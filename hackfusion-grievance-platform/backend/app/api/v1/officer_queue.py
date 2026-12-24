"""Officer-facing department work queue API routes for LokSuno O7."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Query, UploadFile

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.schemas.officer_queue import (
    AssignmentFilterScope,
    CanonicalStatus,
    OfficerWorkQueueResponse,
    PriorityLevel,
    QueueSortOption,
)
from app.services import (
    closure_proof_service,
    domino_detector_service,
    officer_queue_service,
    relapse_radar_service,
)
from app.services.closure_proof_service import ClosureProofVerificationResponse
from app.services.domino_detector_service import DominoCoordinationContext
from app.services.evidence_service import StorageGateway, get_storage_gateway
from app.services.officer_queue_service import OfficerQueueQuery
from app.services.relapse_radar_service import (
    LegacyClosedRecordRequest,
    LegacyClosedRecordResponse,
    RelapseContext,
)

router = APIRouter(prefix="/officer", tags=["officer-queue"])


@router.get("/grievances", response_model=OfficerWorkQueueResponse)
def read_department_work_queue(
    department_id: uuid.UUID | None = None,
    status_filter: CanonicalStatus | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None, max_length=120),
    subcategory: str | None = Query(default=None, max_length=120),
    jurisdiction_id: uuid.UUID | None = None,
    assigned_officer_id: uuid.UUID | None = None,
    unassigned: bool = False,
    assigned_scope: AssignmentFilterScope = "all",
    priority: PriorityLevel | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = Query(default=None, max_length=120),
    sort: QueueSortOption = "newest",
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> OfficerWorkQueueResponse:
    """List paginated, filterable grievances strictly scoped to verified staff scope."""
    query = OfficerQueueQuery(
        department_id=department_id,
        status_filter=status_filter,
        category=category,
        subcategory=subcategory,
        jurisdiction_id=jurisdiction_id,
        assigned_officer_id=assigned_officer_id,
        unassigned=unassigned,
        assigned_scope=assigned_scope,
        priority=priority,
        date_from=date_from,
        date_to=date_to,
        search=search,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return officer_queue_service.list_department_work_queue(actor, query, settings=settings)


@router.post(
    "/grievances/{ref_or_id}/closure-proof",
    response_model=ClosureProofVerificationResponse,
)
async def upload_closure_proof(
    ref_or_id: str,
    file: UploadFile = File(...),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    storage_gateway: StorageGateway = Depends(get_storage_gateway),
) -> ClosureProofVerificationResponse:
    """Verify staff closure photo EXIF GPS & timestamp in memory before stripping EXIF."""
    raw_bytes = await file.read(10 * 1024 * 1024 + 1)
    if len(raw_bytes) > 10 * 1024 * 1024:
        raw_bytes = raw_bytes[: 10 * 1024 * 1024 + 1]
    return closure_proof_service.upload_and_verify_closure_proof(
        actor=actor,
        ref_or_id=ref_or_id,
        raw_bytes=raw_bytes,
        filename=file.filename or "closure_proof.jpg",
        content_type=file.content_type,
        settings=settings,
        storage_gateway=storage_gateway,
    )


@router.get("/grievances/{ref_or_id}/relapse-check", response_model=RelapseContext)
def check_grievance_relapse(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> RelapseContext:
    """Check whether a grievance is a 90-day / 50m Zombie-Fix relapse (#2)."""
    return relapse_radar_service.get_grievance_relapse_status(actor, ref_or_id, settings)


@router.post("/grievances/legacy-closed", response_model=LegacyClosedRecordResponse)
def log_legacy_closed_record(
    payload: LegacyClosedRecordRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> LegacyClosedRecordResponse:
    """Log a prior/legacy closed municipal fix so 90-day Relapse Radar tracks it from Day 1."""
    return relapse_radar_service.create_legacy_closed_record(actor, payload, settings)


@router.get("/grievances/{ref_or_id}/domino-check", response_model=DominoCoordinationContext)
def check_grievance_domino_dependency(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> DominoCoordinationContext:
    """Check whether a grievance has a cross-department dependency within 100m & 21 days (#3)."""
    return domino_detector_service.get_grievance_domino_status(actor, ref_or_id, settings)
