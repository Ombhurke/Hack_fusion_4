"""API routes for Public Safety Priority Intelligence & human override."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.priority_intelligence import service
from app.features.priority_intelligence.schemas import (
    PriorityDecisionRequest,
    PriorityDecisionResult,
    PriorityIntelligenceResponse,
)

router = APIRouter(prefix="/officer/grievances", tags=["priority-intelligence"])


@router.get(
    "/{ref_or_id}/priority-intelligence",
    response_model=PriorityIntelligenceResponse,
)
def read_priority_intelligence(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> PriorityIntelligenceResponse:
    """Return explainable priority recommendation, factors, and decision history."""
    return service.get_priority_intelligence(actor, ref_or_id, settings)


@router.post(
    "/{ref_or_id}/priority-decision",
    response_model=PriorityDecisionResult,
)
def submit_priority_decision(
    ref_or_id: str,
    payload: PriorityDecisionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> PriorityDecisionResult:
    """Approve priority recommendation or apply manual override with mandatory rationale."""
    return service.apply_priority_decision(actor, ref_or_id, payload, settings)
