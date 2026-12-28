"""Level 2: turns a diagnosis into a plan a person can review, check and undo. Nothing here can carry a plan out.

Steps come from runbooks. Impact comes from measured readings against the service objectives. Every validation check is a
SELECT that passes the same guard as the agents' queries, and is run once at diagnosis to record what it says today.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import yaml

from .models import Check, Evidence, Impact, RemediationStep, Risks, Rollback, Tags, Validation
from .reasoner import graph_of
from .warehouse import guard

SAFE = re.compile(r"^[\w.\- /]{1,120}$")  # names that may appear inside a generated query
WINDOW = 5


@lru_cache
def objectives(folder: Path) -> dict[str, dict]:
    f = folder / "service_objectives.yaml"
    return yaml.safe_load(f.read_text()) if f.exists() else {}


def holds(value: float | None, op: str, target: float) -> bool | None:
    """None means no data. Silence is not proof that a fix worked."""
    if value is None: return None
    return {"<=": value <= target, ">=": value >= target, "=": value == target, ">": value > target, "<": value < target, "!=": value != target}[op]


def num(v: float) -> str: return f"{v:,.0f}" if abs(v) >= 100 or v == int(v) else f"{v:.3g}"


# --- checks --------------------------------------------------------------------------------------------------------------
def _metric(service, metric, slo, baseline, direction) -> dict:
    if slo: op, target, unit, name = slo["op"], float(slo["target"]), slo["unit"], f"{service} {slo['label']}"
    else: op, target, unit, name = ("<=", round(max(baseline * 1.5, baseline), 4), "", f"{service} {metric}") if direction == "up" else (">=", round(baseline * .75, 4), "", f"{service} {metric}")
    return {"name": f"{name}, average of the last {WINDOW} minutes", "op": op, "target": target, "unit": unit,
            "sql": f"SELECT sum(total) / sum(points) AS value FROM cairn.metrics_1m WHERE service = '{service}' AND metric = '{metric}' AND minute >= now() - INTERVAL {WINDOW} MINUTE"}


def build_checks(evidence: list[Evidence], slos: dict) -> dict[str, list[dict]]:
    """Read-only checks by kind, derived from what this fault actually changed."""
    out: dict[str, list[dict]] = {"errors": [], "metrics": [], "schema": [], "runs": [], "quality": []}
    ok = lambda *names: all(isinstance(n, str) and SAFE.match(n) for n in names)
    quality = "SELECT argMax({col}, ts) AS value FROM cairn.dq_checks WHERE table_name = '{t}' AND check_name = '{c}'"
    for e in evidence:
        d = e.data
        if e.kind == "LOG" and e.tool == "query_error_clusters" and ok(e.service) and re.fullmatch("[a-j]{1,20}", d["signature"]):
            sig = "".join(str(ord(c) - 97) for c in d["signature"])
            text = re.sub(r"\s+", " ", re.sub(r"<\w+>", "…", d["template"])).strip()
            text = text if len(text) <= 70 else text[:70].rsplit(" ", 1)[0] + " …"
            out["errors"].append({"name": f"{e.service} errors like “{text}”, last {WINDOW} minutes", "op": "<=", "target": float(round(d["expected"] / 6)), "unit": "lines",
                                  "sql": f"SELECT sum(hits) AS value FROM cairn.error_clusters_1m WHERE service = '{e.service}' AND signature = {sig} AND minute >= now() - INTERVAL {WINDOW} MINUTE"})
        elif e.kind == "METRIC" and ok(d["service"], d["metric"]):
            out["metrics"].append(_metric(d["service"], d["metric"], slos.get(d["service"], {}).get(d["metric"]), d["baseline"], d["direction"]))
        elif e.kind == "SCHEMA" and e.tool == "get_schema_diff" and ok(d["table"]):
            for col in d["removed"]:
                if ok(col): out["schema"].append({"name": f"{d['table']} has the column {col} in its latest schema", "op": "=", "target": 1.0, "unit": "",
                    "sql": f"SELECT countIf(column_name = '{col}') AS value FROM cairn.schema_snapshots WHERE table_name = '{d['table']}' AND captured_at = (SELECT max(captured_at) FROM cairn.schema_snapshots WHERE table_name = '{d['table']}')"})
            out["quality"].append({"name": f"{d['table']} row count against the expected count, latest check", "op": ">=", "target": .8, "unit": "", "sql": quality.format(col="observed", t=d["table"], c="row_count_ratio")})
        elif e.kind == "RUN" and ok(e.service, d["job"]):
            out["runs"].append({"name": f"{d['job']} succeeded on its latest run", "op": "=", "target": 1.0, "unit": "",
                                "sql": f"SELECT argMax(status = 'success', ts) AS value FROM cairn.pipeline_runs WHERE service = '{e.service}' AND job = '{d['job']}'"})
        elif e.kind == "DQ" and ok(d["table"], d["check"]):
            out["quality"].append({"name": f"{d['table']} passes its {d['check'].replace('_', ' ')} check, latest result", "op": "=", "target": 1.0, "unit": "", "sql": quality.format(col="status = 'pass'", t=d["table"], c=d["check"])})
    for k, rows in out.items(): out[k] = list({r["sql"]: r for r in rows if guard(r["sql"])}.values())[:4]
    return out


def read_value(box, sql: str) -> float | None:
    rows = box.q(sql)
    try: v = float(rows[0]["value"])
    except (IndexError, KeyError, TypeError, ValueError): return None
    return round(v, 4) if v == v else None


def run_checks(box, plan: list[dict], phase: str = "checks") -> list[dict]:
    """Runs a stored plan's checks again, or its `preflight` ones. The stored text goes through the guard like any other query."""
    seen = {}
    for s in plan:
        for c in s["validation"][phase]:
            if c["id"] in seen: continue
            v = read_value(box, guard(c["sql"]))
            seen[c["id"]] = {"id": c["id"], "name": c["name"], "op": c["op"], "target": c["target"], "unit": c["unit"], "sql": c["sql"], "value": v, "passed": holds(v, c["op"], c["target"])}
    return list(seen.values())


# --- plan ----------------------------------------------------------------------------------------------------------------
def measured(box, services: list[str], slos: dict) -> list[dict]:
    """Current readings for every objective of the affected services."""
    out = []
    for s in services:
        for m, o in slos.get(s, {}).items():
            v = read_value(box, _metric(s, m, o, 0, "")["sql"])
            if v is not None: out.append({**o, "service": s, "value": v, "ok": holds(v, o["op"], o["target"])})
    return out


def plan_for(box, ledger, faults: list[dict], slos: dict) -> list[RemediationStep]:
    """faults: [{service, domain, entity, evidence_ids, book}], primary first. One combined, ordered plan."""
    g, steps, ids, before = graph_of(ledger), [], {}, {}
    since = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def preflight(**c) -> Check:
        if c["sql"] not in before:
            v = read_value(box, guard(c["sql"]))
            before[c["sql"]] = Check(id=f"P{len(before) + 1}", phase="preflight", observed_at_diagnosis=v, passed_at_diagnosis=holds(v, c["op"], c["target"]), **c)
        return before[c["sql"]]
    for n, f in enumerate(faults):
        fill = lambda t: t.replace("{entity}", f["entity"]).replace("{service}", f["service"])
        lst = lambda v: [fill(x) for x in v]
        reach = [s for s in g.reach(f["service"])]
        evidence = [ledger[i] for i in f["evidence_ids"] if i in ledger]
        touched = list(dict.fromkeys([f["service"], *(e.service for e in evidence if e.service), *(e.data["service"] for e in evidence if e.kind == "METRIC")]))
        kinds, now = build_checks(evidence, slos), measured(box, touched, slos)
        missed = [f"{r['service']} {r['label']}: {num(r['value'])} {r['unit']}".rstrip() + f", objective {r['op']} {num(r['target'])}" for r in now if r["ok"] is False]
        facts = lambda kind: "; ".join(f"{r['service']} {r['label']} is {num(r['value'])} {r['unit']}".rstrip() + f" (objective {r['op']} {num(r['target'])})" for r in now if r["kind"] == kind)
        for k, s in enumerate(f["book"].data["steps"]):
            checks = []
            for kind in s["verify"]:
                for c in kinds[kind]:
                    if c["sql"] not in ids:
                        v = read_value(box, c["sql"])
                        ids[c["sql"]] = Check(id=f"C{len(ids) + 1}", observed_at_diagnosis=v, passed_at_diagnosis=holds(v, c["op"], c["target"]), **c)
                    checks.append(ids[c["sql"]])
            pre = [preflight(name=f"No commit on {f['service']} since the diagnosis", op="=", target=0.0, unit="commits",
                             sql=f"SELECT count() AS value FROM cairn.commits WHERE service = '{f['service']}' AND ts > toDateTime('{since}', 'UTC')")] if SAFE.match(f["service"]) else []
            if not k and (still := next((c for c in checks if c.passed_at_diagnosis is False), None)):  # later steps start from a system step 1 has already changed
                pre.append(preflight(name=f"Still broken: {still.name}", op={"<=": ">", ">=": "<", "=": "!="}[still.op], target=still.target, unit=still.unit, sql=still.sql))
            manual = lst(s["manual"])
            if not checks and not manual: manual = ["No machine check fits this evidence; ask the service owner to confirm recovery"]
            summary = f"{len(checks)} read-only {'query' if len(checks) == 1 else 'queries'} must meet their target" + (f", and {len(manual)} item{'s' * (len(manual) > 1)} to confirm by hand" if manual else "") if checks else f"{len(manual)} item{'s' * (len(manual) > 1)} to confirm by hand"
            wide = s["reaches"] == "downstream"  # a CI check or an alert changes nothing downstream today
            add = lambda text, fact: f"{text}. Today: {fact}" if fact and wide else text
            steps.append(RemediationStep(
                order=len(steps) + 1, fault="secondary" if n else "primary", fault_service=f["service"], action=fill(s["action"]), target=fill(s["target"]), source_id=f["book"].id,
                tags=Tags(blast_radius="contained" if not wide or len(reach) < 2 else "downstream" if len(reach) < 4 else "wide", sla="breaching" if missed else "within_objective" if now else "not_measured"),
                risks=Risks(level=s["risk_level"], summary=fill(s["risks"]), side_effects=lst(s["side_effects"]), blast_radius=reach if wide else [f["service"]]),
                impact=Impact(summary=fill(s["impact"]), latency=add(fill(s["latency"]), facts("latency")), freshness=add(fill(s["freshness"]), facts("freshness")),
                              downstream_consumers=[x for x in reach if x != f["service"]] if wide else [], service_objectives=missed),
                validation=Validation(summary=summary, canary=fill(s["canary"]), preflight=pre, checks=checks, manual_checks=manual),
                rollback=Rollback(category=s["rollback_category"], summary=fill(s["rollback"]), when=fill(s["rollback_when"]), preconditions=lst(s["preconditions"]), steps=lst(s["rollback_steps"]))))
    return steps


HASHED = ("incident_id", "revision", "root_cause", "failure_domain", "root_service", "remediation_plan", "plan_lock")


def plan_hash(p: dict, keys: tuple = HASHED) -> str:
    """SHA-256 over the diagnosis and the plan. A decision, an audit entry and an exported file can all be compared by it."""
    body = {k: p[k] for k in keys}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def upgrade(p: dict) -> dict:
    """Reads a package saved under contract 1.0 or 2.0, so a database from an earlier version still opens. What was never recorded is said to be so, not guessed."""
    v = p.get("schema_version")
    if v not in ("1.0", "2.0"): return p
    from .models import LEVELS
    old = p.get("plan_sha256", "")
    honest = v == "1.0" or plan_hash(p, HASHED[:-1]) == old
    if v == "1.0":
        plan = []
        for s in p.pop("remediation"):
            level, _, text = s["risks"].partition(". ")
            plan.append(RemediationStep(order=s["order"], fault_service=p["root_service"], action=s["action"], target=p["root_service"], source_id=s["source_id"], tags=Tags(blast_radius="contained", sla="not_measured"),
                                        risks=Risks(level=level.lower() if level.lower() in ("low", "medium", "high") else "medium", summary=text or s["risks"]),
                                        impact=Impact(summary=s["impact"], latency="Not recorded", freshness="Not recorded"),
                                        validation=Validation(summary=s["validation"], canary="Not recorded", manual_checks=[s["validation"]]),
                                        rollback=Rollback(category="manual_only", summary=s["rollback"], when="Validation fails")).model_dump(mode="json"))
        p |= {"remediation_plan": plan, "approval_required": True, "plan_version": f"{p['incident_id']}-r{p['revision']}"}
    for s in p["remediation_plan"]:
        s.setdefault("tags", {"blast_radius": "contained", "sla": "not_measured"}); s["rollback"].setdefault("category", "manual_only")
    made = datetime.fromisoformat(p["created_at"].replace("Z", "+00:00"))
    p |= {"schema_version": "2.1", "levels": {k: list(v) for k, v in LEVELS.items()},
          "causal_order": {"verdict": "not_established", "note": f"Not recorded under contract {v}"}, "falsification": {"verdict": "not_tested"},
          "evidence_coverage": {"score": 0.0, "level": "thin", "sources_queried": [], "sources_succeeded": [], "missing_evidence": p["missing_evidence"]},
          "plan_lock": {"covers": list(HASHED), "diagnosed_at": p["created_at"], "expires_at": (made + timedelta(minutes=240)).isoformat(), "plan_ttl_minutes": 240, "approval_ttl_minutes": 60,
                        "superseded_by_commits_on": sorted({s["fault_service"] for s in p["remediation_plan"]})}}
    from .models import ApprovalPackage
    p = ApprovalPackage.model_validate(p | {"plan_sha256": ""}).model_dump(mode="json")
    p["plan_sha256"] = plan_hash(p) if honest else old  # an edited plan stays refused
    if p["approval"]["plan_sha256"] and p["approval"]["plan_sha256"] == old: p["approval"]["plan_sha256"] = p["plan_sha256"]
    return p
