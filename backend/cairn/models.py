"""Typed contracts. Every hand-off between nodes is one of these, never free text."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Domain(str, Enum):
    pipeline = "pipeline"
    schema_contract = "schema_contract"
    sql_dbt = "sql_dbt"
    gcp = "gcp"
    auth_connectivity = "auth_connectivity"
    infra_config = "infra_config"
    rate_limit = "rate_limit"
    data_quality = "data_quality"
    code_defect = "code_defect"
    undetermined = "undetermined"


class Severity(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class Evidence(Strict):
    id: str
    kind: Literal["LOG", "METRIC", "SCHEMA", "GIT", "DQ", "RUN", "DEP", "COVER", "TICKET", "RUNBOOK", "PAST", "PROBE"]
    tool: str
    service: str = ""
    ts: datetime | None = None
    title: str
    source: Literal["LIVE", "SIMULATED", "UNLABELLED", ""] = ""
    data: dict[str, Any] = Field(default_factory=dict)
    digest: str = ""


class Alert(Strict):
    service: str
    metric: str
    onset: datetime
    baseline: float
    observed: float
    score: float
    minutes: int
    source: str = "detector"
    text: str = ""


class Hypothesis(Strict):
    domain: Domain
    statement: str
    prior: float


class Finding(Strict):
    claim: str
    evidence_ids: list[str]
    service: str = ""


class AgentReport(Strict):
    agent: str
    findings: list[Finding] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    tool_calls: int = 0
    duration_ms: int = 0


class ChainStep(Strict):
    order: int
    ts: datetime | None = None
    service: str
    event: str
    evidence_ids: list[str]


class Diagnosis(Strict):
    root_cause: str
    failure_domain: Domain
    root_service: str
    causal_chain: list[ChainStep]
    evidence_ids: list[str]
    alternatives: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)


class Confidence(Strict):
    score: float
    level: Literal["high", "medium", "low"]
    factors: dict[str, float]
    caps: list[str] = Field(default_factory=list)


class CausalOrder(Strict):
    """Did the suspected change really come before the first symptom? Every time is read from evidence."""
    verdict: Literal["cause_first", "within_clock_skew", "cause_after_symptom", "no_change_event", "not_established"]
    commit_ts: datetime | None = None
    schema_change_ts: datetime | None = None  # when a snapshot first showed the change, so the change itself may be earlier
    symptom_onset_ts: datetime | None = None
    lead_seconds: float | None = None         # positive when the change came first
    clock_skew_tolerance_s: int = 60
    note: str = ""


class FalsificationCheck(Strict):
    """One attempt to prove the diagnosis wrong."""
    id: str
    question: str
    would_disprove: str
    observed: str
    result: Literal["survived", "falsified", "inconclusive"]
    evidence_ids: list[str] = Field(default_factory=list)


class CompetingHypothesis(Strict):
    hypothesis: str
    outcome: Literal["separate_fault", "no_evidence", "weaker", "downstream", "wrong_time", "out_of_reach", "no_link"]
    why: str
    evidence_ids: list[str] = Field(default_factory=list)


class Falsification(Strict):
    verdict: Literal["survived", "falsified", "inconclusive", "not_tested"] = "not_tested"
    checks: list[FalsificationCheck] = Field(default_factory=list)
    competing: list[CompetingHypothesis] = Field(default_factory=list)
    would_change_the_diagnosis: list[str] = Field(default_factory=list)


class EvidenceCoverage(Strict):
    """How much Cairn could see. Kept apart from confidence, which says how well the visible evidence fits."""
    score: float
    level: Literal["complete", "partial", "thin"]
    sources_queried: list[str]
    sources_succeeded: list[str]
    sources_failed: list[str] = Field(default_factory=list)
    sources_silent: list[str] = Field(default_factory=list)  # answered, but have held nothing for a day
    feeds_stopped: list[str] = Field(default_factory=list)   # were sending, then went quiet
    missing_evidence: list[str] = Field(default_factory=list)


class Verification(Strict):
    passed: bool
    cited: int
    verified: int
    rejected_ids: list[str] = Field(default_factory=list)
    unsupported_entities: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    confidence: Confidence


class Risks(Strict):
    level: Literal["low", "medium", "high"]
    summary: str
    side_effects: list[str] = Field(default_factory=list)
    blast_radius: list[str] = Field(default_factory=list)  # services the step itself could disturb


class Impact(Strict):
    summary: str
    latency: str
    freshness: str
    downstream_consumers: list[str] = Field(default_factory=list)
    service_objectives: list[str] = Field(default_factory=list)  # measured at diagnosis, against knowledge/service_objectives.yaml


class Check(Strict):
    """A read-only query. Cairn runs it once at diagnosis, so the reading today is on record."""
    id: str
    phase: Literal["preflight", "post_apply"] = "post_apply"
    name: str
    sql: str
    op: Literal["<=", ">=", "=", ">", "<", "!="]
    target: float
    unit: str = ""
    observed_at_diagnosis: float | None = None
    passed_at_diagnosis: bool | None = None


class Validation(Strict):
    summary: str
    canary: str
    preflight: list[Check] = Field(default_factory=list)  # run before applying: is it still broken, and has nothing changed since?
    checks: list[Check] = Field(default_factory=list)
    manual_checks: list[str] = Field(default_factory=list)


class Rollback(Strict):
    category: Literal["reversible", "lossy", "manual_only"]  # lossy: undoing it removes data. manual_only: only a person or another company can undo it
    summary: str
    when: str
    preconditions: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)


class Tags(Strict):
    blast_radius: Literal["contained", "downstream", "wide"]             # 1, 2 to 3, or 4 and more services
    sla: Literal["breaching", "within_objective", "not_measured"]        # against knowledge/service_objectives.yaml


class RemediationStep(Strict):
    """Advice for a person. There is no field, method or tool that could carry it out."""
    order: int
    fault: Literal["primary", "secondary"] = "primary"
    fault_service: str
    action: str
    target: str
    tags: Tags
    risks: Risks
    impact: Impact
    validation: Validation
    rollback: Rollback
    source_id: str = ""
    execution_permitted: Literal[False] = False


class ConcurrentFault(Strict):
    root_cause: str
    failure_domain: Domain
    root_service: str
    evidence_ids: list[str]


class TimelineEvent(Strict):
    ts: datetime
    service: str
    event: str
    evidence_id: str


class Approval(Strict):
    state: Literal["PENDING", "APPROVED", "REJECTED", "MORE_EVIDENCE_REQUESTED", "EXPIRED", "SUPERSEDED"] = "PENDING"
    reviewer: str | None = None
    note: str | None = None
    decided_at: datetime | None = None
    plan_version: str | None = None
    plan_sha256: str | None = None  # the exact plan this person decided on
    expires_at: datetime | None = None  # set on approval only
    ended_at: datetime | None = None    # when an approval expired or was overtaken by a newer commit
    ended_reason: str | None = None


class PlanLock(Strict):
    """What ties a decision to one plan. The hash covers this block too, so the expiry cannot be moved."""
    algorithm: Literal["sha256"] = "sha256"
    covers: list[str]
    diagnosed_at: datetime
    expires_at: datetime
    plan_ttl_minutes: int
    approval_ttl_minutes: int
    superseded_by_commits_on: list[str]


class ModelUse(Strict):
    role: str
    provider: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    failures: int = 0
    reported_versions: list[str] = Field(default_factory=list)
    latency_ms: int = 0


class ModelCall(Strict):
    """One request to a model provider, as measured here and as reported by the provider."""
    role: str
    requested_model: str
    reported_model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    ok: bool = False
    error: str = ""


class UsageDeclaration(Strict):
    cairn_version: str
    mode: str  # rules_fallback, live_llm:<provider>/<model>, or the latter with "+rules_fallback"
    reasoning_mode: Literal["live_llm", "live_llm_with_rules_fallback", "rules_fallback"]
    models: list[ModelUse]
    model_calls: list[ModelCall] = Field(default_factory=list)
    versions: list[str]
    tokens_in: int
    tokens_out: int
    total_tokens: int
    tool_calls: dict[str, int]
    tool_calls_total: int
    tool_timeouts: int
    tool_latency_ms: dict[str, int]
    external_services: list[str]
    prompt_version: str
    prompts_sha256: dict[str, str]
    config_sha256: str
    configuration: dict[str, Any]
    seed: int
    seed_sent_to_model: bool = False  # some providers take no seed
    latency_ms: int


class DataOrigin(Strict):
    label: Literal["LIVE", "SIMULATED", "MIXED", "UNLABELLED"]
    cited_evidence: dict[str, int]
    live_services: list[str]


# Which fields answer which hackathon level.
LEVELS = {"level_1_detection_and_diagnosis": ("status", "root_cause", "causal_chain", "timeline", "blast_radius", "concurrent_faults", "causal_order", "falsification", "evidence_coverage", "confidence", "verification", "evidence_ids", "missing_evidence"),
          "level_2_recommendation_and_approval": ("remediation_plan", "plan_version", "plan_sha256", "plan_lock", "approval_required", "approval", "execution_permitted")}


class ApprovalPackage(Strict):
    schema_version: Literal["2.1"] = "2.1"
    levels: dict[str, list[str]] = Field(default_factory=lambda: {k: list(v) for k, v in LEVELS.items()})
    incident_id: str
    run_id: str
    revision: int
    created_at: datetime
    title: str
    severity: Severity
    status: Literal["DIAGNOSED", "INCONCLUSIVE", "FALSE_ALARM"]
    failure_domain: Domain
    data_origin: DataOrigin
    root_service: str
    root_cause: str
    causal_chain: list[ChainStep]
    timeline: list[TimelineEvent]
    blast_radius: list[str]
    concurrent_faults: list[ConcurrentFault]
    alternatives_considered: list[str]
    causal_order: CausalOrder
    falsification: Falsification
    evidence_coverage: EvidenceCoverage
    confidence: Confidence
    verification: Verification
    evidence_ids: list[str]
    missing_evidence: list[str]
    remediation_plan: list[RemediationStep]
    plan_version: str = ""
    plan_sha256: str = ""
    plan_lock: PlanLock
    similar_incidents: list[str]
    approval: Approval
    approval_required: Literal[True] = True
    execution_permitted: Literal[False] = False
    usage_declaration: UsageDeclaration
