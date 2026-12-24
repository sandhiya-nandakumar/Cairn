"""Redpanda -> ClickHouse + MinIO loader with crash recovery.

Order of operations for each batch:
  1. write the intended offset range to PostgreSQL
  2. insert into ClickHouse with a deduplication token derived from that range
  3. write the Parquet file, whose name is also derived from that range
  4. advance the checkpoint
A crash at any point replays the *same* range with the *same* token, so ClickHouse drops the duplicate block
(including its rollups) and the Parquet object is overwritten with identical content.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
from pathlib import Path
from typing import Protocol

from .sinks import TABLES

log = logging.getLogger("cairn.ingest")


class Log(Protocol):
    async def read(self, topic: str, part: int, start: int, limit: int, end: int | None = None) -> tuple[list[bytes], int]: ...


class Loader:
    def __init__(self, source: Log, store, checkpoints, archive=None, batch: int = 5000):
        self.source, self.store, self.ck, self.archive, self.batch = source, store, checkpoints, archive, batch

    async def recover(self, topic: str, part: int):
        start, intent = self.ck.get(topic, part)
        if intent is not None:
            log.warning("replaying unfinished batch %s/%s %s-%s", topic, part, start, intent)
            rows, _ = await self.source.read(topic, part, start, self.batch, end=intent)
            self._load(topic, part, start, intent, rows)

    async def step(self, topic: str, part: int) -> int:
        start, _ = self.ck.get(topic, part)
        rows, end = await self.source.read(topic, part, start, self.batch)
        if not rows: return 0
        self.ck.intend(topic, part, end)
        self._load(topic, part, start, end, rows)
        return len(rows)

    def _load(self, topic, part, start, end, rows):
        table = topic.split(".", 1)[1]
        good, bad = [], []
        for r in rows:
            try: good.append(json.dumps(json.loads(r), ensure_ascii=False))
            except ValueError: bad.append(r)
        name = f"{topic}-{part}-{start:012d}-{end:012d}"
        if good:
            self.store.insert_lines(table, good, token=name)
            if self.archive: self.archive.put(table, name, good)
        if bad: self.ck.dead_letter(topic, part, start, bad)
        self.ck.commit(topic, part, end)


class PostgresCheckpoints:
    DDL = """CREATE TABLE IF NOT EXISTS ingest_checkpoints (topic text, part int, next_offset bigint NOT NULL DEFAULT 0,
             intent_end bigint, updated_at timestamptz DEFAULT now(), PRIMARY KEY (topic, part));
             CREATE TABLE IF NOT EXISTS dead_letters (id bigserial PRIMARY KEY, topic text, part int, batch_start bigint, payload bytea)"""

    def __init__(self, dsn: str):
        import psycopg
        self.c = psycopg.connect(dsn, autocommit=True)
        self.c.execute(self.DDL)

    def get(self, t, p):
        return self.c.execute("SELECT next_offset, intent_end FROM ingest_checkpoints WHERE topic=%s AND part=%s", (t, p)).fetchone() or (0, None)

    def intend(self, t, p, end):
        self.c.execute("INSERT INTO ingest_checkpoints(topic,part,intent_end) VALUES(%s,%s,%s) ON CONFLICT(topic,part) DO UPDATE SET intent_end=excluded.intent_end", (t, p, end))

    def commit(self, t, p, end):
        self.c.execute("UPDATE ingest_checkpoints SET next_offset=%s, intent_end=NULL, updated_at=now() WHERE topic=%s AND part=%s", (end, t, p))

    def dead_letter(self, t, p, start, rows):
        with self.c.cursor() as cur:
            cur.executemany("INSERT INTO dead_letters(topic,part,batch_start,payload) VALUES(%s,%s,%s,%s)", [(t, p, start, r) for r in rows])


class ParquetArchive:
    """Cold copy of the raw rows. Expiry is a bucket lifecycle rule; compact() merges small files per day."""

    def __init__(self, endpoint, key, secret, bucket="cairn-raw", retention_days=90, secure=False):
        from minio import Minio
        from minio.commonconfig import ENABLED, Filter
        from minio.lifecycleconfig import Expiration, LifecycleConfig, Rule
        self.m, self.bucket = Minio(endpoint, access_key=key, secret_key=secret, secure=secure), bucket
        if not self.m.bucket_exists(bucket): self.m.make_bucket(bucket)
        self.m.set_bucket_lifecycle(bucket, LifecycleConfig([Rule(ENABLED, rule_filter=Filter(prefix="raw/"), rule_id="expire-raw",
                                                                  expiration=Expiration(days=retention_days))]))

    def _write(self, path, table):
        import pyarrow.parquet as pq
        buf = io.BytesIO()
        pq.write_table(table, buf, compression="zstd")
        self.m.put_object(self.bucket, path, io.BytesIO(buf.getvalue()), buf.tell())

    def put(self, table, name, lines):
        import pyarrow as pa
        rows = [json.loads(l) for l in lines]
        day = str(rows[0].get("ts") or rows[0].get("captured_at") or "unknown")[:10]
        self._write(f"raw/{table}/dt={day}/{name}.parquet", pa.Table.from_pylist(rows))

    def compact(self, table: str, min_files: int = 20) -> int:
        import pyarrow as pa
        import pyarrow.parquet as pq
        merged, days = 0, {}
        for o in self.m.list_objects(self.bucket, f"raw/{table}/", recursive=True):
            days.setdefault(o.object_name.rsplit("/", 1)[0], []).append(o.object_name)
        for day, names in days.items():
            small = sorted(n for n in names if "/compact-" not in n)
            if len(small) < min_files: continue
            parts = []
            for n in small:
                r = self.m.get_object(self.bucket, n)
                parts.append(pq.read_table(io.BytesIO(r.read())))
                r.close(); r.release_conn()
            first, last = small[0].rsplit("/", 1)[1][:-8], small[-1].rsplit("/", 1)[1][:-8]
            self._write(f"{day}/compact-{first}__{last}.parquet", pa.concat_tables(parts, promote_options="permissive"))
            for n in small: self.m.remove_object(self.bucket, n)
            merged += len(small)
        return merged


class RedpandaLog:
    def __init__(self, consumer): self.c = consumer

    async def read(self, topic, part, start, limit, end=None):
        from aiokafka import TopicPartition
        tp = TopicPartition(topic, part)
        self.c.seek(tp, start)
        out, pos = [], start
        while end is None or pos < end:
            got = (await self.c.getmany(tp, timeout_ms=2000 if end is None else 5000, max_records=limit)).get(tp, [])
            if not got: break
            for r in got:
                if end is not None and r.offset >= end: return out, end
                out.append(r.value); pos = r.offset + 1
            if end is None: break
        return out, pos


async def pump(consumer, tps, loader) -> int:
    """One pass over every partition. Returns the number of rows loaded."""
    moved = 0
    ends = await consumer.end_offsets(tps)  # skip idle partitions instead of waiting on each one
    consumer.pause(*tps)
    for tp in tps:
        if ends[tp] <= loader.ck.get(tp.topic, tp.partition)[0]: continue
        consumer.resume(tp)
        moved += await loader.step(tp.topic, tp.partition)
        consumer.pause(tp)
    return moved


async def patiently(what: str, make, limit_s=90):
    """Stores start in any order. Wait for each one instead of exiting, which would fail `docker compose up --wait`."""
    for left in range(limit_s, 0, -2):
        try: return await asyncio.to_thread(make)
        except Exception as e:
            if left <= 2: raise
            log.info("waiting for %s (%s)", what, type(e).__name__); await asyncio.sleep(2)


async def main():
    from aiokafka import AIOKafkaConsumer, TopicPartition
    from aiokafka.admin import AIOKafkaAdminClient, NewTopic
    from .sinks import ClickHouseStore, ddl
    logging.basicConfig(level="INFO")
    brokers, parts = os.environ["CAIRN_BROKERS"], int(os.getenv("CAIRN_TOPIC_PARTITIONS", "3"))
    store = await patiently("ClickHouse", ClickHouseStore)
    for s in ddl(): store.command(s)
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    await admin.start()
    have = set(await admin.list_topics())
    await admin.create_topics([NewTopic(f"cairn.{t}", parts, 1) for t in TABLES if f"cairn.{t}" not in have])
    await admin.close()
    archive = await patiently("MinIO", lambda: ParquetArchive(os.environ["CAIRN_S3_ENDPOINT"], os.environ["CAIRN_S3_KEY"], os.environ["CAIRN_S3_SECRET"],
                             retention_days=int(os.getenv("CAIRN_ARCHIVE_DAYS", "90")))) if os.getenv("CAIRN_S3_ENDPOINT") else None
    tps = [TopicPartition(f"cairn.{t}", p) for t in TABLES for p in range(parts)]
    # Offsets live in PostgreSQL, next to the intent record, so the consumer-group commit is not used.
    consumer = AIOKafkaConsumer(bootstrap_servers=brokers, enable_auto_commit=False, auto_offset_reset="earliest")
    await consumer.start()
    consumer.assign(tps)
    loader = Loader(RedpandaLog(consumer), store, PostgresCheckpoints(os.environ["CAIRN_POSTGRES_DSN"]), archive,
                    int(os.getenv("CAIRN_INGEST_BATCH", "5000")))
    for tp in tps: await loader.recover(tp.topic, tp.partition)
    log.info("loader ready on %d partitions", len(tps))
    loops = 0
    while True:
        moved = await pump(consumer, tps, loader)
        Path("/tmp/cairn-ingest-alive").touch()  # read by the container health check
        loops += 1
        if archive and loops % 500 == 0:
            for t in ("logs", "metrics"): await asyncio.to_thread(archive.compact, t)
        if not moved: await asyncio.sleep(.5)


if __name__ == "__main__":
    asyncio.run(main())
