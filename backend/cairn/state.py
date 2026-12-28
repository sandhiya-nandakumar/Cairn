"""Cairn's own notebook: incidents, traces, evidence, packages, audit. PostgreSQL in full mode, SQLite in lite mode."""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DDL = """
CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, onset TEXT NOT NULL, title TEXT NOT NULL,
  severity TEXT NOT NULL, status TEXT NOT NULL, failure_domain TEXT NOT NULL, approval TEXT NOT NULL, source TEXT NOT NULL, alerts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trace_events (id {serial}, incident_id TEXT NOT NULL, run_id TEXT NOT NULL, ts TEXT NOT NULL, type TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS trace_by_incident ON trace_events (incident_id, id);
CREATE TABLE IF NOT EXISTS evidence (run_id TEXT NOT NULL, id TEXT NOT NULL, incident_id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (run_id, id));
CREATE TABLE IF NOT EXISTS packages (incident_id TEXT NOT NULL, revision INTEGER NOT NULL, run_id TEXT NOT NULL, sha256 TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (incident_id, revision));
CREATE TABLE IF NOT EXISTS sanitizer_events (id {serial}, ts TEXT NOT NULL, incident_id TEXT NOT NULL, tool TEXT NOT NULL, evidence_id TEXT NOT NULL, kind TEXT NOT NULL, action TEXT NOT NULL, excerpt TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log (id {serial}, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, subject TEXT NOT NULL, detail TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL)
"""


def now() -> datetime: return datetime.now(timezone.utc)


def dumps(v: Any) -> str:
    return json.dumps(v, default=lambda o: o.isoformat() if isinstance(o, datetime) else o.value if hasattr(o, "value") else str(o), ensure_ascii=False)


class State:
    def __init__(self, dsn: str = "", path: Path | None = None):
        self.lock, self.pg = threading.RLock(), bool(dsn)
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row
            self.name = "PostgreSQL"
            self.connect = lambda: psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
            self.db = self.connect()
        else:
            import sqlite3
            self.name = "SQLite"
            if path: path.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(str(path or ":memory:"), check_same_thread=False, isolation_level=None)
            self.db.row_factory = lambda c, r: {d[0]: v for d, v in zip(c.description, r)}
            self.db.execute("PRAGMA journal_mode=WAL")
        for s in DDL.format(serial="BIGSERIAL PRIMARY KEY" if self.pg else "INTEGER PRIMARY KEY AUTOINCREMENT").split(";"):
            self.run(s)

    def run(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.lock:
            if self.pg:
                if self.db.closed: self.db = self.connect()
                sql = sql.replace("?", "%s")
            cur = self.db.execute(sql, args) if args or not self.pg else self.db.execute(sql)
            return cur.fetchall() if cur.description else []

    # incidents
    def add_incident(self, *, onset, title, severity, source, alerts) -> str:
        with self.lock:
            last = self.run("SELECT id FROM incidents ORDER BY length(id) DESC, id DESC LIMIT 1")
            iid = f"INC-{(int(last[0]['id'][4:]) if last else 0) + 1:03d}"
            self.run("INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?)", (iid, now().isoformat(), onset.isoformat(), title, severity, "OPEN",
                                                                          "undetermined", "NONE", source, dumps(alerts)))
        self.audit(source, "incident.opened", iid, {"title": title})
        return iid

    def update_incident(self, iid: str, **cols):
        allowed = {"title", "severity", "status", "failure_domain", "approval", "onset"}
        assert set(cols) <= allowed
        self.run(f"UPDATE incidents SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?", (*cols.values(), iid))

    def incident(self, iid: str) -> dict | None:
        r = self.run("SELECT * FROM incidents WHERE id=?", (iid,))
        return self._inc(r[0]) if r else None

    @staticmethod
    def _inc(r): return {**r, "alerts": json.loads(r["alerts"])}

    def incidents(self, severity="", domain="", approval="", limit=100) -> list[dict]:
        where = [(c, v) for c, v in (("severity", severity), ("failure_domain", domain), ("approval", approval)) if v]
        sql = "SELECT * FROM incidents" + (" WHERE " + " AND ".join(f"{c}=?" for c, _ in where) if where else "") + " ORDER BY created_at DESC LIMIT ?"
        return [self._inc(r) for r in self.run(sql, (*[v for _, v in where], limit))]

    # traces and evidence
    def add_event(self, iid, run_id, type_, payload) -> dict:
        ts = now().isoformat()
        r = self.run("INSERT INTO trace_events (incident_id, run_id, ts, type, payload) VALUES (?,?,?,?,?) RETURNING id", (iid, run_id, ts, type_, dumps(payload)))
        return {"id": r[0]["id"], "incident_id": iid, "run_id": run_id, "ts": ts, "type": type_, "payload": json.loads(dumps(payload))}

    def events(self, iid, after=0, run_id="") -> list[dict]:
        q, a = "SELECT * FROM trace_events WHERE incident_id=? AND id>?", [iid, after]
        if run_id: q += " AND run_id=?"; a.append(run_id)
        return [{**r, "payload": json.loads(r["payload"])} for r in self.run(q + " ORDER BY id", tuple(a))]

    def save_evidence(self, iid, run_id, ev):
        self.run("INSERT INTO evidence VALUES (?,?,?,?) ON CONFLICT DO NOTHING", (run_id, ev.id, iid, ev.model_dump_json()))

    def evidence(self, run_id) -> list[dict]:
        return [json.loads(r["body"]) for r in self.run("SELECT body FROM evidence WHERE run_id=?", (run_id,))]

    # packages
    def save_package(self, pkg) -> str:
        body = pkg.model_dump_json()
        sha = hashlib.sha256(body.encode()).hexdigest()
        self.run("INSERT INTO packages VALUES (?,?,?,?,?) ON CONFLICT (incident_id, revision) DO UPDATE SET body=excluded.body, sha256=excluded.sha256",
                 (pkg.incident_id, pkg.revision, pkg.run_id, sha, body))
        return sha

    def package(self, iid) -> tuple[dict, str] | None:
        r = self.run("SELECT body, sha256 FROM packages WHERE incident_id=? ORDER BY revision DESC LIMIT 1", (iid,))
        if not r: return None
        from .remedy import upgrade
        return upgrade(json.loads(r[0]["body"])), r[0]["sha256"]

    # sanitizer and audit
    def add_sanitizer(self, iid, tool, evidence_id, findings, excerpt):
        seen = {(f["kind"], f["action"]) for f in findings}
        for kind, action in sorted(seen):
            self.run("INSERT INTO sanitizer_events (ts, incident_id, tool, evidence_id, kind, action, excerpt) VALUES (?,?,?,?,?,?,?)",
                     (now().isoformat(), iid, tool, evidence_id, kind, action, excerpt[:240]))

    def sanitizer(self, limit=60) -> dict:
        rows = self.run("SELECT * FROM sanitizer_events ORDER BY id DESC LIMIT ?", (limit,))
        totals = self.run("SELECT kind, action, count(*) AS n FROM sanitizer_events GROUP BY kind, action ORDER BY n DESC")
        return {"events": rows, "totals": totals}

    def audit(self, actor, action, subject, detail):
        with self.lock:
            last = self.run("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1")
            prev, ts, body = last[0]["hash"] if last else "0" * 64, now().isoformat(), dumps(detail)
            h = hashlib.sha256("|".join([prev, ts, actor, action, subject, body]).encode()).hexdigest()
            self.run("INSERT INTO audit_log (ts, actor, action, subject, detail, prev_hash, hash) VALUES (?,?,?,?,?,?,?)", (ts, actor, action, subject, body, prev, h))

    def audit_entries(self, subject: str) -> list[dict]:
        rows = self.run("SELECT * FROM audit_log WHERE subject=? ORDER BY id DESC LIMIT 100", (subject,))
        return [{"id": r["id"], "timestamp": r["ts"], "reviewer": r["actor"], "decision": r["action"], "incident_id": r["subject"], "execution_permitted": False,
                 "detail": json.loads(r["detail"]), "prev_hash": r["prev_hash"], "hash": r["hash"]} for r in rows]

    def audit_intact(self) -> bool:
        prev = "0" * 64
        for r in self.run("SELECT * FROM audit_log ORDER BY id"):
            h = hashlib.sha256("|".join([prev, r["ts"], r["actor"], r["action"], r["subject"], r["detail"]]).encode()).hexdigest()
            if r["prev_hash"] != prev or r["hash"] != h: return False
            prev = h
        return True
