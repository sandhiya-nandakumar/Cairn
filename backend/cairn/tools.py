"""Schema-agnostic, read-only discovery tools and the gateway every call must pass through."""
from __future__ import annotations

import asyncio
import hashlib
import re
import math
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .models import Evidence
from .sanitizer import clean, safe_template
from .state import dumps

UTC = timezone.utc
Emit = Callable[[str, dict], Awaitable[None]]


# Signatures are long numbers. Spelled in letters, they can never be mistaken for a card number and masked.
TO_LETTERS, TO_DIGITS = str.maketrans("0123456789", "abcdefghij"), str.maketrans("abcdefghij", "0123456789")


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: datetime
    end: datetime
    services: list[str] = Field(default_factory=list, max_length=30)


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=2, max_length=600)
    limit: int = Field(default=3, ge=1, le=8)


class Before(Window):
    signatures: list[str] = Field(min_length=1, max_length=8)
    pivot: datetime  # the moment the suspected cause took effect


class Samples(Window):
    signature: str = Field(pattern=r"^[a-j]{1,20}$")


class Nothing(BaseModel):
    model_config = ConfigDict(extra="forbid")


def plain(v: float) -> str:
    return f"{v:,.0f}" if abs(v) >= 100 else f"{v:.3g}"


def ts(v: str) -> datetime:
    d = datetime.fromisoformat(v)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def make(kind: str, tool: str, title: str, data: dict, service="", when: datetime | None = None) -> Evidence:
    digest = hashlib.sha256(dumps([kind, tool, service, data]).encode()).hexdigest()
    return Evidence(id=f"{kind}-{digest[:6].upper()}", kind=kind, tool=tool, service=service, ts=when, title=title, data=data, digest=digest)


def digest_of(e: Evidence) -> str:
    return hashlib.sha256(dumps([e.kind, e.tool, e.service, e.data]).encode()).hexdigest()


# --- anomaly maths (shared with the detector) ------------------------------------------------------------------------
def find_anomalies(rows: list[dict], test_from: datetime, threshold: float = 6.0, persist: int = 3) -> tuple[list[dict], list[dict]]:
    """Robust z-score per (service, metric) against the median and MAD before `test_from`.

    Returns (persistent anomalies, short spikes). A spike shorter than `persist` minutes is reported separately
    so it can be recognised as a false alarm rather than silently dropped.
    """
    series: dict[tuple[str, str], list[tuple[datetime, float]]] = defaultdict(list)
    for r in rows: series[r["service"], r["metric"]].append((ts(r["minute"]), float(r["value"])))
    held, spikes = [], []
    for (svc, met), pts in series.items():
        pts.sort()
        base = [v for t, v in pts if t < test_from]
        test = [(t, v) for t, v in pts if t >= test_from]
        if len(base) < 15 or not test: continue
        med = statistics.median(base)
        mad = statistics.median(abs(v - med) for v in base) * 1.4826
        floor = max(mad, .04 * abs(med), 1e-3)
        hot = [(t, v, (v - med) / floor) for t, v in test if abs(v - med) / floor >= threshold]
        if not hot: continue
        run = best = [hot[0]]
        for p in hot[1:]:
            run = run + [p] if (p[0] - run[-1][0]) <= timedelta(minutes=2) else [p]
            if len(run) > len(best): best = run
        worst = max(best, key=lambda p: abs(p[2]))
        a = {"service": svc, "metric": met, "onset": best[0][0], "baseline": round(med, 4), "observed": round(worst[1], 4),
             "score": round(min(abs(worst[2]), 999), 1), "direction": "up" if worst[2] > 0 else "down", "minutes": len(best),
             "series": [[t.isoformat(), round(v, 4)] for t, v in pts[-60:]]}
        (held if len(best) >= persist else spikes).append(a)
    key = lambda a: (-a["score"], a["service"], a["metric"])
    return sorted(held, key=key), sorted(spikes, key=key)


ROLLUP = """SELECT minute, service, metric, sum(total) / sum(points) AS value FROM cairn.metrics_1m
WHERE minute >= {lo:DateTime('UTC')} AND minute < {hi:DateTime('UTC')} AND (empty({svc:Array(String)}) OR service IN {svc:Array(String)})
GROUP BY minute, service, metric ORDER BY service, metric, minute LIMIT 200000"""


class Toolbox:
    """Implementations. Each takes validated arguments and returns evidence; none can write."""

    def __init__(self, wh, knowledge, timeout_s: float = 5):
        self.wh, self.kb, self.t = wh, knowledge, timeout_s

    def q(self, sql: str, a: Window | None = None, **extra) -> list[dict]:
        p = {"lo": a.start.astimezone(UTC), "hi": a.end.astimezone(UTC), "svc": a.services} if a else {}
        return self.wh.query(sql, p | extra, self.t)

    def origins(self, want: str = "") -> dict[str, str]:
        """service -> LIVE or SIMULATED, refreshed every 20 seconds, or at once when it is empty or `want` is not in it. Unknown services stay unlabelled, never assumed."""
        at, known = getattr(self, "_origins", (0.0, {}))
        if time.monotonic() - at > (20 if known and (not want or want in known) else .25) or not at:
            try: known = {r["service"]: r["origin"] for r in self.q("SELECT service, max(origin) AS origin FROM cairn.sources GROUP BY service LIMIT 2000")}
            except Exception: pass
            self._origins = (time.monotonic(), known)
        return known

    def origin(self, e: Evidence) -> str:
        if not e.service: return ""
        got = e.data.get("origin") if e.kind == "GIT" else self.origins(e.service).get(e.service)
        return got if got in ("LIVE", "SIMULATED") else "UNLABELLED"

    def rollup_rows(self, lo, hi, services=()):
        # one hour at a time keeps each response under the row cap
        rows, cur = [], lo
        while cur < hi:
            nxt = min(cur + timedelta(hours=1), hi)
            rows += self.q(ROLLUP, Window(start=cur, end=nxt, services=list(services)))
            cur = nxt
        return rows

    def list_tables(self, a: Nothing):
        rows = self.q("""SELECT table_name, any(owner_service) AS owner, groupUniqArray(column_name) AS cols, max(captured_at) AS seen
                         FROM cairn.schema_snapshots GROUP BY table_name ORDER BY table_name LIMIT 500""")
        return [make("SCHEMA", "list_tables", f"Catalog lists {len(rows)} tables",
                     {"catalog": {r["table_name"]: {"owner": r["owner"], "columns": sorted(r["cols"])} for r in rows}})] if rows else []

    def get_metrics_rollup(self, a: Window):
        lo = a.start.replace(second=0, microsecond=0) - timedelta(minutes=105)
        held, spikes = find_anomalies(self.rollup_rows(lo, a.end, a.services), a.start)
        verb = lambda x: "rose" if x["direction"] == "up" else "fell"
        return [make("METRIC", "get_metrics_rollup", f"{x['metric']} {verb(x)} from {plain(x['baseline'])} to {plain(x['observed'])}"
                     + ("" if keep else f" for only {x['minutes']} min"),
                     {**{k: v for k, v in x.items() if k != "onset"}, "onset": x["onset"].isoformat(), "persistent": keep}, x["service"], x["onset"])
                for group, keep in ((held, True), (spikes[:5], False)) for x in group]

    def query_error_clusters(self, a: Window):
        rows = self.q("""
SELECT service, severity, toString(signature) AS sig, any(template) AS tpl, any(example) AS example_line,
       sumIf(hits, minute >= {lo:DateTime('UTC')}) AS n, sumIf(hits, minute < {lo:DateTime('UTC')}) AS base,
       minIf(first_seen, minute >= {lo:DateTime('UTC')}) AS first, max(last_seen) AS last
FROM cairn.error_clusters_1m
WHERE minute >= {lo:DateTime('UTC')} - INTERVAL 3 HOUR AND minute < {hi:DateTime('UTC')} AND (empty({svc:Array(String)}) OR service IN {svc:Array(String)})
GROUP BY service, severity, signature HAVING n > 0 ORDER BY n DESC LIMIT 400""", a)
        minutes = max((a.end - a.start).total_seconds() / 60, 1)
        out = []
        for r in rows:
            n, expected = int(r["n"]), int(r["base"]) * minutes / 180
            ratio = n / (expected + 1)
            if ratio < 3 or n < 3: continue
            # A message that is always there must rise well beyond chance. A handful of routine lines is not a symptom.
            if expected and n - expected < 6 * math.sqrt(expected + 1): continue
            r["tpl"] = safe_template(r["tpl"], r["example_line"])
            out.append((ratio, make("LOG", "query_error_clusters", f"{n} × {r['tpl'][:160]}",
                       {"template": r["tpl"], "sample": r["example_line"], "severity": r["severity"], "count": n, "expected": round(expected, 1),
                        "signature": r["sig"].translate(TO_LETTERS), "first_seen": r["first"], "last_seen": r["last"]}, r["service"], ts(r["first"]))))
        return [e for _, e in sorted(out, key=lambda p: -p[0])[:20]]

    def get_log_samples(self, a: Samples):
        rows = self.q("""SELECT ts, service, severity, host, message FROM cairn.logs
WHERE ts >= {lo:DateTime('UTC')} AND ts < {hi:DateTime('UTC')} AND service IN {svc:Array(String)} AND severity IN ('WARN','ERROR','FATAL')
  AND cityHash64(service, template) = toUInt64({sig:String}) ORDER BY ts LIMIT 4""", a, sig=a.signature.translate(TO_DIGITS))
        return [make("LOG", "get_log_samples", f"{len(rows)} raw lines from {rows[0]['service']}",
                     {"lines": [f"{r['ts']} {r['host']} {r['severity']} {r['message']}" for r in rows], "signature": a.signature},
                     rows[0]["service"], ts(rows[0]["ts"]))] if rows else []

    def get_schema_diff(self, a: Window):
        rows = self.q("""SELECT toString(captured_at) AS at, table_name, any(owner_service) AS owner,
       groupArray(concat(column_name, '\\t', data_type)) AS cols FROM cairn.schema_snapshots
WHERE captured_at < {hi:DateTime('UTC')} AND captured_at >= {lo:DateTime('UTC')} - INTERVAL 2 DAY GROUP BY captured_at, table_name ORDER BY table_name, captured_at LIMIT 5000""", a)
        snaps = defaultdict(list)
        for r in rows: snaps[r["table_name"]].append((ts(r["at"]), r["owner"], dict(c.split("\t") for c in r["cols"])))
        out = []
        for table, items in snaps.items():
            for (_, _, old), (at, owner, new) in zip(items, items[1:]):
                if at < a.start or old == new: continue
                gone, added = sorted(set(old) - set(new)), sorted(set(new) - set(old))
                typed = {c: [old[c], new[c]] for c in set(old) & set(new) if old[c] != new[c]}
                renames = [[g, n] for g in gone for n in added if old[g] == new[n] and (g in n or n in g or len(gone) == len(added) == 1)]
                what = "; ".join([f"{g} became {n}" for g, n in renames] or ([f"removed {', '.join(gone)}"] if gone else [])
                                 + ([f"added {', '.join(added)}"] if added else []) + [f"{c} changed type {x} to {y}" for c, (x, y) in typed.items()])
                out.append(make("SCHEMA", "get_schema_diff", f"{table}: {what}", {"table": table, "removed": gone, "added": added, "retyped": typed,
                                "likely_renames": renames}, owner, at))
        return out

    def get_recent_commits(self, a: Window):
        rows = self.q("""SELECT ts, sha, author, service, message, files, diff, origin FROM cairn.commits
WHERE ts >= {lo:DateTime('UTC')} AND ts < {hi:DateTime('UTC')} AND (empty({svc:Array(String)}) OR service IN {svc:Array(String)}) ORDER BY ts DESC LIMIT 40""", a)
        return [make("GIT", "get_recent_commits", f"{r['sha'][:7]} {r['message']}", {k: r[k] for k in ("sha", "author", "message", "files", "diff", "origin")},
                     r["service"], ts(r["ts"])) for r in rows]

    def get_telemetry_coverage(self, a: Window):
        """How much data exists per service. Silence only means health when there was something to hear."""
        lr = self.q("SELECT service, countIf(ts >= {lo:DateTime('UTC')}) AS n, countIf(ts < {lo:DateTime('UTC')}) AS before, max(ts) AS last FROM cairn.logs WHERE ts >= {lo:DateTime('UTC')} - INTERVAL 1 HOUR AND ts < {hi:DateTime('UTC')} GROUP BY service LIMIT 1000", a)
        mr = self.q("SELECT service, sumIf(points, minute >= toStartOfMinute({lo:DateTime('UTC')})) AS n, sumIf(points, minute < toStartOfMinute({lo:DateTime('UTC')})) AS before, max(minute) AS last FROM cairn.metrics_1m WHERE minute >= {lo:DateTime('UTC')} - INTERVAL 1 HOUR AND minute <= {hi:DateTime('UTC')} GROUP BY service LIMIT 1000", a)
        logs, pts = ({r["service"]: int(r["n"]) for r in rows if int(r["n"])} for rows in (lr, mr))
        # A feed that dies half-way still answers every query. Compare the gap at the end with the rate an hour earlier.
        stopped = []
        for feed, rows in (("logs", lr), ("metrics", mr)):
            for r in rows:
                gap = (a.end - ts(r["last"])).total_seconds() / 60
                if gap >= 5 and int(r["before"]) / 60 * gap >= 10: stopped.append({"service": r["service"], "feed": feed, "last": r["last"], "expected_since": round(int(r["before"]) / 60 * gap)})
        feeds = {"logs": sum(int(r["n"]) + int(r["before"]) for r in lr), "metrics": sum(int(r["n"]) + int(r["before"]) for r in mr)}
        for r in self.q(" UNION ALL ".join(f"SELECT '{t}' AS feed, count() AS n FROM cairn.{t} WHERE {c} >= {{hi:DateTime('UTC')}} - INTERVAL 1 DAY" for t, c in (("pipeline_runs", "ts"), ("dq_checks", "ts"), ("schema_snapshots", "captured_at"), ("commits", "ts"))) + " LIMIT 10", a): feeds[r["feed"]] = int(r["n"])
        want = a.services or sorted(set(logs) | set(pts))
        cov = {s: {"log_lines": logs.get(s, 0), "metric_points": pts.get(s, 0)} for s in want}
        silent = [s for s, c in cov.items() if not any(c.values())]
        return [make("COVER", "get_telemetry_coverage", f"No telemetry from {', '.join(silent)}" if silent else f"Telemetry present for {len(cov)} services", {"services": cov, "silent": silent, "stopped": sorted(stopped, key=lambda s: (s["service"], s["feed"])), "feeds": feeds})]

    def get_prior_occurrences(self, a: Before):
        """Tries to prove a diagnosis wrong: were these same errors already there before the suspected cause?"""
        rows = self.q("""SELECT sum(b) AS before, sum(a) AS after, max(b) AS peak, argMax(t, b) AS peak_at FROM (
SELECT toStartOfInterval(minute, INTERVAL 15 MINUTE) AS t, sumIf(hits, minute < {at:DateTime('UTC')}) AS b, sumIf(hits, minute >= {at:DateTime('UTC')}) AS a
FROM cairn.error_clusters_1m WHERE minute >= {lo:DateTime('UTC')} AND minute <= {hi:DateTime('UTC')} AND service IN {svc:Array(String)}
  AND signature IN (SELECT arrayJoin(arrayMap(x -> toUInt64(x), {sig:Array(String)}))) GROUP BY t) LIMIT 1""", a, at=a.pivot.astimezone(UTC), sig=[s.translate(TO_DIGITS) for s in a.signatures if re.fullmatch("[a-j]{1,20}", s)])
        before, after, peak = (int(rows[0][k]) for k in ("before", "after", "peak"))
        m0, m1 = max((a.pivot - a.start).total_seconds() / 60, 1), max((a.end - a.pivot).total_seconds() / 60, 1)
        return [make("PROBE", "get_prior_occurrences", f"The same errors: {before} lines in the {m0 / 60:.0f} h before, {after} lines after",
                     {"before": before, "after": after, "busiest_15_min_before": peak, "busiest_at": rows[0]["peak_at"] if peak else "", "minutes_before": round(m0), "minutes_after": round(m1), "pivot": a.pivot.isoformat(), "services": a.services})]

    def get_dependencies(self, a: Nothing):
        rows = self.q("SELECT DISTINCT upstream, downstream, kind FROM cairn.dependencies ORDER BY upstream, downstream LIMIT 2000")
        return [make("DEP", "get_dependencies", f"Dependency map with {len(rows)} links", {"edges": [[r["upstream"], r["downstream"], r["kind"]] for r in rows]})] if rows else []

    def get_pipeline_runs(self, a: Window):
        rows = self.q("""SELECT service, job, countIf(status != 'success') AS bad, count() AS n, minIf(ts, status != 'success') AS first,
       anyIf(error, status != 'success') AS err FROM cairn.pipeline_runs WHERE ts >= {lo:DateTime('UTC')} AND ts < {hi:DateTime('UTC')}
GROUP BY service, job HAVING bad > 0 ORDER BY bad DESC LIMIT 50""", a)
        return [make("RUN", "get_pipeline_runs", f"{r['job']} failed {r['bad']} of {r['n']} runs", {"job": r["job"], "failed": int(r["bad"]), "runs": int(r["n"]),
                     "error": r["err"]}, r["service"], ts(r["first"])) for r in rows]

    def get_data_quality(self, a: Window):
        rows = self.q("""SELECT service, table_name, check_name, countIf(status = 'fail') AS bad, count() AS n, minIf(ts, status = 'fail') AS first,
       anyIf(observed, status = 'fail') AS seen, any(expected) AS want, anyIf(detail, status = 'fail') AS why FROM cairn.dq_checks
WHERE ts >= {lo:DateTime('UTC')} AND ts < {hi:DateTime('UTC')} GROUP BY service, table_name, check_name HAVING bad > 0 ORDER BY bad DESC LIMIT 50""", a)
        return [make("DQ", "get_data_quality", f"{r['table_name']} {r['check_name']} is {r['seen']:g}, limit {r['want']:g}",
                     {"table": r["table_name"], "check": r["check_name"], "observed": r["seen"], "expected": r["want"], "failures": int(r["bad"]), "detail": r["why"]},
                     r["service"], ts(r["first"])) for r in rows]

    def search_runbooks(self, a: Search):
        return [make("RUNBOOK", "search_runbooks", d["title"], {**d, "similarity": s}) for s, d in self.kb.search("runbooks", a.query, a.limit)]

    def search_past_incidents(self, a: Search):
        return [make("PAST", "search_past_incidents", d["title"], {**d, "similarity": s}) for s, d in self.kb.search("past_incidents", a.query, a.limit)]


REGISTRY: dict[str, tuple[type[BaseModel], str]] = {
    "list_tables": (Nothing, "List tables, owners and columns"),
    "get_schema_diff": (Window, "Column changes between schema snapshots"),
    "query_error_clusters": (Window, "Error signatures that are new or far above their normal rate"),
    "get_log_samples": (Samples, "A few raw lines for one error signature"),
    "get_metrics_rollup": (Window, "1-minute metric rollups that left their normal range"),
    "get_recent_commits": (Window, "Commits and config changes in a window"),
    "get_telemetry_coverage": (Window, "How many log lines and metric points each service sent"),
    "get_prior_occurrences": (Before, "Whether the same errors already existed before a suspected cause"),
    "get_dependencies": (Nothing, "Upstream and downstream service links"),
    "get_pipeline_runs": (Window, "Failed pipeline runs"),
    "get_data_quality": (Window, "Failed data-quality checks"),
    "search_runbooks": (Search, "Runbooks similar to a description"),
    "search_past_incidents": (Search, "Resolved incidents similar to a description"),
}


class ToolDenied(PermissionError): ...


class Gateway:
    """One per investigation. Allow-list, argument validation, timeout, sanitizing, ledger and accounting."""

    def __init__(self, toolbox: Toolbox, state, incident_id: str, run_id: str, emit: Emit, timeout_s=5.0, fail: set[str] = frozenset()):
        self.box, self.state, self.iid, self.rid, self.emit = toolbox, state, incident_id, run_id, emit
        self.timeout, self.fail = timeout_s, fail
        self.ledger: dict[str, Evidence] = {}
        self.calls: Counter[str] = Counter()
        self.missing: list[str] = []
        self.failed: set[str] = set()
        self.ms: Counter[str] = Counter()

    async def call(self, agent: str, tool: str, **args: Any) -> list[Evidence]:
        if tool not in REGISTRY:
            self.state.audit(agent, "tool.denied", self.iid, {"tool": str(tool)[:80]})
            raise ToolDenied(f"{tool!r} is not on the read-only allow-list")
        try: parsed = REGISTRY[tool][0](**args)
        except ValidationError as e: raise ToolDenied(f"bad arguments for {tool}: {e.error_count()} error(s)") from e
        self.calls[tool] += 1
        t0 = time.perf_counter()
        await self.emit("tool.start", {"agent": agent, "tool": tool})
        try:
            if tool in self.fail: raise asyncio.TimeoutError
            raw = await asyncio.wait_for(asyncio.to_thread(getattr(self.box, tool), parsed), self.timeout)
            await asyncio.to_thread(self.box.origins)
        except Exception as e:
            self.ms[tool] += int((time.perf_counter() - t0) * 1000)
            why = f"timed out after {self.timeout:g}s" if isinstance(e, (asyncio.TimeoutError, TimeoutError)) else f"failed ({type(e).__name__})"
            note = f"{tool} {why}; its findings are not part of this diagnosis"
            self.failed.add(tool)
            if note not in self.missing: self.missing.append(note)
            self.state.audit(agent, "tool.error", self.iid, {"tool": tool, "error": str(e)[:200]})
            await self.emit("tool.end", {"agent": agent, "tool": tool, "ok": False, "ms": int((time.perf_counter() - t0) * 1000), "note": why})
            return []
        out = [self._admit(agent, e) for e in raw]
        self.ms[tool] += int((time.perf_counter() - t0) * 1000)
        await self.emit("tool.end", {"agent": agent, "tool": tool, "ok": True, "ms": int((time.perf_counter() - t0) * 1000),
                                     "evidence": [{"id": e.id, "title": e.title, "service": e.service} for e in out[:12]]})
        return out

    def _admit(self, agent: str, e: Evidence) -> Evidence:
        (title, data), found = clean([e.title, e.data])
        e = make(e.kind, e.tool, title, data, e.service, e.ts).model_copy(update={"source": self.box.origin(e)})
        if (twin := self.ledger.get(e.id)) and twin.digest != e.digest:  # two facts, one short id: lengthen the second so neither is lost
            e = e.model_copy(update={"id": f"{e.kind}-{e.digest[:12].upper()}"})
        if e.id not in self.ledger:
            self.ledger[e.id] = e
            self.state.save_evidence(self.iid, self.rid, e)
            if found:
                text = dumps(data)
                m = re.search(r"\[(?:MASKED|BLOCKED):", text)
                at = m.start() if m else 0
                self.state.add_sanitizer(self.iid, e.tool, e.id, found, text[max(0, at - 90): at + 140])
        return self.ledger[e.id]
