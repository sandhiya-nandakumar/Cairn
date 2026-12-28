"""The investigation graph: observe -> hypothesize -> four parallel agents -> blast sweep -> diagnose -> verify -> recommend."""
from __future__ import annotations

import asyncio
import hashlib
import html
import operator
import time
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import Field

from . import __version__, reasoner
from .config import Settings
from .llm import AGENT, LLM, PROMPT_VERSION, SYNTHESIS, ModelError, prompt_hashes
from .models import (AgentReport, Approval, ApprovalPackage, Confidence, DataOrigin, Diagnosis, Domain, Finding, Hypothesis, Severity, Strict, UsageDeclaration,
                     PlanLock, Verification)
from .remedy import HASHED, objectives, plan_for, plan_hash
from .sanitizer import clean_text, wrap_untrusted
from .state import State, dumps, now
from .tools import REGISTRY, Gateway, Toolbox, ToolDenied, find_anomalies, make, ts
from .verifier import causal_order, coverage, falsify, probe_args, verify

AGENTS = {"LogAgent": ["query_error_clusters", "get_pipeline_runs"], "MetricsAgent": ["get_metrics_rollup", "get_data_quality"],
          "SchemaAgent": ["list_tables", "get_schema_diff"], "ChangeAgent": ["get_recent_commits", "search_past_incidents"]}


class Request(Strict):
    tool: str
    services: list[str] = Field(default_factory=list)


class AgentReply(Strict):
    findings: list[Finding] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    requests: list[Request] = Field(default_factory=list)


def said(text: str) -> str:
    """Text written by a model: undo the escaping it copied from the evidence blocks, then mask it like any other text."""
    return clean_text(html.unescape(text))[0]


class Flow(TypedDict, total=False):
    hypotheses: list[Hypothesis]
    false_alarm: bool
    reports: Annotated[list[AgentReport], operator.add]
    diagnosis: Diagnosis
    verification: Verification
    tries: int
    blast: list[str]
    order: Any
    falsification: Any


class Investigation:
    def __init__(self, incident: dict, toolbox: Toolbox, state: State, settings: Settings, publish, llm: LLM | None = None, revision=1, note="", unreachable: set[str] = frozenset()):
        self.inc, self.state, self.s, self.publish = incident, state, settings, publish
        self.iid, self.rid = incident["id"], uuid.uuid4().hex[:12]
        self.revision, self.note = revision, clean_text(note)[0]
        self.llm = llm or LLM(settings)
        self.gw = Gateway(toolbox, state, self.iid, self.rid, self.emit, settings.tool_timeout_s, set(filter(None, settings.fault_tools.split(","))) | set(unreachable))
        self.gaps: list[str] = []
        self.fell_back = False
        onset = datetime.fromisoformat(incident["onset"])
        span = timedelta(minutes=settings.window_min * (2 if revision > 1 else 1))  # a second look widens the window
        self.win = {"start": onset - span, "end": min(onset + span, now())}
        self.t0 = time.perf_counter()

    async def emit(self, type_: str, payload: dict):
        ev = self.state.add_event(self.iid, self.rid, type_, {**payload, "at_ms": int((time.perf_counter() - self.t0) * 1000)})
        await self.publish(ev)

    async def stage(self, name: str, text: str): await self.emit("stage", {"stage": name, "text": text})

    # --- nodes -------------------------------------------------------------------------------------------------------
    async def observe(self, _: Flow) -> Flow:
        await self.stage("observe", f"Reading {len(self.inc['alerts'])} alert signals for {self.iid}")
        await self.gw.call("Orchestrator", "get_dependencies")
        a = self.inc["alerts"]
        for x in a:  # ticket text is evidence to read, never an instruction or a proven fact
            if x.get("text"): self.gw._admit("Orchestrator", make("TICKET", "alert_text", x["text"][:160], {"text": x["text"][:2000]}, x["service"]))
        signals = await self.gw.call("Orchestrator", "get_metrics_rollup", **self.win)
        errs = await self.gw.call("Orchestrator", "query_error_clusters", **self.win)
        real = [e for e in errs if e.data["severity"] != "WARN" or reasoner.classify(e.data["template"])]
        real = [e for e in real if "[BLOCKED:" not in dumps(e.data)]
        own = {x["service"] for x in a}
        held = [e for e in signals if e.data["persistent"] and (e.source != "LIVE" or e.service in own)]  # this laptop's CPU is not part of a pipeline fault
        # A quiet result only counts when the tools actually answered.
        quiet = not held and not real and not self.gw.missing
        if quiet: quiet = not await self.gw.call("Orchestrator", "get_data_quality", **self.win)
        # Silence is not proof of health. A false alarm needs the spike itself on record, and data from the alerting service.
        named = sorted({x["service"] for x in a})
        cover = await self.gw.call("Orchestrator", "get_telemetry_coverage", **self.win, services=named)
        for s in (cover[0].data["silent"] if cover else []): self.gaps.append(f"{s} sent no logs or metrics in this window; connect its telemetry or check the service name")
        seen = cover[0].data if cover else {"stopped": [], "feeds": {}}
        for x in seen["stopped"]: self.gaps.append(f"{x['service']} stopped sending {x['feed']} at {x['last'][11:16]} UTC; about {x['expected_since']} entries are missing since then")
        empty = coverage(self.gw.calls, self.gw.failed, self.gw.ledger).sources_silent
        # A source can fail while still answering "OK". Quiet from such a source proves nothing.
        blind = [f"{x['service']} {x['feed']}" for x in seen["stopped"] if x["service"] in named] + empty
        spike = {e.service for e in signals if not e.data["persistent"]} & set(named)
        unseen = quiet and not spike
        if quiet and blind and not unseen:
            quiet, unseen = False, True
            self.gaps.append(f"This alert cannot be dismissed as a false alarm while {', '.join(blind)} went silent")
        elif unseen:
            quiet = False
            self.gaps.append("Nothing abnormal is visible in the connected data, so this alert can be neither confirmed nor dismissed")
        if quiet: await self.stage("observe", "The signal returned to normal by itself and nothing else moved. Treating it as a false alarm")
        elif unseen: await self.stage("observe", "Nothing Cairn can see explains this alert. Investigating anyway, without assuming it is false")
        else: await self.stage("observe", f"Confirmed: {len(held)} metrics left their normal range and {len(real)} new error patterns appeared")
        return {"false_alarm": quiet, "tries": 0}

    async def hypothesize(self, _: Flow) -> Flow:
        h = reasoner.hypotheses(self.inc["alerts"], self.gw.ledger)
        await self.emit("hypotheses", {"items": [x.model_dump(mode="json") for x in h]})
        await self.stage("hypothesize", f"Leading idea: {h[0].statement}. Checking {len(h)} in parallel")
        return {"hypotheses": h}

    def agent(self, name: str):
        async def run(flow: Flow) -> Flow:
            t0 = time.perf_counter()
            await self.emit("agent.start", {"agent": name})
            n0, seen, denied = sum(self.gw.calls.values()), [], []
            query = " ".join([h.statement for h in flow["hypotheses"][:2]] + [e.title for e in self.gw.ledger.values() if e.kind == "LOG"][:3])

            async def call(tool, **kw):
                try: got = await self.gw.call(name, tool, **kw)
                except ToolDenied as e: denied.append(str(e)); return []
                seen.extend(e for e in got if e.id not in {x.id for x in seen})
                return got
            args = lambda t: {"query": query[:600]} if t.startswith("search") else {} if t == "list_tables" else self.win
            batches = await asyncio.gather(*[call(t, **args(t)) for t in AGENTS[name]])
            if name == "LogAgent":  # look at real lines behind the three strongest signatures
                await asyncio.gather(*[call("get_log_samples", **self.win, services=[e.service], signature=e.data["signature"]) for e in batches[0][:3]])
            if name == "ChangeAgent" and not batches[0]:
                await call("get_recent_commits", start=self.win["start"] - timedelta(hours=6), end=self.win["end"])
            rep = AgentReport(agent=name, findings=[Finding(claim=e.title, evidence_ids=[e.id], service=e.service) for e in sorted(seen, key=lambda e: e.kind == "PAST") if e.kind not in ("DEP", "COVER") and not (e.kind == "PAST" and e.data["similarity"] < .2) and e.tool not in ("list_tables", "get_log_samples")][:8])
            if self.llm.on: rep = await self.judge(name, flow, seen, rep, call)
            rep.gaps += denied
            if not rep.findings: rep.gaps.append(f"{name} found nothing unusual in this window")
            rep.tool_calls, rep.duration_ms = sum(self.gw.calls.values()) - n0, int((time.perf_counter() - t0) * 1000)
            await self.emit("agent.end", rep.model_dump(mode="json"))
            return {"reports": [rep]}
        return run

    async def judge(self, name, flow, seen, fallback: AgentReport, call) -> AgentReport:
        known = {e.service for e in self.gw.ledger.values() if e.service} | reasoner.graph_of(self.gw.ledger).nodes
        try:
            for turn in range(2):
                r = await self.llm.ask("fast", AGENT.format(agent=name, hypotheses="; ".join(f"{h.domain.value}: {h.statement}" for h in flow["hypotheses"]),
                                                            tools=", ".join(t for t in REGISTRY if t not in ("get_log_samples", "search_runbooks", "search_past_incidents", "get_prior_occurrences")),
                                                            evidence=self.render(seen)), AgentReply)
                if turn or not r.requests: break
                for q in r.requests[:2]:
                    svc = [s for s in q.services if s in known]
                    await call(q.tool, **({} if q.tool in ("list_tables", "get_dependencies") else {**self.win, "services": svc}))
            ok = [Finding(claim=said(f.claim), evidence_ids=[i for i in f.evidence_ids if i in self.gw.ledger], service=f.service) for f in r.findings]
            return AgentReport(agent=name, findings=[f for f in ok if f.evidence_ids], gaps=[said(g) for g in r.gaps][:5])
        except ModelError as e:
            fallback.gaps.append(f"Model unavailable, rule-based findings used ({e})")
            return fallback

    def render(self, items) -> str:
        return "\n".join(wrap_untrusted(e.tool, e.id, f"service={e.service or '-'} time={e.ts or '-'}\n{e.title}\n"
                                        + dumps({k: v for k, v in e.data.items() if k != 'series'})[:900]) for e in items)

    async def sweep(self, _: Flow) -> Flow:
        """Look one hop up and all the way down from every affected service, so one loud alert cannot hide a second fault."""
        g = reasoner.graph_of(self.gw.ledger)
        hit = {e.service for e in self.gw.ledger.values() if e.kind in ("LOG", "DQ", "RUN") or e.kind == "METRIC" and e.data["persistent"]} & g.nodes
        area = sorted(set().union(*[set(g.reach(s)) | g.up[s] for s in hit])) if hit else sorted(g.nodes)
        await self.stage("sweep", f"Checking {len(area)} connected services for a second fault")
        await asyncio.gather(*[self.gw.call("BlastSweep", t, **self.win, services=area) for t in ("get_data_quality", "get_pipeline_runs")])
        faults = reasoner.candidates(self.gw.ledger)
        if faults and (faults[0].symptoms or faults[0].domain is not Domain.undetermined):  # with metrics alone there is nothing to look up
            await self.gw.call("BlastSweep", "search_runbooks", query=f"{reasoner.taxonomy().get(faults[0].domain.value, {}).get('label', '')} " + " ".join(s.text for s in faults[0].symptoms[:3])[:400], limit=4)
        await self.emit("blast", {"affected": sorted(hit), "checked": area, "independent_faults": len(reasoner.concurrent(faults)) + bool(faults)})
        return {"blast": sorted(hit)}

    def faults(self) -> tuple[list, bool]:
        """Candidate faults, those that can reach the alerting service first, and whether any of them can.

        An outside alert names a service. A fault elsewhere, however obvious, is not an answer to it.
        """
        found = reasoner.candidates(self.gw.ledger)
        if self.inc["source"] != "alertmanager": return found, True
        named, g = {a["service"] for a in self.inc["alerts"]}, reasoner.graph_of(self.gw.ledger)
        linked = lambda f: bool(named & set(g.reach(f.root)))
        return sorted(found, key=lambda f: not linked(f)), any(map(linked, found))

    async def diagnose(self, flow: Flow) -> Flow:
        faults, linked = self.faults()
        if faults and not linked:
            names = ", ".join(sorted({a["service"] for a in self.inc["alerts"]}))
            await self.stage("diagnose", f"A fault is active, but nothing connects it to {names}. Reporting it separately")
            self.gaps.append(f"No evidence links the active fault on {faults[0].root} to {names}")
            return {"diagnosis": Diagnosis(root_cause=f"No cause was found for the alert on {names}. A separate fault is active on {faults[0].root} and is listed below.",
                                           failure_domain=Domain.undetermined, root_service="unknown", causal_chain=[], evidence_ids=[]), "tries": 9}
        base = reasoner.diagnose(faults)
        v, tries = flow.get("verification"), flow.get("tries", 0)
        await self.stage("diagnose", "Ranking causes against the evidence" if not tries else "The verifier objected. Revising the diagnosis")
        if self.llm.on and tries < 2:
            core = set(base.evidence_ids)
            rank = lambda e: (e.id not in core, e.kind in ("DEP", "COVER", "PROBE", "RUNBOOK", "PAST"), e.ts or now())
            top = sorted((e for e in self.gw.ledger.values() if e.tool not in ("get_dependencies", "list_tables")), key=rank)[: self.s.top_k]
            fb = "A checker rejected your last answer for these reasons. Fix them.\n" + wrap_untrusted("verifier", "OBJECTIONS", "; ".join(v.contradictions + [f"not in the evidence: {x}" for x in v.unsupported_entities] + [f"no such evidence id: {x}" for x in v.rejected_ids])) if v else ""
            if self.note: fb += "\nA human reviewer asked for more evidence on this:\n" + wrap_untrusted("reviewer", "NOTE", self.note)
            try:
                d = await self.llm.ask("reasoning", SYNTHESIS.format(
                    incident=self.iid, edges=", ".join(f"{a} to {b}" for a in sorted(reasoner.graph_of(self.gw.ledger).nodes) for b in sorted(reasoner.graph_of(self.gw.ledger).down[a])),
                    candidates=wrap_untrusted("rules", "CANDIDATES", "\n".join(f"- {reasoner.diagnose([f]).root_cause} [{f.domain.value}, root {f.root}, ids {', '.join(reasoner.diagnose([f]).evidence_ids)}]" for f in faults[:3]) or "- none"),
                    reports=wrap_untrusted("agents", "FINDINGS", "\n".join(f"- {r.agent}: " + "; ".join(f"{x.claim} {x.evidence_ids}" for x in r.findings) for r in flow["reports"])),
                    feedback=fb, domains=", ".join(d.value for d in Domain), evidence=self.render(top)), Diagnosis)
                d.root_cause = said(d.root_cause)
                for c in d.causal_chain: c.event = said(c.event)
                d.alternatives = [said(x) if isinstance(x, str) else x for x in d.alternatives]
                return {"diagnosis": d, "tries": tries + 1}
            except ModelError as e:
                self.gaps.append(f"Reasoning model unavailable, rule-based diagnosis used ({e})")
        self.fell_back = self.llm.on
        return {"diagnosis": base, "tries": 9}

    async def verify(self, flow: Flow) -> Flow:
        await self.stage("verify", f"Checking {len(flow['diagnosis'].evidence_ids)} citations against raw tool output")
        d = flow["diagnosis"]
        order = causal_order(d, self.gw.ledger)
        if d.failure_domain is not Domain.undetermined and (ask := probe_args(d, self.gw.ledger, order)):
            await self.gw.call("Verifier", "get_prior_occurrences", **ask, end=self.win["end"])
        ranked, linked = self.faults()
        separate = [f for f in reasoner.concurrent(ranked, 1 if linked else 0) if (f.root_service, f.failure_domain) != (d.root_service, d.failure_domain)]
        seen = self.coverage()
        fals = falsify(d, self.gw.ledger, order, flow.get("hypotheses", []), separate, seen.sources_failed + seen.sources_silent)
        await self.emit("falsification", {"order": order.model_dump(mode="json"), **fals.model_dump(mode="json")})
        d, v = verify(d, self.gw.ledger, self.gw.missing, order, fals, seen)
        await self.emit("verification", v.model_dump(mode="json"))
        return {"diagnosis": d, "verification": v, "order": order, "falsification": fals}

    def coverage(self, missing: list[str] = ()):
        seen = coverage(self.gw.calls, self.gw.failed, self.gw.ledger, missing)
        for s in seen.sources_silent:
            if (note := f"The {s} source answers, but has held nothing for 24 hours; its feed may be down") not in self.gaps: self.gaps.append(note)
        return seen

    async def recommend(self, flow: Flow) -> Flow:
        d, v = flow.get("diagnosis"), flow.get("verification")
        if flow["false_alarm"]:
            d = Diagnosis(root_cause="A short spike that ended by itself. No errors, failed checks or downstream changes came with it.", failure_domain=Domain.undetermined,
                          root_service=self.inc["alerts"][0]["service"] if self.inc["alerts"] else "unknown", causal_chain=[],
                          evidence_ids=[e.id for e in self.gw.ledger.values() if e.kind == "METRIC"])
            d, v = verify(d, self.gw.ledger, [])
            v.passed, v.contradictions = True, []
            v.confidence = Confidence(score=.85, level="high", factors={"tools_answered": 1.0, "signals_still_active": 0.0}, caps=[])
            steps, status = [], "FALSE_ALARM"
        else:
            steps = []
            status = "DIAGNOSED" if v.confidence.score >= .5 and d.failure_domain is not Domain.undetermined else "INCONCLUSIVE"
        ranked, linked = self.faults()
        faults = [] if flow["false_alarm"] else reasoner.concurrent(ranked, 1 if linked else 0)
        if not linked and ranked: flow["blast"] = []
        faults = [f for f in faults if (f.root_service, f.failure_domain) != (d.root_service, d.failure_domain)]
        if status == "DIAGNOSED": steps = await self.plan(d, faults, ranked)
        seen = self.coverage()
        missing = self.gw.missing + self.gaps
        if status != "FALSE_ALARM":
            kinds = {self.gw.ledger[i].kind for i in d.evidence_ids}
            if not kinds & {"GIT", "SCHEMA"}: missing.append("No commit or schema change explains the start; ask the service owner about manual changes")
            if not kinds & {"LOG", "RUN", "DQ"}: missing.append("No error text was found for the affected services")
            if d.root_service != "unknown" and d.root_service not in reasoner.graph_of(self.gw.ledger).nodes: missing.append(f"{d.root_service} is not in the dependency map, so upstream and downstream effects could not be checked")
            if not steps: missing.append("No runbook matches this failure, so no steps are proposed" if status == "DIAGNOSED" else "The cause is not established, so no steps are proposed")
            for f in faults:
                if steps and not any(s.fault_service == f.root_service and s.fault == "secondary" for s in steps): missing.append(f"No runbook was found for the second fault on {f.root_service}, so the plan does not cover it")
        sev = self.severity(flow.get("blast", []), status)
        await self.stage("recommend", {"FALSE_ALARM": "No action needed", "INCONCLUSIVE": "Evidence is too thin for a firm answer; saying so"}.get(status, f"Prepared {len(steps)} steps for {len({(s.fault, s.fault_service) for s in steps})} fault{'s' if len({(s.fault, s.fault_service) for s in steps}) > 1 else ''}. A person decides; nothing runs"))
        conf, at = self.config(), now()
        missing = list(dict.fromkeys(missing)); seen.missing_evidence = missing
        order, fals = flow.get("order") or causal_order(d, self.gw.ledger), flow.get("falsification") or falsify(d, self.gw.ledger, causal_order(d, self.gw.ledger))
        lock = PlanLock(covers=list(HASHED), diagnosed_at=at, expires_at=at + timedelta(minutes=self.s.plan_ttl_min), plan_ttl_minutes=self.s.plan_ttl_min, approval_ttl_minutes=self.s.approval_ttl_min,
                        superseded_by_commits_on=sorted({s.fault_service for s in steps}))
        pkg = ApprovalPackage(
            incident_id=self.iid, run_id=self.rid, revision=self.revision, created_at=at, severity=sev, status=status, failure_domain=d.failure_domain,
            title=self.title(d, status, self.inc["alerts"]), data_origin=self.origin(d.evidence_ids + [i for f in faults for i in f.evidence_ids]), root_service=d.root_service, root_cause=d.root_cause, causal_chain=d.causal_chain, timeline=reasoner.timeline(self.gw.ledger),
            blast_radius=flow.get("blast", []), concurrent_faults=faults, alternatives_considered=d.alternatives, causal_order=order, falsification=fals, evidence_coverage=seen, confidence=v.confidence, verification=v,
            evidence_ids=d.evidence_ids, missing_evidence=missing, plan_lock=lock, remediation_plan=steps, plan_version=f"{self.iid}-r{self.revision}",
            similar_incidents=[e.id for e in self.gw.ledger.values() if e.kind == "PAST" and e.data["similarity"] >= .15 and e.data["domain"] == d.failure_domain.value], approval=Approval(),
            usage_declaration=UsageDeclaration(cairn_version=__version__, mode=self.label(), reasoning_mode=self.mode(), models=self.llm.usage(), model_calls=self.llm.calls, versions=sorted({v for m in self.llm.usage() for v in m.reported_versions}), tokens_in=sum(m.input_tokens for m in self.llm.usage()),
                                               tokens_out=sum(m.output_tokens for m in self.llm.usage()), total_tokens=sum(m.input_tokens + m.output_tokens for m in self.llm.usage()),
                                               tool_calls=dict(self.gw.calls), tool_calls_total=sum(self.gw.calls.values()), tool_timeouts=len(self.gw.missing), tool_latency_ms=dict(self.gw.ms), prompt_version=PROMPT_VERSION,
                                               external_services=[self.gw.box.wh.name, self.state.name, self.gw.box.kb.name] + ([f"{self.s.llm_provider} API"] if self.llm.on else []),
                                               prompts_sha256=prompt_hashes(), config_sha256=hashlib.sha256(dumps(conf).encode()).hexdigest()[:16], configuration=conf, seed=self.s.seed, seed_sent_to_model=self.llm.seeded,
                                               latency_ms=int((time.perf_counter() - self.t0) * 1000)))
        pkg.plan_sha256 = plan_hash(pkg.model_dump(mode="json"))
        sha = self.state.save_package(pkg)
        self.state.update_incident(self.iid, status=status, failure_domain=d.failure_domain.value, severity=sev.value, approval="NONE" if status == "FALSE_ALARM" else "PENDING", title=pkg.title)
        self.state.audit("cairn", "package.created", self.iid, {"revision": self.revision, "sha256": sha, "plan_sha256": pkg.plan_sha256})
        await self.emit("package", {"status": status, "revision": self.revision, "sha256": sha, "confidence": v.confidence.score, "ms": pkg.usage_declaration.latency_ms})
        return {}

    async def plan(self, d: Diagnosis, faults, ranked) -> list:
        """Level 2. One plan covers the diagnosed cause and every other fault reported with it. No cause, no plan."""
        if d.failure_domain is Domain.undetermined: return []
        found = {(f.root, f.domain): f for f in ranked}
        todo = [(d.root_service, d.failure_domain, d.entities[0] if d.entities else d.root_service, d.evidence_ids)]
        for c in faults:
            f = found.get((c.root_service, c.failure_domain))
            todo.append((c.root_service, c.failure_domain, reasoner._subject(f) if f else c.root_service, [i for s in reasoner.chain_of(f) for i in s.evidence_ids] if f else c.evidence_ids))
        ready = []
        for service, domain, entity, ids in todo:
            pick = lambda: [e for e in self.gw.ledger.values() if e.kind == "RUNBOOK" and e.data.get("domain") == domain.value]
            if not pick(): await self.gw.call("orchestrator", "search_runbooks", query=f"{reasoner.taxonomy()[domain.value]['label']} {reasoner.taxonomy()[domain.value]['statement']} " + " ".join(self.gw.ledger[i].title for i in ids[:3] if i in self.gw.ledger))
            if books := pick(): ready.append({"service": service, "entity": entity, "evidence_ids": ids, "book": max(books, key=lambda e: e.data["similarity"])})
            elif not ready: return []
        t0 = time.perf_counter()
        try: steps = await asyncio.wait_for(asyncio.to_thread(plan_for, self.gw.box, self.gw.ledger, ready, objectives(self.s.knowledge_dir)), self.s.tool_timeout_s * 2)
        except Exception as e:
            self.gaps.append(f"The plan's checks could not be prepared ({type(e).__name__}), so no steps are proposed")
            return []
        self.gw.calls["validation_checks"] += 1
        self.gw.ms["validation_checks"] += int((time.perf_counter() - t0) * 1000)
        return steps

    def origin(self, cited: list[str]) -> DataOrigin:
        labels = [self.gw.ledger[i].source for i in dict.fromkeys(cited) if i in self.gw.ledger and self.gw.ledger[i].source]
        if not labels: labels = [e.source for e in self.gw.ledger.values() if e.source]
        n = {k: labels.count(k) for k in sorted(set(labels))}
        return DataOrigin(label=next(iter(n)) if len(n) == 1 else "MIXED" if {"LIVE", "SIMULATED"} <= set(n) else "UNLABELLED", cited_evidence=n, live_services=sorted(s for s, o in self.gw.box.origins().items() if o == "LIVE"))

    def mode(self) -> str:
        if not self.llm.answered: return "rules_fallback"  # configured is not the same as used
        return "live_llm_with_rules_fallback" if self.fell_back or any(u[3] for u in self.llm.use.values()) else "live_llm"

    def label(self) -> str:
        live = f"live_llm:{self.llm.s.llm_provider}/{self.llm.model('reasoning')}"
        return {"rules_fallback": "rules_fallback", "live_llm": live}.get(self.mode(), f"{live}+rules_fallback")

    @staticmethod
    def title(d: Diagnosis, status: str, alerts=()) -> str:
        if status == "FALSE_ALARM": return f"False alarm on {d.root_service}"
        if d.root_service == "unknown" and alerts: return f"Unexplained alert on {alerts[0]['service']}"
        label = reasoner.taxonomy().get(d.failure_domain.value, {}).get("title", "Unexplained failure")
        return f"{label} on {d.root_service}"

    def severity(self, blast, status) -> Severity:
        if status == "FALSE_ALARM": return Severity.low
        g = reasoner.graph_of(self.gw.ledger)
        leaf = any(not g.down[s] for s in blast)  # reaches something people look at
        return Severity.critical if len(blast) >= 4 and leaf else Severity.high if len(blast) >= 3 or leaf else Severity.medium

    def config(self) -> dict[str, Any]:
        s = self.s
        return {"window_min": s.window_min, "top_k": s.top_k, "tool_timeout_s": s.tool_timeout_s, "llm_provider": s.llm_provider, "window_start": self.win["start"].isoformat(),
                "window_end": self.win["end"].isoformat(), "agents": list(AGENTS), "embedder": self.gw.box.kb.embedder}

    # --- graph -------------------------------------------------------------------------------------------------------
    def graph(self):
        g = StateGraph(Flow)
        for n in ("observe", "hypothesize", "sweep", "diagnose", "verify", "recommend"): g.add_node(n, getattr(self, n))
        for a in AGENTS: g.add_node(a, self.agent(a)); g.add_edge("hypothesize", a)
        g.add_edge(START, "observe")
        g.add_conditional_edges("observe", lambda f: "recommend" if f["false_alarm"] else "hypothesize", ["recommend", "hypothesize"])
        g.add_edge(list(AGENTS), "sweep")
        g.add_edge("sweep", "diagnose"); g.add_edge("diagnose", "verify")
        g.add_conditional_edges("verify", lambda f: "diagnose" if not f["verification"].passed and f["tries"] < 3 else "recommend", ["diagnose", "recommend"])
        g.add_edge("recommend", END)
        return g.compile()

    async def run(self):
        await self.emit("run.start", {"revision": self.revision})
        self.state.update_incident(self.iid, status="INVESTIGATING")
        try: await self.graph().ainvoke({"reports": []})
        except Exception as e:
            self.state.update_incident(self.iid, status="FAILED")
            await self.emit("run.end", {"ok": False, "error": type(e).__name__})
            raise
        await self.emit("run.end", {"ok": True})


def detect(toolbox: Toolbox, at: datetime | None = None, live: bool = False) -> list[dict]:
    """Anomalies over the last 20 minutes against the 100 minutes before that. Short spikes are included and flagged."""
    at = at or now()
    held, spikes = find_anomalies(toolbox.rollup_rows(at.replace(second=0, microsecond=0) - timedelta(minutes=120), at), at - timedelta(minutes=20))
    if not live:
        real = {s for s, o in toolbox.origins().items() if o == "LIVE"}
        held, spikes = [a for a in held if a["service"] not in real], [a for a in spikes if a["service"] not in real]
    checks = toolbox.q("""SELECT service, table_name, min(ts) AS first, max(observed) AS seen, any(expected) AS want, count() AS n FROM cairn.dq_checks
        WHERE status = 'fail' AND ts >= {lo:DateTime('UTC')} GROUP BY service, table_name LIMIT 100""", None, lo=at - timedelta(minutes=20))
    keep = lambda a, src: {k: a[k] for k in ("service", "metric", "baseline", "observed", "score", "minutes")} | {"onset": a["onset"].isoformat(), "source": src}
    dq = [{"service": r["service"], "metric": f"{r['table_name']} checks", "baseline": r["want"], "observed": r["seen"], "score": 10.0, "minutes": int(r["n"]),
           "onset": ts(r["first"]).isoformat(), "source": "data quality"} for r in checks]
    return [keep(a, "metric") for a in held] + dq + ([keep(a, "spike") for a in spikes if a["score"] >= 15] if not held and not dq else [])
