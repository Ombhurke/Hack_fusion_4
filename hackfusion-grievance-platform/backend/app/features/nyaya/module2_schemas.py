"""Pydantic v2 schemas for LokSuno Nyaya Module 2 (Coordination Unit, Assignment & Directory)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.nyaya.schemas import NyayaConcernLabel, NyayaSafetyLevel

AvailabilityStatus = Literal["AVAILABLE", "LIMITED", "UNAVAILABLE"]
PartnerClass = Literal["STATUTORY_AUTHORITY", "SUPPORT_PARTNER"]
VerificationStatus = Literal["UNVERIFIED", "PENDING_REVIEW", "VERIFIED", "EXPIRED", "REJECTED"]
DataOrigin = Literal["SYNTHETIC_DEMO", "VERIFIED_REAL"]
ConflictType = Literal[
    "NAMED_IN_COMPLAINT",
    "SELF_DECLARED",
    "PRIOR_PERSONAL_CONNECTION",
    "DEPARTMENT_CONFLICT",
    "OTHER_CONFLICT",
]


class StrictM2Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NyayaOfficerProfileConfig(StrictM2Model):
    officer_user_id: uuid.UUID
    display_name: str = Field(..., min_length=2, max_length=120)
    is_active: bool = True
    can_handle_sensitive_cases: bool = False
    can_manage_directory: bool = False
    jurisdiction_scope: str = Field(default="NANDED_DISTRICT", min_length=2, max_length=64)
    covered_talukas: list[str] = Field(default_factory=list)
    specializations: list[NyayaConcernLabel] = Field(default_factory=list)
    availability_status: AvailabilityStatus = "AVAILABLE"
    max_concurrent_cases: int = Field(default=5, ge=0, le=100)


class NyayaOfficerProfileView(NyayaOfficerProfileConfig):
    active_workload: int = 0
    created_at: datetime
    updated_at: datetime


class ConflictDeclarationRequest(StrictM2Model):
    protected_case_id: uuid.UUID
    officer_user_id: uuid.UUID
    conflict_type: ConflictType
    reason_redacted: str = Field(default="", max_length=300)


class ConflictRecordView(ConflictDeclarationRequest):
    id: uuid.UUID
    declared_by_user_id: uuid.UUID
    is_active: bool = True
    created_at: datetime


class AssignmentRequest(StrictM2Model):
    protected_case_id: uuid.UUID
    jurisdiction: str | None = Field(default=None, max_length=64)
    preferred_officer_user_id: uuid.UUID | None = None
    excluded_officer_user_ids: list[uuid.UUID] = Field(default_factory=list)
    reason_code: str = Field(default="DETERMINISTIC_ASSIGN", min_length=2, max_length=64)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class AssignmentRecordView(BaseModel):
    assignment_id: uuid.UUID
    protected_case_id: uuid.UUID
    officer_user_id: uuid.UUID
    previous_officer_user_id: uuid.UUID | None = None
    assignment_kind: Literal["AUTO_ASSIGN", "MANUAL_ASSIGN", "REASSIGN"]
    assignment_status: Literal["ACTIVE", "RELEASED", "REASSIGNED"]
    reason_code: str
    case_version: int
    created_at: datetime


class AssignmentDecisionResult(BaseModel):
    assigned: bool
    assignment: AssignmentRecordView | None = None
    escalated_unassigned: bool = False
    escalation_event: dict[str, Any] | None = None
    rejected_candidates: list[dict[str, str]] = Field(default_factory=list)
    deduplicated: bool = False


class PrivateCaseNoteCreate(StrictM2Model):
    note_text: str = Field(..., min_length=1, max_length=4000)


class PrivateCaseNoteView(BaseModel):
    note_id: uuid.UUID
    protected_case_id: uuid.UUID
    author_officer_user_id: uuid.UUID
    note_text: str
    created_at: datetime


class Module3CaseContext(BaseModel):
    """Stable read contract for Module 3 (never leaks unauthorized fields)."""

    protected_case_id: uuid.UUID
    tracking_ref: str
    routing_track: str
    concern_labels: list[NyayaConcernLabel]
    safety_level: NyayaSafetyLevel
    assigned_officer_user_id: uuid.UUID
    assignment_id: uuid.UUID
    eligible_partner_count: int
    live_referrals_enabled: Literal[False] = False


class ReferralPartnerCreate(StrictM2Model):
    partner_code: str = Field(..., min_length=2, max_length=64)
    organization_name: str = Field(..., min_length=2, max_length=200)
    partner_class: PartnerClass
    authority_type: str = Field(..., min_length=2, max_length=120)
    can_determine_legal_outcome: bool = False
    legal_jurisdiction: str = Field(..., min_length=2, max_length=120)
    geographic_coverage: list[str] = Field(default_factory=list)
    complaint_types_handled: list[NyayaConcernLabel] = Field(default_factory=list)
    eligibility_requirements: str = Field(default="", max_length=500)
    authorized_referral_channels: list[str] = Field(default_factory=list)
    official_email: str | None = Field(default=None, max_length=200)
    official_phone: str | None = Field(default=None, max_length=40)
    escalation_contact: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=500)
    verification_document_ref: str | None = Field(default=None, max_length=200)
    verification_status: VerificationStatus = "UNVERIFIED"
    expires_at: datetime | None = None
    is_active: bool = False
    data_origin: DataOrigin = "SYNTHETIC_DEMO"


class ReferralPartnerView(ReferralPartnerCreate):
    partner_id: uuid.UUID
    verified_at: datetime | None = None
    eligible_for_live_referral: bool = False
    created_at: datetime
    updated_at: datetime


class PartnerImportPreviewResult(BaseModel):
    valid_rows: int
    invalid_rows: int
    duplicates_detected: list[str] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    would_create: int = 0
    would_update: int = 0
    committed: bool = False
