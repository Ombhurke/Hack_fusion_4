"""B07: Proactive Follow-up & SLA Coordination Agent (event-driven, idempotent)."""

from __future__ import annotations

import threading
from datetime import datetime

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    SlaCoordinationTrigger,
    SlaFollowUpRecommendation,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    RegisteredTool,
)


class SlaCoordinationRequest(BaseModel):
    """Persisted operational event input for B07 SLA coordination."""

    grievance_id: str = Field(..., min_length=1, max_length=128)
    trigger: SlaCoordinationTrigger
    authoritative_sla_due_at: datetime | None = None
    event_id: str = Field(..., min_length=1, max_length=128)
    current_status: str = Field(..., min_length=1, max_length=64)
    assigned_officer_id: str | None = Field(default=None, max_length=128)
    hours_remaining: float | None = None


_IDEMPOTENCY_LOCK = threading.Lock()
_PROCESSED_FOLLOWUPS: dict[str, SlaFollowUpRecommendation] = {}


def _build_recommendation(req: SlaCoordinationRequest) -> SlaFollowUpRecommendation:
    idempotency_key = f"{req.grievance_id}:{req.trigger.value}:{req.event_id}"
    with _IDEMPOTENCY_LOCK:
        cached = _PROCESSED_FOLLOWUPS.get(idempotency_key)
        if cached is not None:
            return cached

    if req.trigger == SlaCoordinationTrigger.SLA_OVERDUE:
        action = (
            "Recommend supervisor escalation alert via O10 and outbox reminder to assigned officer."
        )
        summary = (
            f"Grievance {req.grievance_id} is overdue against authoritative SLA "
            f"(status={req.current_status})."
        )
    elif req.trigger == SlaCoordinationTrigger.SLA_APPROACHING:
        action = "Recommend proactive officer SLA reminder via existing notification outbox."
        summary = (
            f"SLA deadline approaching for {req.grievance_id} "
            f"({req.hours_remaining or 'few'}h remaining)."
        )
    elif req.trigger == SlaCoordinationTrigger.CITIZEN_RESPONSE_RECEIVED:
        action = "Notify assigned officer that citizen clarification has arrived."
        summary = f"Citizen responded on {req.grievance_id}; officer review pending."
    elif req.trigger == SlaCoordinationTrigger.RESOLUTION_AWAITING_FEEDBACK:
        action = "Schedule gentle citizen feedback prompt via existing outbox."
        summary = f"Proposed resolution on {req.grievance_id} awaits citizen feedback."
    else:
        action = f"Log follow-up check for trigger '{req.trigger.value}' without changing status."
        summary = f"Operational event '{req.trigger.value}' observed for {req.grievance_id}."

    rec = SlaFollowUpRecommendation(
        grievance_id=req.grievance_id,
        trigger=req.trigger,
        authoritative_sla_due_at=req.authoritative_sla_due_at,
        recommended_action=action,
        escalation_context_summary=summary,
        idempotency_key=idempotency_key,
        mutated_case_status=False,
    )
    with _IDEMPOTENCY_LOCK:
        _PROCESSED_FOLLOWUPS[idempotency_key] = rec
    return rec


def _handle_sla_coordination(
    inp: BaseModel,
    _context: CaseExecutionContext,
    _orchestrator: CaseIntelligenceOrchestrator,
) -> SlaFollowUpRecommendation:
    req = SlaCoordinationRequest.model_validate(inp)
    return _build_recommendation(req)


def ensure_b07_tool_registered(orchestrator: CaseIntelligenceOrchestrator) -> None:
    """Idempotently register B07 evaluate_sla_followup tool."""
    try:
        orchestrator.registry.get(CaseDomainToolName.EVALUATE_SLA_FOLLOWUP)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.EVALUATE_SLA_FOLLOWUP,
                allowed_scopes=frozenset(
                    {ActorScope.OFFICER, ActorScope.SUPERVISOR, ActorScope.SYSTEM}
                ),
                input_schema=SlaCoordinationRequest,
                output_schema=SlaFollowUpRecommendation,
                handler=lambda inp, ctx: _handle_sla_coordination(inp, ctx, orchestrator),
                description="Generate idempotent SLA follow-up recommendations from O5/O10 events.",
            )
        )


def coordinate_sla_followup(
    orchestrator: CaseIntelligenceOrchestrator,
    req: SlaCoordinationRequest,
    context: CaseExecutionContext,
) -> SlaFollowUpRecommendation:
    ensure_b07_tool_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.EVALUATE_SLA_FOLLOWUP,
        req.model_dump(),
        context,
    )
    return SlaFollowUpRecommendation.model_validate(res)
