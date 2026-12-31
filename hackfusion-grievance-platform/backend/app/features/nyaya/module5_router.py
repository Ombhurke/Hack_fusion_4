"""FastAPI router for LokSuno Nyaya Module 5 (Outcomes, Appeals & Final Integration)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.module2_router import get_coordination_service
from app.features.nyaya.module4_router import get_referral_service
from app.features.nyaya.module5_schemas import (
    AdminClosureRequest,
    AdminClosureView,
    CitizenOutcomeRedactedView,
    CitizenResponseRequest,
    OfficialOutcomeView,
    RecordOutcomeRequest,
    VerifyOutcomeRequest,
)
from app.features.nyaya.outcomes import NyayaOutcomeAndAppealService
from app.features.nyaya.referrals import NyayaReferralService
from app.features.nyaya.service import NyayaProtectedCaseService, get_nyaya_service

router = APIRouter(prefix="/nyaya/outcomes", tags=["nyaya-module-5"])

_OUTCOME_SINGLETON: NyayaOutcomeAndAppealService | None = None


def get_outcome_service(
    case_svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
    coord_svc: NyayaCoordinationUnitService = Depends(get_coordination_service),
    ref_svc: NyayaReferralService = Depends(get_referral_service),
) -> NyayaOutcomeAndAppealService:
    global _OUTCOME_SINGLETON
    if _OUTCOME_SINGLETON is None:
        _OUTCOME_SINGLETON = NyayaOutcomeAndAppealService(
            case_svc,
            coord_svc,
            ref_svc,
            use_postgres=True,
        )
    return _OUTCOME_SINGLETON


def _require_module5_chain(settings: Settings) -> None:
    """Enforce secure feature-flag dependency chain across Modules 1–5."""
    missing = [
        name
        for name in (
            "nyaya_module1_enabled",
            "nyaya_module2_enabled",
            "nyaya_module3_enabled",
            "nyaya_module4_enabled",
            "nyaya_module5_enabled",
        )
        if not getattr(settings, name, False)
    ]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": "NYAYA_MODULE5_DISABLED",
                "missing_flags": missing,
                "message": "All Nyaya module flags (1–5) must be explicitly enabled after verification.",
            },
        )


@router.post("", response_model=OfficialOutcomeView, status_code=status.HTTP_201_CREATED)
def record_official_outcome(
    payload: RecordOutcomeRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaOutcomeAndAppealService = Depends(get_outcome_service),
) -> OfficialOutcomeView:
    _require_module5_chain(settings)
    try:
        return svc.record_outcome(officer_user_id=actor.user_id, req=payload)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{outcome_id}/verify", response_model=OfficialOutcomeView)
def verify_official_outcome(
    outcome_id: uuid.UUID,
    payload: VerifyOutcomeRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaOutcomeAndAppealService = Depends(get_outcome_service),
) -> OfficialOutcomeView:
    _require_module5_chain(settings)
    try:
        return svc.verify_outcome(
            outcome_id=outcome_id,
            officer_user_id=actor.user_id,
            req=payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/my-outcomes/{tracking_ref}", response_model=list[CitizenOutcomeRedactedView])
def get_my_outcomes(
    tracking_ref: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaOutcomeAndAppealService = Depends(get_outcome_service),
) -> list[CitizenOutcomeRedactedView]:
    _require_module5_chain(settings)
    try:
        return svc.list_citizen_outcomes(
            citizen_user_id=actor.user_id,
            tracking_ref=tracking_ref,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post("/my-outcomes/{tracking_ref}/respond")
def respond_to_outcome(
    tracking_ref: str,
    payload: CitizenResponseRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaOutcomeAndAppealService = Depends(get_outcome_service),
) -> dict[str, Any]:
    _require_module5_chain(settings)
    try:
        resp, appeal = svc.submit_citizen_response(
            citizen_user_id=actor.user_id,
            tracking_ref=tracking_ref,
            req=payload,
        )
        return {
            "response": resp.model_dump(mode="json"),
            "appeal_assistance": appeal.model_dump(mode="json") if appeal else None,
        }
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/cases/{protected_case_id}/close", response_model=AdminClosureView)
def authorize_case_admin_closure(
    protected_case_id: uuid.UUID,
    payload: AdminClosureRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaOutcomeAndAppealService = Depends(get_outcome_service),
) -> AdminClosureView:
    _require_module5_chain(settings)
    try:
        return svc.authorize_admin_closure(
            protected_case_id=protected_case_id,
            officer_user_id=actor.user_id,
            req=payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
