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
    kind: Literal["LOG", "METRIC", "SCHEMA", "GIT", "DQ", "RUN", "DEP", "COVER", "TICKET", "RUNBOOK", "PAST"]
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


class Verification(Strict):
    passed: bool
    cited: int
    verified: int
    rejected_ids: list[str] = Field(default_factory=list)
    unsupported_entities: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    confidence: Confidence


class RemediationStep(Strict):
    order: int
    action: str
    risks: str
    impact: str
    validation: str
    rollback: str
    source_id: str = ""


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
    state: Literal["PENDING", "APPROVED", "REJECTED", "MORE_EVIDENCE_REQUESTED"] = "PENDING"
    reviewer: str | None = None
    note: str | None = None
    decided_at: datetime | None = None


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


class ApprovalPackage(Strict):
    schema_version: Literal["1.0"] = "1.0"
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
    confidence: Confidence
    verification: Verification
    evidence_ids: list[str]
    missing_evidence: list[str]
    remediation: list[RemediationStep]
    similar_incidents: list[str]
    approval: Approval
    execution_permitted: Literal[False] = False
    usage_declaration: UsageDeclaration
