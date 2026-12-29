"""Pydantic v2 schemas for Group 2 Officer Field Work Scheduling & Rescheduling."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ScheduleStatus = Literal["SCHEDULED", "RESCHEDULED", "COMPLETED", "CANCELLED"]
ContractorResponseStatus = Literal[
    "NOT_CONTACTED",
    "AWAITING_RESPONSE",
    "ACCEPTED",
    "DECLINED",
    "FAILED_TO_RESPOND",
    "REASSIGNED",
]

CONTRACTOR_RESPONSE_LABELS: dict[ContractorResponseStatus, str] = {
    "NOT_CONTACTED": "Not yet contacted",
    "AWAITING_RESPONSE": "Awaiting response",
    "ACCEPTED": "Accepted",
    "DECLINED": "Declined",
    "FAILED_TO_RESPOND": "Failed to respond",
    "REASSIGNED": "Reassigned",
}


class ScheduleConflictItem(BaseModel):
    """Detected scheduling overlap on same date & overlapping time window."""

    model_config = ConfigDict(extra="forbid")

    conflicting_schedule_id: uuid.UUID
    conflicting_tracking_ref: str
    scheduled_date: date
    time_window_start: time
    time_window_end: time
    conflict_kind: Literal["OFFICER_OVERLAP", "CONTRACTOR_OVERLAP"]
    detail: str


class ScheduleHistoryItem(BaseModel):
    """Immutable log entry for a schedule creation, reschedule, or status change."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    action: str
    previous_date: date | None = None
    previous_window_start: time | None = None
    previous_window_end: time | None = None
    new_date: date
    new_window_start: time
    new_window_end: time
    reason: str
    changed_by_user_id: uuid.UUID
    actor_role: str
    created_at: datetime


class FieldVisitScheduleItem(BaseModel):
    """Persisted officer field visit schedule enriched with honest contractor response status."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    grievance_id: uuid.UUID
    tracking_ref: str
    grievance_title: str
    department_id: uuid.UUID
    department_name: str
    scheduled_date: date
    time_window_start: time
    time_window_end: time
    assigned_officer_id: uuid.UUID | None = None
    assigned_officer_label: str | None = None
    contractor_contact_id: uuid.UUID | None = None
    contractor_name: str | None = None
    contractor_field_team: str | None = None
    contractor_email: str | None = None
    contractor_whatsapp: str | None = None
    field_work_task_id: uuid.UUID | None = None
    contractor_response_status: ContractorResponseStatus = "NOT_CONTACTED"
    contractor_response_label: str = "Not yet contacted"
    contractor_response_note: str | None = None
    schedule_status: ScheduleStatus
    reschedule_count: int = 0
    reschedule_reason: str | None = None
    notes: str = ""
    has_conflict: bool = False
    conflicts: list[ScheduleConflictItem] = Field(default_factory=list)
    history: list[ScheduleHistoryItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PendingFieldWorkCandidate(BaseModel):
    """Active open grievance in scope that has no active upcoming field visit schedule."""

    model_config = ConfigDict(extra="forbid")

    grievance_id: uuid.UUID
    tracking_ref: str
    title: str
    department_id: uuid.UUID
    department_name: str
    canonical_status: str
    priority: str | None = None
    sla_due_at: datetime | None = None
    assigned_officer_id: uuid.UUID | None = None


class CreateFieldVisitScheduleRequest(BaseModel):
    """Request to schedule a grievance field visit with time window and contractor/officer."""

    model_config = ConfigDict(extra="forbid")

    grievance_ref_or_id: str = Field(..., min_length=1, max_length=120)
    department_id: uuid.UUID | None = None
    scheduled_date: date
    time_window_start: time
    time_window_end: time
    assigned_officer_id: uuid.UUID | None = None
    contractor_contact_id: uuid.UUID | None = None
    field_work_task_id: uuid.UUID | None = None
    notes: str = Field(default="", max_length=500)
    allow_conflict_override: bool = False


class RescheduleFieldVisitRequest(BaseModel):
    """Request to reschedule an existing field visit with mandatory reason."""

    model_config = ConfigDict(extra="forbid")

    scheduled_date: date
    time_window_start: time
    time_window_end: time
    assigned_officer_id: uuid.UUID | None = None
    contractor_contact_id: uuid.UUID | None = None
    reschedule_reason: str = Field(..., min_length=5, max_length=500)
    allow_conflict_override: bool = False


class ScheduleWorkspaceResponse(BaseModel):
    """Combined scheduling workspace view: schedules, pending field work, availability gaps."""

    model_config = ConfigDict(extra="forbid")

    start_date: date
    end_date: date
    schedules: list[FieldVisitScheduleItem]
    pending_field_work: list[PendingFieldWorkCandidate]
    total_conflicts: int = 0
    contractor_availability_note: str
