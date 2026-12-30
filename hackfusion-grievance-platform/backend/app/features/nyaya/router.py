"""FastAPI router for LokSuno Nyaya Module 1 (feature-flag gated, fail-closed)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.routing import evaluate_nyaya_routing
from app.features.nyaya.schemas import (
    NyayaClassificationRequest,
    NyayaHealthResponse,
    NyayaRoutingDecision,
    ProtectedCaseCitizenView,
    ProtectedIntakeRequest,
)
from app.features.nyaya.service import NyayaProtectedCaseService, get_nyaya_service

router = APIRouter(prefix="/nyaya", tags=["nyaya-module-1"])


def _require_module_enabled(settings: Settings) -> None:
    if not getattr(settings, "nyaya_module1_enabled", False):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": "NYAYA_MODULE_DISABLED",
                "message": (
                    "Nyaya Module 1 protected intake is disabled until authorized "
                    "human handling and confidentiality safeguards are verified."
                ),
            },
        )


@router.get("/health", response_model=NyayaHealthResponse)
def nyaya_health(
    settings: Settings = Depends(get_settings),
    svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
) -> NyayaHealthResponse:
    return NyayaHealthResponse(
        intake_enabled=bool(getattr(settings, "nyaya_module1_enabled", False)),
        storage_mode="postgres" if svc.storage_mode == "postgres" else "memory",
        invariants={
            "auto_close_blocked": True,
            "contractor_dispatch_blocked": True,
            "public_feed_blocked": True,
            "auto_duplicate_link_blocked": True,
            "majority_voting_blocked": True,
            "external_comms_blocked": True,
            "ordinary_staff_access_blocked": True,
            "photo_not_required": True,
            "gps_not_required": True,
        },
    )


@router.post("/classify", response_model=NyayaRoutingDecision)
def classify_nyaya_concern(
    payload: NyayaClassificationRequest,
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> NyayaRoutingDecision:
    _require_module_enabled(settings)
    return evaluate_nyaya_routing(
        payload.text,
        language=payload.language,
        category_priority=payload.category_priority,
        category_sensitive=payload.category_sensitive,
        category_identity_hiding=payload.category_identity_hiding,
        auto_resolution_allowed=payload.auto_resolution_allowed,
    )


@router.post("/intake", response_model=ProtectedCaseCitizenView, status_code=status.HTTP_201_CREATED)
def submit_nyaya_intake(
    payload: ProtectedIntakeRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
) -> ProtectedCaseCitizenView:
    _require_module_enabled(settings)
    return svc.submit_protected_intake(
        citizen_user_id=actor.user_id,
        payload=payload,
    )


@router.get("/my-cases", response_model=list[ProtectedCaseCitizenView])
def list_my_nyaya_cases(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
) -> list[ProtectedCaseCitizenView]:
    _require_module_enabled(settings)
    return svc.list_citizen_cases(actor.user_id)


@router.get("/my-cases/{tracking_ref}", response_model=ProtectedCaseCitizenView)
def get_my_nyaya_case(
    tracking_ref: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
) -> ProtectedCaseCitizenView:
    _require_module_enabled(settings)
    try:
        case = svc.get_case_for_actor(
            tracking_ref=tracking_ref,
            actor_user_id=actor.user_id,
            actor_role=getattr(actor, "role", "citizen") or "citizen",
            is_nyaya_specialist=False,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this protected case.",
        ) from exc
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Protected case not found.",
        )
    return case
