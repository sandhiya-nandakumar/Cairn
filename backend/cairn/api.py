from __future__ import annotations

import asyncio
import hmac
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__, reasoner
from .report import markdown
from .service import Conflict, Service
from .state import now
from .tools import REGISTRY

svc: Service | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global svc
    svc = Service()
    task = asyncio.create_task(svc.watch())
    yield
    task.cancel()


app = FastAPI(title="Cairn", version=__version__, lifespan=lifespan)


def bearer(name: str):
    def check(authorization: str = Header(default="")):
        want = getattr(svc.s, name)
        if want and not hmac.compare_digest(f"Bearer {want}", authorization): raise HTTPException(401, "Token missing or wrong.")
    return check


@app.exception_handler(KeyError)
async def missing(_: Request, e: KeyError): return JSONResponse({"detail": f"{e.args[0]} was not found."}, 404)


@app.exception_handler(Conflict)
async def conflict(_: Request, e: Conflict): return JSONResponse({"detail": str(e)}, 409)


def pack(iid: str) -> tuple[dict, str]:
    svc.settle(iid)
    found = svc.state.package(iid)
    if not found: raise HTTPException(404, f"{iid} has no approval package yet.")
    return found


@app.get("/api/health")
def health():
    s = svc.s
    return {"ok": True, "version": __version__, "mode": "lite" if s.lite else "full", "stores": [svc.wh.name, svc.state.name, svc.kb.name],
            "llm": s.llm_provider, "llm_status": s.llm_status, "llm_note": s.llm_note, "llm_last_mode": getattr(svc, "last_mode", None), "models": [s.llm_fast_model, s.llm_reasoning_model] if s.llm_provider != "offline" else [], "execution_permitted": False,
            "tools": {k: d for k, (_, d) in REGISTRY.items()}, "audit_chain_intact": svc.state.audit_intact(), "reviewer_token_required": bool(s.reviewer_token)}


@app.get("/api/overview")
def overview():
    inc = svc.state.incidents(limit=200)
    pkgs = [p[0] for p in (svc.state.package(i["id"]) for i in inc[:40]) if p]
    done = [p for p in pkgs if p["status"] != "FALSE_ALARM"]
    ms = sorted(p["usage_declaration"]["latency_ms"] for p in pkgs)
    now_ = now().replace(second=0, microsecond=0)
    rows = svc.box.q("SELECT count() AS n FROM cairn.logs LIMIT 1")
    rate = svc.box.q("SELECT count() / 5 AS n FROM cairn.logs WHERE ts >= {lo:DateTime('UTC')} LIMIT 1", None, lo=now_ - timedelta(minutes=5))
    return {"open": sum(i["approval"] == "PENDING" or i["status"] in ("OPEN", "INVESTIGATING") for i in inc), "awaiting": sum(i["approval"] == "PENDING" for i in inc),
            "false_alarms": sum(i["status"] == "FALSE_ALARM" for i in inc), "total": len(inc), "median_ms": ms[len(ms) // 2] if ms else None,
            "mean_confidence": round(sum(p["confidence"]["score"] for p in done) / len(done), 2) if done else None,
            "log_rows": int(rows[0]["n"]), "logs_per_min": round(float(rate[0]["n"]))}


@app.get("/api/incidents")
def incidents(severity: str = "", domain: str = "", approval: str = ""):
    return svc.state.incidents(severity, domain, approval)


@app.get("/api/incidents/{iid}")
def incident(iid: str):
    if not svc.state.incident(iid): raise KeyError(iid)
    svc.settle(iid)
    inc = svc.state.incident(iid)
    found = svc.state.package(iid)
    ev = {e["id"]: e for e in svc.state.evidence(found[0]["run_id"])} if found else {}
    return {"incident": inc, "package": found[0] if found else None, "sha256": found[1] if found else None, "evidence": ev}


@app.post("/api/incidents/{iid}/investigate", status_code=202)
async def investigate(iid: str):
    if not svc.investigate(iid): raise HTTPException(409, f"{iid} is already being investigated.")
    return {"ok": True}


class Decision(BaseModel):
    decision: Literal["APPROVE", "REJECT", "REQUEST_MORE_EVIDENCE"]
    reviewer: str = Field(min_length=2, max_length=80)
    note: str = Field(default="", max_length=2000)
    sha256: str
    plan_sha256: str = ""


@app.post("/api/incidents/{iid}/decision", dependencies=[Depends(bearer("reviewer_token"))])
async def decide(iid: str, d: Decision):
    try: return svc.decide(iid, d.decision, d.reviewer.strip(), d.note, d.sha256, d.plan_sha256)
    except ValueError as e: raise HTTPException(422, str(e)) from e


@app.post("/api/incidents/{iid}/checks")
def checks(iid: str):
    """Run the plan's validation queries now. SELECT only, through the same guard as every other query."""
    return svc.checks(iid)


@app.get("/api/incidents/{iid}/stream")
async def stream(iid: str, request: Request, after: int = 0, last_event_id: str = Header(default="")):
    if not svc.state.incident(iid): raise KeyError(iid)
    if last_event_id.isdigit(): after = max(after, int(last_event_id))
    q: asyncio.Queue = asyncio.Queue()
    svc.subs[iid].add(q)  # subscribe before replaying, so nothing falls between the two

    async def feed():
        last = after
        try:
            for e in svc.state.events(iid, after):
                last = e["id"]
                yield f"id: {e['id']}\ndata: {json.dumps(e)}\n\n"
            yield "event: replayed\ndata: {}\n\n"
            while not await request.is_disconnected():
                try: e = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError: yield ": keep-alive\n\n"; continue
                if e["id"] > last: yield f"id: {e['id']}\ndata: {json.dumps(e)}\n\n"
        finally: svc.subs[iid].discard(q)
    return StreamingResponse(feed(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/incidents/{iid}/stream-position")
def position(iid: str):
    ev = svc.state.run("SELECT max(id) AS last FROM trace_events WHERE incident_id=?", (iid,))
    return {"last": ev[0]["last"] or 0}


@app.get("/api/incidents/{iid}/export/{kind}")
def export(iid: str, kind: Literal["package", "report", "trace"]):
    body, _ = pack(iid)
    name = {"package": "approval_package.json", "report": f"{iid}_report.md", "trace": f"{iid}_reasoning_trace.json"}[kind]
    head = {"Content-Disposition": f'attachment; filename="{name}"'}
    if kind == "report": return PlainTextResponse(markdown(body), media_type="text/markdown", headers=head)
    data = body if kind == "package" else {"incident_id": iid, "events": svc.state.events(iid), "evidence": svc.state.evidence(body["run_id"])}
    return PlainTextResponse(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json", headers=head)


@app.get("/api/telemetry")
def telemetry():
    end = now()
    lo = end.replace(second=0, microsecond=0) - timedelta(minutes=60)
    series: dict[str, dict] = {}
    for r in svc.box.rollup_rows(lo, end): series.setdefault(f"{r['service']}/{r['metric']}", []).append([r["minute"], round(float(r["value"]), 4)])
    clusters = svc.box.q("""SELECT service, severity, any(template) AS template, any(example) AS line, sum(hits) AS hits, max(last_seen) AS last FROM cairn.error_clusters_1m
        WHERE minute >= {lo:DateTime('UTC')} GROUP BY service, severity, signature ORDER BY hits DESC LIMIT 500""", None, lo=lo)
    raw = svc.box.q("SELECT count() AS n FROM cairn.logs WHERE ts >= {lo:DateTime('UTC')} AND severity IN ('WARN','ERROR','FATAL') LIMIT 1", None, lo=lo)
    from .sanitizer import clean, safe_template
    for c in clusters: c["template"] = safe_template(c["template"], c.pop("line"))
    return {"series": series, "clusters": clean(clusters[:14])[0], "signatures": len(clusters), "raw_lines": int(raw[0]["n"]), "sanitizer": svc.state.sanitizer(), "origins": svc.box.origins()}


@app.get("/api/graph")
def graph():
    ev = svc.box.get_dependencies(REGISTRY["get_dependencies"][0]())
    return {"edges": ev[0].data["edges"] if ev else []}


@app.get("/api/incidents/{iid}/audit")
def audit(iid: str):
    """Decisions and other events for one incident, from the hash-chained log. `intact` covers the whole chain."""
    if not svc.state.incident(iid): raise KeyError(iid)
    return {"intact": svc.state.audit_intact(), "entries": svc.state.audit_entries(iid)}


@app.post("/api/llm/check", dependencies=[Depends(bearer("reviewer_token"))])
async def llm_check():
    """One tiny request to each configured model, to prove the key works before an investigation depends on it."""
    from .llm import LLM, Ping
    llm = LLM(svc.s)
    if not llm.on: return {"ok": False, "status": svc.s.llm_status, "detail": svc.s.llm_note}
    try:
        for tier in ("fast", "reasoning"): await llm.ask(tier, "This is a connection check. Set ok to true.", Ping)
    except Exception as e: return {"ok": False, "status": svc.s.llm_status, "detail": str(e)[:300]}
    return {"ok": True, "status": svc.s.llm_status, "models": [m.model_dump() for m in llm.usage()]}


@app.post("/api/detect")
async def detect_now(force: bool = Query(default=False), unreachable: str = Query(default="")):
    """`unreachable` makes named read-only tools time out for this run, to show how a missing source is handled."""
    down = {t for t in unreachable.split(",") if t}
    if down and not svc.s.demo_mode: raise HTTPException(403, "Only available in demo mode.")
    if down - set(REGISTRY): raise HTTPException(422, f"Unknown tool: {', '.join(sorted(down - set(REGISTRY)))}.")
    return {"opened": await svc.scan(force, down)}


@app.post("/api/webhooks/alertmanager", status_code=202, dependencies=[Depends(bearer("webhook_token"))])
async def alertmanager(body: dict[str, Any]):
    """Prometheus Alertmanager v4 payload. Labels only choose the time window and title; they are never trusted as findings."""
    alerts = []
    for a in body.get("alerts", [])[:50]:
        if not isinstance(a, dict) or a.get("status", "firing") != "firing": continue
        lab = a.get("labels") or {}
        try: at = datetime.fromisoformat(str(a["startsAt"]).replace("Z", "+00:00"))
        except (KeyError, ValueError): at = now()
        if at.tzinfo is None: raise HTTPException(422, "startsAt needs a time zone.")
        alerts.append({"service": str(lab.get("service") or lab.get("job") or "unknown")[:80], "metric": str(lab.get("alertname", "alert"))[:80], "onset": at.isoformat(),
                       "baseline": 0.0, "observed": 0.0, "score": 10.0, "minutes": 0, "source": "alertmanager",
                       "text": " ".join(str(v) for k, v in sorted((a.get("annotations") or {}).items()) if k in ("summary", "description"))[:2000]})
    if not alerts: raise HTTPException(422, "No firing alerts in this payload.")
    from .sanitizer import clean
    alerts, found = clean(alerts)
    if same := svc.known(alerts): return {"incident_id": same, "duplicate": True}
    iid = svc.open_incident(alerts, "alertmanager")
    if found: svc.state.add_sanitizer(iid, "alert_text", "TICKET", found, " ".join(a["text"] for a in alerts))
    svc.investigate(iid)
    return {"incident_id": iid, "duplicate": False}


@app.get("/api/taxonomy")
def taxonomy(): return {k: v["label"] for k, v in reasoner.taxonomy().items()}
