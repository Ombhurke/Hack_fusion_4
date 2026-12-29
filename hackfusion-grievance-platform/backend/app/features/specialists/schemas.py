"""Typed Pydantic v2 contracts for LokSuno's 7-specialist LangGraph architecture."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SpecialistId = Literal[
    "intake_agent",
    "policy_triage_agent",
    "case_memory_agent",
    "incident_intelligence_agent",
    "predictive_intelligence_agent",
    "action_coordination_agent",
    "evidence_verification_agent",
]

MemoryScopeClass = Literal[
    "citizen_private_session",
    "department_case_epoch",
]

MemorySourceClass = Literal[
    "synthetic_history",
    "live_case",
    "approved_department_kb",
    "learned_memory",
]

LiveOfficeStationId = Literal[
    "intake",
    "evidence",
    "memory",
    "contacts",
    "comms",
    "queue",
    "feedback",
    "officer_review",
    "avatar",
]

EvidenceKind = Literal[
    "none",
    "photo",
    "document",
    "inspection_record",
    "digital_readback",
    "citizen_confirmation",
    "text_claim_only",
]

ReplyClassification = Literal[
    "no_reply",
    "acknowledgment",
    "eta_update",
    "work_in_progress",
    "claimed_completion",
    "verified_proof",
    "unrelated_or_off_topic",
    "prompt_injection_blocked",
    "contradiction_or_denial",
    "late_reply_stale_epoch",
    "auto_reply",
]


class SpecialistDefinition(BaseModel):
    """Immutable descriptor of a specialist role, tool allowlist, and memory boundary."""

    model_config = ConfigDict(extra="forbid")

    specialist_id: SpecialistId
    display_name: str
    capability_code: str
    station_id: LiveOfficeStationId
    role_prompt: str
    allowed_tools: tuple[str, ...]
    memory_scope: MemoryScopeClass
    uses_llm_on_tick: bool = False
    max_retries: int = Field(default=1, ge=0, le=3)
    can_write_official_status: bool = False
    can_auto_reject: bool = False


class AiSystemAuditRecord(BaseModel):
    """HackFusion-compliant `AI_SYSTEM` audit entry (no hidden chain-of-thought)."""

    model_config = ConfigDict(extra="forbid")

    actor: Literal["AI_SYSTEM"] = "AI_SYSTEM"
    model: str
    confidence: float = Field(ge=0.0, le=1.0)
    timestamp: datetime
    reasoning: str = Field(max_length=500)
    specialist_id: SpecialistId
    policy_rule: str
    source_ids: list[str] = Field(default_factory=list)
    tool_calls: list[str] = Field(default_factory=list)
    db_actor_kind: Literal["agent", "system"] = "agent"
    human_actor_ref: str | None = None


class SpecialistHandoffReceipt(BaseModel):
    """Concise, verifiable execution receipt persisted per specialist node."""

    model_config = ConfigDict(extra="forbid")

    receipt_id: str
    specialist_id: SpecialistId
    display_name: str
    station_id: LiveOfficeStationId
    status: Literal["COMPLETED", "HELD_FOR_REVIEW", "SKIPPED", "DEGRADED", "BLOCKED"]
    started_at: datetime
    finished_at: datetime
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str = Field(max_length=500)
    tools_invoked: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    policy_gate: str | None = None
    fallback_mode: str | None = None
    next_handoff: SpecialistId | Literal["END"] = "END"


class SpecialistCaseInput(BaseModel):
    """Authoritative per-case payload entering the single LangGraph workflow."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=2, max_length=128)
    tracking_ref: str = Field(min_length=2, max_length=64)
    citizen_user_id: str = Field(min_length=2, max_length=128)
    epoch: int = Field(default=1, ge=1)
    case_version: int = Field(default=1, ge=1)
    title: str = Field(min_length=3, max_length=240)
    description: str = Field(min_length=3, max_length=5000)
    preferred_language: Literal["en", "hi", "mr"] = "en"
    intake_channel: Literal["text", "voice", "form", "api"] = "text"
    citizen_confirmed: bool = True
    suggested_category_id: str | None = None
    taluka: str | None = None
    locality: str | None = None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    asset_id: str | None = None
    urgency_hint: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] | None = None
    missing_details: list[str] = Field(default_factory=list)
    triage_confidence: float = Field(default=0.88, ge=0.0, le=1.0)
    sentiment: Literal["calm", "frustrated", "urgent", "neutral", "distressed"] | None = None
    is_physical_work: bool = False
    has_photo: bool = False
    manual_override_department_id: str | None = None
    active_department_workload: int = Field(default=0, ge=0)
    created_at: datetime | None = None
    sla_due_at: datetime | None = None
    target_record_id: str | None = None
    digital_correction_field: str | None = None
    digital_correction_value: str | None = None
    inbound_reply_text: str | None = None
    inbound_reply_epoch: int | None = None
    inbound_evidence_type: EvidenceKind = "none"
    inbound_evidence_provenance_verified: bool = False
    inbound_evidence_relevant: bool = False
    inbound_evidence_sufficient: bool = False
    citizen_feedback: Literal["none", "confirmed", "disputed", "unsure", "no_response"] = "none"
    feedback_reason: str | None = None
    feedback_tie_or_conflict: bool = False
    feedback_late: bool = False
    candidate_cases: list[dict[str, Any]] = Field(default_factory=list)
    prior_alert_keys: list[str] = Field(default_factory=list)
    owner_id: str | None = None
    human_review_approved: bool = False
    policy_profile: Literal["contest", "municipality"] = "contest"
    current_status: str = "SUBMITTED"
    current_resolution_id: str | None = None
    claimed_resolution_id: str | None = None


class IntakeHandoffOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_confirmed: bool
    preferred_language: Literal["en", "hi", "mr"]
    intake_channel: str
    structured_summary: str
    extracted_urgency: str
    missing_details: list[str] = Field(default_factory=list)
    citizen_memory_isolated: bool = True
    ready_for_triage: bool
    sentiment: str | None = None


class PolicyTriageOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: str | None
    category_name: str | None
    subcategory: str | None
    department_id: str | None
    department_name: str | None
    default_assignee: str | None
    taluka_valid: bool
    taluka: str | None
    sla_days: int | None
    priority: str
    sensitive: bool
    identity_hiding: bool
    auto_resolution_allowed: bool
    configured_ai_employee: bool
    confidence: float = Field(ge=0.0, le=1.0)
    confidence_band: Literal["HIGH", "MEDIUM", "LOW"]
    requires_human_review: bool
    policy_gate_reason: str
    policy_rule: str
    routing_mode: Literal[
        "ai_employee_workflow",
        "authorized_human_queue",
        "protected_human_review",
    ]
    rejected: bool = False
    legal_liability_determined: bool = False
    public_location_masked: bool = False


class HistoricalCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: str
    department_id: str
    category_id: str
    similarity: float = Field(ge=0.0, le=1.0)
    status: str
    resolution_summary: str
    actual_resolution_days: float | None = None
    configured_sla_days: int | None = None
    source_class: MemorySourceClass = "synthetic_history"
    data_origin: str = "SYNTHETIC_DEMO"


class CaseMemoryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retrieval_mode: Literal[
        "semantic_vector",
        "hybrid_semantic_lexical",
        "multilingual_lexical_historical_reference",
        "unavailable",
    ]
    is_vector_retrieval: bool
    honesty_note: str
    top_k_citations: list[HistoricalCitation] = Field(default_factory=list)
    approved_kb_refs: list[str] = Field(default_factory=list)
    learned_memory_refs: list[str] = Field(default_factory=list)
    live_case_refs: list[str] = Field(default_factory=list)
    excluded_sensitive_count: int = 0
    advisory_only: bool = True


class IncidentMatchCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_case_id: str
    candidate_tracking_ref: str
    similarity_score: float = Field(ge=0.0, le=1.0)
    structural_score: float = Field(ge=0.0, le=1.0)
    combined_score: float = Field(ge=0.0, le=1.0)
    distance_meters: float | None = None
    hours_apart: float | None = None
    asset_match: bool = False
    decision: Literal["GROUP_CANDIDATE", "UNCERTAIN_REVIEW", "UNRELATED"]
    rationale: str


class IncidentIntelligenceOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root_incident_key: str
    matched_candidates: list[IncidentMatchCandidate] = Field(default_factory=list)
    uncertain_candidates: list[IncidentMatchCandidate] = Field(default_factory=list)
    preserved_tracking_refs: list[str] = Field(default_factory=list)
    silent_merge_prevented: bool = True
    masked_for_sensitivity: bool = False
    requires_human_review: bool = False
    retrieval_basis: Literal["embedding_plus_geo_time", "lexical_plus_geo_time"]


class PredictiveIntelligenceOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    risk_level: Literal["NORMAL", "APPROACHING", "AT_RISK", "OVERDUE", "UNKNOWN"]
    escalation_tier: str | None = None
    trigger_kind: str | None = None
    is_ml_model: bool = False
    uses_llm: bool = False
    actual_sample_size: int = 0
    actual_median_resolution_days: float | None = None
    actual_p90_resolution_days: float | None = None
    historical_breach_rate: float | None = None
    configured_sla_days: int | None = None
    case_age_hours: float = 0.0
    remaining_hours: float | None = None
    active_workload: int = 0
    recurrence_count: int = 0
    should_alert: bool = False
    alert_dedup_key: str | None = None
    explanation: str


class ActionCoordinationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_status: Literal[
        "WORK_ORDER_CREATED",
        "ROUTED_HUMAN_QUEUE",
        "AWAITING_REPLY",
        "DIGITAL_CORRECTION_EXECUTED",
        "BLOCKED_MISSING_POLICY",
        "SKIPPED",
    ]
    responsible_department_id: str | None
    responsible_party: str
    work_order_id: str | None = None
    mock_webhook_id: str | None = None
    delivery_mode: Literal["local_safe_adapter", "human_queue_only"] = "local_safe_adapter"
    external_send_executed: bool = False
    n8n_deferred: bool = True
    blocked_placeholder_target: bool = False
    durable_wait_deadline: datetime | None = None
    escalation_on_timeout: bool = True
    receipts: list[dict[str, Any]] = Field(default_factory=list)


class EvidenceVerificationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_type: EvidenceKind
    evidence_relevant: bool
    evidence_provenance_verified: bool
    evidence_sufficient: bool
    reply_classification: ReplyClassification
    injection_blocked: bool = False
    requires_human_review: bool = True
    digital_readback_verified: bool = False
    digital_readback_receipt: str | None = None
    can_auto_resolve_digital: bool = False
    controlling_rule_id: str
    blocker_codes: list[str] = Field(default_factory=list)
    decision_outcome: Literal[
        "AUTO_RESOLVED_DIGITAL",
        "REOPENED_BY_DISPUTE",
        "HELD_FOR_HUMAN_REVIEW",
        "HELD_FOR_PROOF",
        "ESCALATED_UNVERIFIED",
        "AWAITING_CITIZEN_FEEDBACK",
        "BLOCKED_PROMPT_INJECTION",
        "REJECTED_STALE_EPOCH",
    ]
    dispute_reopened: bool = False
    new_epoch: int
    rationale: str


class SpecialistCaseWorkflowResult(BaseModel):
    """Complete result emitted by the single case-level LangGraph workflow."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    tracking_ref: str
    epoch: int
    checkpoint_id: str
    final_status: str
    intake: IntakeHandoffOutput
    policy_triage: PolicyTriageOutput | None = None
    case_memory: CaseMemoryOutput | None = None
    incident_intelligence: IncidentIntelligenceOutput | None = None
    predictive_intelligence: PredictiveIntelligenceOutput | None = None
    action_coordination: ActionCoordinationOutput | None = None
    evidence_verification: EvidenceVerificationOutput | None = None
    handoff_receipts: list[SpecialistHandoffReceipt] = Field(default_factory=list)
    ai_system_audits: list[AiSystemAuditRecord] = Field(default_factory=list)
    memory_proposals_rejected: list[str] = Field(default_factory=list)
    parallel_branches_executed: list[str] = Field(default_factory=list)
