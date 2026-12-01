"""API router for Developer B Case Intelligence AI (`ai_case`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.ai_case.contracts import CaseAuditEvent, EvidenceAnalysisResult
from app.features.ai_case.evidence_service import (
    EvidenceAnalysisRequest,
    analyse_evidence_for_actor,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    get_case_orchestrator,
)

router = APIRouter(prefix="/ai/case", tags=["AI Case Intelligence (Dev B)"])


@router.get("/runtime/health")
def get_case_runtime_health(
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return B-domain AI runtime readiness without exposing any secrets."""
    orchestrator = get_case_orchestrator(settings)
    return {
        "domain": "case_operations",
        "status": "ready",
        "live_llm_configured": orchestrator.provider.is_live_configured,
        "provider": settings.llm_provider or "deterministic-fallback",
        "registered_tools_count": len(orchestrator.registry.list_tools()),
    }


@router.get("/runtime/tools")
def list_case_runtime_tools(
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[dict[str, Any]]:
    """List allow-listed tools registered in the B-domain orchestrator."""
    orchestrator = get_case_orchestrator(settings)
    return orchestrator.registry.list_tools()


@router.get("/runtime/audit", response_model=list[CaseAuditEvent])
def list_my_case_audit_events(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[CaseAuditEvent]:
    """Return AI case-intelligence audit events owned by the authenticated actor."""
    orchestrator = get_case_orchestrator(settings)
    return orchestrator.get_actor_audit_events(str(actor.user_id))


@router.post("/evidence/analyse", response_model=EvidenceAnalysisResult)
def analyse_evidence_endpoint(
    payload: EvidenceAnalysisRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> EvidenceAnalysisResult:
    """Analyse citizen-uploaded evidence cautiously (B02) via B01 runtime."""
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.CITIZEN,
    )
    return analyse_evidence_for_actor(orchestrator, payload, context)
