"""Citizen-authenticated API routes for LokSuno Phase 1."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.schemas.citizen import (
    CategoryMasterItem,
    CitizenProfileResponse,
    CreateGrievanceRequest,
    GrievanceDetailResponse,
    GrievanceFilterGroup,
    GrievanceListResponse,
    JurisdictionItem,
    UpdateCitizenProfileRequest,
)
from app.schemas.communication import (
    CitizenReplyRequest,
    ConversationPageResponse,
    GrievanceMessageItem,
    MarkMessageReadResponse,
)
from app.services import citizen_service, communication_service, receipt_service

router = APIRouter(tags=["citizen"])


@router.get("/me/profile", response_model=CitizenProfileResponse)
def read_my_profile(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> CitizenProfileResponse:
    """Return the authenticated citizen's profile."""
    return citizen_service.get_citizen_profile(citizen, settings)


@router.put("/me/profile", response_model=CitizenProfileResponse)
def update_my_profile(
    payload: UpdateCitizenProfileRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> CitizenProfileResponse:
    """Create or update permitted profile fields for the authenticated citizen."""
    return citizen_service.upsert_citizen_profile(citizen, payload, settings)


@router.get("/catalog/categories", response_model=list[CategoryMasterItem])
def read_category_master(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[CategoryMasterItem]:
    """Return approved category master rows with read-only department and SLA policy."""
    return citizen_service.list_categories(citizen, settings)


@router.get("/catalog/jurisdictions", response_model=list[JurisdictionItem])
def read_jurisdictions(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[JurisdictionItem]:
    """Return approved taluka jurisdictions for grievance intake."""
    return citizen_service.list_taluka_jurisdictions(citizen, settings)


@router.post(
    "/grievances",
    response_model=GrievanceDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_grievance(
    payload: CreateGrievanceRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> GrievanceDetailResponse:
    """Submit a validated manual citizen grievance with database-enforced policy."""
    return citizen_service.create_manual_grievance(citizen, payload, settings)


@router.get("/grievances", response_model=GrievanceListResponse)
def list_my_grievances(
    status_filter: GrievanceFilterGroup = Query(default="all"),
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> GrievanceListResponse:
    """List only grievances owned by the authenticated citizen."""
    return citizen_service.list_citizen_grievances(citizen, status_filter, settings)


@router.get("/grievances/{ref_or_id}", response_model=GrievanceDetailResponse)
def read_my_grievance_detail(
    ref_or_id: str,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> GrievanceDetailResponse:
    """Return full details and status history for a citizen-owned grievance."""
    return citizen_service.get_citizen_grievance_detail(citizen, ref_or_id, settings)


@router.get("/grievances/{ref_or_id}/receipt.pdf")
def download_my_grievance_receipt(
    ref_or_id: str,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Generate and stream an acknowledgement PDF receipt for a citizen-owned grievance."""
    detail = citizen_service.get_citizen_grievance_detail(citizen, ref_or_id, settings)
    profile = citizen_service.get_citizen_profile(citizen, settings)
    try:
        pdf_bytes = receipt_service.build_grievance_receipt_pdf(
            detail=detail,
            profile=profile,
            language=profile.preferred_language,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to generate grievance submission receipt right now.",
        ) from exc

    safe_name = receipt_service.safe_receipt_filename(detail.tracking_ref)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/grievances/{ref_or_id}/messages", response_model=ConversationPageResponse)
def read_my_grievance_messages(
    ref_or_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ConversationPageResponse:
    """List paginated chronological messages for a citizen-owned grievance."""
    return communication_service.list_citizen_messages(
        citizen, ref_or_id, limit=limit, offset=offset, settings=settings
    )


@router.post(
    "/grievances/{ref_or_id}/messages",
    response_model=GrievanceMessageItem,
    status_code=status.HTTP_201_CREATED,
)
def send_my_grievance_message(
    ref_or_id: str,
    payload: CitizenReplyRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> GrievanceMessageItem:
    """Post a citizen reply or clarification on an owned grievance."""
    return communication_service.send_citizen_reply(citizen, ref_or_id, payload, settings=settings)


@router.post(
    "/grievances/{ref_or_id}/messages/{message_id}/read",
    response_model=MarkMessageReadResponse,
)
def mark_my_grievance_message_read(
    ref_or_id: str,
    message_id: uuid.UUID,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> MarkMessageReadResponse:
    """Mark an incoming department or system message as read by the citizen."""
    return communication_service.mark_message_read_by_citizen(
        citizen, ref_or_id, message_id, settings=settings
    )
