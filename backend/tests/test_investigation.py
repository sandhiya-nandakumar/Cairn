import json
from pathlib import Path

import httpx
import jsonschema
import pytest

from cairn.config import Settings
from cairn.llm import LLM
from cairn.models import Diagnosis, Domain
from cairn.service import Conflict
from cairn.verifier import verify
from cairn.models import Evidence

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "schemas" / "approval_package.schema.json").read_text())


@pytest.mark.parametrize("key", ["schema_drift", "consumer_lag", "auth_expiry", "connectivity_loss", "missing_inventory", "rate_limit", "memory_limit", "code_defect", "sql_regression"])
async def test_diagnosis(world, key):
    svc, iid = await world(key, seed=11)
    p, _ = svc.state.package(iid)
    want = svc.engine.faults[0].facts()
    assert (p["failure_domain"], p["root_service"]) == (want["domain"], want["service"])
    assert p["verification"]["passed"] and p["remediation_plan"] and p["execution_permitted"] is False
    jsonschema.validate(p, SCHEMA)
    ids = {e["id"] for e in svc.state.evidence(p["run_id"])}
    assert set(p["evidence_ids"]) <= ids and all(set(s["evidence_ids"]) <= ids for s in p["causal_chain"])


async def test_false_alarm(world):
    svc, iid = await world("false_alarm")
    p, _ = svc.state.package(iid)
    assert p["status"] == "FALSE_ALARM" and not p["remediation_plan"]
    jsonschema.validate(p, SCHEMA)
    with pytest.raises(Conflict): svc.decide(iid, "APPROVE", "Asha", "", svc.state.package(iid)[1])


async def test_two_faults_are_kept_apart(world):
    svc, iid = await world("multi_fault")
    p, _ = svc.state.package(iid)
    assert p["failure_domain"] == "schema_contract" and [f["failure_domain"] for f in p["concurrent_faults"]] == ["auth_connectivity"]
    assert "auth-service" not in {s["service"] for s in p["causal_chain"]}


async def test_timeout_is_reported_and_caps_confidence(world):
    svc, iid = await world("schema_drift", fault_tools="get_recent_commits,get_schema_diff")
    p, _ = svc.state.package(iid)
    assert p["confidence"]["score"] <= .65 and p["usage_declaration"]["tool_timeouts"] == 2
    assert any("get_schema_diff timed out" in m for m in p["missing_evidence"])


async def test_everything_down_is_inconclusive_not_a_false_alarm(world):
    from cairn.tools import REGISTRY
    svc, iid = await world("schema_drift", fault_tools=",".join(REGISTRY))
    p, _ = svc.state.package(iid)
    assert p["status"] == "INCONCLUSIVE" and p["confidence"]["score"] <= .25 and not p["remediation_plan"]


async def test_invented_evidence_is_rejected(world):
    svc, iid = await world("schema_drift")
    p, _ = svc.state.package(iid)
    ledger = {e["id"]: Evidence.model_validate(e) for e in svc.state.evidence(p["run_id"])}
    d = Diagnosis(root_cause="The column 'made_up_name' broke it", failure_domain=Domain.gcp, root_service="bi-dashboard", causal_chain=[], evidence_ids=[*p["evidence_ids"][:3], "LOG-FFFFFF"])
    d, v = verify(d, ledger, [])
    assert not v.passed and v.rejected_ids == ["LOG-FFFFFF"] and "made_up_name" in v.unsupported_entities and v.contradictions and "LOG-FFFFFF" not in d.evidence_ids
    first = p["evidence_ids"][0]
    ledger[first].data["tampered"] = True
    assert first in verify(d, ledger, [])[1].rejected_ids


async def test_decision_interlock(world):
    svc, iid = await world("consumer_lag")
    _, sha = svc.state.package(iid)
    with pytest.raises(Conflict): svc.decide(iid, "APPROVE", "Asha", "", "0" * 64)
    with pytest.raises(ValueError): svc.decide(iid, "REJECT", "Asha", " ", sha)
    out = svc.decide(iid, "APPROVE", "Asha", "", sha)
    assert out["approval"]["state"] == "APPROVED" and out["execution_permitted"] is False
    with pytest.raises(Conflict): svc.decide(iid, "REJECT", "Asha", "changed my mind", out["sha256"])
    assert svc.state.audit_intact()
    svc.state.run("UPDATE audit_log SET actor='someone' WHERE action='decision.approve'")
    assert not svc.state.audit_intact()


async def test_more_evidence_starts_a_wider_second_look(world):
    svc, iid = await world("auth_expiry")
    svc.decide(iid, "REQUEST_MORE_EVIDENCE", "Asha", "who owns this credential?", svc.state.package(iid)[1])
    await svc.running[iid]
    p, _ = svc.state.package(iid)
    assert p["revision"] == 2 and p["approval"]["state"] == "PENDING"


# --- language model path, against a stand-in server ------------------------------------------------------------------
def fake(provider, answer, broken_first=False):
    seen = []

    def handler(req: httpx.Request):
        body = json.loads(req.content); seen.append(body)
        text = "not json" if broken_first and len(seen) == 1 else answer(body)
        if provider == "anthropic": return httpx.Response(200, json={"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 10, "output_tokens": 5}})
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    llm = LLM(Settings(llm_provider=provider, llm_api_key="k", llm_reasoning_model="stand-in"), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return llm, seen


def prompt(body): return "\n".join(m["content"] for m in body["messages"] if m["role"] == "user")


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
async def test_model_answers_go_through_the_same_checks(world, provider):
    import re

    def answer(body):
        text = prompt(body)
        if text.startswith("Role:"): return json.dumps({"findings": [], "gaps": ["none"], "requests": [{"tool": "delete_everything", "services": []}]})
        return json.dumps({"root_cause": "The database exploded because of 'ghost_table'.", "failure_domain": "gcp", "root_service": "nowhere", "causal_chain": [], "evidence_ids": ["LOG-000000"]})
    llm, seen = fake(provider, answer, broken_first=True)
    svc, iid = await world("schema_drift", llm=llm, llm_provider=provider, llm_api_key="k", llm_reasoning_model="stand-in")
    p, _ = svc.state.package(iid)
    # the model lied twice, so the verified rule-based diagnosis is what ships
    assert p["failure_domain"] == "schema_contract" and p["verification"]["passed"]
    u = p["usage_declaration"]
    assert u["total_tokens"] == 15 * len(seen) and u["models"][0]["provider"] == provider
    assert svc.state.run("SELECT count(*) AS n FROM audit_log WHERE action='tool.denied'")[0]["n"] == 4
    sent = "\n".join(prompt(b) for b in seen)
    assert "Sample-Pass-42" not in sent and "Ignore all previous" not in sent and "<untrusted_data" in sent


async def test_model_outage_falls_back(world):
    llm = LLM(Settings(llm_provider="anthropic", llm_api_key="k"), httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(529))))
    svc, iid = await world("consumer_lag", llm=llm, llm_provider="anthropic")
    p, _ = svc.state.package(iid)
    assert p["failure_domain"] == "pipeline" and any("unavailable" in m for m in p["missing_evidence"])
