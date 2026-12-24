"""Runs after the model and does not use one. Checks every citation against this run's raw tool output, then scores confidence."""
from __future__ import annotations

import re
from datetime import timedelta

from .models import Confidence, Diagnosis, Domain, Evidence, Verification
from .reasoner import Graph, classify, graph_of
from .state import dumps
from .tools import digest_of

PRIMARY = {"LOG", "METRIC", "SCHEMA", "GIT", "DQ", "RUN"}
SOFT = timedelta(minutes=2)


def valid(e: Evidence | None) -> bool:
    return e is not None and digest_of(e) == e.digest


def quoted_entities(text: str) -> set[str]:
    return set(re.findall(r"[`'\"]([\w.-]{3,60})[`'\"]", text)) | set(re.findall(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b", text)) | set(re.findall(r"\b[0-9a-f]{7,10}\b", text))


def verify(diag: Diagnosis, ledger: dict[str, Evidence], missing: list[str]) -> tuple[Diagnosis, Verification]:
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
    causes = [e for e in primary if e.kind in ("GIT", "SCHEMA") and e.ts]
    effects = [e for e in primary if e.kind in ("LOG", "METRIC", "DQ", "RUN") and e.ts]
    if causes and effects and min(c.ts for c in causes) > min(x.ts for x in effects) + SOFT:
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
    if not causes: cap(.75, "No change event explains the start")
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
