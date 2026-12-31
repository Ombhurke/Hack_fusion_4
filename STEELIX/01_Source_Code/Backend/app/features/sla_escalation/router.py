"""API routes for O10 Automatic & Manual SLA Escalation Rules."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.sla_escalation import service
from app.features.sla_escalation.schemas import (
    EscalationEvaluateResponse,
    EscalationHistoryItem,
    EscalationListResponse,
    GrievanceEscalationHistoryResponse,
    ManualEscalationRequest,
)

router = APIRouter(prefix="/officer/escalations", tags=["sla-escalation"])


@router.get("", response_model=EscalationListResponse)
def read_escalations(
    tier: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> EscalationListResponse:
    """List open grievances meeting SLA warning or breach escalation criteria."""
    return service.list_escalations(actor, settings, tier_filter=tier)


@router.post("/evaluate", response_model=EscalationEvaluateResponse)
def evaluate_escalations(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> EscalationEvaluateResponse:
    """Run escalation threshold evaluation and idempotent notification emission."""
    return service.evaluate_and_emit_escalations(actor, settings)


@router.post("/grievances/{ref_or_id}", response_model=EscalationHistoryItem)
def manually_escalate_grievance(
    ref_or_id: str,
    payload: ManualEscalationRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> EscalationHistoryItem:
    """Persist an authorized manual SLA escalation with mandatory reason & audit event."""
    return service.manual_escalate_grievance(actor, ref_or_id, payload, settings)


@router.get(
    "/grievances/{ref_or_id}/history",
    response_model=GrievanceEscalationHistoryResponse,
)
def read_grievance_escalation_history(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> GrievanceEscalationHistoryResponse:
    """Return chronological SLA escalation history for one authorized grievance."""
    return service.get_grievance_escalation_history(actor, ref_or_id, settings)
