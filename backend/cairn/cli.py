"""cairn: command-line client for a running Cairn server."""
from __future__ import annotations

import json
import os
import sys

from datetime import datetime, timezone

import httpx
import typer
from dotenv import load_dotenv

from .config import ENV_FILE

if ENV_FILE: load_dotenv(ENV_FILE)  # tokens and model settings, the same file the server reads

app = typer.Typer(help="Read-only incident intelligence.", no_args_is_help=True)
BASE = os.getenv("CAIRN_API", "http://localhost:8000")


def get(path, **kw):
    try: r = httpx.request(kw.pop("method", "GET"), BASE + path, timeout=60, **kw)
    except httpx.ConnectError: sys.exit(f"Cairn is not running at {BASE}. Start it with `make up` or `make lite`, or set CAIRN_API.")
    if r.is_error: sys.exit(r.json().get("detail", r.text) if "json" in r.headers.get("content-type", "") else r.text)
    return r


@app.command("list")
def list_():
    """Show incidents, newest first."""
    for i in get("/api/incidents").json(): print(f"{i['id']:8} {i['severity']:9} {i['status']:13} {i['approval']:24} {i['title']}")


@app.command()
def investigate(incident: str = typer.Option(..., help="Incident id, for example INC-001"), json_out: bool = typer.Option(False, "--json", help="Print the approval package as JSON")):
    """Run an investigation and stream its reasoning."""
    past = get(f"/api/incidents/{incident}/stream-position").json()["last"]
    get(f"/api/incidents/{incident}/investigate", method="POST")
    follow(incident, past, json_out)


@app.command()
def alert(service: str = typer.Option("", help="Service the alert is about"), name: str = typer.Option("ManualAlert", help="Alert name"),
          started: str = typer.Option("", help="ISO time with zone; default is now"), file: str = typer.Option("", help="Alertmanager JSON payload, or - for stdin"),
          json_out: bool = typer.Option(False, "--json")):
    """Investigate an alert Cairn has never seen. It needs no preset."""
    if file: body = json.loads(sys.stdin.read() if file == "-" else open(file).read())
    elif service: body = {"alerts": [{"status": "firing", "labels": {"alertname": name, "service": service}, "startsAt": started or datetime.now(timezone.utc).isoformat()}]}
    else: sys.exit("Give --service, or --file with an Alertmanager payload.")
    token = os.getenv("CAIRN_WEBHOOK_TOKEN", "")
    r = get("/api/webhooks/alertmanager", method="POST", json=body, headers={"Authorization": f"Bearer {token}"} if token else {}).json()
    if r["duplicate"]: print(f"This alert already belongs to {r['incident_id']}.", file=sys.stderr)
    follow(r["incident_id"], 0, json_out)


def follow(incident: str, past: int, json_out: bool):
    with httpx.stream("GET", f"{BASE}/api/incidents/{incident}/stream?after={past}", timeout=None) as r:
        for line in r.iter_lines():
            if not line.startswith("data: {\"id\""): continue
            e = json.loads(line[6:]); p = e["payload"]; t = f"{p['at_ms'] / 1000:6.2f}s"
            out = sys.stderr if json_out else sys.stdout
            if e["type"] == "stage": print(t, f"{p['stage']:12}", p["text"], file=out)
            elif e["type"] == "tool.end": print(t, " " * 12, f"{p['agent']}: {p['tool']} {'ok' if p['ok'] else p['note']} ({p['ms']} ms)", file=out)
            elif e["type"] == "run.end":
                if not p["ok"]: sys.exit("The investigation failed. See the server log.")
                break
    print(get(f"/api/incidents/{incident}/export/{'package' if json_out else 'report'}").text)


@app.command("check-llm")
def check_llm():
    """Send one tiny request to each configured model. Run this before a live demo."""
    token = os.getenv("CAIRN_REVIEWER_TOKEN", "")
    r = get("/api/llm/check", method="POST", headers={"Authorization": f"Bearer {token}"} if token else {}).json()
    print(r["status"])
    if not r["ok"]: sys.exit(f"Not live: {r['detail']}")
    for m in r["models"]: print(f"  {m['role']:10} {m['model']}, reported as {', '.join(m['reported_versions']) or 'unknown'}, {m['input_tokens']} in, {m['output_tokens']} out, {m['latency_ms']} ms")


@app.command("run-unseen")
def run_unseen(unreachable: str = typer.Option("get_pipeline_runs", help="Read-only tool to cut off, or empty for none"), seed: int = typer.Option(1),
               out: str = typer.Option("", help="Folder; default is docs/sample_outputs/level2/unseen_incident, or level2/live_llm/unseen_incident when a model answered")):
    """Investigate a composite incident that is not a preset, with a hostile commit message and a source cut off.

    Uses the running server, or starts one inside this command. Replaces the simulated data on that server.
    """
    from pathlib import Path
    folder = Path(out) if out else None
    head = {"X-Admin-Token": os.getenv("CAIRN_ADMIN_TOKEN", "")}
    try:
        httpx.get(BASE + "/api/health", timeout=3)
        _unseen(httpx.Client(base_url=BASE, timeout=120), unreachable, seed, folder, head)
    except httpx.TransportError:
        import tempfile
        os.environ |= {"CAIRN_DATA_DIR": tempfile.mkdtemp(), "CAIRN_DETECT_EVERY_S": "3600"}
        from fastapi.testclient import TestClient
        from .lite import app as lite
        print("No server is running, so this command starts its own.", file=sys.stderr)
        with TestClient(lite) as c: _unseen(c, unreachable, seed, folder, {"X-Admin-Token": os.getenv("CAIRN_ADMIN_TOKEN", "")})


def _unseen(c, unreachable: str, seed: int, folder, head: dict):
    import time
    ok = lambda r: r if r.status_code < 400 else sys.exit(f"{r.status_code}: {r.text[:300]}")
    ok(c.post(f"/sim/unseen?seed={seed}", headers=head))
    iid = None
    for _ in range(30):  # in the full stack the rows travel through the stream first
        if got := ok(c.post(f"/api/detect?force=true&unreachable={unreachable}")).json()["opened"]: iid = got[0]; break
        time.sleep(1)
    if not iid: sys.exit("Nothing abnormal was detected.")
    while not ok(c.get(f"/api/incidents/{iid}")).json()["package"]:
        if c.get(f"/api/incidents/{iid}").json()["incident"]["status"] == "FAILED": sys.exit("The investigation failed. See the server log.")
        time.sleep(.2)
    time.sleep(.3)
    text = {k: ok(c.get(f"/api/incidents/{iid}/export/{k}")).text for k in ("package", "report", "trace")}
    u = json.loads(text["package"])["usage_declaration"]
    if not folder:  # filed by what really happened, not by what was configured
        from .config import ROOT
        folder = ROOT / "docs" / "sample_outputs" / "level2" / ("live_llm" if u["mode"].startswith("live_llm") else ".") / "unseen_incident"
    folder.mkdir(parents=True, exist_ok=True)
    for kind, name in (("package", "approval_package.json"), ("report", "report.md"), ("trace", "reasoning_trace.json")):
        (folder / name).write_text(text[kind])
    p, everything = json.loads(text["package"]), "".join(text.values())
    print(f"mode                 {u['mode']}  (provider reported {', '.join(u['versions']) or 'nothing'})")
    for m in u["model_calls"]: print(f"model call           {m['role']:10} {m['requested_model']}: {'ok' if m['ok'] else 'FAILED, ' + m['error']}, {m['input_tokens']} in, {m['output_tokens']} out, {m['latency_ms']} ms")
    print(f"status               {p['status']}, confidence {p['confidence']['score']:.0%}")
    print(f"primary cause        [{p['failure_domain']}] {p['root_cause']}")
    for f in p["concurrent_faults"]: print(f"second fault         [{f['failure_domain']}] {f['root_cause']}")
    for m in p["missing_evidence"]: print(f"missing evidence     {m}")
    for x in p["confidence"]["caps"]: print(f"confidence cap       {x}")
    print(f"instructions blocked {everything.count('[BLOCKED:INSTRUCTION]')} places in the outputs")
    print(f"secrets masked       {everything.count('[MASKED:')} places in the outputs")
    print(f"tokens               {u['tokens_in']} in, {u['tokens_out']} out;  tool calls {u['tool_calls_total']};  {u['latency_ms']} ms")
    print(f"plan                 {len(p['remediation_plan'])} steps for {len({(s['fault'], s['fault_service']) for s in p['remediation_plan']})} faults, {p['plan_version']} {p['plan_sha256'][:12]}")
    print(f"approval             {p['approval']['state']}, execution_permitted {str(p['execution_permitted']).lower()}")
    print(f"saved                {folder}")


@app.command()
def checks(incident: str):
    """Run a plan's read-only checks now, to see whether a fix has worked. Exit code 1 means not recovered."""
    r = get(f"/api/incidents/{incident}/checks", method="POST").json()
    print(f"Plan {r['plan_version']}  {r['plan_sha256']}")
    for k in r["checks"]: print(f"  {'met    ' if k['passed'] else 'NOT MET'} {k['id']:4} {k['name']}: {'no data' if k['value'] is None else format(k['value'], 'g')}, target {k['op']} {k['target']:g} {k['unit']}")
    for k in ([] if r["recovered"] else r["preflight"]): print(f"  before you apply: {'ok     ' if k['passed'] else 'STOP   '} {k['id']:4} {k['name']}")
    print("Recovered" if r["recovered"] else "Not recovered"); sys.exit(0 if r["recovered"] else 1)


@app.command("verify-package")
def verify_package(file: str):
    """Check an exported approval package offline: contract, plan hash, and that it still needs a person."""
    from .models import ApprovalPackage
    from .remedy import plan_hash, upgrade
    try: p = ApprovalPackage.model_validate(upgrade(json.loads(open(file).read()))).model_dump(mode="json")
    except (ValueError, KeyError, OSError) as e: sys.exit(f"Not a valid package: {str(e)[:400]}")
    if plan_hash(p) != p["plan_sha256"]: sys.exit(f"The plan was changed after it was made. Recorded {p['plan_sha256'][:12]}, found {plan_hash(p)[:12]}.")
    from datetime import datetime, timezone
    a, f, cov = p["approval"], p["falsification"], p["evidence_coverage"]
    if a["plan_sha256"] and a["plan_sha256"] != p["plan_sha256"]: sys.exit("The decision was made on a different plan.")
    print(f"{p['incident_id']}: valid, plan {p['plan_version']} {p['plan_sha256'][:12]}, {len(p['remediation_plan'])} steps, {a['state']}, approval_required true, execution_permitted false")
    print(f"  falsification {f['verdict']} ({len(f['checks'])} checks), order {p['causal_order']['verdict']}, coverage {len(cov['sources_succeeded'])} of {len(cov['sources_queried'])} sources, confidence {p['confidence']['score']:.0%}")
    until = a["expires_at"] or p["plan_lock"]["expires_at"]
    late = datetime.fromisoformat(until.replace("Z", "+00:00")) <= datetime.now(timezone.utc)
    print(f"  {'approval' if a['expires_at'] else 'plan'} {'EXPIRED' if late else 'valid until'} {'at ' if late else ''}{until[:16].replace('T', ' ')} UTC. Newer commits can only be checked on a running server")


@app.command()
def export(incident: str, kind: str = typer.Argument("report", help="package, report or trace")):
    """Print an export."""
    print(get(f"/api/incidents/{incident}/export/{kind}").text)


if __name__ == "__main__": app()
