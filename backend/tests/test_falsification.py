"""Can Cairn prove itself wrong? Order in time, disconfirming checks, coverage, and approvals that end."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from cairn.models import Diagnosis, Evidence
from cairn.remedy import plan_hash, upgrade
from cairn.service import Conflict
from cairn.tools import make
from cairn.verifier import causal_order, coverage, falsify, verify
from cairn_sim.world import commit
from test_level2 import FAULTS, case
from tests_schema import SCHEMA

T = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


def small(lead_s: float, log="Missing columns: 'hub_id'", kind="LOG"):
    """One commit, one symptom, `lead_s` apart."""
    g = make("GIT", "get_recent_commits", "abc1234 rename hub_id", {"sha": "abc1234", "author": "dev", "message": "rename hub_id", "files": [], "diff": "- hub_id", "origin": "SIMULATED"}, "inventory-db", T)
    at = T + timedelta(seconds=lead_s)
    s = make("LOG", "query_error_clusters", log, {"template": log, "sample": log, "severity": "ERROR", "count": 40, "expected": 0, "signature": "abc", "first_seen": "", "last_seen": ""}, "clickhouse", at) if kind == "LOG" else \
        make("METRIC", "get_metrics_rollup", "errors rose", {"service": "clickhouse", "metric": "insert_errors", "persistent": True, "direction": "up", "baseline": 0, "observed": 9}, "clickhouse", at)
    dep = make("DEP", "get_dependencies", "map", {"edges": [["inventory-db", "clickhouse", "sql"], ["clickhouse", "dbt", "sql"]]})
    d = Diagnosis(root_cause="A rename broke the load", failure_domain="schema_contract", root_service="inventory-db", causal_chain=[], evidence_ids=[g.id, s.id])
    return d, {e.id: e for e in (g, s, dep)}


@pytest.mark.parametrize("lead,want", [(600, "cause_first"), (61, "cause_first"), (59, "within_clock_skew"), (-59, "within_clock_skew"), (-61, "cause_after_symptom")])
def test_order_in_time(lead, want):
    d, led = small(lead)
    o = causal_order(d, led)
    assert o.verdict == want and o.lead_seconds == lead and o.commit_ts == T
    v = verify(d, led, [])[1]
    if want == "cause_after_symptom": assert not v.passed and any("after the first symptom" in c for c in v.contradictions)
    if want == "within_clock_skew": assert v.confidence.score <= .7 and any("too close in time" in c for c in v.confidence.caps)


def test_a_metric_is_only_known_to_the_minute():
    assert causal_order(*small(90, kind="METRIC")).verdict == "within_clock_skew" and causal_order(*small(90)).verdict == "cause_first"


def test_times_come_from_evidence_not_from_the_model():
    d, led = small(-600)
    lie = d.model_copy(update={"causal_chain": [{"order": 1, "ts": T - timedelta(hours=1), "service": "inventory-db", "event": "x", "evidence_ids": d.evidence_ids[:1]}]})
    assert causal_order(Diagnosis.model_validate(lie.model_dump()), led).verdict == "cause_after_symptom"


def test_an_earlier_burst_of_the_same_errors_sinks_the_diagnosis():
    d, led = small(300)
    probe = lambda peak: make("PROBE", "get_prior_occurrences", "p", {"before": peak, "after": 40, "busiest_15_min_before": peak, "busiest_at": "2026-12-25 07:15:00", "minutes_before": 360, "minutes_after": 15, "pivot": "", "services": []})
    for peak, want in ((0, "survived"), (300, "falsified")):
        full = led | {(p := probe(peak)).id: p}; o = causal_order(d, full); f = falsify(d, full, o)
        assert f.verdict == want
        v = verify(d, full, [], o, f)[1]
        assert v.passed is (want == "survived")
    assert "07:15" in f.checks[0].observed and any("disprove" in c for c in v.contradictions)
    assert falsify(d, led, causal_order(d, led)).checks[0].result == "inconclusive"  # history unreadable is not "survived"


async def test_a_recurring_error_is_caught_end_to_end():
    """The same failure burst already happened five hours ago, well before the commit that looks guilty."""
    import random
    from cairn.config import Settings
    from cairn.service import Service
    from cairn.state import State
    from cairn_sim.engine import Engine
    from cairn_sim.sinks import ChdbStore, DirectSink
    from cairn_sim.world import log
    store = ChdbStore(); eng = Engine(store, DirectSink(store), rows=4000); await eng.reset()
    now, r, msg = datetime.now(timezone.utc), random.Random(1), "Traceback: KeyError in merge_stop_list at solver.py line 88"
    burst = lambda ago: [log(now - timedelta(minutes=ago - r.random() * 8), "routing-service", "ERROR", msg, r) for _ in range(120)]
    async def look(old):
        await eng.reset()
        await DirectSink(store).write({"logs": burst(9) + (burst(300) if old else []), "commits": [commit(now - timedelta(minutes=13), "routing-service", "feat: faster merge_stop_list", ["solver.py"], "+ merge_stop_list", r)]})
        svc = Service(Settings(), state=State())
        iid = svc.open_incident([{"service": "routing-service", "metric": "Errors", "onset": (now - timedelta(minutes=9)).isoformat(), "baseline": 0.0, "observed": 0.0, "score": 10.0, "minutes": 0, "source": "alertmanager"}], "alertmanager")
        svc.investigate(iid); await svc.running[iid]; return svc.state.package(iid)[0]
    fresh, again = await look(False), await look(True)
    assert fresh["falsification"]["verdict"] == "survived" and again["falsification"]["verdict"] == "falsified"
    assert again["confidence"]["score"] <= fresh["confidence"]["score"] - .15 and not again["verification"]["passed"]


async def test_blaming_an_effect_is_caught():
    svc, eng, iid, p = await case("schema_drift")
    led = {e["id"]: Evidence.model_validate(e) for e in svc.state.evidence(p["run_id"])}
    late = [i for i, e in led.items() if e.kind in ("LOG", "RUN") and e.service == "dbt" and e.tool != "get_log_samples"]
    wrong = Diagnosis(root_cause="dbt is broken", failure_domain="schema_contract", root_service="dbt", causal_chain=[], evidence_ids=late)
    f = falsify(wrong, led, causal_order(wrong, led))
    assert late and f.verdict in ("falsified", "inconclusive") and any("upstream" in c.question and c.result != "survived" for c in f.checks)


@pytest.mark.parametrize("key", FAULTS)
async def test_every_diagnosis_was_put_to_the_test(key):
    svc, eng, iid, p = await case(key)
    f = p["falsification"]
    Draft202012Validator(SCHEMA).validate(p)
    assert f["verdict"] == "survived" and f["checks"] and f["competing"] and f["would_change_the_diagnosis"]
    ids = {e["id"] for e in svc.state.evidence(p["run_id"])}
    assert all(set(c["evidence_ids"]) <= ids for c in f["checks"] + f["competing"])
    assert p["causal_order"]["verdict"] in ("cause_first", "no_change_event") and p["causal_order"]["symptom_onset_ts"]
    assert p["evidence_coverage"]["score"] == 1 and p["evidence_coverage"]["sources_failed"] == []


async def test_coverage_and_confidence_are_separate():
    _, _, _, p = await case("schema_drift", fault_tools="get_recent_commits,get_pipeline_runs")
    c = p["evidence_coverage"]
    assert set(c["sources_failed"]) == {"commits", "pipeline runs"} and c["score"] == .75 and c["level"] == "partial" and p["confidence"]["score"] <= .65 and c["missing_evidence"] == p["missing_evidence"]
    assert coverage({}, set(), {}).score == 0


# --- approvals that end ---------------------------------------------------------------------------------------------------
def land(svc, eng, service, ago=0):
    import random
    from cairn_sim.sinks import DirectSink
    return DirectSink(eng.store).write({"commits": [commit(datetime.now(timezone.utc) + timedelta(seconds=1 - ago), service, "fix: something else", ["a"], "+ a", random.Random(ago))]})


async def approve(svc, iid):
    p, sha = svc.state.package(iid); return svc.decide(iid, "APPROVE", "Asha", "", sha, p["plan_sha256"])


async def test_a_new_commit_ends_an_approval_and_blocks_a_pending_one():
    svc, eng, iid, p = await case("schema_drift")
    svc.settle(iid); assert (await approve(svc, iid))["approval"]["expires_at"]
    await land(svc, eng, "bi-dashboard"); svc.settle(iid)
    assert svc.state.package(iid)[0]["approval"]["state"] == "APPROVED"  # another service's commit does not matter
    before = svc.checks(iid)["preflight"]; assert before and all(c["passed"] for c in before)
    await land(svc, eng, p["root_service"]); svc.settle(iid)
    q = svc.state.package(iid)[0]; a = q["approval"]
    assert a["state"] == "SUPERSEDED" and a["reviewer"] == "Asha" and "Commit" in a["ended_reason"] and svc.state.incident(iid)["approval"] == "SUPERSEDED"
    assert plan_hash(q) == q["plan_sha256"] and svc.state.audit_entries(iid)[0]["decision"] == "approval.superseded" and svc.state.audit_intact()
    assert any(not c["passed"] for c in svc.checks(iid)["preflight"])
    svc2, eng2, two, r = await case("rate_limit")
    await land(svc2, eng2, r["root_service"])
    with pytest.raises(Conflict, match="landed"): await approve(svc2, two)
    assert svc2.state.package(two)[0]["approval"]["state"] == "PENDING"


async def test_approvals_and_plans_run_out(monkeypatch):
    import cairn.service as sv
    svc, eng, iid, p = await case("auth_expiry", approval_ttl_min=5, plan_ttl_min=30)
    real = sv.now
    monkeypatch.setattr(sv, "now", lambda: real() + timedelta(minutes=31))
    with pytest.raises(Conflict, match="expired"): await approve(svc, iid)
    monkeypatch.setattr(sv, "now", real); await approve(svc, iid)
    monkeypatch.setattr(sv, "now", lambda: real() + timedelta(minutes=6)); svc.settle(iid)
    assert svc.state.package(iid)[0]["approval"]["state"] == "EXPIRED" and svc.state.audit_entries(iid)[0]["decision"] == "approval.expired"
    with pytest.raises(Conflict, match="Already decided"): await approve(svc, iid)


async def test_an_approval_fails_closed_when_commits_cannot_be_read(monkeypatch):
    svc, eng, iid, _ = await case("rate_limit")
    monkeypatch.setattr(svc, "newer_commits", lambda body: 1 / 0)
    with pytest.raises(Conflict, match="could not check"): await approve(svc, iid)


async def test_the_expiry_cannot_be_moved():
    svc, eng, iid, p = await case("auth_expiry")
    p["plan_lock"]["expires_at"] = "2099-01-01T00:00:00Z"
    svc.state.run("UPDATE packages SET body=? WHERE incident_id=?", (json.dumps(p), iid))
    with pytest.raises(Conflict, match="hash"): await approve(svc, iid)


async def test_steps_carry_tags_preflight_checks_and_a_rollback_category():
    _, _, _, p = await case("multi_fault", 6)
    plan = p["remediation_plan"]
    assert [s["rollback"]["category"] for s in plan] == ["reversible", "lossy", "reversible", "manual_only", "lossy", "reversible"]
    assert plan[0]["tags"] == {"blast_radius": "wide", "sla": "breaching"} and plan[2]["tags"]["blast_radius"] == "contained"
    for s in plan: assert s["validation"]["preflight"] and all(c["phase"] == "preflight" and c["passed_at_diagnosis"] for c in s["validation"]["preflight"]) and all(c["phase"] == "post_apply" for c in s["validation"]["checks"])
    assert any("Still broken" in c["name"] for c in plan[0]["validation"]["preflight"]) and any("Still broken" in c["name"] for c in plan[3]["validation"]["preflight"])


def test_contract_2_0_packages_still_open_and_edited_ones_stay_refused():
    raw = json.loads((Path(__file__).parent / "fixtures/package_contract_2_0.json").read_text())
    p = upgrade(json.loads(json.dumps(raw)))
    Draft202012Validator(SCHEMA).validate(p)
    assert raw["schema_version"] == "2.0" and plan_hash(p) == p["plan_sha256"] == p["approval"]["plan_sha256"] and p["falsification"]["verdict"] == "not_tested"
    raw["remediation_plan"][0]["action"] = "Drop the table"
    q = upgrade(raw); assert plan_hash(q) != q["plan_sha256"]
