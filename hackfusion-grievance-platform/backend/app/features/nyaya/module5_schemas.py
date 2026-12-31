"""Pydantic v2 schemas for LokSuno Nyaya Module 5 (Outcomes, Appeals & Final Integration)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.nyaya.module3_schemas import LegalSourceRecord

AdminCaseLifecycleState = Literal[
    "REGISTERED_AND_ASSIGNED",
    "REFERRED_AWAITING_RESPONSE",
    "OUTCOME_RECEIVED_UNVERIFIED",
    "OUTCOME_VERIFIED_CITIZEN_NOTIFIED",
    "ACKNOWLEDGEMENT_RECEIVED",
    "REVIEW_OR_APPEAL_REQUESTED",
    "REOPENED_ACTION_REQUIRED",
    "ADMIN_CLOSURE_AUTHORIZED",
]

OutcomeVerificationStatus = Literal[
    "AUTHORITY_REPORTED",
    "HUMAN_VERIFIED_OFFICIAL",
    "SUPERSEDED",
    "REJECTED_UNAUTHENTIC",
]

CitizenResponseKind = Literal[
    "ACKNOWLEDGED_RECEIPT",
    "EXPRESS_DISSATISFACTION",
    "REQUEST_CLARIFICATION",
    "SUBMIT_ADDITIONAL_INFO",
    "REQUEST_APPEAL_ASSISTANCE",
]


class StrictM5Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecordOutcomeRequest(StrictM5Model):
    protected_case_id: uuid.UUID
    referral_id: uuid.UUID
    partner_code: str = Field(..., min_length=2, max_length=64)
    external_reference: str | None = Field(default=None, max_length=128)
    issuing_authority: str = Field(..., min_length=2, max_length=200)
    outcome_summary: str = Field(..., min_length=5, max_length=4000)
    restricted_evidence_ref: str | None = Field(default=None, max_length=300)
    supersedes_outcome_id: uuid.UUID | None = None


class VerifyOutcomeRequest(StrictM5Model):
    verified: bool
    verification_note: str = Field(..., min_length=3, max_length=1000)


class OfficialOutcomeView(BaseModel):
    outcome_id: uuid.UUID
    protected_case_id: uuid.UUID
    referral_id: uuid.UUID
    partner_code: str
    external_reference: str | None = None
    issuing_authority: str
    outcome_status: OutcomeVerificationStatus
    outcome_summary: str
    restricted_evidence_ref: str | None = None
    version: int
    superseded_by_outcome_id: uuid.UUID | None = None
    verified_by_officer_id: uuid.UUID | None = None
    verified_at: datetime | None = None
    determines_guilt: Literal[False] = False
    created_at: datetime


class CitizenOutcomeRedactedView(BaseModel):
    outcome_id: uuid.UUID
    tracking_ref: str
    partner_code: str
    outcome_status: OutcomeVerificationStatus
    redacted_outcome_summary: str
    external_reference_present: bool
    admin_case_state: AdminCaseLifecycleState
    acknowledgement_is_not_agreement: Literal[True] = True
    verified_at: datetime | None = None


class CitizenResponseRequest(StrictM5Model):
    outcome_id: uuid.UUID
    response_kind: CitizenResponseKind
    message: str = Field(default="", max_length=2000)


class CitizenResponseView(BaseModel):
    response_id: uuid.UUID
    protected_case_id: uuid.UUID
    outcome_id: uuid.UUID
    response_kind: CitizenResponseKind
    message: str
    acknowledgement_is_not_agreement: Literal[True] = True
    triggers_auto_close: Literal[False] = False
    created_at: datetime


class AppealAssistanceView(BaseModel):
    appeal_id: uuid.UUID
    protected_case_id: uuid.UUID
    outcome_id: uuid.UUID
    appeal_reason: str
    guidance_summary: str
    citations: list[LegalSourceRecord]
    human_legal_verification_required: Literal[True] = True
    status: Literal["OPEN_FOR_HUMAN_REVIEW", "IN_REVIEW", "ESCALATED", "CLOSED_BY_OFFICER"]
    created_at: datetime


class AdminClosureRequest(StrictM5Model):
    closure_basis: str = Field(..., min_length=5, max_length=1000)
    external_proceeding_note: str = Field(default="", max_length=1000)


class AdminClosureView(BaseModel):
    closure_id: uuid.UUID
    protected_case_id: uuid.UUID
    authorized_by_officer_id: uuid.UUID
    closure_basis: str
    documented_outcome_ids: list[uuid.UUID]
    external_proceeding_note: str
    admin_case_state: Literal["ADMIN_CLOSURE_AUTHORIZED"] = "ADMIN_CLOSURE_AUTHORIZED"
    auto_closed: Literal[False] = False
    created_at: datetime
