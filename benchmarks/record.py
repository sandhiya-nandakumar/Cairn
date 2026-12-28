"""Records real runs into frontend/replay.json, which the UI plays when no server is reachable."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ |= {"CAIRN_DATA_DIR": tempfile.mkdtemp(), "CAIRN_DETECT_EVERY_S": "3600", "CAIRN_SEED_ROWS": "1000000", "CAIRN_LLM_PROVIDER": "offline"}
from fastapi.testclient import TestClient  # noqa: E402

from cairn.lite import app  # noqa: E402

PLAN = [("false_alarm", 1), ("missing_inventory", 2), ("rate_limit", 1), ("memory_limit", 1), ("code_defect", 2), ("sql_regression", 1), ("connectivity_loss", 4),
        ("auth_expiry", 1), ("consumer_lag", 3), ("multi_fault", 6), ("schema_drift", 4)]
with TestClient(app) as c:
    get = lambda p: c.get(p).json()
    rec = {"health": get("/api/health"), "graph": get("/api/graph"), "scenarios": get("/sim/scenarios"), "incidents": {}, "by_scenario": {}}
    for key, seed in PLAN:
        c.post("/sim/inject", json={"scenario": key, "seed": seed}).raise_for_status()
        iid = c.post("/api/detect?force=true").json()["opened"][0]
        while not (d := get(f"/api/incidents/{iid}"))["package"]: time.sleep(.05)
        time.sleep(.2)
        tr = json.loads(c.get(f"/api/incidents/{iid}/export/trace").text)
        rec["incidents"][iid] = {**get(f"/api/incidents/{iid}"), "events": tr["events"], "report": c.get(f"/api/incidents/{iid}/export/report").text, "telemetry": get("/api/telemetry"), "audit": get(f"/api/incidents/{iid}/audit"), "checks_before": c.post(f"/api/incidents/{iid}/checks").json()}
        c.post("/sim/reset").raise_for_status()
        rec["incidents"][iid]["checks_after"] = c.post(f"/api/incidents/{iid}/checks").json()
        rec["by_scenario"][key] = iid
        print(iid, key, d["package"]["status"], d["package"]["title"], d["package"]["confidence"]["score"])
    rec["overview"] = get("/api/overview"); rec["order"] = list(rec["incidents"])[::-1]
(ROOT / "frontend" / "replay.json").write_text(json.dumps(rec, separators=(",", ":"), ensure_ascii=False))
