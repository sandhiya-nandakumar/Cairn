"""Everything the API, CLI and webhook share: incident intake, investigation scheduling, decisions, live events."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timedelta

from .config import Settings, settings
from .knowledge import Knowledge
from .models import Approval, ApprovalPackage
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
            try: await self.scan()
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

    # --- decision ----------------------------------------------------------------------------------------------------
    def decide(self, iid: str, decision: str, reviewer: str, note: str, sha: str) -> dict:
        found = self.state.package(iid)
        if not found: raise KeyError(iid)
        body, current = found
        if sha != current: raise Conflict("This package changed after you opened it. Reload and review the latest version.")
        if body["status"] == "FALSE_ALARM": raise Conflict("A false alarm has nothing to approve.")
        if body["approval"]["state"] != "PENDING": raise Conflict(f"Already decided: {body['approval']['state']}.")
        if decision != "APPROVE" and not note.strip(): raise ValueError("Add a note so the next person knows why.")
        if decision == "APPROVE" and not body["remediation"]: raise Conflict("There are no proposed steps to approve. Reject it or ask for more evidence.")
        body["approval"] = Approval(state=DECISIONS[decision], reviewer=clean_text(reviewer)[0], note=clean_text(note)[0] or None, decided_at=now()).model_dump(mode="json")
        new = self.state.save_package(ApprovalPackage.model_validate(body))
        self.state.update_incident(iid, approval=DECISIONS[decision])
        self.state.audit(clean_text(reviewer)[0], f"decision.{decision.lower()}", iid, {"note": clean_text(note)[0], "reviewed_sha256": sha, "new_sha256": new, "execution_permitted": False})
        if decision == "REQUEST_MORE_EVIDENCE": self.investigate(iid, note)
        return {"approval": body["approval"], "sha256": new, "execution_permitted": False}
