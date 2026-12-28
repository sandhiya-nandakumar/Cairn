"""Everything the API, CLI and webhook share: incident intake, investigation scheduling, decisions, live events."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timedelta

from .config import Settings, settings
from .knowledge import Knowledge
from .models import Approval, ApprovalPackage
from .remedy import plan_hash, run_checks
from .sanitizer import clean_text
from .state import State, now
from .tools import Toolbox
from .warehouse import warehouse
from .workflow import Investigation, detect

log = logging.getLogger("cairn")
DECISIONS = {"APPROVE": "APPROVED", "REJECT": "REJECTED", "REQUEST_MORE_EVIDENCE": "MORE_EVIDENCE_REQUESTED"}


class Conflict(Exception): ...


class Service:
    def __init__(self, s: Settings | None = None, wh=None, state: State | None = None, kb=None):
        self.s = s or settings()
        self.wh = wh or warehouse(self.s)
        self.state = state or State(self.s.postgres_dsn, self.s.data_dir / "state.db")
        self.kb = kb or Knowledge(self.s.knowledge_dir, self.s.qdrant_url)
        self.box = Toolbox(self.wh, self.kb, self.s.tool_timeout_s)
        self.subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self.running: dict[str, asyncio.Task] = {}
        self.slots = asyncio.Semaphore(self.s.max_parallel_investigations)
        self.scan_lock = asyncio.Lock()

    async def publish(self, ev: dict):
        for q in list(self.subs[ev["incident_id"]]): q.put_nowait(ev)

    # --- intake ------------------------------------------------------------------------------------------------------
    def open_incident(self, alerts: list[dict], source: str, title="") -> str:
        alerts = sorted(alerts, key=lambda a: (a["onset"], -a["score"]))
        lead = max(alerts, key=lambda a: a["score"])
        return self.state.add_incident(onset=datetime.fromisoformat(alerts[0]["onset"]), source=source, alerts=alerts, severity="medium",
                                       title=clean_text(title or f"{lead['metric'].replace('_', ' ')} is abnormal on {lead['service']}")[0][:200])

    def known(self, alerts: list[dict]) -> str | None:
        """The same signal starting at the same minute belongs to an incident that is already open."""
        for inc in self.state.incidents(limit=30):
            old = {(a["service"], a["metric"]): datetime.fromisoformat(a["onset"]) for a in inc["alerts"]}
            for a in alerts:
                t = old.get((a["service"], a["metric"]))
                if t and abs(t - datetime.fromisoformat(a["onset"])) <= timedelta(seconds=90): return inc["id"]
        return None

    async def scan(self, force=False, unreachable: set[str] = frozenset()) -> list[str]:
        async with self.scan_lock:
            alerts = await asyncio.to_thread(detect, self.box, None, self.s.live_detect)
            if not alerts: return []
            same = self.known(alerts)
            if same and not force: return []
            iid = self.open_incident(alerts, "detector")
        if self.s.auto_investigate: self.investigate(iid, unreachable=unreachable)
        return [iid]

    async def watch(self):
        while True:
            try:
                await self.scan()
                for i in self.state.incidents(approval="APPROVED"): await asyncio.to_thread(self.settle, i["id"])
            except asyncio.CancelledError: raise
            except Exception as e: log.warning("detector pass skipped: %s", e)
            await asyncio.sleep(self.s.detect_every_s)

    # --- investigation -----------------------------------------------------------------------------------------------
    def investigate(self, iid: str, note="", unreachable: set[str] = frozenset()) -> bool:
        """Start in the background. False when one is already running."""
        inc = self.state.incident(iid)
        if inc is None: raise KeyError(iid)
        if iid in self.running and not self.running[iid].done(): return False
        old = self.state.package(iid)
        run = Investigation(inc, self.box, self.state, self.s, self.publish, revision=(old[0]["revision"] + 1 if old else 1), note=note, unreachable=unreachable)

        async def job():
            async with self.slots:
                try: await run.run(); self.last_mode = run.label()
                except Exception: log.exception("investigation %s failed", iid)
        self.running[iid] = asyncio.create_task(job())
        return True

    # --- plan lock -------------------------------------------------------------------------------------------------------
    def newer_commits(self, body: dict) -> list[dict]:
        """Commits on the plan's services that landed after the diagnosis. The plan never saw them."""
        lock = body["plan_lock"]
        if not lock["superseded_by_commits_on"]: return []
        return self.box.q("SELECT ts, sha, service FROM cairn.commits WHERE ts > {at:DateTime('UTC')} AND service IN {svc:Array(String)} ORDER BY ts LIMIT 5", None, at=datetime.fromisoformat(lock["diagnosed_at"]), svc=lock["superseded_by_commits_on"])

    def settle(self, iid: str) -> None:
        """Ends an approval that ran out of time or was overtaken. This changes Cairn's own record and nothing else."""
        found = self.state.package(iid)
        if not found or found[0]["approval"]["state"] != "APPROVED": return
        body, a = found[0], found[0]["approval"]
        until = datetime.fromisoformat(a["expires_at"]) if a["expires_at"] else datetime.fromisoformat(body["plan_lock"]["expires_at"])
        if now() >= until: state, why = "EXPIRED", f"The approval ended at {until:%H:%M} UTC. Investigate again before acting"
        else:
            try: new = self.newer_commits(body)
            except Exception as e: log.warning("could not check %s for newer commits: %s", iid, e); return
            if not new: return
            state, why = "SUPERSEDED", f"Commit {new[0]['sha'][:7]} landed on {new[0]['service']} after the diagnosis. Investigate again before the next step"
        body["approval"] = a | {"state": state, "ended_at": now().isoformat(), "ended_reason": why}
        self.state.save_package(ApprovalPackage.model_validate(body)); self.state.update_incident(iid, approval=state)
        self.state.audit("cairn", f"approval.{state.lower()}", iid, {"note": why, "plan_version": body["plan_version"], "plan_sha256": body["plan_sha256"]})

    # --- decision ----------------------------------------------------------------------------------------------------
    def checks(self, iid: str) -> dict:
        """Runs the plan's own read-only queries now, so a person can see whether their fix worked. It changes nothing."""
        found = self.state.package(iid)
        if not found: raise KeyError(iid)
        self.settle(iid)
        body = self.state.package(iid)[0]
        if plan_hash(body) != body["plan_sha256"]: raise Conflict("The stored plan does not match its own hash, so its checks were not run.")
        rows = run_checks(self.box, body["remediation_plan"])
        self.state.audit("cairn", "checks.run", iid, {"passed": sum(r["passed"] is True for r in rows), "total": len(rows), "plan_sha256": body["plan_sha256"]})
        return {"incident_id": iid, "plan_version": body["plan_version"], "plan_sha256": body["plan_sha256"], "ran_at": now().isoformat(), "recovered": bool(rows) and all(r["passed"] for r in rows), "checks": rows, "preflight": run_checks(self.box, body["remediation_plan"], "preflight"), "execution_permitted": False}

    def decide(self, iid: str, decision: str, reviewer: str, note: str, sha: str, plan_sha: str = "") -> dict:
        found = self.state.package(iid)
        if not found: raise KeyError(iid)
        body, current = found
        if sha != current: raise Conflict("This package changed after you opened it. Reload and review the latest version.")
        if plan_sha and plan_sha != body["plan_sha256"]: raise Conflict(f"The plan is now {body['plan_version']}. Reload and review that version.")
        if plan_hash(body) != body["plan_sha256"]: raise Conflict("The stored plan does not match its own hash, so it cannot be decided on. Run the investigation again.")
        if body["status"] == "FALSE_ALARM": raise Conflict("A false alarm has nothing to approve.")
        if body["approval"]["state"] != "PENDING": raise Conflict(f"Already decided: {body['approval']['state']}.")
        if decision != "APPROVE" and not note.strip(): raise ValueError("Add a note so the next person knows why.")
        if decision == "APPROVE" and not body["remediation_plan"]: raise Conflict("There are no proposed steps to approve. Reject it or ask for more evidence.")
        if decision == "APPROVE":
            if now() >= datetime.fromisoformat(body["plan_lock"]["expires_at"]): raise Conflict(f"This plan is more than {body['plan_lock']['plan_ttl_minutes']} minutes old and has expired. Investigate again.")
            try: new = self.newer_commits(body)
            except Exception as e: raise Conflict("Cairn could not check for newer commits, so the plan cannot be approved now. Try again.") from e
            if new: raise Conflict(f"Commit {new[0]['sha'][:7]} landed on {new[0]['service']} after this plan was made. Investigate again.")
        body["approval"] = Approval(state=DECISIONS[decision], reviewer=clean_text(reviewer)[0], note=clean_text(note)[0] or None, decided_at=now(), plan_version=body["plan_version"], plan_sha256=body["plan_sha256"],
                                    expires_at=now() + timedelta(minutes=body["plan_lock"]["approval_ttl_minutes"]) if decision == "APPROVE" else None).model_dump(mode="json")
        new = self.state.save_package(ApprovalPackage.model_validate(body))
        self.state.update_incident(iid, approval=DECISIONS[decision])
        self.state.audit(clean_text(reviewer)[0], f"decision.{decision.lower()}", iid, {"note": clean_text(note)[0], "reviewed_sha256": sha, "new_sha256": new, "plan_version": body["plan_version"], "plan_sha256": body["plan_sha256"], "expires_at": body["approval"]["expires_at"], "execution_permitted": False})
        if decision == "REQUEST_MORE_EVIDENCE": self.investigate(iid, note)
        return {"approval": body["approval"], "sha256": new, "plan_sha256": body["plan_sha256"], "execution_permitted": False}
