"""Pydantic schemas for I7 Offline Field-Staff Capture & Idempotent Sync."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_EVIDENCE_MIME_TYPES = (
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/pdf",
)
MAX_EVIDENCE_BYTES = 10 * 1024 * 1024  # 10 MiB (C1 contract)


class StaffContextResponse(BaseModel):
    """Authorised field-staff identity and scope contract (O1/O2 adapter)."""

    user_id: UUID
    role: Literal["officer", "supervisor", "admin"]
    department_id: UUID
    jurisdiction_id: UUID | None = None
    is_active: bool = True


class FieldCaptureLocation(BaseModel):
    """Optional explicit-consent single-shot GPS capture."""

    model_config = ConfigDict(extra="forbid")

    consent_granted: Literal[True]
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    accuracy_metres: float = Field(..., gt=0.0, le=5000.0)
    captured_at: datetime


class FieldCaptureAttachmentMeta(BaseModel):
    """C1-aligned queued attachment metadata (never claims uploaded while local)."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(..., min_length=1, max_length=255)
    mime_type: Literal["image/jpeg", "image/png", "image/webp", "application/pdf"]
    byte_size: int = Field(..., ge=1, le=MAX_EVIDENCE_BYTES)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    upload_status: Literal["LOCAL_QUEUED_NOT_UPLOADED"] = "LOCAL_QUEUED_NOT_UPLOADED"


class FieldCaptureSyncRequest(BaseModel):
    """Idempotent offline field-staff capture sync payload."""

    model_config = ConfigDict(extra="forbid")

    idempotency_key: UUID
    client_captured_at: datetime
    client_base_version: int | None = Field(default=None, ge=1)
    resolution_strategy: Literal["FAIL_ON_CONFLICT", "KEEP_SERVER", "OVERWRITE_WITH_CLIENT"] = (
        "FAIL_ON_CONFLICT"
    )
    title: str = Field(..., min_length=5, max_length=200)
    category_id: str = Field(..., min_length=2, max_length=32)
    subcategory: str = Field(..., min_length=2, max_length=160)
    description: str = Field(..., min_length=15, max_length=5000)
    jurisdiction_id: UUID
    locality: str = Field(..., min_length=2, max_length=200)
    location: FieldCaptureLocation | None = None
    attachments: list[FieldCaptureAttachmentMeta] = Field(default_factory=list, max_length=5)

    @field_validator("title", "subcategory", "locality")
    @classmethod
    def _clean_single_line(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _clean_description(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 15:
            raise ValueError("Description must contain at least 15 characters.")
        return cleaned


class FieldCaptureConflictDetail(BaseModel):
    """Details returned when a stale-version or payload conflict is detected."""

    server_version: int
    client_base_version: int | None
    server_title: str
    server_status: str
    reason: str


class FieldCaptureSyncResponse(BaseModel):
    """Server response for idempotent field-staff capture sync."""

    status: Literal["ACCEPTED", "DUPLICATE_IDEMPOTENT", "CONFLICT"]
    idempotency_key: UUID
    grievance_id: UUID | None = None
    tracking_ref: str | None = None
    server_version: int | None = None
    client_captured_at: datetime
    server_accepted_at: datetime | None = None
    conflict_detail: FieldCaptureConflictDetail | None = None
    message: str
