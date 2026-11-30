"""API routes for O1 Officer Dashboard Foundation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.officer_dashboard import service
from app.features.officer_dashboard.schemas import (
    OfficerAssignedCasesResponse,
    OfficerContextResponse,
    OfficerGrievanceDetailResponse,
)

router = APIRouter(prefix="/officer", tags=["officer-dashboard"])


@router.get("/me", response_model=OfficerContextResponse)
def read_officer_context(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> OfficerContextResponse:
    """Return active staff assignment scopes and assigned workload summary."""
    return service.get_officer_context(actor, settings)


@router.get("/assigned-cases", response_model=OfficerAssignedCasesResponse)
def read_assigned_cases(
    status: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> OfficerAssignedCasesResponse:
    """List cases currently assigned to the authenticated officer."""
    return service.list_assigned_cases(
        actor,
        settings,
        status_filter=status,
        priority_filter=priority,
        search_query=q,
        limit=limit,
        offset=offset,
    )


@router.get("/grievances/{ref_or_id}", response_model=OfficerGrievanceDetailResponse)
def read_officer_grievance_detail(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> OfficerGrievanceDetailResponse:
    """Return grievance detail scoped by active staff RLS."""
    return service.get_officer_grievance_detail(actor, ref_or_id, settings)
