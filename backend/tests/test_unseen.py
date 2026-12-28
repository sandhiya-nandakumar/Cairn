"""Alerts and failures that match none of the simulator's presets, plus the real-source hooks and the streaming path."""
import json
import random
from datetime import datetime, timedelta, timezone

import httpx
import jsonschema
import pytest

from cairn.sanitizer import clean_text
from tests_schema import SCHEMA

UTC = timezone.utc


@pytest.fixture
async def alerted():
    """alerted(service, alert, rows) -> package, for an external alert over a healthy world plus `rows`."""
    from cairn.config import Settings
    from cairn.service import Service
    from cairn.state import State
    from cairn_sim.engine import Engine
    from cairn_sim.sinks import ChdbStore, DirectSink

    async def go(service, alert, logs=(), **cfg):
        from cairn_sim.world import log
        store, now, r = ChdbStore(), datetime.now(UTC), random.Random(5)
        await Engine(store, DirectSink(store), rows=8000).reset()
        rows = [log(now - timedelta(seconds=r.random() * 580), s, "ERROR", m, r) for s, m in logs for _ in range(60)]
        if rows: await DirectSink(store).write({"logs": rows})
        svc = Service(Settings(**cfg), state=State())
        iid = svc.open_incident([{"service": service, "metric": alert, "onset": (now - timedelta(minutes=10)).isoformat(), "baseline": 0.0, "observed": 0.0, "score": 10.0,
                                  "minutes": 0, "source": "alertmanager"}], "alertmanager")
        svc.investigate(iid); await svc.running[iid]
        p, _ = svc.state.package(iid)
        jsonschema.validate(p, SCHEMA)
        assert p["execution_permitted"] is False
        return p
    return go


async def test_alert_without_telemetry_is_never_called_a_false_alarm(alerted):
    p = await alerted("billing-gateway", "PaymentLatencyHigh")
    assert p["status"] == "INCONCLUSIVE" and p["confidence"]["level"] == "low" and not p["remediation_plan"]
    assert any("billing-gateway sent no logs or metrics" in m for m in p["missing_evidence"])
    assert any("neither confirmed nor dismissed" in m for m in p["missing_evidence"])
    assert p["title"] == "Unexplained alert on billing-gateway"


async def test_unrelated_fault_is_not_blamed(alerted):
    p = await alerted("billing-gateway", "PaymentLatencyHigh", [("source-api", "429 Too Many Requests from maps: quota exceeded")])
    assert p["status"] == "INCONCLUSIVE" and p["failure_domain"] == "undetermined" and p["confidence"]["level"] == "low" and not p["remediation_plan"]
    assert [f["root_service"] for f in p["concurrent_faults"]] == ["source-api"]
    assert any("No evidence links" in m for m in p["missing_evidence"])


async def test_alert_downstream_of_a_fault_is_linked(alerted):
    p = await alerted("bi-dashboard", "Stale", [("source-api", "429 Too Many Requests from maps: quota exceeded")])
    assert (p["failure_domain"], p["root_service"]) == ("rate_limit", "source-api")


async def test_alert_on_a_healthy_service_is_inconclusive(alerted):
    p = await alerted("dbt", "SomethingOdd")
    assert p["status"] == "INCONCLUSIVE" and not any("sent no logs" in m for m in p["missing_evidence"])


@pytest.mark.parametrize("service,line,domain", [
    ("clickhouse", "No space left on device while writing part tmp_merge_7", "infra_config"),
    ("billing-gateway", "x509: certificate has expired or is not yet valid for payments.internal", "auth_connectivity"),
    ("gcs-landing", "BigQuery job failed: Access Denied: Table acme:ops.daily permission bigquery.tables.getData", "gcp"),
    ("routing-service", "java.lang.NullPointerException at com.acme.Router.plan(Router.java:88)", "code_defect")])
async def test_unseen_failures_are_classified_from_their_text(alerted, service, line, domain):
    p = await alerted(service, "Unknown", [(service, line)])
    assert (p["failure_domain"], p["root_service"]) == (domain, service)
    assert p["confidence"]["score"] <= .5 and p["missing_evidence"]  # one kind of evidence is not enough to be sure
    if service == "billing-gateway": assert any("not in the dependency map" in m for m in p["missing_evidence"])


async def test_text_that_fits_no_domain_is_admitted(alerted):
    p = await alerted("source-api", "WidgetFailures", [("source-api", "flux capacitor misaligned at stage delta")])
    assert p["failure_domain"] == "undetermined" and p["status"] == "INCONCLUSIVE" and not p["remediation_plan"]
    assert "flux capacitor" in p["root_cause"]


async def test_cut_tokens_are_masked_in_every_output(alerted):
    parts = ["eyJhbGciOiJIUzI1NiJ9.eyJzdW", "AKIAIOSFODNN7", "ghp_abcd1234ef"]
    p = await alerted("source-api", "Leak", [("source-api", f"429 too many requests, header {x}") for x in parts])
    for x in ("eyJ", "AKIA", "ghp_"): assert x not in json.dumps(p)


@pytest.mark.parametrize("text", ["eyJhbGciOiJIUzI<n>NiJ<n>.eyJzdWIi", "dump eyJhbGciOi", "AKIAIOSFODNN<n>EXAMPLE", "ghp_abcd<n>efgh<n>", "sk-proj<n>abcd<n>efgh", "Bearer abcd<n>efghijkl"])
def test_partial_tokens(text): assert "[MASKED:" in clean_text(text)[0]


@pytest.mark.parametrize("text", ["constraint pk_shipments_hub violated", "stage sk-learn-pipeline", "table rk_ranking_view", "the word keyJump"])
def test_ordinary_names_are_not_tokens(text): assert clean_text(text)[0] == text


async def test_usage_declaration_is_complete(alerted):
    u = (await alerted("dbt", "X"))["usage_declaration"]
    assert u["reasoning_mode"] == "rules_fallback" and u["total_tokens"] == 0 and u["models"][0]["model"].startswith("cairn-rules")
    assert set(u["tool_calls"]) == set(u["tool_latency_ms"]) and u["tool_calls_total"] == sum(u["tool_calls"].values()) and u["latency_ms"] > 0
    assert u["prompt_version"] and u["prompts_sha256"] and u["config_sha256"]


# --- real sources ------------------------------------------------------------------------------------------------------
async def test_host_metrics_and_reset(monkeypatch):
    from cairn.warehouse import embedded_session as sql
    from cairn_sim.engine import Engine
    from cairn_sim.sinks import ChdbStore, DirectSink
    monkeypatch.setenv("CAIRN_LIVE_HOST", "1")
    store = ChdbStore(); e = Engine(store, DirectSink(store), rows=1000)
    await e.reset(); await e.tick()
    n = lambda: int(sql("SELECT count() FROM cairn.metrics WHERE startsWith(service, 'host-')"))
    assert n() == 3
    await e.reset(); assert n() == 3


async def test_github_reader_only_gets():
    from cairn_sim.live import GitHubCommits, LiveSources
    calls = []

    def handler(req):
        calls.append(req.method)
        c = {"sha": "a" * 40, "commit": {"message": "fix: x", "author": {"name": "Dev"}, "committer": {"date": "2026-12-24T01:00:00Z"}}}
        return httpx.Response(200, json=[c] if req.url.path.endswith("/commits") else {**c, "files": [{"filename": "a.py", "patch": "-a\n+b"}]})
    live = LiveSources([GitHubCommits("acme/pipeline", client=httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler)))])
    row = (await live.collect(datetime.now(UTC)))["commits"][0]
    assert row["service"] == "pipeline" and row["files"] == ["a.py"] and set(calls) == {"GET"}
    live.due = dict.fromkeys(live.due, 0)
    assert await live.collect(datetime.now(UTC)) == {}  # nothing new the second time

    broken = LiveSources([GitHubCommits("acme/x", client=httpx.Client(base_url="https://x", transport=httpx.MockTransport(lambda r: httpx.Response(403))))])
    assert await broken.collect(datetime.now(UTC)) == {}


# --- streaming, over the real Kafka protocol ---------------------------------------------------------------------------
async def test_producer_to_consumer_over_kafka_protocol():
    confluent = pytest.importorskip("confluent_kafka")
    from aiokafka import AIOKafkaConsumer, TopicPartition
    from cairn.warehouse import embedded_session as sql
    from cairn_sim.ingest import Loader, RedpandaLog, pump
    from cairn_sim.scenarios import SchemaDrift
    from cairn_sim.sinks import ChdbStore, RedpandaSink, ddl
    from test_ingest import MemoryCheckpoints
    broker = confluent.Producer({"test.mock.num.brokers": 1, "bootstrap.servers": "unused"})
    addr = f"127.0.0.1:{next(iter(broker.list_topics(timeout=10).brokers.values())).port}"
    for s in ddl(): sql(s)
    for t in ("logs", "metrics", "error_clusters_1m", "metrics_1m"): sql(f"TRUNCATE TABLE cairn.{t}")
    t0 = datetime.now(UTC) - timedelta(minutes=3)
    batch = {k: v for k, v in SchemaDrift(1, t0).minute(2, t0).items() if k in ("logs", "metrics")}
    sink = RedpandaSink(addr); await sink.write(batch); await sink.close()
    c = AIOKafkaConsumer(bootstrap_servers=addr, enable_auto_commit=False, auto_offset_reset="earliest"); await c.start()
    try:
        tps = [TopicPartition(f"cairn.{t}", p) for t in batch for p in range(4)]
        c.assign(tps)
        ld = Loader(RedpandaLog(c), ChdbStore(), MemoryCheckpoints(), batch=10)
        total = 0
        while n := await pump(c, tps, ld): total += n
        assert total == sum(map(len, batch.values()))
    finally: await c.stop()
    assert int(sql("SELECT count() FROM cairn.logs")) == int(sql("SELECT sum(hits) FROM cairn.error_clusters_1m")) == len(batch["logs"])
