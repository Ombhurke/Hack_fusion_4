"""Pydantic schemas for O2 Single Grievance Assignment Foundation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class DepartmentStaffCandidate(BaseModel):
    """Assignable active staff member within a department."""

    user_id: uuid.UUID
    display_name: str
    role: str
    department_id: uuid.UUID | None
    jurisdiction_id: uuid.UUID | None
    jurisdiction_name: str | None


class DepartmentStaffDirectoryResponse(BaseModel):
    """Directory of assignable officers for a department."""

    department_id: uuid.UUID
    directory_mode: Literal["department_directory", "self_only_migration_pending"]
    staff: list[DepartmentStaffCandidate]


class AssignGrievanceRequest(BaseModel):
    """Payload to assign a grievance to a department officer."""

    assigned_officer_id: uuid.UUID
    assignment_reason: str | None = Field(default=None, max_length=240)
    jurisdiction_id: uuid.UUID | None = None
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=128)


class AssignGrievanceResponse(BaseModel):
    """Confirmation payload after assigning a grievance."""

    assignment_id: uuid.UUID
    grievance_id: uuid.UUID
    tracking_ref: str
    department_id: uuid.UUID | None
    jurisdiction_id: uuid.UUID | None
    assigned_officer_id: uuid.UUID | None
    canonical_status: str
    assignment_reason: str | None
    effective_from: datetime
    sla_due_at_preserved: bool = True
    replayed: bool = False
    fallback_queue: str | None = None


DelegationScope = Literal[
    "FIELD_INSPECTION",
    "ONSITE_VERIFICATION",
    "FOLLOW_UP",
    "CITIZEN_COORDINATION",
]


class FieldDelegationRequest(BaseModel):
    """Supervisor request to delegate a field task to an eligible available officer."""

    target_officer_id: uuid.UUID
    delegation_scope: DelegationScope = "FIELD_INSPECTION"
    rationale: str = Field(..., min_length=5, max_length=500)
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=128)
    fallback_to_safe_queue: bool = True


class FieldDelegationResponse(BaseModel):
    """Outcome of a field delegation request (assigned or safely queued)."""

    delegation_id: uuid.UUID
    grievance_id: uuid.UUID
    tracking_ref: str
    outcome: Literal["DELEGATED", "SAFE_QUEUE_FALLBACK"]
    target_officer_id: uuid.UUID | None
    delegation_scope: DelegationScope
    queue_name: str | None = None
    reason: str
    sla_due_at_snapshot: datetime | None = None
    sla_due_at_preserved: bool = True
    replayed: bool = False


class SafeQueueFallbackRequest(BaseModel):
    """Place a case in a visible accountable queue when no officer is available."""

    reason: str = Field(..., min_length=5, max_length=300)
    queue_name: Literal["UNASSIGNED_SAFE_QUEUE", "SUPERVISOR_QUEUE", "SENSITIVE_REVIEW_QUEUE"] = (
        "UNASSIGNED_SAFE_QUEUE"
    )
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=128)


class SafeQueueFallbackResponse(BaseModel):
    """Confirmation after keeping a grievance safely in an accountable queue."""

    assignment_id: uuid.UUID | None
    grievance_id: uuid.UUID
    tracking_ref: str
    queue_name: str
    canonical_status: str
    reason: str
    sla_due_at_preserved: bool = True
    effective_from: datetime
    replayed: bool = False


class GrievanceAssignmentHistoryItem(BaseModel):
    """Single row in grievance assignment trail."""

    assignment_id: uuid.UUID
    department_id: uuid.UUID | None
    jurisdiction_id: uuid.UUID | None
    assigned_officer_id: uuid.UUID | None
    assigned_by_user_id: uuid.UUID | None
    assignment_reason: str | None
    effective_from: datetime
    effective_to: datetime | None
    is_current: bool
    created_at: datetime


class GrievanceAssignmentHistoryResponse(BaseModel):
    """Chronological assignment history for a grievance."""

    grievance_id: uuid.UUID
    tracking_ref: str
    items: list[GrievanceAssignmentHistoryItem]
