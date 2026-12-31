"""Pydantic v2 DTOs for Group 3 Contractor Assignment, Multi-Channel & Evidence Workflow."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AssignmentLifecycleState = Literal[
    "PENDING_CONFIRMATION",
    "ACCEPTED",
    "REJECTED",
    "EXPIRED",
    "IN_PROGRESS",
    "COMPLETED",
    "REASSIGNED",
    "CANCELLED",
]

ChannelKind = Literal["EMAIL", "WHATSAPP", "PHONE_CALL", "IN_APP"]
AudienceKind = Literal["CONTRACTOR", "CITIZEN", "OFFICER"]
DeliveryStatusKind = Literal[
    "QUEUED",
    "SENT",
    "DELIVERED",
    "FAILED",
    "PROVIDER_NOT_CONFIGURED",
    "SKIPPED_SANDBOX_POLICY",
    "RECEIVED",
]
EvidenceVerificationState = Literal["PENDING_REVIEW", "APPROVED", "REJECTED"]


class ChannelReadinessItem(BaseModel):
    """Exact non-secret runtime readiness state of a single notification channel."""

    model_config = ConfigDict(extra="forbid")

    channel: ChannelKind
    configured: bool
    mode: str
    sender_identity: str | None = None
    reason: str


class MultiChannelReadinessResponse(BaseModel):
    """Honest runtime readiness snapshot across Email, WhatsApp, and Voice Call fallback."""

    model_config = ConfigDict(extra="forbid")

    email: ChannelReadinessItem
    whatsapp: ChannelReadinessItem
    voice_call: ChannelReadinessItem


class ContractorCommunicationLogItem(BaseModel):
    """Audited communication attempt across contractor notifications, calls, and citizen updates."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    assignment_id: uuid.UUID | None = None
    grievance_id: uuid.UUID
    audience: AudienceKind
    channel: ChannelKind
    event_stage: str
    recipient_masked: str
    subject: str | None = None
    body_preview: str
    delivery_status: DeliveryStatusKind
    provider_name: str | None = None
    provider_message_sid: str | None = None
    error_code: str | None = None
    error_detail: str | None = None
    retry_count: int = 0
    attempted_at: datetime


class ContractorCompletionEvidenceItem(BaseModel):
    """Submitted contractor completion photo metadata & verification state."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    assignment_id: uuid.UUID
    grievance_id: uuid.UUID
    original_filename: str
    verified_mime_type: str
    file_size_bytes: int
    sha256: str
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    gps_source: Literal["exif", "device_reported", "unavailable"] = "unavailable"
    gps_distance_meters: float | None = None
    gps_verification_status: Literal[
        "WITHIN_RADIUS", "OUTSIDE_RADIUS", "GPS_MISSING", "CASE_LOCATION_MISSING"
    ] = "GPS_MISSING"
    evidence_role: Literal["BEFORE", "AFTER"] = "AFTER"
    exif_captured_at: str | None = None
    exif_integrity_status: str = "UNAVAILABLE"
    duplicate_match_warning: str | None = None
    completion_notes: str = ""
    verification_status: EvidenceVerificationState
    review_reason: str | None = None
    reviewed_at: datetime | None = None
    submitted_at: datetime


class BeforeAfterLocationComparison(BaseModel):
    """Pairwise distance check between the latest active BEFORE and AFTER photographs."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[
        "MATCHED",
        "OUTSIDE_RANGE",
        "MISSING_BEFORE_PHOTO",
        "MISSING_AFTER_PHOTO",
        "MISSING_BEFORE_GPS",
        "MISSING_AFTER_GPS",
        "MISSING_BOTH_GPS",
    ]
    distance_meters: float | None = None
    max_radius_meters: float = 150.0
    flag_for_review: bool = True
    before_evidence_id: str | None = None
    before_filename: str | None = None
    before_latitude: float | None = None
    before_longitude: float | None = None
    before_source: str | None = None
    after_evidence_id: str | None = None
    after_filename: str | None = None
    after_latitude: float | None = None
    after_longitude: float | None = None
    after_source: str | None = None
    summary: str


class ContractorAssignmentItem(BaseModel):
    """Full Group 3 assignment record with contractor info, communications, and evidence."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    grievance_id: uuid.UUID
    tracking_ref: str
    grievance_title: str
    grievance_summary: str
    location_label: str
    department_id: uuid.UUID
    department_name: str
    contractor_contact_id: uuid.UUID
    contractor_name: str | None = None
    contractor_field_team: str | None = None
    contractor_email_masked: str | None = None
    contractor_phone_masked: str | None = None
    field_visit_schedule_id: uuid.UUID | None = None
    assignment_status: AssignmentLifecycleState
    work_instructions: str
    visit_date: date
    visit_window_start: time
    visit_window_end: time
    resolution_deadline: datetime
    confirmation_deadline: datetime
    confirmation_decision_note: str | None = None
    confirmed_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    reassigned_from_id: uuid.UUID | None = None
    phone_fallback_attempts: int = 0
    phone_fallback_max_attempts: int = 2
    phone_fallback_next_at: datetime | None = None
    phone_fallback_last_status: str | None = None
    confirmation_link_preview: str | None = None
    communications: list[ContractorCommunicationLogItem] = Field(default_factory=list)
    evidence: list[ContractorCompletionEvidenceItem] = Field(default_factory=list)
    before_after_comparison: BeforeAfterLocationComparison | None = None
    created_at: datetime
    updated_at: datetime


class CreateContractorAssignmentRequest(BaseModel):
    """Create contractor assignment + trigger Email & WhatsApp notifications + schedule."""

    model_config = ConfigDict(extra="forbid")

    grievance_ref_or_id: str = Field(..., min_length=1, max_length=120)
    contractor_contact_id: uuid.UUID
    work_instructions: str = Field(..., min_length=5, max_length=1000)
    visit_date: date
    visit_window_start: time
    visit_window_end: time
    resolution_deadline: datetime
    confirmation_deadline: datetime
    idempotency_key: str | None = Field(default=None, max_length=120)


class ReassignContractorRequest(BaseModel):
    """Reassign grievance work to another active contractor after rejection/expiry/need."""

    model_config = ConfigDict(extra="forbid")

    new_contractor_contact_id: uuid.UUID
    reason: str = Field(..., min_length=5, max_length=500)
    work_instructions: str | None = Field(default=None, min_length=5, max_length=1000)
    visit_date: date | None = None
    visit_window_start: time | None = None
    visit_window_end: time | None = None
    resolution_deadline: datetime | None = None
    confirmation_deadline: datetime | None = None


class ContractorRespondRequest(BaseModel):
    """Contractor confirmation/progress action via secure token or authenticated channel."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["ACCEPT", "REJECT", "START_WORK"]
    note: str = Field(default="", max_length=500)
    token: str | None = Field(default=None, max_length=256)


class OfficerVerifyEvidenceRequest(BaseModel):
    """Officer decision approving or rejecting contractor completion photographs."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["APPROVE", "REJECT"]
    reason: str = Field(default="", max_length=1000)
    target_terminal_status: Literal["RESOLVED", "CLOSED"] = "RESOLVED"


class OfficerProofAssessment(BaseModel):
    """Advisory BEFORE / AFTER photo comparison. For officers only, never a contractor response."""

    model_config = ConfigDict(extra="forbid")

    assignment_id: uuid.UUID
    before_evidence_id: uuid.UUID | None = None
    after_evidence_id: uuid.UUID | None = None
    verdict: Literal[
        "LIKELY_DUPLICATE_IMAGE",
        "SAME_SPOT_WORK_VISIBLE",
        "SAME_SPOT_LOW_CHANGE",
        "SAME_GPS_DIFFERENT_SCENE",
        "LOCATION_MISMATCH",
        "GPS_MISSING_REVIEW",
        "INSUFFICIENT_DATA",
    ]
    combined_score: int = Field(ge=0, le=100)
    one_line_summary: str
    risk_flags: list[str] = Field(default_factory=list)
    exact_sha256_match: bool = False
    dhash_hamming_distance: int | None = Field(default=None, ge=0, le=64)
    dhash_similarity_pct: float | None = None
    scene_edge_similarity_pct: float | None = None
    visual_change_pct: float | None = None
    gps_distance_meters: float | None = None


class ContractorPortalAssignmentView(BaseModel):
    """Sanitized assignment view shown on the contractor response & upload page."""

    model_config = ConfigDict(extra="forbid")

    assignment_id: uuid.UUID
    tracking_ref: str
    grievance_title: str
    grievance_summary: str
    location_label: str
    case_latitude: float | None = None
    case_longitude: float | None = None
    google_maps_url: str | None = None
    max_gps_distance_meters: float = 150.0
    department_name: str
    contractor_name: str | None = None
    assignment_status: AssignmentLifecycleState
    work_instructions: str
    visit_date: date
    visit_window_start: time
    visit_window_end: time
    resolution_deadline: datetime
    confirmation_deadline: datetime
    confirmation_decision_note: str | None = None
    confirmed_at: datetime | None = None
    evidence: list[ContractorCompletionEvidenceItem] = Field(default_factory=list)
    before_after_comparison: BeforeAfterLocationComparison | None = None


class ContractorDashboardSummary(BaseModel):
    """Aggregated operational counts for officer contractor/automation dashboard."""

    model_config = ConfigDict(extra="forbid")

    total_active: int = 0
    pending_confirmation: int = 0
    accepted: int = 0
    in_progress: int = 0
    awaiting_evidence_verification: int = 0
    rejected_or_expired: int = 0
    overdue_confirmations: int = 0
    overdue_resolutions: int = 0
    failed_notifications: int = 0


class ContractorWorkspaceResponse(BaseModel):
    """Combined Officer Group 3 Contractor Automation workspace payload."""

    model_config = ConfigDict(extra="forbid")

    readiness: MultiChannelReadinessResponse
    summary: ContractorDashboardSummary
    assignments: list[ContractorAssignmentItem]
    recent_communications: list[ContractorCommunicationLogItem]


class SweepTimeoutsResponse(BaseModel):
    """Summary returned after sweeping confirmation deadlines and phone call fallbacks."""

    model_config = ConfigDict(extra="forbid")

    scanned_count: int = 0
    calls_attempted: int = 0
    calls_sent: int = 0
    calls_unconfigured: int = 0
    expired_count: int = 0
