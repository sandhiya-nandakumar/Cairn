"""Where simulated rows go. Lite mode writes to the embedded engine; full mode goes through Redpanda."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

TABLES = ["logs", "metrics", "schema_snapshots", "commits", "dependencies", "dq_checks", "pipeline_runs", "sources"]
ROLLUPS = ["metrics_1m", "error_clusters_1m"]


def encode(row: dict) -> str:
    f = lambda v: v.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] if isinstance(v, datetime) else v
    return json.dumps({k: f(v) for k, v in row.items()}, ensure_ascii=False)


def ddl() -> list[str]:
    text = Path(__file__).with_name("schema.sql").read_text()
    text = "\n".join(l for l in text.splitlines() if not l.strip().startswith("--"))
    return [s for s in text.split(";") if s.strip()]


class ChdbStore:
    """Writes to the same in-process ClickHouse engine the lite backend reads from."""

    def __init__(self):
        from cairn.warehouse import embedded_session
        self._run = embedded_session

    def command(self, sql: str):
        self._run(sql)

    def insert_lines(self, table: str, lines: list[str], token: str | None = None):
        s = f" SETTINGS insert_deduplication_token='{token}'" if token else ""
        self._run(f"INSERT INTO cairn.{table}{s} FORMAT JSONEachRow\n" + "\n".join(lines))


class ClickHouseStore:
    def __init__(self, url: str | None = None):
        import clickhouse_connect
        self.client = clickhouse_connect.get_client(dsn=url or os.environ["CAIRN_CLICKHOUSE_WRITER_DSN"], autogenerate_session_id=False)

    def command(self, sql: str):
        self.client.command(sql)

    def insert_lines(self, table, lines, token=None):
        self.client.raw_insert(f"cairn.{table}", insert_block="\n".join(lines).encode(), fmt="JSONEachRow",
                               settings={"insert_deduplication_token": token} if token else None)


class DirectSink:
    """Rows straight into a store."""

    def __init__(self, store): self.store = store

    async def write(self, batch: dict[str, list[dict]]):
        for table, rows in batch.items():
            if rows: self.store.insert_lines(table, [encode(r) for r in rows])

    async def close(self): ...


class RedpandaSink:
    """One topic per table, keyed by service. Awaiting each send is the backpressure: a slow broker slows the producer."""

    def __init__(self, brokers: str): self.brokers, self.producer = brokers, None

    async def write(self, batch):
        import asyncio
        from aiokafka import AIOKafkaProducer
        if self.producer is None:
            self.producer = AIOKafkaProducer(bootstrap_servers=self.brokers, enable_idempotence=True, acks="all",
                                             compression_type="gzip", linger_ms=20)
            await self.producer.start()
        futures = [await self.producer.send(f"cairn.{t}", encode(r).encode(), key=str(r.get("service", t)).encode())
                   for t, rows in batch.items() for r in rows]
        if futures: await asyncio.gather(*futures)

    async def settle(self, batch, store, limit_s=30):
        """Wait until the loader has caught up with this batch, so a demo does not look at half of it."""
        import asyncio
        last = {(t, r["service"]): r for t in ("logs", "metrics") for r in batch.get(t, [])}
        tests = [f"SELECT count() FROM cairn.{t} WHERE service = '{s}' AND " + (f"event_id = '{r['event_id']}'" if t == "logs" else
                 f"metric = '{r['metric']}' AND ts = toDateTime64('{r['ts']:%Y-%m-%d %H:%M:%S}.{r['ts'].microsecond // 1000:03d}', 3, 'UTC')") for (t, s), r in last.items()]
        for _ in range(limit_s * 2):
            tests = [q for q in tests if not int(await asyncio.to_thread(store.client.command, q))]
            if not tests: return
            await asyncio.sleep(.5)

    async def close(self):
        if self.producer: await self.producer.stop()
