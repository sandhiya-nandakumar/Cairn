"""Deterministic reasoning over evidence: build fault candidates, rank them, explain the best one.

It knows how failures behave in general (causes precede symptoms, symptoms flow downstream, a change that names the same
identifier as the error is suspicious). It does not know any service, table or scenario by name.
In LLM mode its candidates are given to the model as input; in offline mode the top candidate is the answer.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import yaml

from .models import ChainStep, ConcurrentFault, Diagnosis, Domain, Evidence, Hypothesis, RemediationStep, TimelineEvent


@lru_cache
def taxonomy() -> dict:
    t = yaml.safe_load(Path(__file__).with_name("taxonomy.yaml").read_text())
    for d in t.values(): d["patterns"] = [(re.compile(p, re.I), w) for p, w in d["patterns"]]
    return t


def classify(text: str) -> dict[str, float]:
    scores = {k: sum(w for p, w in d["patterns"] if p.search(text)) for k, d in taxonomy().items()}
    return {k: v for k, v in scores.items() if v}


IDENT = re.compile(r"[A-Za-z][\w]*(?:[._-][A-Za-z0-9]+)+")
GENERIC = {"e.g", "i.e", "read_only", "group.id", "not_null", "googleapis.com"}


def identifiers(text: str, ignore: set[str]) -> set[str]:
    out = set()
    for m in IDENT.findall(re.sub(r"\[(?:MASKED|BLOCKED):\w+\]", " ", text)):
        m = m.strip("._-").lower()
        for x in {m, *(p for p in m.split(".") if "_" in p)}:  # client_name.setting also counts as client_name
            if len(x) >= 5 and x not in ignore and x not in GENERIC and "exception" not in x: out.add(x)
    return out


class Graph:
    def __init__(self, edges: list[list[str]]):
        self.down, self.up = defaultdict(set), defaultdict(set)
        for a, b, *_ in edges: self.down[a].add(b); self.up[b].add(a)
        self.nodes = set(self.down) | set(self.up)

    def reach(self, s: str, up=False) -> dict[str, int]:
        side, seen, todo = self.up if up else self.down, {s: 0}, [s]
        while todo:
            n = todo.pop(0)
            for m in sorted(side[n]):
                if m not in seen: seen[m] = seen[n] + 1; todo.append(m)
        return seen


@dataclass
class Symptom:
    ev: Evidence
    service: str
    onset: datetime
    text: str
    domains: dict[str, float]
    idents: set[str]
    weight: float


@dataclass
class Fault:
    root: str
    triggers: list[Evidence] = field(default_factory=list)
    symptoms: list[Symptom] = field(default_factory=list)
    metrics: list[Evidence] = field(default_factory=list)
    shared: set[str] = field(default_factory=set)
    domain: Domain = Domain.undetermined
    score: float = 0
    exact: bool = False  # the change names the same identifier as the errors


def split(ledger: dict[str, Evidence]):
    by = defaultdict(list)
    for e in ledger.values(): by[e.kind].append(e)
    return by


def graph_of(ledger) -> Graph:
    dep = [e for e in ledger.values() if e.kind == "DEP"]
    return Graph(dep[0].data["edges"] if dep else [])


def symptoms_of(by, ignore) -> list[Symptom]:
    out = []
    for e in by["LOG"]:
        if e.tool != "query_error_clusters": continue
        text = f"{e.data['template']} {e.data['sample']}"
        if "[BLOCKED:" in text or not classify(text) and e.data["severity"] == "WARN": continue  # hostile or meaningless text is not a symptom
        out.append(Symptom(e, e.service, e.ts, text, classify(text), identifiers(text, ignore), 1 + min(e.data["count"], 400) / 100))
    for e in by["RUN"]:
        out.append(Symptom(e, e.service, e.ts, e.data["error"], classify(e.data["error"]), identifiers(e.data["error"], ignore), 1))
    for e in by["DQ"]:
        d = classify(e.data["detail"]); d["data_quality"] = d.get("data_quality", 0) + 3
        out.append(Symptom(e, e.service, e.ts, f"{e.data['table']} {e.data['check']} {e.data['detail']}", d, {e.data["table"]}, 1.5))
    return sorted(out, key=lambda s: (s.onset, s.service))


def change_text(e: Evidence) -> str:
    if e.kind == "SCHEMA":
        return " ".join([e.data["table"], *e.data["removed"], *e.data["added"], *e.data["retyped"]])
    return f"{e.data['message']} {' '.join(e.data['files'])} {e.data['diff']}"


def candidates(ledger: dict[str, Evidence]) -> list[Fault]:
    by, g = split(ledger), graph_of(ledger)
    ignore = {s.lower() for s in g.nodes}
    symptoms = symptoms_of(by, ignore)
    metrics = [m for m in by["METRIC"] if m.data["persistent"]]
    changes = [e for e in by["SCHEMA"] if e.tool == "get_schema_diff"] + by["GIT"]
    down = {s: g.reach(s) for s in g.nodes | {x.service for x in symptoms} | {c.service for c in changes}}
    faults: list[Fault] = []
    claimed: set[str] = set()

    # 1. changes whose identifiers appear in later errors at or below the changed service
    for c in sorted(changes, key=lambda e: (e.kind != "SCHEMA", e.ts)):
        ids = identifiers(change_text(c), ignore) | ({x.lower() for k in ("removed", "added") for x in c.data[k]} if c.kind == "SCHEMA" else set())
        hits = [s for s in symptoms if s.service in down[c.service] and s.onset >= c.ts - timedelta(minutes=1) and s.idents & ids]
        if not hits: continue
        shared = set().union(*[s.idents & ids for s in hits])
        twin = next((f for f in faults if f.shared & shared and (f.root == c.service or c.service in down[f.root])), None)
        f = twin or Fault(root=c.service, exact=True)
        if not twin: faults.append(f)
        f.triggers.append(c); f.shared |= shared
        f.symptoms += [s for s in hits if s.ev.id not in {x.ev.id for x in f.symptoms}]
        claimed |= {s.ev.id for s in hits}

    # 2. remaining errors: the most upstream service, earliest first, absorbs what lies downstream of it
    rest = [s for s in symptoms if s.ev.id not in claimed]
    depth = {n: len(g.reach(n, up=True)) for n in g.nodes}
    for s in sorted(rest, key=lambda s: (depth.get(s.service, 0), s.onset)):
        if s.ev.id in claimed: continue
        home = next((f for f in faults if s.service in down[f.root] and not f.exact), None)
        if home is None:
            # join an exact fault only when it is the same kind of failure or the error is weak on its own
            home = next((f for f in faults if s.service in down[f.root] and (not s.domains or max(s.domains.values()) < 2
                         or set(s.domains) & set().union(*[set(x.domains) for x in f.symptoms]))), None)
        if home is None: home = Fault(root=s.service); faults.append(home)
        home.symptoms.append(s); claimed.add(s.ev.id)

    if not faults and metrics:
        first = min(metrics, key=lambda m: (depth.get(m.service, 0), m.ts))
        faults.append(Fault(root=first.service))

    for f in faults:
        reach = down.get(f.root) or g.reach(f.root)
        f.metrics = [m for m in metrics if m.service in reach and owner(m, faults, down) is f]
        # 3. a change on the root service shortly before onset, without a shared identifier, is only circumstantial
        start = min([s.onset for s in f.symptoms] + [m.ts for m in f.metrics], default=None)
        if start and not f.triggers:
            near = [c for c in changes if c.service == f.root and timedelta(0) <= start - c.ts <= timedelta(minutes=30) and classify(change_text(c))]
            f.triggers += near[:1]
        votes: dict[str, float] = defaultdict(float)
        for s in f.symptoms:
            for d, w in s.domains.items(): votes[d] += w * s.weight * .6 ** reach.get(s.service, 3)
        if any(c.kind == "SCHEMA" for c in f.triggers): votes["schema_contract"] += 12
        f.domain = Domain(max(votes, key=lambda k: (votes[k], k))) if votes else Domain.undetermined
        f.score = sum(s.weight for s in f.symptoms) + len(f.metrics) + 3 * f.exact
    return sorted(faults, key=lambda f: (-f.score, f.root))


def owner(m: Evidence, faults: list[Fault], down) -> Fault | None:
    """With several faults active, a metric belongs to the one whose errors are closest upstream of it."""
    def distance(f: Fault) -> float:
        hops = [down[s.service][m.service] for s in f.symptoms if m.service in down.get(s.service, {})]
        return min(hops) if hops else 50 + down[f.root][m.service] if m.service in down.get(f.root, {}) else 999
    best = min(faults, key=distance, default=None)
    return best if best and distance(best) < 999 else None


def hypotheses(alerts: list[dict], ledger: dict[str, Evidence]) -> list[Hypothesis]:
    """Priors from the alerting metric names and any error text already seen. All domains stay open."""
    votes = {k: .5 for k in taxonomy()}
    text = " ".join(a["metric"].replace("_", " ") for a in alerts)
    for e in ledger.values():
        if e.tool == "query_error_clusters":
            for d, w in classify(e.data["template"]).items(): votes[d] += w
    for d, w in classify(text).items(): votes[d] += w / 2
    total = sum(votes.values())
    return [Hypothesis(domain=Domain(k), statement=taxonomy()[k]["statement"], prior=round(v / total, 3))
            for k, v in sorted(votes.items(), key=lambda p: (-p[1], p[0]))][:5]


def _subject(f: Fault) -> str:
    """The most specific thing the fault is about, taken from evidence."""
    for c in f.triggers:
        if c.kind == "SCHEMA" and (c.data["removed"] or c.data["retyped"]): return (c.data["removed"] or list(c.data["retyped"]))[0]
    pool = [i for s in f.symptoms for i in s.idents if not f.shared or i in f.shared]
    if pool: return max(sorted(set(pool)), key=lambda i: (pool.count(i), len(i)))
    return f.root


def root_cause_text(f: Fault) -> str:
    lead = f.symptoms[0] if f.symptoms else None
    said = re.sub(r"\s+", " ", lead.ev.data.get("sample") or lead.text).strip()[:170] if lead else ""
    schema = next((c for c in f.triggers if c.kind == "SCHEMA"), None)
    commit = next((c for c in f.triggers if c.kind == "GIT"), None)
    ref = f" in commit {commit.data['sha'][:7]}" if commit else ""
    if schema:
        d = schema.data
        change = "; ".join(f"{a} was renamed to {b}" for a, b in d["likely_renames"]) or schema.title.split(": ", 1)[1]
        return f"{change} in {d['table']}{ref}, and readers still use the old shape. First error: {said}"
    if commit and f.exact:
        return f"The change \"{commit.data['message']}\"{ref} on {f.root} altered {_subject(f)}, the same name that appears in the errors. First error: {said}"
    if commit:
        return f"{f.root} began failing shortly after the change \"{commit.data['message']}\"{ref}. The link is timing only. First error: {said}"
    if lead:
        return f"{f.root} is where the failure starts: {said}. No related change was found."
    return f"{f.root} moved away from its normal range first. No error text explains why."


def chain_of(f: Fault) -> list[ChainStep]:
    steps = [(c.ts, c.service, c.title, [c.id]) for c in f.triggers]
    for svc in dict.fromkeys([s.service for s in f.symptoms] + [m.service for m in f.metrics]):
        ss = [s for s in f.symptoms if s.service == svc]
        ms = [m for m in f.metrics if m.service == svc]
        when = min([s.onset for s in ss] + [m.ts for m in ms])
        what = (ss[0].ev.title if ss else "") + (" and " if ss and ms else "") + ", ".join(m.title for m in ms[:2])
        steps.append((when, svc, what, [s.ev.id for s in ss[:3]] + [m.id for m in ms[:3]]))
    steps.sort(key=lambda s: s[0])
    return [ChainStep(order=i, ts=t, service=s, event=e[:260], evidence_ids=ids) for i, (t, s, e, ids) in enumerate(steps, 1)]


def diagnose(faults: list[Fault]) -> Diagnosis:
    if not faults:
        return Diagnosis(root_cause="The evidence does not point to a cause.", failure_domain=Domain.undetermined, root_service="unknown", causal_chain=[], evidence_ids=[])
    f = faults[0]
    chain = chain_of(f)
    others = []
    for d in sorted({d for s in f.symptoms for d in s.domains} - {f.domain.value}):
        others.append(f"{taxonomy()[d]['label']}: some error text fits, but it is weaker or appears further downstream")
    if not f.triggers: others.append("An unrecorded manual change: possible, because no commit or schema change was found")
    return Diagnosis(root_cause=root_cause_text(f), failure_domain=f.domain, root_service=f.root, causal_chain=chain,
                     evidence_ids=list(dict.fromkeys(i for s in chain for i in s.evidence_ids)), alternatives=others, entities=[_subject(f)])


def concurrent(faults: list[Fault], skip: int = 1) -> list[ConcurrentFault]:
    return [ConcurrentFault(root_cause=root_cause_text(f), failure_domain=f.domain, root_service=f.root,
                            evidence_ids=[e.id for e in f.triggers] + [s.ev.id for s in f.symptoms])
            for i, f in enumerate(faults) if i >= skip and f.domain is not Domain.undetermined and (f.score >= 2 or not i)][:3]


def timeline(ledger) -> list[TimelineEvent]:
    ev = [e for e in ledger.values() if e.ts and e.kind in ("LOG", "METRIC", "SCHEMA", "GIT", "DQ", "RUN") and e.tool != "get_log_samples"]
    return [TimelineEvent(ts=e.ts, service=e.service, event=e.title[:200], evidence_id=e.id) for e in sorted(ev, key=lambda e: (e.ts, e.id))][:40]


def remediation(diag: Diagnosis, ledger) -> list[RemediationStep]:
    """Steps come from the retrieved runbook, filled with entities from the evidence."""
    books = [e for e in ledger.values() if e.kind == "RUNBOOK" and e.data.get("domain") == diag.failure_domain.value]
    if not books: return []
    b = max(books, key=lambda e: e.data["similarity"])
    entity = diag.entities[0] if diag.entities else diag.root_service
    fill = lambda t: t.replace("{entity}", entity).replace("{service}", diag.root_service)
    return [RemediationStep(order=i, source_id=b.id, **{k: fill(s[k]) for k in ("action", "risks", "impact", "validation", "rollback")})
            for i, s in enumerate(b.data["steps"], 1)]
