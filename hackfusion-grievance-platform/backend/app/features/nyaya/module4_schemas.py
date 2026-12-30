"""Pydantic v2 schemas for LokSuno Nyaya Module 4 (Confidential Referral, Tracking & Escalation)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.nyaya.module3_schemas import LegalSourceRecord

ReferralLifecycleState = Literal[
    "DRAFT_AWAITING_AUTH",
    "APPROVED_QUEUED",
    "SIMULATED_DISPATCHED",
    "SENT",
    "DELIVERED",
    "ACKNOWLEDGED",
    "EXTERNAL_REF_RECORDED",
    "AWAITING_AUTHORITY_RESPONSE",
    "FAILED",
    "UNCERTAIN",
    "ESCALATION_REQUIRED",
    "OFFICIAL_OUTCOME_RECEIVED",
]

OutboxStatus = Literal["QUEUED", "SIMULATED", "RETRYING", "FAILED", "UNCERTAIN"]
DeadlineKind = Literal[
    "PENDING_ACKNOWLEDGMENT",
    "MISSING_UPDATE",
    "STATUTORY_DEADLINE_REVIEW",
    "URGENT_SAFETY_FOLLOWUP",
]


class StrictM4Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateConfidentialReferralRequest(StrictM4Model):
    protected_case_id: uuid.UUID
    recommendation_id: uuid.UUID
    partner_code: str = Field(..., min_length=2, max_length=64)
    approved_channel: str = Field(..., min_length=2, max_length=64)
    permitted_disclosure_scope: list[str] = Field(default_factory=list)
    draft_text: str = Field(..., min_length=10, max_length=6000)
    consent_confirmed: bool = False
    idempotency_key: str = Field(..., min_length=8, max_length=128)


class ReferralStatusEvent(BaseModel):
    event_id: uuid.UUID
    from_state: ReferralLifecycleState | None
    to_state: ReferralLifecycleState
    actor_kind: Literal["authorized_officer", "system", "verified_partner_callback"]
    reason_code: str
    redacted_note: str
    created_at: datetime


class ReferralOutboxRecord(BaseModel):
    outbox_id: uuid.UUID
    referral_id: uuid.UUID
    partner_code: str
    channel: str
    dispatch_mode: Literal["SIMULATED_DEMO", "LIVE_DISABLED"]
    outbox_status: OutboxStatus
    attempt_count: int = 0
    max_attempts: int = 3
    idempotency_key: str
    last_error_code: str | None = None
    updated_at: datetime


class ConfidentialReferralView(BaseModel):
    referral_id: uuid.UUID
    protected_case_id: uuid.UUID
    tracking_ref: str
    recommendation_id: uuid.UUID
    partner_code: str
    partner_name: str
    partner_class: Literal["STATUTORY_AUTHORITY", "SUPPORT_PARTNER"]
    can_determine_legal_outcome: bool
    approved_channel: str
    approval_digest: str
    assignment_id: uuid.UUID
    case_version: int
    referral_state: ReferralLifecycleState
    external_reference: str | None = None
    is_simulated: bool = True
    permitted_disclosure_scope: list[str]
    redacted_citizen_status: str
    history: list[ReferralStatusEvent] = Field(default_factory=list)
    outbox: ReferralOutboxRecord | None = None
    official_outcome_summary: str | None = None
    created_at: datetime
    updated_at: datetime


class CitizenReferralStatusView(BaseModel):
    """Strictly redacted private citizen view (NO officer notes, accused info, or partner secrets)."""

    tracking_ref: str
    referral_state: ReferralLifecycleState
    partner_class: Literal["STATUTORY_AUTHORITY", "SUPPORT_PARTNER"]
    has_external_reference: bool
    redacted_status_message: str
    is_simulated: bool
    updated_at: datetime


class SignedCallbackPayload(StrictM4Model):
    event_id: str = Field(..., min_length=6, max_length=128)
    referral_id: uuid.UUID
    partner_code: str = Field(..., min_length=2, max_length=64)
    external_reference: str | None = Field(default=None, max_length=128)
    update_kind: Literal["ACKNOWLEDGED", "EXTERNAL_REF", "INQUIRY", "OFFICIAL_OUTCOME"]
    summary: str = Field(default="", max_length=1000)
    signature: str = Field(..., min_length=16, max_length=256)


class ReferralDeadlineCreate(StrictM4Model):
    deadline_kind: DeadlineKind
    due_at: datetime
    dedupe_key: str = Field(..., min_length=6, max_length=128)


class ReferralDeadlineView(BaseModel):
    deadline_id: uuid.UUID
    referral_id: uuid.UUID
    protected_case_id: uuid.UUID
    deadline_kind: DeadlineKind
    due_at: datetime
    alert_status: Literal["ARMED", "FIRED", "ESCALATED", "CANCELLED"]
    dedupe_key: str
    escalated_to_independent_review: bool = False
    updated_at: datetime


class Module5OutcomeContract(BaseModel):
    """Stable versioned handoff contract for Module 5 (NO adjudication or closure in Module 4)."""

    contract_version: str = "nyaya-m5-contract-v1"
    protected_case_id: uuid.UUID
    tracking_ref: str
    case_version: int
    referrals: list[dict[str, Any]]
    verified_official_outcomes: list[dict[str, Any]]
    evidence_and_source_refs: list[str]
    citations: list[LegalSourceRecord]
    pending_actions: list[str]
    appeals_eligible_for_human_review: bool = True
    audit_event_ids: list[uuid.UUID]
    closure_automation_allowed: Literal[False] = False
