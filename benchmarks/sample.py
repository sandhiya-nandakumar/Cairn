"""Saves the combined Level 1 + Level 2 samples to docs/sample_outputs/level2/, or to level2/live_llm/ when a model answered.

    python benchmarks/sample.py            # uses whatever model .env configures; rules mode when none is set

INC-001: two faults at once, sent back for more evidence, approved, then checked again after the simulator was restored.
INC-002: an outside alert about a service nobody has connected, while INC-001's faults are active.
"""
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ |= {"CAIRN_DATA_DIR": tempfile.mkdtemp(), "CAIRN_DETECT_EVERY_S": "3600", "CAIRN_ADMIN_TOKEN": "", "CAIRN_WEBHOOK_TOKEN": "", "CAIRN_REVIEWER_TOKEN": ""}
from fastapi.testclient import TestClient  # noqa: E402

from cairn.lite import app  # noqa: E402

BASE = ROOT / "docs" / "sample_outputs" / "level2"
ok = lambda r: r if r.status_code < 400 else sys.exit(f"{r.status_code}: {r.text[:300]}")

with TestClient(app) as c:
    get = lambda p: ok(c.get(p)).json()

    def finished(iid, revision=1):
        for _ in range(1800):
            p = get(f"/api/incidents/{iid}")["package"]
            if p and p["revision"] >= revision: time.sleep(.3); return p
            time.sleep(.1)
        sys.exit("The investigation did not finish. Check the key and model name.")

    def folder(iid):  # filed by what really happened, not by what was configured
        return BASE / ("live_llm" if get(f"/api/incidents/{iid}")["package"]["usage_declaration"]["mode"].startswith("live_llm") else ".")

    def save(iid, to):
        to.mkdir(parents=True, exist_ok=True)
        for kind, file in (("package", "approval_package.json"), ("report", "report.md"), ("trace", "reasoning_trace.json")):
            (to / file).write_text(ok(c.get(f"/api/incidents/{iid}/export/{kind}")).text)
        p = json.loads((to / "approval_package.json").read_text()); u = p["usage_declaration"]
        print(f"{to.relative_to(ROOT)}: {p['status']}, {p['confidence']['score']:.0%}, {len(p['remediation_plan'])} steps, {p['approval']['state']}, {u['mode']}, {u['total_tokens']} tokens")

    write = lambda to, name, body: (to / name).write_text(json.dumps(body, indent=2, ensure_ascii=False))
    decide = lambda iid, what, note="": ok(c.post(f"/api/incidents/{iid}/decision", json={"decision": what, "reviewer": "Demo reviewer", "note": note, "sha256": get(f"/api/incidents/{iid}")["sha256"], "plan_sha256": get(f"/api/incidents/{iid}")["package"]["plan_sha256"]}))

    ok(c.post("/sim/inject", json={"scenario": "multi_fault", "seed": 6}))
    one = ok(c.post("/api/detect?force=true")).json()["opened"][0]; finished(one)
    out = folder(one) / "INC-001_dual_fault"; save(one, out)
    at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    two = ok(c.post("/api/webhooks/alertmanager", json={"alerts": [{"status": "firing", "labels": {"alertname": "PaymentLatencyHigh", "service": "billing-gateway"}, "startsAt": at}]})).json()["incident_id"]; finished(two)
    save(two, folder(two) / "INC-002_unseen_alert")

    after = out / "after_review"
    decide(one, "REQUEST_MORE_EVIDENCE", "Look again before we act: is the expired credential part of the same change?"); finished(one, 2)
    decide(one, "APPROVE", "Two separate faults confirmed. Schema owner takes steps 1 to 3, identity team steps 4 to 6.")
    save(one, after)
    write(after, "checks_while_broken.json", ok(c.post(f"/api/incidents/{one}/checks")).json())
    ok(c.post("/sim/reset"))  # stands in for the engineers applying the plan; Cairn has no part in it
    write(after, "checks_after_fix.json", ok(c.post(f"/api/incidents/{one}/checks")).json())
    write(after, "audit_log.json", get(f"/api/incidents/{one}/audit"))
