"""FastAPI router for location-scoped nearby grievances & anti-spam weighted support."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nearby_support import service
from app.features.nearby_support.schemas import (
    NearbyGrievancesResponse,
    OfficerSupportGroupSummary,
    RemoveSupportResponse,
    SupportGrievanceRequest,
    SupportGrievanceResponse,
)

router = APIRouter(tags=["nearby-support"])


@router.get("/citizen/nearby-grievances", response_model=NearbyGrievancesResponse)
def get_nearby_grievances(
    latitude: float | None = Query(default=None, ge=-90.0, le=90.0, allow_inf_nan=False),
    longitude: float | None = Query(default=None, ge=-180.0, le=180.0, allow_inf_nan=False),
    radius_meters: int = Query(default=2500, ge=250, le=5000),
    locality: str | None = Query(default=None, max_length=120),
    taluka: str | None = Query(default=None, max_length=120),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> NearbyGrievancesResponse:
    """Return ONLY nearby non-sensitive grievances for the signed-in citizen (no PII)."""
    return service.list_nearby_grievances(
        actor,
        settings,
        latitude=latitude,
        longitude=longitude,
        radius_meters=radius_meters,
        locality=locality,
        taluka=taluka,
    )


@router.post(
    "/citizen/grievances/{ref_or_id}/support",
    response_model=SupportGrievanceResponse,
)
def support_nearby_grievance(
    ref_or_id: str,
    payload: SupportGrievanceRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> SupportGrievanceResponse:
    """Record 1 verified nearby 'I'm affected too' vote per authenticated citizen."""
    return service.add_grievance_support(actor, ref_or_id, payload, settings)


@router.delete(
    "/citizen/grievances/{ref_or_id}/support",
    response_model=RemoveSupportResponse,
)
def remove_nearby_support(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> RemoveSupportResponse:
    """Withdraw the signed-in citizen's own support vote."""
    return service.remove_grievance_support(actor, ref_or_id, settings)


@router.get(
    "/officer/grievances/{ref_or_id}/support-summary",
    response_model=OfficerSupportGroupSummary,
)
def officer_support_summary(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> OfficerSupportGroupSummary:
    """Return weighted community support breakdown & contractor target briefing for officers."""
    return service.get_officer_support_summary(actor, ref_or_id, settings)
