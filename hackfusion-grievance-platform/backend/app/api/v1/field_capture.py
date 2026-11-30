"""API routes for I7 Offline Field-Staff Capture & Idempotent Sync."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import JSONResponse

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.schemas.field_capture import (
    FieldCaptureSyncRequest,
    FieldCaptureSyncResponse,
    StaffContextResponse,
)
from app.services import field_capture_service
from app.services.field_capture_service import (
    StaffAssignmentProvider,
    get_staff_assignment_provider,
)

router = APIRouter(prefix="/field-capture", tags=["field-capture"])


@router.get("/staff-context", response_model=StaffContextResponse)
def read_staff_context(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    staff_provider: StaffAssignmentProvider = Depends(get_staff_assignment_provider),
) -> StaffContextResponse:
    """Return active staff assignment or fail closed with 403."""
    return staff_provider.get_active_staff_context(
        user_id=citizen.user_id,
        settings=settings,
    )


@router.post("/sync", response_model=FieldCaptureSyncResponse)
def sync_offline_capture(
    payload: FieldCaptureSyncRequest,
    response: Response,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    staff_provider: StaffAssignmentProvider = Depends(get_staff_assignment_provider),
) -> FieldCaptureSyncResponse | JSONResponse:
    """Idempotently persist an offline field-staff capture with conflict detection."""
    result = field_capture_service.sync_field_capture(
        actor_user_id=citizen.user_id,
        payload=payload,
        settings=settings,
        staff_provider=staff_provider,
    )
    if result.status == "CONFLICT":
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=result.model_dump(mode="json"),
        )
    if result.status == "ACCEPTED":
        response.status_code = status.HTTP_201_CREATED
    return result
