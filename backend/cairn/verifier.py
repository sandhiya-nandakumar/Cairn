"""Runs after the model and does not use one. Checks every citation against this run's raw tool output, then scores confidence."""
from __future__ import annotations

import re
from datetime import timedelta

from .models import (CausalOrder, CompetingHypothesis, Confidence, Diagnosis, Domain, Evidence, EvidenceCoverage, Falsification, FalsificationCheck, Hypothesis,
                     Verification)
from .reasoner import SKEW, Graph, change_text, classify, graph_of, identifiers, split, symptoms_of, taxonomy
from .state import dumps
from .tools import digest_of

PRIMARY = {"LOG", "METRIC", "SCHEMA", "GIT", "DQ", "RUN"}
SOFT = timedelta(minutes=2)


def valid(e: Evidence | None) -> bool:
    return e is not None and digest_of(e) == e.digest


def quoted_entities(text: str) -> set[str]:
    return set(re.findall(r"[`'\"]([\w.-]{3,60})[`'\"]", text)) | set(re.findall(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b", text)) | set(re.findall(r"\b[0-9a-f]{7,10}\b", text))


# --- order in time -------------------------------------------------------------------------------------------------------
def span(seconds: float) -> str:
    s = abs(round(seconds))
    return f"{s} s" if s < 120 else f"{s // 60} min {s % 60} s" if s % 60 else f"{s // 60} min"


def causal_order(diag: Diagnosis, ledger: dict[str, Evidence]) -> CausalOrder:
    ev = [ledger[i] for i in dict.fromkeys(diag.evidence_ids + [i for s in diag.causal_chain for i in s.evidence_ids]) if valid(ledger.get(i)) and ledger[i].ts]
    first = lambda *kinds: min((e.ts for e in ev if e.kind in kinds), default=None)
    commit, schema, exact, metric = first("GIT"), first("SCHEMA"), first("LOG", "RUN", "DQ"), first("METRIC")
    onset, tol = exact or metric, SKEW if exact else SKEW * 2  # a metric is only known to the minute
    base = {"commit_ts": commit, "schema_change_ts": schema, "symptom_onset_ts": onset, "clock_skew_tolerance_s": int(tol.total_seconds())}
    cause = min((t for t in (commit, schema) if t), default=None)
    if not onset: return CausalOrder(verdict="not_established", note="No dated symptom is cited, so nothing can be ordered", **base)
    if not cause: return CausalOrder(verdict="no_change_event", note="No commit or schema change is part of this diagnosis, so there is no cause and effect to order", **base)
    lead = (onset - cause).total_seconds()
    if abs(lead) <= tol.total_seconds(): v, note = "within_clock_skew", f"The change and the first symptom are {span(lead)} apart. Clocks on two machines can differ by that much, so the order is not proven"
    elif lead > 0: v, note = "cause_first", f"The change came {span(lead)} before the first symptom, more than the {span(tol.total_seconds())} allowed for clock skew"
    else: v, note = "cause_after_symptom", f"The change came {span(lead)} after the first symptom, so it cannot be the cause"
    return CausalOrder(verdict=v, lead_seconds=round(lead, 1), note=note, **base)


# --- how much could be seen ----------------------------------------------------------------------------------------------
SOURCES = {"logs": ("query_error_clusters", "get_log_samples"), "metrics": ("get_metrics_rollup",), "pipeline runs": ("get_pipeline_runs",), "data checks": ("get_data_quality",),
           "schemas": ("get_schema_diff", "list_tables"), "commits": ("get_recent_commits",), "dependencies": ("get_dependencies",), "telemetry coverage": ("get_telemetry_coverage",)}
FEEDS = {"logs": "logs", "metrics": "metrics", "pipeline_runs": "pipeline runs", "dq_checks": "data checks", "schema_snapshots": "schemas", "commits": "commits"}


def coverage(calls: dict[str, int], failed: set[str], ledger: dict[str, Evidence], missing: list[str] = ()) -> EvidenceCoverage:
    seen = next((e.data for e in ledger.values() if e.kind == "COVER"), {})
    queried = [s for s, tools in SOURCES.items() if any(calls.get(t) for t in tools)]
    down = [s for s in queried if any(t in failed for t in SOURCES[s])]
    silent = [s for f, s in FEEDS.items() if s in queried and s not in down and seen.get("feeds", {}).get(f, 1) == 0]
    good = [s for s in queried if s not in down and s not in silent]
    stopped = [f"{x['service']} {x['feed']} since {str(x['last'])[11:16]} UTC" for x in seen.get("stopped", [])]
    score = len(good) / len(queried) if queried else 0.0
    return EvidenceCoverage(score=round(score, 2), level="complete" if score == 1 and not stopped else "partial" if score >= .7 else "thin", sources_queried=queried, sources_succeeded=good,
                            sources_failed=down, sources_silent=silent, feeds_stopped=stopped, missing_evidence=list(missing))


# --- trying to prove it wrong ---------------------------------------------------------------------------------------------
def probe_args(diag: Diagnosis, ledger: dict[str, Evidence], order: CausalOrder) -> dict | None:
    """What to ask the store: did these same errors exist before the suspected cause?"""
    logs = [ledger[i] for i in diag.evidence_ids if i in ledger and ledger[i].kind == "LOG" and ledger[i].tool == "query_error_clusters"][:8]
    pivot = min((t for t in (order.commit_ts, order.schema_change_ts, order.symptom_onset_ts) if t), default=None)
    if not logs or not pivot or not order.symptom_onset_ts: return None
    return {"start": pivot - timedelta(hours=6), "pivot": min(pivot, order.symptom_onset_ts) - SKEW, "services": sorted({e.service for e in logs}), "signatures": sorted({e.data["signature"] for e in logs})}


def falsify(diag: Diagnosis, ledger: dict[str, Evidence], order: CausalOrder, ideas: list[Hypothesis] = (), separate: list = (), unseen: list[str] = ()) -> Falsification:
    """Plain code, no model. Each check could have sunk the diagnosis; each rival gets the reason it lost."""
    g, by = graph_of(ledger), split(ledger)
    symptoms = [s for s in symptoms_of(by, {n.lower() for n in g.nodes}) if valid(s.ev)]
    cited = [ledger[i] for i in dict.fromkeys(diag.evidence_ids) if valid(ledger.get(i))]
    changes = [e for e in cited if e.kind in ("GIT", "SCHEMA")]
    others = {i for f in separate for i in f.evidence_ids}
    decided = diag.failure_domain is not Domain.undetermined and diag.root_service != "unknown" and bool(cited)
    checks: list[FalsificationCheck] = []

    def add(question, would, observed, result, ids=()): checks.append(FalsificationCheck(id=f"F{len(checks) + 1}", question=question, would_disprove=would, observed=observed, result=result, evidence_ids=list(ids)))

    if decided:
        what = "the suspected change" if changes else "this incident began"
        probe = next((e for e in reversed(list(ledger.values())) if e.kind == "PROBE" and valid(e)), None)
        if any(e.kind == "LOG" for e in cited):
            q, w = f"Did the same errors already happen before {what}?", "An earlier burst of the same errors, at half today's rate or more"
            if probe:
                p = probe.data; burst = p["busiest_15_min_before"] / 15 >= p["after"] / p["minutes_after"] / 2
                add(q, w, f"{p['before']} matching lines in the {p['minutes_before'] / 60:.0f} h before, {p['after']} in the {p['minutes_after']} min after" + (f". A similar burst came at {p['busiest_at'][11:16]} UTC" if burst else ""), ("falsified" if changes else "inconclusive") if burst else "survived", [probe.id])
            else: add(q, w, "The history could not be read, so this was not ruled out", "inconclusive")
        onset, up = order.symptom_onset_ts, set(g.reach(diag.root_service, up=True)) - {diag.root_service}
        if onset and up:
            early = [s for s in symptoms if s.service in up and s.onset < onset - SKEW]
            own = [s for s in early if s.ev.id not in others]
            same = [s for s in own if diag.failure_domain.value in s.domains]
            q, w = f"Did anything upstream of {diag.root_service} fail first?", "An earlier failure of the same kind in a service that feeds it"
            if own: add(q, w, f"{own[0].service} failed {span((onset - own[0].onset).total_seconds())} earlier" + (" in the same way" if same else ", but in a different way"), "falsified" if same else "inconclusive", [s.ev.id for s in own[:3]])
            elif early: add(q, w, f"{early[0].service} failed earlier, but that is the separate fault reported beside this one", "survived", [s.ev.id for s in early[:3]])
            else: add(q, w, f"Nothing abnormal earlier in {', '.join(sorted(up))}", "survived")
        if changes:
            ignore = {n.lower() for n in g.nodes}
            names = set().union(*[identifiers(change_text(c), ignore) | ({x.lower() for k in ("removed", "added") for x in c.data[k]} if c.kind == "SCHEMA" else set()) for c in changes])
            hit = sorted(names & set().union(*[s.idents for s in symptoms if s.ev.id in {e.id for e in cited}] or [set()]))
            add("Do the errors name what the change touched?", "Errors that never mention it, which leaves timing as the only link", f"Both name {', '.join(hit[:3])}" if hit else "They share no name. Timing is the only link", "survived" if hit else "inconclusive", [c.id for c in changes[:2]])

    rivals: list[CompetingHypothesis] = []
    reach = g.reach(diag.root_service) if diag.root_service in g.nodes else {}
    caveat = f". {', '.join(unseen)} could not be read, so this is not proof" if unseen else ""
    for h in [h for h in ideas if h.domain is not diag.failure_domain][:3]:
        d, label = h.domain.value, taxonomy()[h.domain.value]["label"]
        fits = sorted((s for s in symptoms if d in s.domains), key=lambda s: s.onset)
        sep = next((f for f in separate if f.failure_domain is h.domain), None)
        if sep: out, why, ids = "separate_fault", f"True, but on {sep.root_service} and with its own cause. It is reported as a second fault", sep.evidence_ids[:3]
        elif not fits: out, why, ids = "no_evidence", "No error, failed run or data check in this window fits it" + caveat, []
        elif decided and all(s.service != diag.root_service and s.service in reach for s in fits):
            s = fits[0]; late = f", {span((s.onset - order.symptom_onset_ts).total_seconds())} after the first symptom" if order.symptom_onset_ts and s.onset > order.symptom_onset_ts else ""
            out, why, ids = "downstream", f"It fits errors in {s.service} only, which {diag.root_service} feeds{late}. That is an effect, not the start", [s.ev.id]
        else: out, why, ids = "weaker", f"Some words in the errors fit it, but {taxonomy()[diag.failure_domain.value]['label']} explains more of them" if decided else "Some words in the errors fit it, but nothing links them to the service in the alert", [fits[0].ev.id]
        rivals.append(CompetingHypothesis(hypothesis=label, outcome=out, why=why, evidence_ids=ids))
    used = {e.id for e in cited} | others
    start = order.symptom_onset_ts or min((s.onset for s in symptoms), default=None)
    for c in sorted([e for e in by["GIT"] + by["SCHEMA"] if e.ts and e.tool != "list_tables" and e.id not in used and valid(e)], key=lambda e: abs((e.ts - start).total_seconds()) if start else 0)[:3]:
        if not decided or not start: out, why = "no_link", "No error can be tied to it"
        elif c.ts > start + SKEW: out, why = "wrong_time", f"It came {span((c.ts - start).total_seconds())} after the first symptom"
        elif g.nodes and diag.root_service not in g.reach(c.service): out, why = "out_of_reach", f"{c.service} does not feed {diag.root_service}"
        else: out, why = "no_link", "No error names anything it touched"
        rivals.append(CompetingHypothesis(hypothesis=f"Change on {c.service}: {c.title}"[:160], outcome=out, why=why, evidence_ids=[c.id]))

    signals = []
    if decided:
        name = diag.entities[0] if diag.entities else diag.root_service
        signals.append(f"The errors continue after {name} is put back as it was" if changes else "The errors continue after the first step of the plan")
        if order.lead_seconds is not None and order.verdict in ("cause_first", "within_clock_skew"): signals.append(f"A clock is found to be off by more than {span(order.lead_seconds)}, which would put the change after the first symptom")
        if any(e.kind == "LOG" for e in cited): signals.append("The same errors are found in older logs, from before the change" if changes else "A commit or manual change is found shortly before the first symptom")
    got = {c.result for c in checks}
    return Falsification(verdict="falsified" if "falsified" in got else "survived" if "survived" in got else "inconclusive" if got else "not_tested", checks=checks, competing=rivals, would_change_the_diagnosis=signals)


def verify(diag: Diagnosis, ledger: dict[str, Evidence], missing: list[str], order: CausalOrder | None = None, fals: Falsification | None = None, seen: EvidenceCoverage | None = None) -> tuple[Diagnosis, Verification]:
    g: Graph = graph_of(ledger)
    chain_ids = [i for s in diag.causal_chain for i in s.evidence_ids]
    cited = list(dict.fromkeys(diag.evidence_ids + chain_ids))
    bad = [i for i in cited if not valid(ledger.get(i))]
    good = [i for i in cited if i not in bad]
    steps = []
    for s in diag.causal_chain:
        ids = [i for i in s.evidence_ids if i in good]
        when = min((ledger[i].ts for i in ids if ledger[i].ts), default=None)  # times come from evidence, never from the model
        if ids: steps.append(s.model_copy(update={"order": len(steps) + 1, "evidence_ids": ids, "ts": when}))
    diag = diag.model_copy(update={"evidence_ids": good, "causal_chain": steps})
    ev = [ledger[i] for i in good]
    primary = [e for e in ev if e.kind in PRIMARY]

    corpus = dumps([[e.title, e.service, e.data] for e in ev])
    unsupported = sorted(x for x in quoted_entities(diag.root_cause) if x not in corpus)

    contradictions = []
    timing = order or causal_order(diag, ledger)
    causes = [e for e in primary if e.kind in ("GIT", "SCHEMA") and e.ts]
    effects = [e for e in primary if e.kind in ("LOG", "METRIC", "DQ", "RUN") and e.ts]
    if timing.verdict == "cause_after_symptom" or causes and effects and min(c.ts for c in causes) > min(x.ts for x in effects) + SOFT:
        contradictions.append("The suspected change came after the first symptom")
    unmapped = bool(g.nodes) and diag.root_service not in g.nodes and diag.root_service != "unknown"
    if unmapped and diag.root_service not in {e.service for e in ledger.values()}: contradictions.append(f"{diag.root_service} does not appear in any evidence")
    elif g.nodes and not unmapped and diag.root_service != "unknown":
        reach = g.reach(diag.root_service)
        off = sorted({e.service for e in effects if e.service and e.service not in reach})
        if off: contradictions.append(f"{', '.join(off)} cannot be affected by {diag.root_service} through known dependencies")
    if diag.failure_domain is not Domain.undetermined and effects:
        text = " ".join(dumps(e.data) for e in ev if e.kind in ("LOG", "DQ", "RUN"))
        fits = classify(text) if text else {}
        if any(e.kind == "DQ" for e in ev): fits["data_quality"] = 1
        if any(e.tool == "get_schema_diff" for e in ev): fits["schema_contract"] = 1
        if fits and diag.failure_domain.value not in fits: contradictions.append(f"No cited text supports the domain {diag.failure_domain.value}")

    for c in (fals.checks if fals else []):
        if c.result == "falsified": contradictions.append(f"A check meant to disprove this succeeded. {c.question} {c.observed}")

    # confidence: three positive factors, then penalties, then hard caps
    kinds = {e.kind for e in primary}
    corroboration = min(len(kinds) / 4, 1) * .7 + min(len(primary) / 6, 1) * .3
    first_effect = min((x.ts for x in effects), default=None)
    lead = [c for c in causes if first_effect and timedelta(0) <= first_effect - c.ts + SOFT <= timedelta(minutes=30)]
    alignment = 1.0 if lead else .45 if effects else 0.0
    order = [s.ts for s in steps if s.ts]
    if order != sorted(order): alignment *= .6
    # Runbooks and past incidents are context. Citing them can neither raise nor dilute the score.
    citation = len(primary) / (len(primary) + len(bad)) if primary or bad else 0
    penalty = .2 * len(contradictions) + .15 * bool(unsupported) + .2 * bool(bad)
    score = max(0.0, .42 * corroboration + .33 * alignment + .25 * citation - penalty)
    caps = []

    def cap(limit, why):
        nonlocal score
        if score > limit: score = limit
        caps.append(f"{why} (max {limit:.0%})")
    if missing: cap(.65, "A tool did not answer")
    elif seen and (blind := seen.sources_silent + [x for x in seen.feeds_stopped if x.split()[0] in {e.service for e in ev}]): cap(.65, f"Went silent: {', '.join(blind)}")
    if timing.verdict == "within_clock_skew": cap(.7, "The change and the first symptom are too close in time to order")
    if not causes: cap(.75, "No change event explains the start")
    # An error shows where a contract break surfaced, not who broke it. Only the schemas or commits can say that.
    if not causes and diag.failure_domain is Domain.schema_contract and seen and "schemas" in seen.sources_failed + seen.sources_silent: cap(.45, "Schemas could not be read, so the service that changed is unknown")
    if len(kinds) < 2: cap(.45, "Only one kind of evidence")
    if not any(e.kind in ("LOG", "DQ", "RUN", "SCHEMA") for e in primary): cap(.3, "Metrics moved but nothing says why")
    if unmapped: cap(.6, f"{diag.root_service} is not in the dependency map, so its reach is unknown")
    if diag.failure_domain is Domain.undetermined: cap(.25, "No failure domain fits")
    score = round(min(score, .97), 2)
    level = "high" if score >= .8 else "medium" if score >= .5 else "low"
    return diag, Verification(passed=bool(primary) and not bad and not unsupported and not contradictions, cited=len(cited), verified=len(good),
                              rejected_ids=bad, unsupported_entities=unsupported, contradictions=contradictions,
                              confidence=Confidence(score=score, level=level, caps=caps, factors={"corroboration": round(corroboration, 2),
                                                    "temporal_alignment": round(alignment, 2), "citation_validity": round(citation, 2), "penalty": round(penalty, 2)}))
