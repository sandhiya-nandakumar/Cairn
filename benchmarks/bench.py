"""Throughput, query latency and investigation time on a large seed. Writes docs/benchmark_results.json.

    python benchmarks/bench.py --rows 1000000
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path += [str(ROOT / "backend"), str(ROOT / "data_sim")]
os.environ |= {"CAIRN_DATA_DIR": tempfile.mkdtemp(), "CAIRN_LLM_PROVIDER": "offline"}

from cairn.config import Settings  # noqa: E402
from cairn.service import Service  # noqa: E402
from cairn.state import State, now  # noqa: E402
from cairn.tools import Before, Nothing, Samples, Window  # noqa: E402
from cairn.warehouse import embedded_session as sql  # noqa: E402
from cairn_sim.engine import Engine  # noqa: E402
from cairn_sim.ingest import Loader  # noqa: E402
from cairn_sim.sinks import ChdbStore, DirectSink, encode  # noqa: E402
from cairn_sim.world import live_tick  # noqa: E402

p95 = lambda v: sorted(v)[max(0, int(len(v) * .95) - 1)]


async def main(a):
    import random
    out = {"machine": f"{platform.machine()}, {os.cpu_count()} cores", "engine": "embedded ClickHouse " + sql("SELECT version()").strip('"\n'), "log_rows": a.rows}
    store = ChdbStore(); eng = Engine(store, DirectSink(store), rows=a.rows)
    t = time.perf_counter(); await eng.reset(); out["seed_seconds"] = round(time.perf_counter() - t, 2)
    out["bytes_per_row_on_disk"] = round(float(sql("SELECT sum(bytes_on_disk) / sum(rows) FROM system.parts WHERE active AND database='cairn' AND table='logs'")), 1)

    # streaming loader, including JSON decoding, checkpoints, dedup tokens and both rollups
    class Mem:
        def __init__(self, r): self.r = r
        async def read(self, t, p, s, n, end=None): return self.r[s:s + n], min(len(self.r), s + n)

    class Ck(dict):
        def get(self, t, p): return super().get((t, p), (0, None))
        def intend(self, t, p, e): self[t, p] = (self.get(t, p)[0], e)
        def commit(self, t, p, e): self[t, p] = (e, None)
    rng, base = random.Random(1), now() - timedelta(hours=5)
    rows = [encode(r).encode() for i in range(a.stream // 500) for r in live_tick(base + timedelta(seconds=i * 5), rng, lines=500)["logs"]]
    ld = Loader(Mem(rows), store, Ck(), batch=10000)
    t = time.perf_counter()
    while await ld.step("cairn.logs", 0): ...
    out["loader_rows_per_second"] = round(len(rows) / (time.perf_counter() - t))

    # end to end over the Kafka protocol: idempotent producer, consumer, checkpoints, ClickHouse and rollups
    try:
        from aiokafka import AIOKafkaConsumer, TopicPartition
        from confluent_kafka import Producer
        from cairn_sim.ingest import RedpandaLog, pump
        from cairn_sim.sinks import RedpandaSink
        mock = Producer({"test.mock.num.brokers": 1, "bootstrap.servers": "unused"})
        addr = f"127.0.0.1:{next(iter(mock.list_topics(timeout=10).brokers.values())).port}"
        batch = {"logs": [r for i in range(a.kafka // 500) for r in live_tick(base + timedelta(seconds=i * 5), rng, lines=500)["logs"]]}
        sink, tps = RedpandaSink(addr), [TopicPartition("cairn.logs", p) for p in range(4)]
        t = time.perf_counter(); await sink.write(batch); sent = time.perf_counter() - t; await sink.close()
        c = AIOKafkaConsumer(bootstrap_servers=addr, enable_auto_commit=False, auto_offset_reset="earliest"); await c.start(); c.assign(tps)
        ld, got = Loader(RedpandaLog(c), store, Ck(), batch=5000), 0
        while n := await pump(c, tps, ld): got += n
        whole = time.perf_counter() - t; await c.stop()
        assert got == len(batch["logs"]), (got, len(batch["logs"]))
        out["kafka_protocol"] = {"broker": "librdkafka mock, not Redpanda", "events": got, "producer_events_per_second": round(got / sent), "end_to_end_events_per_second": round(got / whole), "lost": len(batch["logs"]) - got}
    except ImportError: out["kafka_protocol"] = "skipped: pip install confluent-kafka aiokafka"

    await eng.inject("schema_drift", 5)
    svc = Service(Settings(), state=State()); w = Window(start=now() - timedelta(minutes=27), end=now())
    sig = svc.box.query_error_clusters(w)[0]
    calls = {"get_metrics_rollup": w, "query_error_clusters": w, "get_schema_diff": w, "get_recent_commits": w, "get_pipeline_runs": w, "get_data_quality": w,
             "get_dependencies": Nothing(), "list_tables": Nothing(), "get_prior_occurrences": Before(start=w.start - timedelta(hours=6), end=w.end, pivot=w.start, services=[sig.service], signatures=[sig.data["signature"]]), "get_log_samples": Samples(**w.model_dump() | {"services": [sig.service]}, signature=sig.data["signature"])}
    lat = {}
    for name, arg in calls.items():
        v = []
        for _ in range(a.repeat):
            t = time.perf_counter(); getattr(svc.box, name)(arg); v.append((time.perf_counter() - t) * 1000)
        lat[name] = round(p95(v), 1)
    out["tool_p95_ms"] = lat
    ms, toks, tools = [], 0, []
    for _ in range(a.repeat):
        iid = (await svc.scan(force=True))[0]; await svc.running[iid]
        u = svc.state.package(iid)[0]["usage_declaration"]; ms.append(u["latency_ms"]); toks += u["total_tokens"]; tools.append(u["tool_calls_total"])
    out["investigation_ms"] = {"median": sorted(ms)[len(ms) // 2], "p95": p95(ms)}
    out["tool_calls_per_investigation"], out["model_tokens"] = max(tools), toks
    out["model_versions"] = u["versions"]
    out["investigations"] = a.repeat
    print(json.dumps(out, indent=2)); (ROOT / "docs" / "benchmark_results.json").write_text(json.dumps(out, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("--rows", type=int, default=1_000_000); p.add_argument("--stream", type=int, default=100_000); p.add_argument("--kafka", type=int, default=20_000); p.add_argument("--repeat", type=int, default=30)
    asyncio.run(main(p.parse_args()))
