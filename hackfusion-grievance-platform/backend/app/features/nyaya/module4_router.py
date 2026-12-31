"""FastAPI router for LokSuno Nyaya Module 4 (Confidential Referral, Tracking & Escalation)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.assistant import NyayaLegalAssistantService
from app.features.nyaya.directory import NyayaReferralDirectoryService
from app.features.nyaya.module2_router import get_coordination_service, get_directory_service
from app.features.nyaya.module3_router import get_assistant_service
from app.features.nyaya.module4_schemas import (
    CitizenReferralStatusView,
    ConfidentialReferralView,
    CreateConfidentialReferralRequest,
    Module5OutcomeContract,
    ReferralDeadlineCreate,
    ReferralDeadlineView,
    SignedCallbackPayload,
)
from app.features.nyaya.referrals import NyayaReferralService
from app.features.nyaya.service import NyayaProtectedCaseService, get_nyaya_service

router = APIRouter(prefix="/nyaya/referrals", tags=["nyaya-module-4"])

_REF_SINGLETON: NyayaReferralService | None = None


def get_referral_service(
    case_svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
    coord_svc: NyayaCoordinationUnitService = Depends(get_coordination_service),
    dir_svc: NyayaReferralDirectoryService = Depends(get_directory_service),
    assistant_svc: NyayaLegalAssistantService = Depends(get_assistant_service),
) -> NyayaReferralService:
    global _REF_SINGLETON
    if _REF_SINGLETON is None:
        _REF_SINGLETON = NyayaReferralService(
            case_svc,
            coord_svc,
            dir_svc,
            assistant_svc,
            live_referrals_enabled=False,
            use_postgres=True,
        )
    return _REF_SINGLETON


def _require_module4(settings: Settings) -> None:
    if not getattr(settings, "nyaya_module4_enabled", False):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": "NYAYA_MODULE4_DISABLED",
                "message": "Nyaya Module 4 confidential referral service is disabled until verified.",
            },
        )


@router.post("", response_model=ConfidentialReferralView, status_code=status.HTTP_201_CREATED)
def create_confidential_referral(
    payload: CreateConfidentialReferralRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaReferralService = Depends(get_referral_service),
) -> ConfidentialReferralView:
    _require_module4(settings)
    try:
        return svc.create_referral(officer_user_id=actor.user_id, req=payload)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{referral_id}/dispatch-simulated", response_model=ConfidentialReferralView)
def dispatch_referral_simulated(
    referral_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaReferralService = Depends(get_referral_service),
) -> ConfidentialReferralView:
    _require_module4(settings)
    try:
        return svc.dispatch_simulated(referral_id=referral_id, officer_user_id=actor.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/callbacks", response_model=ConfidentialReferralView)
def ingest_signed_callback(
    payload: SignedCallbackPayload,
    settings: Settings = Depends(get_settings),
    svc: NyayaReferralService = Depends(get_referral_service),
) -> ConfidentialReferralView:
    _require_module4(settings)
    try:
        return svc.handle_signed_callback(payload)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/{referral_id}/deadlines", response_model=ReferralDeadlineView, status_code=status.HTTP_201_CREATED)
def add_referral_deadline(
    referral_id: uuid.UUID,
    payload: ReferralDeadlineCreate,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaReferralService = Depends(get_referral_service),
) -> ReferralDeadlineView:
    _require_module4(settings)
    try:
        return svc.schedule_deadline(
            referral_id=referral_id,
            officer_user_id=actor.user_id,
            payload=payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/cases/{protected_case_id}", response_model=list[ConfidentialReferralView])
def list_referrals_for_case(
    protected_case_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaReferralService = Depends(get_referral_service),
) -> list[ConfidentialReferralView]:
    _require_module4(settings)
    try:
        return svc.list_case_referrals(
            protected_case_id=protected_case_id,
            officer_user_id=actor.user_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/my-status/{tracking_ref}", response_model=list[CitizenReferralStatusView])
def get_my_referral_status(
    tracking_ref: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaReferralService = Depends(get_referral_service),
) -> list[CitizenReferralStatusView]:
    _require_module4(settings)
    try:
        return svc.list_citizen_referral_statuses(
            citizen_user_id=actor.user_id,
            tracking_ref=tracking_ref,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/cases/{protected_case_id}/module5-contract", response_model=Module5OutcomeContract)
def get_module5_handoff_contract(
    protected_case_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: NyayaReferralService = Depends(get_referral_service),
) -> Module5OutcomeContract:
    _require_module4(settings)
    try:
        return svc.build_module5_contract(
            protected_case_id=protected_case_id,
            officer_user_id=actor.user_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
