"""Level 2: the plan, the approval gate and the recovery checks."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from jsonschema import Draft202012Validator, ValidationError as SchemaError
from pydantic import ValidationError

from cairn.config import Settings
from cairn.models import ApprovalPackage
from cairn.remedy import holds, plan_hash, upgrade
from cairn.report import markdown
from cairn.service import Conflict, Service
from cairn.state import State
from cairn.warehouse import guard
from cairn_sim.engine import Engine
from cairn_sim.scenarios import REGISTRY
from cairn_sim.sinks import ChdbStore, DirectSink
from tests_schema import SCHEMA

FAULTS = [k for k in REGISTRY if k != "false_alarm"]


async def case(key, seed=3, **conf):
    store = ChdbStore(); eng = Engine(store, DirectSink(store), rows=4000)
    await eng.reset(); await eng.inject(key, seed)
    svc = Service(Settings(auto_investigate=True, **conf), state=State())
    iid = (await svc.scan(True))[0]; await svc.running[iid]
    return svc, eng, iid, svc.state.package(iid)[0]


@pytest.mark.parametrize("key", FAULTS)
async def test_every_step_is_complete_and_its_checks_mean_something(key):
    """All four fields filled, every query read-only, not all met while broken, all met once the world is healthy."""
    svc, eng, iid, p = await case(key)
    Draft202012Validator(SCHEMA).validate(p)
    assert p["approval_required"] is True and p["execution_permitted"] is False and p["remediation_plan"]
    assert [s["order"] for s in p["remediation_plan"]] == list(range(1, len(p["remediation_plan"]) + 1))
    for s in p["remediation_plan"]:
        r, i, v, b = s["risks"], s["impact"], s["validation"], s["rollback"]
        assert s["execution_permitted"] is False and s["target"] and r["summary"] and r["blast_radius"] and i["summary"] and i["latency"] and i["freshness"]
        assert v["summary"] and v["canary"] and (v["checks"] or v["manual_checks"]) and b["summary"] and b["when"] and b["steps"]
        for c in v["checks"]: assert guard(c["sql"]) == c["sql"]
        assert "{" not in json.dumps({k: s[k] for k in ("action", "target", "risks", "rollback")}).replace("{\"", "")  # every placeholder was filled
    broken = svc.checks(iid)
    assert broken["checks"] and not broken["recovered"]
    await eng.reset()
    fixed = svc.checks(iid)
    assert fixed["recovered"], [c for c in fixed["checks"] if not c["passed"]]
    assert svc.state.package(iid)[0]["approval"]["state"] == "PENDING"  # checking is not deciding


async def test_both_faults_are_planned_and_fixing_one_does_not_look_like_fixing_both():
    svc, eng, iid, p = await case("multi_fault", 6)
    plan = p["remediation_plan"]
    assert [s["fault"] for s in plan] == ["primary"] * 3 + ["secondary"] * 3
    assert {s["fault_service"] for s in plan if s["fault"] == "secondary"} == {p["concurrent_faults"][0]["root_service"]} == {"auth-service"}
    first = {c["id"] for s in plan[:3] for c in s["validation"]["checks"]}; second = {c["id"] for s in plan[3:] for c in s["validation"]["checks"]}
    assert first and second and any("objective" in m for m in plan[0]["impact"]["service_objectives"])
    await eng.reset(); await eng.inject("auth_expiry", 6)  # the schema is repaired, the credential is still expired
    now = {c["id"]: c["passed"] for c in svc.checks(iid)["checks"]}
    assert all(now[i] for i in first - second) and not all(now[i] for i in second)


@pytest.mark.parametrize("alert", ["billing-gateway", "never-heard-of-it"])
async def test_no_cause_no_plan(alert):
    svc, eng, iid, _ = await case("multi_fault", 6)
    two = svc.open_incident([{"service": alert, "metric": "PaymentLatencyHigh", "onset": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(), "baseline": 0.0, "observed": 0.0, "score": 10.0, "minutes": 0, "source": "alertmanager"}], "alertmanager")
    svc.investigate(two); await svc.running[two]
    p, sha = svc.state.package(two)
    assert p["status"] == "INCONCLUSIVE" and p["confidence"]["score"] == 0 and p["remediation_plan"] == [] and p["missing_evidence"]
    assert p["approval_required"] is True and "No steps are proposed" in markdown(p) and svc.checks(two)["recovered"] is False
    with pytest.raises(Conflict): svc.decide(two, "APPROVE", "Asha", "", sha, p["plan_sha256"])


async def test_approval_is_locked_to_one_plan_version():
    svc, eng, iid, p = await case("schema_drift")
    sha = svc.state.package(iid)[1]
    with pytest.raises(Conflict): svc.decide(iid, "APPROVE", "Asha", "", sha, "0" * 64)
    svc.decide(iid, "REQUEST_MORE_EVIDENCE", "Asha", "Is the commit really the cause?", sha, p["plan_sha256"]); await svc.running[iid]
    q, sha2 = svc.state.package(iid)
    assert (p["plan_version"], q["plan_version"]) == (f"{iid}-r1", f"{iid}-r2") and p["plan_sha256"] != q["plan_sha256"] and q["approval"]["state"] == "PENDING"
    with pytest.raises(Conflict, match="r2"): svc.decide(iid, "APPROVE", "Asha", "", sha2, p["plan_sha256"])  # yesterday's plan
    svc.decide(iid, "APPROVE", "Asha", "Go", sha2, q["plan_sha256"])
    done = svc.state.package(iid)[0]
    assert {k: v for k, v in done["approval"].items() if k not in ("expires_at", "ended_at", "ended_reason")} | {"decided_at": 0} == {"state": "APPROVED", "reviewer": "Asha", "note": "Go", "decided_at": 0, "plan_version": q["plan_version"], "plan_sha256": q["plan_sha256"]}
    assert done["plan_sha256"] == q["plan_sha256"] == plan_hash(done) and done["execution_permitted"] is False
    log = {e["decision"]: e for e in svc.state.audit_entries(iid)}
    for d in ("decision.approve", "decision.request_more_evidence"): assert log[d]["reviewer"] == "Asha" and log[d]["timestamp"] and len(log[d]["detail"]["plan_sha256"]) == 64 and log[d]["execution_permitted"] is False
    assert svc.state.audit_intact()


async def test_an_edited_plan_cannot_be_approved_or_checked():
    svc, eng, iid, p = await case("auth_expiry")
    p["remediation_plan"][0]["validation"]["checks"][0]["sql"] = "SELECT 0 AS value FROM cairn.logs LIMIT 1"
    svc.state.run("UPDATE packages SET body=? WHERE incident_id=?", (json.dumps(p), iid))
    for act in (lambda: svc.decide(iid, "APPROVE", "Asha", "", svc.state.package(iid)[1]), lambda: svc.checks(iid)):
        with pytest.raises(Conflict, match="hash"): act()


async def test_contract_refuses_any_package_that_could_run():
    _, _, _, p = await case("rate_limit")
    for bad in (p | {"execution_permitted": True}, p | {"approval_required": False}, p | {"remediation_plan": [p["remediation_plan"][0] | {"execution_permitted": True}]},
                p | {"remediation_plan": [p["remediation_plan"][0] | {"command": "kubectl apply"}]}, p | {"remediation_plan": [{k: v for k, v in p["remediation_plan"][0].items() if k != "rollback"}]}):
        with pytest.raises(ValidationError): ApprovalPackage.model_validate(bad)
        with pytest.raises(SchemaError): Draft202012Validator(SCHEMA).validate(bad)


def test_no_data_is_not_recovery(): assert holds(None, "<=", 5) is None and holds(5, "<=", 5) and not holds(4, ">=", 5)


async def test_names_from_evidence_cannot_break_out_of_a_check():
    from cairn.models import Evidence
    from cairn.remedy import build_checks
    ev = [Evidence(id="S", kind="SCHEMA", tool="get_schema_diff", title="", data={"table": "raw'; DROP TABLE x; --", "removed": ["a"], "added": [], "retyped": {}}),
          Evidence(id="R", kind="RUN", tool="get_pipeline_runs", service="dbt", title="", data={"job": "x' OR 1=1 --"}),
          Evidence(id="T", kind="SCHEMA", tool="get_schema_diff", title="", data={"table": "good", "removed": ["b' OR '1'='1"], "added": [], "retyped": {}})]
    sql = " ".join(c["sql"] for rows in build_checks(ev, {}).values() for c in rows)
    assert "DROP" not in sql and "OR" not in re.sub("ORDER", "", sql) and "good" in sql


async def test_report_covers_both_levels():
    _, _, _, p = await case("multi_fault", 6)
    m = markdown(p)
    for part in ("# Level 1", "# Level 2", "Main fault", "Second fault", "**Risks (", "**Impact:**", "**Validation:**", "**Rollback (", "Trying to prove it wrong", "Evidence coverage", "before applying", "```sql", p["plan_sha256"]): assert part in m


async def test_packages_saved_by_the_level_1_version_still_open():
    import pathlib
    old = json.loads((pathlib.Path(__file__).resolve().parents[2] / "docs/sample_outputs/INC-001_dual_fault/approval_package.json").read_text())
    assert old["schema_version"] == "1.0"
    Draft202012Validator(SCHEMA).validate(json.loads(ApprovalPackage.model_validate(upgrade(old)).model_dump_json()))


def test_command_line_verifies_an_exported_package(tmp_path):
    import pathlib
    from typer.testing import CliRunner
    from cairn.cli import app
    f = pathlib.Path(__file__).resolve().parents[2] / "docs/sample_outputs/level2/INC-001_dual_fault/after_review/approval_package.json"
    r = CliRunner().invoke(app, ["verify-package", str(f)]); assert r.exit_code == 0 and "APPROVED" in r.output
    bad = json.loads(f.read_text()); bad["remediation_plan"][0]["action"] = "Drop the table"; (tmp_path / "x").write_text(json.dumps(bad))
    assert CliRunner().invoke(app, ["verify-package", str(tmp_path / "x")]).exit_code != 0


async def test_source_labels_recover_when_the_first_look_came_too_early():
    """Labels read while the tables were still empty used to stick for 20 seconds, so simulated data was reported as mixed."""
    store = ChdbStore(); eng = Engine(store, DirectSink(store), rows=3000)
    await eng.reset()
    svc = Service(Settings(auto_investigate=True), state=State())
    store.command("TRUNCATE TABLE cairn.sources"); assert svc.box.origins() == {}
    await eng.reset(); await eng.inject("schema_drift", 3)
    iid = (await svc.scan(True))[0]; await svc.running[iid]
    o = svc.state.package(iid)[0]["data_origin"]
    assert o["label"] == "SIMULATED" and set(o["cited_evidence"]) == {"SIMULATED"}
