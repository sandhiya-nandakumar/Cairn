"""Checks a running Cairn from the outside: python benchmarks/smoke.py [http://localhost:8080]"""
import json
import os
import sys
import time

import httpx

base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/")
c = httpx.Client(base_url=base, timeout=120, follow_redirects=True)
failed = 0


def check(name, fn):
    global failed
    t = time.perf_counter()
    try: note = fn() or ""; mark = "ok  "
    except Exception as e: failed += 1; mark, note = "FAIL", f"{type(e).__name__}: {str(e)[:200]}"
    print(f"{mark} {name:34} {(time.perf_counter() - t) * 1000:7.0f} ms  {note}")


def get(p, **k): r = c.request(k.pop("method", "GET"), p, **k); r.raise_for_status(); return r


state = {}


def health():
    h = get("/api/health").json(); assert h["execution_permitted"] is False and h["audit_chain_intact"]
    return f"{h['mode']}, {h['llm_status']}, {', '.join(h['stores'])}"


def ui(): assert "Cairn" in get("/").text


def data():
    n = get("/api/overview").json()["log_rows"]; assert n > 0, "no log rows; is the sim profile running?"
    return f"{n:,} log rows"


def streaming():
    a = get("/api/overview").json()["log_rows"]; time.sleep(12); b = get("/api/overview").json()["log_rows"]
    assert b > a, "no new events in 12 s"; return f"+{b - a} rows in 12 s"


def investigate():
    get("/sim/inject", method="POST", json={"scenario": "multi_fault", "seed": 6}, headers={"X-Admin-Token": os.getenv("CAIRN_ADMIN_TOKEN", "")})
    for _ in range(20):
        if got := get("/api/detect?force=true", method="POST").json()["opened"]: break
        time.sleep(1)
    state["id"] = got[0]
    for _ in range(600):
        p = get(f"/api/incidents/{got[0]}").json()["package"]
        if p: break
        time.sleep(.2)
    assert p["failure_domain"] == "schema_contract" and p["concurrent_faults"], p["root_cause"]
    return f"{got[0]}: two faults, {p['confidence']['score']:.0%}, {p['usage_declaration']['latency_ms']} ms, {p['usage_declaration']['reasoning_mode']}"


def exports():
    for k in ("package", "report", "trace"): assert len(get(f"/api/incidents/{state['id']}/export/{k}").text) > 500
    p = json.loads(get(f"/api/incidents/{state['id']}/export/package").text)
    assert p["execution_permitted"] is False and p["approval"]["state"] == "PENDING"


def audit(): a = get(f"/api/incidents/{state['id']}/audit").json(); assert a["intact"] and a["entries"]; return f"{len(a['entries'])} entries, chain intact"


for name, fn in (("API health", health), ("UI page", ui), ("seeded data", data), ("live event stream", streaming), ("inject, detect, investigate", investigate), ("three exports", exports), ("audit log", audit)): check(name, fn)
sys.exit(f"{failed} check(s) failed" if failed else 0)
