"""The healthy world: services, dependencies, tables, and what normal looks like."""
from __future__ import annotations

import hashlib
import random
import re
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

DEPENDENCIES = [
    ("auth-service", "source-api", "oauth"),
    ("inventory-db", "source-api", "jdbc"),
    ("source-api", "redpanda", "produce"),
    ("redpanda", "clickhouse", "consume"),
    ("redpanda", "routing-service", "consume"),
    ("gcs-landing", "clickhouse", "external-load"),
    ("clickhouse", "dbt", "sql"),
    ("dbt", "bi-dashboard", "sql"),
]
SERVICES = sorted({s for d in DEPENDENCIES for s in d[:2]})

# service -> metric -> (mean, relative noise)
METRICS = {
    "source-api": {"requests_per_min": (1200, .05), "error_rate": (.004, .15), "latency_p95_ms": (180, .06)},
    "auth-service": {"token_refresh_success": (.999, .0004), "latency_p95_ms": (40, .06)},
    "inventory-db": {"active_connections": (45, .08), "query_latency_ms": (12, .08)},
    "redpanda": {"consumer_lag": (150, .10), "throughput_rps": (950, .05)},
    "gcs-landing": {"objects_per_min": (60, .06), "error_rate": (.002, .15)},
    "clickhouse": {"rows_inserted_per_min": (57000, .05), "insert_errors": (.2, .3), "query_p95_ms": (90, .07)},
    "dbt": {"models_failed": (0, 0), "run_duration_s": (95, .05)},
    "bi-dashboard": {"freshness_min": (4, .08), "null_ratio": (.01, .1)},
    "routing-service": {"error_rate": (.003, .15), "memory_mb": (512, .04)},
}

TABLES = {
    "raw_shipments": ("source-api", {"shipment_id": "String", "origin_hub": "String", "dest_hub": "String",
                                     "status_code": "UInt16", "eta_utc": "DateTime", "weight_kg": "Float64"}),
    "raw_scans": ("source-api", {"scan_id": "String", "shipment_id": "String", "hub_id": "String",
                                 "scanned_at": "DateTime", "scan_type": "String"}),
    "raw_inventory": ("inventory-db", {"sku": "String", "hub_id": "String", "qty_on_hand": "Int32",
                                       "reorder_point": "Int32", "updated_at": "DateTime"}),
    "fct_deliveries": ("dbt", {"shipment_id": "String", "hub_id": "String", "delivered_at": "DateTime",
                               "is_late": "UInt8"}),
}

# Everyday noise. It includes personal data and credentials so the sanitizer has real work on a quiet day.
# (All values are documentation examples, not live credentials.)
NOISE = {
    "source-api": [("INFO", "GET /v1/shipments/{n} 200 in {n}ms"), ("INFO", "published batch of {n} events"),
                   ("WARN", "slow upstream response {n}ms on /v1/hubs"),
                   ("WARN", "notification bounced for priya.raman@example.com phone +91 98400 12345")],
    "auth-service": [("INFO", "issued token for client {n}"), ("WARN", "clock skew of {n}ms tolerated")],
    "inventory-db": [("INFO", "checkpoint complete: wrote {n} buffers"), ("WARN", "autovacuum took {n}ms on stock_ledger")],
    "redpanda": [("INFO", "segment rolled at offset {n}"), ("WARN", "leadership transfer took {n}ms")],
    "gcs-landing": [("INFO", "finalized object part-{n}.parquet"), ("WARN", "retrying upload attempt {n}")],
    "clickhouse": [("INFO", "merged {n} parts"), ("WARN", "too many parts warning threshold {n}"),
                   ("ERROR", "transient socket reset by peer after {n}ms, retried")],
    "dbt": [("INFO", "OK created view model stg_{n}"), ("WARN", "model has {n} unused sources")],
    "bi-dashboard": [("INFO", "rendered tile {n}"), ("WARN", "cache miss ratio {n}")],
    "routing-service": [("INFO", "planned {n} routes"), ("ERROR", "route solver fell back to heuristic for stop {n}"),
                        ("WARN", "debug dump leaked aws_access_key_id=AKIAIOSFODNN7EXAMPLE in request {n}")],
}
NOISE_COMMITS = [
    ("docs: refresh onboarding notes", ["docs/onboarding.md"], "+ Added a paragraph on local setup"),
    ("test: widen fixture coverage", ["tests/test_fixtures.py"], "+ def test_empty_payload(): ..."),
    ("chore: bump linter", [".pre-commit-config.yaml"], "- rev: v0.5.1\n+ rev: v0.5.4"),
    ("style: sort imports", ["app/__init__.py"], "- import sys, os\n+ import os\n+ import sys"),
]


def template_of(message: str) -> str:
    """Collapse the variable parts of a log line so repeats share one signature."""
    t = re.sub(r"\b\d{4}-\d\d-\d\d[T ][\d:.]+Z?", "<ts>", message)
    t = re.sub(r"\b[0-9a-f]{8,}\b", "<hex>", t)
    return re.sub(r"\d+(?:\.\d+)?", "<n>", t)[:400]


def log(ts: datetime, service: str, severity: str, message: str, rng: random.Random) -> dict:
    eid = hashlib.sha1(f"{ts.isoformat()}{service}{message}{rng.random()}".encode()).hexdigest()[:16]
    return {"ts": ts, "service": service, "severity": severity, "event_id": eid,
            "template": template_of(message), "message": message, "host": f"{service}-{rng.randint(1, 3)}"}


def metric(ts, service, name, value) -> dict:
    return {"ts": ts, "service": service, "metric": name, "value": float(value)}


def snapshot(ts: datetime, tables: dict | None = None) -> list[dict]:
    return [{"captured_at": ts, "table_name": t, "column_name": c, "data_type": d, "owner_service": owner}
            for t, (owner, cols) in (tables or TABLES).items() for c, d in cols.items()]


def commit(ts, service, message, files, diff, rng, author="dev") -> dict:
    sha = hashlib.sha1(f"{ts}{message}{rng.random()}".encode()).hexdigest()[:10]
    return {"ts": ts, "sha": sha, "author": author, "service": service, "message": message, "files": files, "diff": diff, "origin": "SIMULATED"}


def healthy_checks(ts: datetime, rng: random.Random) -> list[dict]:
    rows = []
    for t, (owner, _) in TABLES.items():
        rows.append({"ts": ts, "service": owner, "table_name": t, "check_name": "null_ratio", "status": "pass",
                     "observed": round(rng.uniform(.002, .01), 4), "expected": .02, "detail": ""})
        rows.append({"ts": ts, "service": owner, "table_name": t, "check_name": "row_count_ratio", "status": "pass",
                     "observed": round(rng.uniform(.95, 1.05), 3), "expected": .8, "detail": ""})
    return rows


def healthy_runs(ts: datetime, rng: random.Random) -> list[dict]:
    return [{"ts": ts, "service": s, "job": j, "status": "success", "duration_s": round(rng.gauss(95, 5), 1),
             "rows_out": rng.randint(54000, 60000), "error": ""}
            for s, j in (("dbt", "dbt_hourly"), ("clickhouse", "load_raw"))]


def live_tick(ts: datetime, rng: random.Random, muted: set[tuple[str, str]] = frozenset(), lines: int = 40) -> dict[str, list[dict]]:
    """One tick of ordinary traffic. `muted` metrics are being driven by an active fault instead."""
    logs = []
    for _ in range(lines):
        s = rng.choice(SERVICES)
        weights = [20 if sev == "INFO" else 1 for sev, _ in NOISE[s]]
        sev, tpl = rng.choices(NOISE[s], weights)[0]
        logs.append(log(ts - timedelta(seconds=rng.random() * 5), s, sev, tpl.replace("{n}", str(rng.randint(1, 9999))), rng))
    mets = [metric(ts, s, m, max(0, mean * (1 + rng.gauss(0, noise))))
            for s, ms in METRICS.items() for m, (mean, noise) in ms.items() if (s, m) not in muted]
    return {"logs": logs, "metrics": mets}


def baseline_sql(rows: int, hours: int, end: datetime) -> list[str]:
    """Server-side generation of the healthy history. This is what makes a 1M-row seed take seconds."""
    span = hours * 3600
    end_s = end.strftime("%Y-%m-%d %H:%M:%S")
    entries = []  # (service, severity, template, weight)
    for s, items in NOISE.items():
        for sev, tpl in items:
            entries.append((s, sev, tpl, {"INFO": 200, "WARN": 4, "ERROR": 2}[sev]))
    wheel = [i for i, e in enumerate(entries) for _ in range(e[3])]
    q = lambda v: "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"
    arr = lambda k: "[" + ",".join(q(e[k]) for e in entries) + "]"
    sql = [f"""
INSERT INTO cairn.logs (ts, service, severity, event_id, template, message, host)
WITH {arr(0)} AS svc, {arr(1)} AS sev, {arr(2)} AS tpl, {wheel} AS wheel
SELECT toDateTime64('{end_s}', 3, 'UTC') - toIntervalMillisecond(rand64(1) % {span * 1000}) AS ts,
       svc[k] AS service, sev[k] AS severity, hex(cityHash64(number, {end_s!r})) AS event_id,
       replaceRegexpAll(replaceAll(tpl[k], '{{n}}', '0'), '\\\\d+(\\\\.\\\\d+)?', '<n>') AS template,
       replaceAll(tpl[k], '{{n}}', toString(rand(2) % 10000)) AS message,
       concat(service, '-', toString(1 + rand(3) % 3)) AS host
FROM (SELECT number, wheel[1 + rand(4) % length(wheel)] + 1 AS k FROM numbers({rows}))"""]
    for s, ms in METRICS.items():
        for m, (mean, noise) in ms.items():
            sql.append(f"""
INSERT INTO cairn.metrics SELECT toDateTime64('{end_s}', 3, 'UTC') - toIntervalSecond(number * 15), '{s}', '{m}',
       greatest(0, {mean} * (1 + {noise} * randNormal(0, 1))) FROM numbers({span // 15})""")
    return sql


def baseline_rows(hours: int, end: datetime, rng: random.Random) -> dict[str, list[dict]]:
    out = {"schema_snapshots": [], "commits": [], "dq_checks": [], "pipeline_runs": [],
           "sources": [{"service": s, "origin": "SIMULATED", "detail": "cairn_sim"} for s in SERVICES],
           "dependencies": [{"upstream": a, "downstream": b, "kind": k} for a, b, k in DEPENDENCIES]}
    for h in range(hours, 0, -1):
        ts = end - timedelta(hours=h) + timedelta(minutes=rng.randint(0, 20))
        out["schema_snapshots"] += snapshot(ts)
        out["dq_checks"] += healthy_checks(ts, rng)
        out["pipeline_runs"] += healthy_runs(ts, rng)
        msg, files, diff = rng.choice(NOISE_COMMITS)
        out["commits"].append(commit(ts, rng.choice(SERVICES), msg, files, diff, rng, author="kavin@example.com"))
    return out
