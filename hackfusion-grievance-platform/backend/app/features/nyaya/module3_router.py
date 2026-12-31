"""FastAPI router for LokSuno Nyaya Module 3 (AI Legal & Referral Assistant)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.assistant import NyayaLegalAssistantService
from app.features.nyaya.directory import NyayaReferralDirectoryService
from app.features.nyaya.legal_kb import retrieve_legal_sources
from app.features.nyaya.module2_router import get_coordination_service, get_directory_service
from app.features.nyaya.module3_schemas import (
    LegalSourceRecord,
    Module4ApprovedReferralContract,
    NyayaAgentEvent,
    NyayaRecommendationRequest,
    NyayaRecommendationView,
    OfficerRecommendationDecisionRequest,
    OfficerRecommendationDecisionView,
)
from app.features.nyaya.service import NyayaProtectedCaseService, get_nyaya_service

router = APIRouter(prefix="/nyaya/assistant", tags=["nyaya-module-3"])

_ASSISTANT_SINGLETON: NyayaLegalAssistantService | None = None


def get_assistant_service(
    case_svc: NyayaProtectedCaseService = Depends(get_nyaya_service),
    coord_svc: NyayaCoordinationUnitService = Depends(get_coordination_service),
    dir_svc: NyayaReferralDirectoryService = Depends(get_directory_service),
) -> NyayaLegalAssistantService:
    global _ASSISTANT_SINGLETON
    if _ASSISTANT_SINGLETON is None:
        _ASSISTANT_SINGLETON = NyayaLegalAssistantService(
            case_svc,
            coord_svc,
            dir_svc,
            use_postgres=True,
        )
    return _ASSISTANT_SINGLETON


def _require_module3(settings: Settings) -> None:
    if not getattr(settings, "nyaya_module3_enabled", False):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": "NYAYA_MODULE3_DISABLED",
                "message": "Nyaya Module 3 legal assistant is disabled until verified.",
            },
        )


@router.get("/legal-sources", response_model=list[LegalSourceRecord])
def list_legal_sources(
    concern_type: str | None = Query(default=None),
    include_superseded: bool = Query(default=False),
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[LegalSourceRecord]:
    _require_module3(settings)
    labels = [concern_type] if concern_type else []
    sources, _ = retrieve_legal_sources(labels, include_superseded=include_superseded)
    return sources


@router.post("/cases/{protected_case_id}/recommend", response_model=NyayaRecommendationView)
def create_recommendation(
    protected_case_id: uuid.UUID,
    payload: NyayaRecommendationRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    assistant: NyayaLegalAssistantService = Depends(get_assistant_service),
) -> NyayaRecommendationView:
    _require_module3(settings)
    try:
        return assistant.generate_recommendation(
            protected_case_id=protected_case_id,
            officer_user_id=actor.user_id,
            req=payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/cases/{protected_case_id}/recommendations", response_model=list[NyayaRecommendationView])
def get_recommendations(
    protected_case_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    assistant: NyayaLegalAssistantService = Depends(get_assistant_service),
) -> list[NyayaRecommendationView]:
    _require_module3(settings)
    try:
        return assistant.list_case_recommendations(protected_case_id, officer_user_id=actor.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/cases/{protected_case_id}/events", response_model=list[NyayaAgentEvent])
def get_agent_events(
    protected_case_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    assistant: NyayaLegalAssistantService = Depends(get_assistant_service),
) -> list[NyayaAgentEvent]:
    _require_module3(settings)
    try:
        return assistant.list_case_events(protected_case_id, officer_user_id=actor.user_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post(
    "/recommendations/{recommendation_id}/decision",
    response_model=OfficerRecommendationDecisionView,
)
def submit_recommendation_decision(
    recommendation_id: uuid.UUID,
    payload: OfficerRecommendationDecisionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    assistant: NyayaLegalAssistantService = Depends(get_assistant_service),
) -> OfficerRecommendationDecisionView:
    _require_module3(settings)
    try:
        return assistant.decide_recommendation(
            recommendation_id=recommendation_id,
            officer_user_id=actor.user_id,
            payload=payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get(
    "/recommendations/{recommendation_id}/module4-contract",
    response_model=Module4ApprovedReferralContract,
)
def get_module4_handoff_contract(
    recommendation_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    assistant: NyayaLegalAssistantService = Depends(get_assistant_service),
) -> Module4ApprovedReferralContract:
    _require_module3(settings)
    try:
        return assistant.build_module4_contract(
            recommendation_id=recommendation_id,
            officer_user_id=actor.user_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
