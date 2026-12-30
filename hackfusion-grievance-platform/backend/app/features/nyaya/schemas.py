"""Strict Pydantic v2 schemas for LokSuno Nyaya Module 1."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

NyayaConcernLabel = Literal[
    "sexual_harassment",
    "workplace_harassment",
    "discrimination",
    "physical_abuse",
    "child_protection",
    "domestic_abuse",
    "cyber_harassment",
    "threats_intimidation",
    "corruption_abuse_of_authority",
    "other_sensitive_legal",
]

ALL_SENSITIVE_CONCERN_LABELS: tuple[NyayaConcernLabel, ...] = (
    "sexual_harassment",
    "workplace_harassment",
    "discrimination",
    "physical_abuse",
    "child_protection",
    "domestic_abuse",
    "cyber_harassment",
    "threats_intimidation",
    "corruption_abuse_of_authority",
    "other_sensitive_legal",
)

NyayaRoutingTrack = Literal[
    "ORDINARY_MUNICIPAL",
    "PROTECTED_MUNICIPAL",
    "SENSITIVE_LEGAL",
    "UNCERTAIN_CONFIDENTIAL_REVIEW",
]

NyayaSafetyLevel = Literal[
    "STANDARD",
    "ELEVATED",
    "URGENT_ESCALATION",
]

ProtectedCaseLifecycleState = Literal[
    "CONFIDENTIAL_RECEIVED",
    "SAFETY_ASSESSMENT_COMPLETE",
    "QUEUED_FOR_CONFIDENTIAL_REVIEW",
    "URGENT_HUMAN_ESCALATION",
    "CLOSED_BY_AUTHORIZED_REVIEW",
]

SupportedLanguage = Literal["en", "hi", "mr"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NyayaClassificationRequest(StrictModel):
    text: str = Field(..., min_length=3, max_length=6000)
    category_id: str | None = Field(default=None, max_length=32)
    category_priority: str | None = Field(default=None, max_length=32)
    category_sensitive: bool = False
    category_identity_hiding: bool = False
    auto_resolution_allowed: bool = False
    language: SupportedLanguage = "en"


class NyayaClassificationResult(StrictModel):
    concern_labels: list[NyayaConcernLabel] = Field(default_factory=list)
    is_sensitive_legal: bool = False
    is_protected_municipal: bool = False
    is_ambiguous: bool = False
    urgency_signals: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    classifier_source: Literal[
        "deterministic_rules",
        "hybrid_ai_and_rules",
        "fail_closed_fallback",
    ] = "deterministic_rules"
    classifier_model_id: str | None = None
    ai_failed_or_malformed: bool = False
    reasons: list[str] = Field(default_factory=list)
    # Explicit responsible-AI invariants (never determine guilt or liability)
    determines_guilt: Literal[False] = False
    determines_legal_liability: Literal[False] = False
    output_label: Literal["REPORTED_CONCERN_IDENTIFICATION_ONLY"] = (
        "REPORTED_CONCERN_IDENTIFICATION_ONLY"
    )


class SafetyHelplineInfo(StrictModel):
    label: str
    number: str


class SafetyAssessment(StrictModel):
    safety_level: NyayaSafetyLevel
    urgent_escalation_required: bool
    immediate_danger_detected: bool
    guidance_message: str
    helplines: list[SafetyHelplineInfo] = Field(default_factory=list)


class FollowUpQuestion(StrictModel):
    question_id: str
    prompt: str
    optional: bool = True


class NyayaRoutingDecision(StrictModel):
    automation_tier: Literal[
        "TIER_1_AUTONOMOUS",
        "TIER_2_ASSISTED",
        "TIER_3_PROTECTED",
    ]
    routing_track: NyayaRoutingTrack
    requires_confidential_review: bool
    enters_legal_workflow: bool
    mask_identity: bool
    auto_dispatch_allowed: bool
    auto_close_allowed: bool
    contractor_allowed: bool
    work_order_allowed: bool
    public_feed_visible: bool
    auto_duplicate_link_allowed: bool
    voting_allowed: bool
    external_comms_allowed: bool
    classification: NyayaClassificationResult
    safety: SafetyAssessment
    follow_up_questions: list[FollowUpQuestion] = Field(default_factory=list)
    policy_reasons: list[str] = Field(default_factory=list)


class ProtectedIntakeRequest(StrictModel):
    """Confidential intake request. Photos and precise GPS are intentionally NOT required."""

    complaint_text: str = Field(..., min_length=5, max_length=6000)
    preferred_language: SupportedLanguage = "en"
    category_id: str | None = Field(default=None, max_length=32)
    broad_taluka: str | None = Field(default=None, max_length=120)
    follow_up_answers: dict[str, str] = Field(default_factory=dict)
    evidence_attachment_refs: list[str] = Field(default_factory=list, max_length=10)
    # Intentionally optional — sensitive complaints NEVER require photos or precise GPS
    photo_provided: bool = False
    gps_provided: bool = False
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class ProtectedCaseStatusEvent(StrictModel):
    event_id: uuid.UUID
    from_state: ProtectedCaseLifecycleState | None
    to_state: ProtectedCaseLifecycleState
    actor_kind: Literal["citizen", "system", "authorized_specialist"]
    reason_code: str
    redacted_note: str
    created_at: datetime


class ProtectedCaseCitizenView(StrictModel):
    """Private citizen-facing view (never leaks internal specialist notes or raw logs)."""

    case_id: uuid.UUID
    tracking_ref: str
    routing_track: Literal["SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"]
    automation_tier: Literal["TIER_3_PROTECTED"] = "TIER_3_PROTECTED"
    lifecycle_state: ProtectedCaseLifecycleState
    concern_labels: list[NyayaConcernLabel]
    safety_level: NyayaSafetyLevel
    urgent_escalation_required: bool
    preferred_language: SupportedLanguage
    photo_required: Literal[False] = False
    gps_required: Literal[False] = False
    auto_close_allowed: Literal[False] = False
    safety: SafetyAssessment
    follow_up_questions: list[FollowUpQuestion] = Field(default_factory=list)
    status_history: list[ProtectedCaseStatusEvent] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    deduplicated_existing: bool = False


class NyayaQueueHandoffEvent(StrictModel):
    """Redacted durable queue handoff contract for Module 2 (zero PII / zero raw text)."""

    event_type: Literal[
        "nyaya.protected_case.received",
        "nyaya.protected_case.queued",
        "nyaya.protected_case.urgent_escalated",
    ]
    module_version: str = "nyaya-m1-v1"
    protected_case_id: uuid.UUID
    tracking_ref: str
    routing_track: Literal["SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"]
    concern_labels: list[NyayaConcernLabel]
    safety_level: NyayaSafetyLevel
    urgent_flag: bool
    queue_status: Literal["QUEUED", "ESCALATED"]
    priority_rank: int
    occurred_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class NyayaHealthResponse(StrictModel):
    module: str = "loksuno-nyaya-module-1"
    version: str = "nyaya-m1-v1"
    intake_enabled: bool
    storage_mode: Literal["postgres", "memory"]
    invariants: dict[str, bool]
