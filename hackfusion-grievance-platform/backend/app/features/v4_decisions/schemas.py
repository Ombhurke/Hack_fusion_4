"""Schemas & ports for A08 Canonical Decision Engine (R00-R10 / R99)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.features.v4_task_plan import MandatoryTaskCompletionStatus

from ._contracts_bridge import (
    C3ProofAssessmentPacket,
    C4ConsultationCoverageSnapshot,
    C5DecisionPacket,
    C5ReviewDecisionReceipt,
    C7NotificationReceipt,
    DecisionRuleId,
)

DecisionOutcomeState = Literal[
    "RESOLVED",
    "HELD",
    "NEEDS_REVIEW",
    "ESCALATED",
    "REJECTED_STALE",
]


class DigitalCorrectionMismatchError(RuntimeError):
    """Raised when independent read-back contradicts the attempted digital correction."""


class DecisionCommitBlockedError(RuntimeError):
    """Raised when transition prerequisites, scope, or explicit human approval are missing."""

    def __init__(self, rule_id: DecisionRuleId, detail: str) -> None:
        super().__init__(detail)
        self.rule_id = rule_id
        self.detail = detail


class DigitalEffectReceipt(BaseModel):
    """Receipt proving a digital record mutation occurred and passed read-back."""

    model_config = ConfigDict(extra="forbid")

    target_record_id: str
    field_name: str
    before_value: str | None = None
    expected_after_value: str
    readback_value: str
    readback_matched: bool
    receipt_ref: str
    recorded_at: datetime


class DigitalCorrectionPort(Protocol):
    """Authorized tool port executing routine digital record corrections + read-back."""

    def apply_correction(
        self,
        *,
        case_id: str,
        target_record_id: str,
        field_name: str,
        new_value: str,
    ) -> dict[str, Any]: ...

    def read_back(self, *, target_record_id: str, field_name: str) -> str | None: ...


class DecisionBlockerDetail(BaseModel):
    """Human-readable explanation of each active rule blocker for preview & UI display."""

    model_config = ConfigDict(extra="forbid")

    rule_id: DecisionRuleId
    blocker_code: str
    explanation: str
    required_fact: str
    way_out: str


class R07SilenceExceptionApproval(BaseModel):
    """Scoped R07 no-response approval bound strictly to one evidence version (X30)."""

    model_config = ConfigDict(extra="forbid")

    evidence_version: int = Field(ge=1)
    approved_by: str = Field(min_length=2, max_length=128)
    approved_at: datetime
    historical_timeout_receipt: str = Field(min_length=4, max_length=160)
    rationale: str = Field(min_length=3, max_length=500)


class DecisionEvaluationInput(BaseModel):
    """Complete immutable snapshot evaluated by the pure R00-R10 / R99 rule engine."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=4, max_length=128)
    packet_id: str = Field(min_length=4, max_length=128)
    packet_version: int = Field(default=1, ge=1)
    expected_epoch: int = Field(ge=1)
    current_epoch: int = Field(ge=1)
    department_id: str
    expected_department_id: str | None = None
    authority_valid: bool = True
    policy_version_active: bool = True
    category_supported: bool = True
    is_urgent: bool = False
    is_sensitive: bool = False
    identity_hiding: bool = False
    is_physical_work: bool = True
    auto_resolution_allowed: bool = False
    model_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    owner_id: str | None = None
    prior_owner_ids: list[str] = Field(default_factory=list)
    mandatory_tasks: MandatoryTaskCompletionStatus | None = None
    c3_proof: C3ProofAssessmentPacket | None = None
    c4_consultation: C4ConsultationCoverageSnapshot | None = None
    consultation_active: bool = False
    consultation_due_at: datetime | None = None
    early_exit_permitted: bool = False
    requires_independent_review: bool = False
    c5_review_receipt: C5ReviewDecisionReceipt | None = None
    r07_exception: R07SilenceExceptionApproval | None = None
    manual_risk_path_authorized: bool = False


class DecisionPreviewResult(BaseModel):
    """Pure evaluation output showing all blockers & highest-priority controlling rule."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    epoch: int
    controlling_rule_id: DecisionRuleId
    recommended_status: DecisionOutcomeState
    can_auto_resolve_digital: bool
    can_commit_physical: bool
    blockers: list[DecisionBlockerDetail] = Field(default_factory=list)
    required_facts: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    c5_packet: C5DecisionPacket


class DigitalCorrectionPayload(BaseModel):
    """Inputs for executing an R08 routine digital correction."""

    model_config = ConfigDict(extra="forbid")

    target_record_id: str
    field_name: str
    new_value: str


class DecisionCommitRequest(BaseModel):
    """Explicit commit command; physical decisions require explicit_human_approval=True."""

    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=4, max_length=160)
    actor_kind: Literal["AI_SYSTEM", "OFFICER", "SUPERVISOR", "ADMIN"]
    actor_id: str = Field(min_length=2, max_length=128)
    explicit_human_approval: bool = False
    rationale: str = Field(default="", max_length=600)
    digital_correction: DigitalCorrectionPayload | None = None


class DecisionCommitResult(BaseModel):
    """Committed transition receipt emitted atomically with C6 resolution ID, audit & C7 notices."""

    model_config = ConfigDict(extra="forbid")

    commit_id: str
    idempotency_key: str
    case_id: str
    epoch: int
    resolution_identity_id: str
    packet_id: str
    packet_version: int
    packet_digest: str
    controlling_rule_id: DecisionRuleId
    resulting_status: DecisionOutcomeState
    actor_kind: Literal["AI_SYSTEM", "OFFICER", "SUPERVISOR", "ADMIN"]
    actor_id: str
    blockers: list[DecisionBlockerDetail] = Field(default_factory=list)
    digital_effect_receipt: DigitalEffectReceipt | None = None
    digital_readback_verified: bool = False
    r07_exception_evidence_version: int | None = None
    retained_timeout_receipt: str | None = None
    c7_notice_intents: list[C7NotificationReceipt] = Field(default_factory=list)
    audit_event_recorded: bool = True
    replayed_from_original: bool = False
    committed_at: datetime
