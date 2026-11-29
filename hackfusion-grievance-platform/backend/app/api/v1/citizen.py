"""Citizen-authenticated API routes for LokSuno Phase 1."""

from __future__ import annotations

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
from app.schemas.feedback_dispute import (
    GrievanceDisputeItem,
    ResolutionFeedbackItem,
    ResolutionFeedbackOverviewResponse,
    SubmitDisputeRequest,
    SubmitResolutionFeedbackRequest,
)
from app.services import citizen_service, feedback_dispute_service, receipt_service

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


@router.get(
    "/grievances/{ref_or_id}/resolution-feedback",
    response_model=ResolutionFeedbackOverviewResponse,
)
def read_my_grievance_resolution_feedback(
    ref_or_id: str,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ResolutionFeedbackOverviewResponse:
    """Return feedback eligibility, submitted satisfaction rating, and disputes."""
    return feedback_dispute_service.get_resolution_feedback_overview(
        citizen, ref_or_id, settings=settings
    )


@router.post(
    "/grievances/{ref_or_id}/resolution-feedback",
    response_model=ResolutionFeedbackItem,
    status_code=status.HTTP_201_CREATED,
)
def submit_my_grievance_resolution_feedback(
    ref_or_id: str,
    payload: SubmitResolutionFeedbackRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ResolutionFeedbackItem:
    """Submit immutable 1-5 citizen rating and resolution confirmation."""
    return feedback_dispute_service.submit_resolution_feedback(
        citizen, ref_or_id, payload, settings=settings
    )


@router.post(
    "/grievances/{ref_or_id}/disputes",
    response_model=GrievanceDisputeItem,
    status_code=status.HTTP_201_CREATED,
)
def submit_my_grievance_dispute(
    ref_or_id: str,
    payload: SubmitDisputeRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> GrievanceDisputeItem:
    """Submit a resolution dispute review request (does not directly change status)."""
    return feedback_dispute_service.submit_resolution_dispute(
        citizen, ref_or_id, payload, settings=settings
    )
