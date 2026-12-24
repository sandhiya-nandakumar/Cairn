"""Saves INC-001 (two faults) and INC-002 (an unseen alert with no data) to docs/sample_outputs/, or to live_ai/ there when a model answered.

    python benchmarks/sample.py            # uses whatever model .env configures; rules mode when none is set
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
os.environ |= {"CAIRN_DATA_DIR": tempfile.mkdtemp(), "CAIRN_DETECT_EVERY_S": "3600", "CAIRN_ADMIN_TOKEN": "", "CAIRN_WEBHOOK_TOKEN": ""}
from fastapi.testclient import TestClient  # noqa: E402

from cairn.lite import app  # noqa: E402

with TestClient(app) as c:
    live = c.get("/api/health").json()["llm"] != "offline"

    def save(iid, name):
        for _ in range(1800):
            if c.get(f"/api/incidents/{iid}").json()["package"]: break
            time.sleep(.1)
        else: sys.exit("The investigation did not finish. Check the key and model names.")
        time.sleep(.3)
        used = c.get(f"/api/incidents/{iid}").json()["package"]["usage_declaration"]["mode"]
        out = ROOT / "docs" / "sample_outputs" / ("live_ai" if used.startswith("live_llm") else ".")  # filed by what really happened
        (out / name).mkdir(parents=True, exist_ok=True)
        for kind, file in (("package", "approval_package.json"), ("report", "report.md"), ("trace", "reasoning_trace.json")):
            (out / name / file).write_text(c.get(f"/api/incidents/{iid}/export/{kind}").text)
        p = json.loads((out / name / "approval_package.json").read_text()); u = p["usage_declaration"]
        print(name, p["status"], p["failure_domain"], p["confidence"]["score"], u["mode"], [(m["model"], m["reported_versions"], m["failures"]) for m in u["models"]], u["total_tokens"], "tokens")
        if live and u["reasoning_mode"] != "live_llm": print("  Warning: the model failed at least once, so rules were used. See missing_evidence.")

    c.post("/sim/inject", json={"scenario": "multi_fault", "seed": 6}).raise_for_status()
    save(c.post("/api/detect?force=true").json()["opened"][0], "INC-001_dual_fault")
    # An outside alert about a service nobody has connected, while INC-001's faults are still active.
    at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    save(c.post("/api/webhooks/alertmanager", json={"alerts": [{"status": "firing", "labels": {"alertname": "PaymentLatencyHigh", "service": "billing-gateway"}, "startsAt": at}]}).json()["incident_id"], "INC-002_unseen_alert")
