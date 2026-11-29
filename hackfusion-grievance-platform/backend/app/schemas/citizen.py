"""Pydantic v2 request/response DTOs and status mapping for LokSuno Phase 1."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

LanguageCode = Literal["en", "hi", "mr"]
GrievanceFilterGroup = Literal["all", "under_review", "in_progress", "resolved", "closed"]

CANONICAL_STATUS_LABELS: dict[str, str] = {
    "DRAFT": "Draft",
    "SUBMITTED": "Submitted",
    "TRIAGE_PENDING": "Under Review",
    "NEEDS_CLARIFICATION": "Needs Clarification",
    "ASSIGNED": "Assigned",
    "IN_PROGRESS": "In Progress",
    "RESOLUTION_PENDING_REVIEW": "Resolution Pending Review",
    "RESOLVED": "Resolved",
    "REOPENED": "Reopened",
    "CLOSED": "Closed",
}

CANONICAL_STATUS_FILTER_GROUP: dict[
    str, Literal["under_review", "in_progress", "resolved", "closed"]
] = {
    "DRAFT": "under_review",
    "SUBMITTED": "under_review",
    "TRIAGE_PENDING": "under_review",
    "NEEDS_CLARIFICATION": "under_review",
    "ASSIGNED": "under_review",
    "IN_PROGRESS": "in_progress",
    "RESOLUTION_PENDING_REVIEW": "in_progress",
    "RESOLVED": "resolved",
    "REOPENED": "under_review",
    "CLOSED": "closed",
}


def status_to_label(canonical_status: str) -> str:
    """Map canonical PostgreSQL grievance status to citizen-facing label."""
    if canonical_status not in CANONICAL_STATUS_LABELS:
        raise ValueError(f"Unrecognized canonical status: {canonical_status}")
    return CANONICAL_STATUS_LABELS[canonical_status]


def status_to_filter_group(canonical_status: str) -> str:
    """Map canonical PostgreSQL status to citizen list filter bucket."""
    return CANONICAL_STATUS_FILTER_GROUP.get(canonical_status, "under_review")


class CitizenProfileResponse(BaseModel):
    """Citizen profile projected strictly for the authenticated user."""

    id: uuid.UUID
    email: str | None
    display_name: str | None
    preferred_language: LanguageCode
    profile_complete: bool
    account_role: Literal["citizen"] = "citizen"
    created_at: datetime | None = None
    updated_at: datetime | None = None


class UpdateCitizenProfileRequest(BaseModel):
    """Permitted citizen-editable profile fields (role and email are forbidden)."""

    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(..., min_length=2, max_length=120)
    preferred_language: LanguageCode = "en"

    @field_validator("display_name")
    @classmethod
    def _clean_display_name(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must contain at least 2 characters.")
        return cleaned


class CategoryMasterItem(BaseModel):
    """Approved category, subcategory, and authoritative department/SLA policy."""

    category_id: str
    category_name: str
    subcategory: str
    responsible_department_id: uuid.UUID
    responsible_department_code: str
    responsible_department_name: str
    sla_days: int
    default_priority: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    sensitive: bool
    identity_hiding: bool


class JurisdictionItem(BaseModel):
    """Approved district/taluka jurisdiction entry."""

    id: uuid.UUID
    jurisdiction_code: str
    name: str
    jurisdiction_level: str


class CreateGrievanceRequest(BaseModel):
    """Strict manual grievance intake payload (policy, department & user_id forbidden)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=5, max_length=200)
    category_id: str = Field(..., min_length=2, max_length=32)
    subcategory: str = Field(..., min_length=2, max_length=160)
    description: str = Field(..., min_length=15, max_length=5000)
    jurisdiction_id: uuid.UUID
    locality: str = Field(..., min_length=2, max_length=200)

    @field_validator("title", "subcategory", "locality")
    @classmethod
    def _clean_single_line(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if len(cleaned) < 2:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _clean_description(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 15:
            raise ValueError("Complaint description must be at least 15 characters.")
        return cleaned


class GrievanceSummaryCounts(BaseModel):
    """Live database counts grouped by canonical status buckets."""

    total: int
    under_review: int
    in_progress: int
    resolved: int
    closed: int


class GrievanceListItem(BaseModel):
    """Citizen-owned grievance card/row DTO."""

    id: uuid.UUID
    tracking_ref: str
    title: str
    category_id: str
    category_name: str
    subcategory: str
    department_name: str
    taluka_name: str
    locality: str
    canonical_status: str
    status_label: str
    status_group: str
    is_sensitive: bool
    sla_days: int
    sla_due_at: datetime | None
    created_at: datetime
    updated_at: datetime


class GrievanceListResponse(BaseModel):
    """Paginated/filtered citizen grievance list + genuine counts."""

    counts: GrievanceSummaryCounts
    items: list[GrievanceListItem]


class GrievanceStatusHistoryItem(BaseModel):
    """Chronological grievance status transition entry."""

    id: uuid.UUID
    from_status: str | None
    to_status: str
    to_status_label: str
    actor_kind: str
    reason_code: str
    safe_note: str | None
    created_at: datetime


class GrievanceAttachmentItem(BaseModel):
    """Verified evidence attachment metadata stored alongside private Storage objects."""

    id: uuid.UUID
    grievance_id: uuid.UUID
    original_filename: str
    verified_mime_type: str
    file_size_bytes: int
    sha256: str
    scan_status: Literal["QUARANTINED", "CLEAN", "REJECTED", "SCAN_UNAVAILABLE"]
    visibility: Literal["OWNER_ONLY", "CASE_RESTRICTED"]
    exif_stripped: bool = False
    created_at: datetime


class EvidenceSignedUrlResponse(BaseModel):
    """Short-lived authorized download/preview URL response (no public bucket URLs)."""

    attachment_id: uuid.UUID
    signed_url: str
    expires_in_seconds: int
    filename: str
    verified_mime_type: str


class GrievanceDetailResponse(BaseModel):
    """Full citizen-owned grievance projection with status timeline."""

    id: uuid.UUID
    tracking_ref: str
    title: str
    description: str
    category_id: str
    category_name: str
    subcategory: str
    department_name: str
    taluka_name: str
    locality: str
    canonical_status: str
    status_label: str
    priority: str
    is_sensitive: bool
    identity_hiding: bool
    sla_days: int
    sla_due_at: datetime | None
    created_at: datetime
    updated_at: datetime
    status_history: list[GrievanceStatusHistoryItem]
    attachments: list[GrievanceAttachmentItem] = Field(default_factory=list)
