"""Read-only Admin Live Office routes (`/api/v1/admin/live-office/...`).

Every route strictly verifies platform-admin authority via the existing
`DepartmentOperationsService` dashboard scope check before returning any data.
No mutations, sends, model calls, or officer-approval overrides live here.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.department_ai.dependencies import get_department_operations_service
from app.features.department_ai.live_office_schemas import (
    CaseTimelineResponse,
    LiveOfficeDepartmentsResponse,
    LiveOfficeSnapshotResponse,
    LiveOfficeSpecialistsResponse,
    StationDetailResponse,
    StationId,
)
from app.features.department_ai.live_office_service import LiveOfficeService
from app.features.department_ai.operations_service import DepartmentOperationsService

live_office_router = APIRouter()


def get_live_office_service() -> LiveOfficeService:
    return LiveOfficeService()


def _require_platform_admin(
    actor: AuthenticatedCitizen,
    ops_svc: DepartmentOperationsService,
) -> None:
    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(
            status_code=403,
            detail="Platform administrator authority is required to access Live Office.",
        )


@live_office_router.get(
    "/admin/live-office/departments",
    response_model=LiveOfficeDepartmentsResponse,
)
def list_live_office_departments(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
    service: LiveOfficeService = Depends(get_live_office_service),
) -> LiveOfficeDepartmentsResponse:
    _require_platform_admin(actor, ops_svc)
    return service.list_departments()


@live_office_router.get(
    "/admin/live-office/departments/{department_id}",
    response_model=LiveOfficeSnapshotResponse,
)
def get_live_office_department_snapshot(
    department_id: str,
    search: str | None = Query(default=None, max_length=120),
    status: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=30, ge=1, le=50),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
    service: LiveOfficeService = Depends(get_live_office_service),
) -> LiveOfficeSnapshotResponse:
    _require_platform_admin(actor, ops_svc)
    return service.get_department_snapshot(
        department_id,
        search=search,
        status_filter=status,
        limit=limit,
    )


@live_office_router.get(
    "/admin/live-office/departments/{department_id}/stations/{station_id}",
    response_model=StationDetailResponse,
)
def get_live_office_station_detail(
    department_id: str,
    station_id: StationId,
    case_id: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
    service: LiveOfficeService = Depends(get_live_office_service),
) -> StationDetailResponse:
    _require_platform_admin(actor, ops_svc)
    return service.get_station_detail(
        department_id,
        station_id,
        case_id=case_id,
        limit=limit,
        offset=offset,
    )


@live_office_router.get(
    "/admin/live-office/departments/{department_id}/cases/{case_id}/timeline",
    response_model=CaseTimelineResponse,
)
def get_live_office_case_timeline(
    department_id: str,
    case_id: str,
    after_cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=250, ge=1, le=500),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
    service: LiveOfficeService = Depends(get_live_office_service),
) -> CaseTimelineResponse:
    _require_platform_admin(actor, ops_svc)
    return service.get_case_timeline(
        department_id,
        case_id,
        after_cursor=after_cursor,
        limit=limit,
    )


@live_office_router.get(
    "/admin/live-office/specialists",
    response_model=LiveOfficeSpecialistsResponse,
)
def get_live_office_specialists(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
    service: LiveOfficeService = Depends(get_live_office_service),
) -> LiveOfficeSpecialistsResponse:
    """Return real 7-specialist contracts & dynamic DB-discovered employees (zero fake data)."""
    _require_platform_admin(actor, ops_svc)
    return service.list_specialists()
