import json
import os
import time
import uuid

import pytest

from cairn.warehouse import embedded_session as sql
from cairn_sim.ingest import Loader, ParquetArchive, PostgresCheckpoints
from cairn_sim.sinks import ChdbStore, ddl
from cairn_sim.world import template_of


DAY = time.strftime('%Y-%m-%d', time.gmtime())  # recent, because old rows expire on arrival


class MemoryLog:
    def __init__(self, rows): self.rows = rows

    async def read(self, topic, part, start, limit, end=None):
        stop = min(len(self.rows), end if end is not None else start + limit)
        return self.rows[start:stop], stop


class MemoryCheckpoints:
    def __init__(self): self.d, self.dead = {}, []
    def get(self, t, p): return self.d.get((t, p), (0, None))
    def intend(self, t, p, end): self.d[t, p] = (self.get(t, p)[0], end)
    def commit(self, t, p, end): self.d[t, p] = (end, None)
    def dead_letter(self, t, p, s, rows): self.dead += rows


def lines(n, tag):
    return [json.dumps({"ts": f"{DAY} 00:00:{i % 60:02d}.000", "service": tag, "severity": "ERROR", "event_id": f"{tag}{i}", "template": template_of("boom 1"), "message": "boom", "host": "h"}).encode() for i in range(n)]


def counts(tag):
    raw = int(sql(f"SELECT count() FROM cairn.logs WHERE service='{tag}'"))
    return raw, int(sql(f"SELECT sum(hits) FROM cairn.error_clusters_1m WHERE service='{tag}'") or 0)


@pytest.fixture(params=["memory", "postgres"])
def checkpoints(request):
    if request.param == "memory": return MemoryCheckpoints()
    dsn = os.getenv("CAIRN_TEST_POSTGRES_DSN")
    if not dsn: pytest.skip("set CAIRN_TEST_POSTGRES_DSN to test against PostgreSQL")
    return PostgresCheckpoints(dsn)


@pytest.mark.parametrize("crash", ["before_insert", "after_insert", "after_archive"])
async def test_crash_replay_never_double_counts(checkpoints, crash):
    for s in ddl(): sql(s)
    tag, topic = f"t{uuid.uuid4().hex[:8]}", "cairn.logs"
    part = int(uuid.uuid4().int % 1_000_000)
    store, log = ChdbStore(), MemoryLog(lines(250, tag))

    class Boom(Exception): ...

    class Store:
        def insert_lines(self, *a, **k):
            if crash == "before_insert": raise Boom
            store.insert_lines(*a, **k)
            if crash == "after_insert": raise Boom

    class Archive:
        def put(self, *a): raise Boom
    with pytest.raises(Boom): await Loader(log, Store(), checkpoints, Archive(), batch=100).step(topic, part)
    again = Loader(log, store, checkpoints, batch=100)  # a new process
    await again.recover(topic, part)
    while await again.step(topic, part): ...
    assert counts(tag) == (250, 250)  # raw rows and the rollup agree


async def test_bad_rows_go_to_dead_letters():
    for s in ddl(): sql(s)
    ck, tag = MemoryCheckpoints(), f"t{uuid.uuid4().hex[:8]}"
    await Loader(MemoryLog([b"{broken", *lines(3, tag)]), ChdbStore(), ck).step("cairn.logs", 0)
    assert ck.dead == [b"{broken"] and counts(tag)[0] == 3


def test_archive_and_compaction():
    endpoint = os.getenv("CAIRN_TEST_S3_ENDPOINT")
    if not endpoint: pytest.skip("set CAIRN_TEST_S3_ENDPOINT to test against MinIO")
    a = ParquetArchive(endpoint, "minioadmin", "minioadmin", bucket=f"t-{uuid.uuid4().hex[:8]}")
    for i in range(5): a.put("logs", f"x-{i}", [l.decode() for l in lines(10, "z")])
    a.put("logs", "x-4", [l.decode() for l in lines(10, "z")])  # a replay overwrites
    assert a.compact("logs", min_files=5) == 5
    names = [o.object_name for o in a.m.list_objects(a.bucket, recursive=True)]
    import io
    import pyarrow.parquet as pq
    assert len(names) == 1 and pq.read_table(io.BytesIO(a.m.get_object(a.bucket, names[0]).read())).num_rows == 50


async def test_state_on_postgres(world):
    dsn = os.getenv("CAIRN_TEST_POSTGRES_DSN")
    if not dsn: pytest.skip("set CAIRN_TEST_POSTGRES_DSN to test against PostgreSQL")
    from cairn.state import State
    svc, iid = await world("schema_drift", state=State(dsn))
    p, sha = svc.state.package(iid)
    assert p["status"] == "DIAGNOSED" and "PostgreSQL" in p["usage_declaration"]["external_services"]
    svc.decide(iid, "APPROVE", "Asha", "", sha)
    assert svc.state.incidents(approval="APPROVED")[0]["id"] == iid and svc.state.audit_intact() and svc.state.events(iid)
