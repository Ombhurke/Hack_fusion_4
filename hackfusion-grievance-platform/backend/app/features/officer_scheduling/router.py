"""API routes for Group 2 Officer Field Work Scheduling & Rescheduling."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.officer_scheduling import service
from app.features.officer_scheduling.schemas import (
    CreateFieldVisitScheduleRequest,
    FieldVisitScheduleItem,
    RescheduleFieldVisitRequest,
    ScheduleWorkspaceResponse,
)

router = APIRouter(prefix="/officer/schedules", tags=["officer-scheduling"])


@router.get("", response_model=ScheduleWorkspaceResponse)
def read_schedule_workspace(
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    department_id: uuid.UUID | None = Query(default=None),
    grievance_id: uuid.UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ScheduleWorkspaceResponse:
    """List scheduled field visits, conflicts, contractor statuses, and unscheduled cases."""
    return service.list_schedule_workspace(
        actor,
        settings,
        start_date=start_date,
        end_date=end_date,
        department_id=department_id,
        grievance_id=grievance_id,
    )


@router.post("", response_model=FieldVisitScheduleItem)
def create_schedule(
    payload: CreateFieldVisitScheduleRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> FieldVisitScheduleItem:
    """Create a field visit schedule with conflict checks and audit logging."""
    return service.create_field_visit_schedule(actor, payload, settings)


@router.patch("/{schedule_id}/reschedule", response_model=FieldVisitScheduleItem)
def reschedule_visit(
    schedule_id: uuid.UUID,
    payload: RescheduleFieldVisitRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> FieldVisitScheduleItem:
    """Reschedule an existing field visit with mandatory reason and history entry."""
    return service.reschedule_field_visit(actor, schedule_id, payload, settings)
