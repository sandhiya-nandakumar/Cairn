"""Read-only access to the hot store. Three independent locks, none of which the model can influence:
   1. a SQL guard that parses the statement and allows one SELECT over listed tables,
   2. readonly mode enforced by the database engine on every query,
   3. in full mode, a ClickHouse user that holds only SELECT grants (deploy/clickhouse/users.d).
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

import sqlglot
from sqlglot import exp

TABLES = {"logs", "metrics", "metrics_1m", "error_clusters_1m", "schema_snapshots", "commits", "dependencies", "dq_checks", "pipeline_runs", "sources"}
MAX_ROWS = 5000


class ReadOnlyViolation(PermissionError): ...


def guard(sql: str) -> str:
    try: parsed = sqlglot.parse(sql, read="clickhouse")
    except Exception as e: raise ReadOnlyViolation(f"statement could not be parsed: {type(e).__name__}") from e
    if len(parsed) != 1 or not isinstance(parsed[0], (exp.Select, exp.Union)):
        raise ReadOnlyViolation("only a single SELECT is allowed")
    tree = parsed[0]
    ctes = {c.alias for c in tree.find_all(exp.CTE)}
    for node in tree.walk():
        if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Command, exp.Into)):
            raise ReadOnlyViolation(f"{type(node).__name__.upper()} is not allowed")
        if isinstance(node, exp.Table):
            if not isinstance(node.this, exp.Identifier): raise ReadOnlyViolation("table functions are not allowed")
            if node.name in ctes and not node.db: continue
            if node.db != "cairn" or node.name not in TABLES:
                raise ReadOnlyViolation(f"table {node.db}.{node.name} is not on the allow-list")
    if tree.args.get("settings") or tree.args.get("format"): raise ReadOnlyViolation("SETTINGS and FORMAT are not allowed")
    return sql


# --- embedded engine -------------------------------------------------------------------------------------------------
_session, _lock = None, threading.RLock()


def embedded_session(sql: str, fmt: str = "CSV", params: dict | None = None) -> str:
    """The one in-process engine. The simulator writes through this function; the agent never receives it."""
    global _session
    with _lock:
        if _session is None:
            from chdb.session import Session
            from .config import settings
            path = settings().data_dir / "clickhouse"
            path.parent.mkdir(parents=True, exist_ok=True)
            _session = Session(str(path))
        r = _session.query(sql, fmt, params=params or {})
        return r.data() if r is not None else ""


def _param(v: Any) -> Any:
    return v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else v


class EmbeddedWarehouse:
    name = "ClickHouse (embedded chDB)"

    @staticmethod
    def _bind(v):
        if isinstance(v, (list, tuple)): return "[" + ",".join("'" + str(x).replace("\\", "\\\\").replace("'", "\\'") + "'" for x in v) + "]"
        return _param(v)

    def query(self, sql: str, params: dict | None = None, timeout_s: float = 5) -> list[dict]:
        sql = guard(sql)
        out = embedded_session(f"{sql} SETTINGS readonly=1, max_execution_time={timeout_s}, max_result_rows={MAX_ROWS}, "
                               "result_overflow_mode='break'", "JSONEachRow", {k: self._bind(v) for k, v in (params or {}).items()})
        return [json.loads(l) for l in out.splitlines() if l]


class ServerWarehouse:
    name = "ClickHouse"

    def __init__(self, dsn: str):
        import clickhouse_connect
        self.client = clickhouse_connect.get_client(dsn=dsn, autogenerate_session_id=False)

    def query(self, sql, params=None, timeout_s=5):
        # Time and row limits come from the read-only profile; that profile forbids changing settings per query.
        raw = self.client.raw_query(guard(sql), parameters={k: _param(v) for k, v in (params or {}).items()}, fmt="JSONEachRow")
        return [json.loads(l) for l in raw.decode().splitlines() if l]


def warehouse(s):
    return EmbeddedWarehouse() if s.lite else ServerWarehouse(s.clickhouse_dsn)
