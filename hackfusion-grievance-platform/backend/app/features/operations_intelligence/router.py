"""Staff-only routes for the Manager Agent, Execution Explorer and civic city."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.department_ai.dependencies import (
    get_department_ai_service,
    get_department_operations_service,
)
from app.features.department_ai.operations_service import DepartmentOperationsService
from app.features.department_ai.service import DepartmentAiService
from app.features.operations_intelligence import (
    config_proposals,
    controls,
    employee_onboarding,
    manager_agent,
    manager_chat,
    manager_workforce,
    service,
)
from app.features.operations_intelligence import schemas as sc
from app.features.operations_intelligence.repository import EventFilter, resolve_scope

operations_router = APIRouter(prefix="/officer/operations", tags=["operations-intelligence"])

Actor = Annotated[AuthenticatedCitizen, Depends(get_current_citizen)]
Config = Annotated[Settings, Depends(get_settings)]
Reference = Annotated[str, Path(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9-]+$")]


@operations_router.get("/overview", response_model=sc.OverviewResponse)
def read_overview(actor: Actor, settings: Config) -> sc.OverviewResponse:
    return service.get_overview(actor, settings)


@operations_router.get("/incidents", response_model=sc.IncidentListResponse)
def read_incidents(actor: Actor, settings: Config) -> sc.IncidentListResponse:
    return service.list_incidents(actor, settings)


@operations_router.post("/incidents/reconcile", response_model=sc.ReconcileResponse)
def reconcile_incidents(actor: Actor, settings: Config) -> sc.ReconcileResponse:
    return service.reconcile_for_actor(actor, settings)


@operations_router.post(
    "/incidents/{incident_id}/actions", response_model=sc.IncidentActionResponse
)
def run_incident_action(
    incident_id: uuid.UUID,
    payload: sc.IncidentActionRequest,
    actor: Actor,
    settings: Config,
    operations: Annotated[DepartmentOperationsService, Depends(get_department_operations_service)],
) -> sc.IncidentActionResponse:
    return service.act_on_incident(actor, settings, operations, incident_id, payload)


@operations_router.get("/briefing", response_model=sc.BriefingResponse)
def read_briefing(actor: Actor, settings: Config) -> sc.BriefingResponse:
    return service.get_briefing(actor, settings)


@operations_router.get("/metrics", response_model=sc.MetricsResponse)
def read_metrics(
    actor: Actor, settings: Config, period_days: Annotated[int, Query(ge=1, le=365)] = 30
) -> sc.MetricsResponse:
    return service.get_metrics(actor, settings, period_days)


@operations_router.get("/timeline", response_model=sc.TimelineResponse)
def read_timeline(
    actor: Actor,
    settings: Config,
    grievance: Annotated[str | None, Query(max_length=64, pattern=r"^[A-Za-z0-9-]+$")] = None,
    department_id: uuid.UUID | None = None,
    event_type: Annotated[str | None, Query(max_length=100)] = None,
    category: sc.EventCategory | None = None,
    event_status: Annotated[str | None, Query(alias="status", max_length=60)] = None,
    severity: sc.Severity | None = None,
    correlation_id: Annotated[str | None, Query(max_length=120)] = None,
    workflow_id: Annotated[str | None, Query(max_length=64)] = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    before: Annotated[str | None, Query(max_length=200)] = None,
    after: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> sc.TimelineResponse:
    if before and after:
        raise HTTPException(422, "Use either 'before' or 'after', not both.")
    for value in (date_from, date_to):
        if value is not None and value.tzinfo is None:
            raise HTTPException(422, "Dates must include a time zone.")
    return service.get_timeline(
        actor,
        settings,
        EventFilter(
            department_id=department_id,
            event_type=event_type,
            category=category,
            status=event_status,
            severity=severity,
            correlation_id=correlation_id,
            workflow_id=workflow_id,
            date_from=date_from,
            date_to=date_to,
            before=service.decode_cursor(before),
            after=service.decode_cursor(after),
        ),
        grievance_ref=grievance,
        limit=limit,
    )


@operations_router.get("/grievances/{reference}/execution", response_model=sc.ExecutionResponse)
def read_execution(reference: Reference, actor: Actor, settings: Config) -> sc.ExecutionResponse:
    return service.get_execution(actor, settings, reference)


@operations_router.get("/city", response_model=sc.CityResponse)
def read_city(
    actor: Actor, settings: Config, limit: Annotated[int, Query(ge=1, le=500)] = 300
) -> sc.CityResponse:
    return service.get_city(actor, settings, limit)


@operations_router.get("/costs", response_model=sc.CostResponse)
def read_costs(
    actor: Actor, settings: Config, period_days: Annotated[int, Query(ge=1, le=90)] = 7
) -> sc.CostResponse:
    return service.get_costs(actor, settings, period_days)


@operations_router.get("/controls", response_model=sc.ControlListResponse)
def read_controls(actor: Actor, settings: Config) -> sc.ControlListResponse:
    return controls.list_controls(actor, settings)


@operations_router.post("/controls", response_model=sc.ControlResponse)
def change_control(
    payload: sc.ControlRequest, actor: Actor, settings: Config
) -> sc.ControlResponse:
    scope = resolve_scope(actor, settings)
    return controls.change_control(
        actor, settings, payload, is_platform_admin=scope.is_platform_admin
    )


@operations_router.get("/config-proposals", response_model=sc.ConfigProposalListResponse)
def read_config_proposals(actor: Actor, settings: Config) -> sc.ConfigProposalListResponse:
    return config_proposals.list_proposals(actor, settings)


@operations_router.post("/config-proposals", response_model=sc.ConfigProposal, status_code=201)
def create_config_proposal(
    payload: sc.ConfigProposalRequest, actor: Actor, settings: Config
) -> sc.ConfigProposal:
    return config_proposals.propose(actor, settings, payload)


@operations_router.post(
    "/config-proposals/{proposal_id}/decision", response_model=sc.ConfigProposal
)
def decide_config_proposal(
    proposal_id: uuid.UUID,
    payload: sc.ConfigDecisionRequest,
    actor: Actor,
    settings: Config,
    employees: Annotated[DepartmentAiService, Depends(get_department_ai_service)],
) -> sc.ConfigProposal:
    return config_proposals.decide(actor, settings, employees, proposal_id, payload)


# --- Bounded Manager Agent & V4 Employee Onboarding Endpoints (Platform Admin Only) ---


class _OnboardingProposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(
        default="Manager V4 onboarding proposal refresh from active DB policy snapshot",
        min_length=3,
        max_length=300,
    )
    department_ids: list[str] | None = None
    use_model: bool = False
    replace_manual_edits: bool = False


class _OnboardingEditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_proposal_version: int = Field(ge=1)
    edit_note: str = Field(
        default="Reviewed and edited in Manager drawer.", min_length=3, max_length=240
    )
    draft: dict


class _OnboardingDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approve|reject)$")
    reason: str = Field(min_length=3, max_length=240)
    expected_proposal_version: int | None = Field(default=None, ge=1)
    expected_content_sha256: str | None = Field(default=None, min_length=8, max_length=128)

    def require_approval_fences(self) -> None:
        if self.expected_proposal_version is None or not (self.expected_content_sha256 or "").strip():
            raise HTTPException(
                status_code=422,
                detail=(
                    "DECISION_FENCE_REQUIRED: Both expected_proposal_version and "
                    "expected_content_sha256 are required to approve or reject a proposal."
                ),
            )


class _BatchApproveItemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: uuid.UUID
    expected_proposal_version: int = Field(ge=1)
    expected_content_sha256: str = Field(min_length=8, max_length=128)


class _OnboardingBatchApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[_BatchApproveItemBody] = Field(min_length=1, max_length=50)
    reason: str = Field(min_length=3, max_length=240)


class _RecoverBlockedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(
        default="Recovering cases blocked by V4_EMPLOYEE_NOT_PUBLISHED after publish",
        min_length=3,
        max_length=240,
    )


@operations_router.get("/manager/onboarding/preview")
def manager_onboarding_preview(actor: Actor, settings: Config) -> dict:
    return employee_onboarding.preview_onboarding_from_db(actor, settings)


@operations_router.post("/manager/onboarding/propose", status_code=201)
def manager_onboarding_propose(
    payload: _OnboardingProposeBody, actor: Actor, settings: Config
) -> dict:
    return employee_onboarding.propose_onboarding(
        actor,
        settings,
        reason=payload.reason,
        department_ids=payload.department_ids,
        use_model=payload.use_model,
        replace_manual_edits=payload.replace_manual_edits,
    )


@operations_router.get("/manager/onboarding/proposals")
def manager_onboarding_list(actor: Actor, settings: Config) -> dict:
    return employee_onboarding.list_onboarding_proposals(actor, settings)


@operations_router.get("/manager/onboarding/proposals/{proposal_id}")
def manager_onboarding_detail(
    proposal_id: uuid.UUID, actor: Actor, settings: Config
) -> dict:
    return employee_onboarding.get_onboarding_proposal_detail(actor, settings, proposal_id)


@operations_router.patch("/manager/onboarding/proposals/{proposal_id}")
def manager_onboarding_edit(
    proposal_id: uuid.UUID,
    payload: _OnboardingEditBody,
    actor: Actor,
    settings: Config,
) -> dict:
    from pydantic import ValidationError

    from app.features.department_ai.schemas import DepartmentEmployeeDraftInput

    try:
        draft_obj = DepartmentEmployeeDraftInput.model_validate(payload.draft)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Edited draft failed schema validation.",
                "errors": [
                    {
                        "field": ".".join(str(x) for x in err.get("loc", ())),
                        "code": "SCHEMA_VALIDATION_ERROR",
                        "message": str(err.get("msg", "Invalid value")),
                        "severity": "error",
                    }
                    for err in exc.errors()
                ],
            },
        ) from exc
    return employee_onboarding.update_onboarding_proposal_draft(
        actor,
        settings,
        proposal_id,
        draft_input=draft_obj,
        expected_proposal_version=payload.expected_proposal_version,
        edit_note=payload.edit_note,
    )


@operations_router.post("/manager/onboarding/proposals/{proposal_id}/decision")
def manager_onboarding_decide(
    proposal_id: uuid.UUID,
    payload: _OnboardingDecisionBody,
    actor: Actor,
    settings: Config,
    employees: Annotated[DepartmentAiService, Depends(get_department_ai_service)],
) -> dict:
    payload.require_approval_fences()
    return employee_onboarding.decide_onboarding_proposal(
        actor,
        settings,
        employees,
        proposal_id,
        decision=payload.decision,
        reason=payload.reason,
        expected_proposal_version=payload.expected_proposal_version,
        expected_content_sha256=payload.expected_content_sha256,
    )


@operations_router.post("/manager/onboarding/proposals/approve-batch")
def manager_onboarding_approve_batch(
    payload: _OnboardingBatchApproveBody,
    actor: Actor,
    settings: Config,
    employees: Annotated[DepartmentAiService, Depends(get_department_ai_service)],
) -> dict:
    return employee_onboarding.approve_onboarding_proposals_batch(
        actor,
        settings,
        employees,
        items=[item.model_dump() for item in payload.items],
        reason=payload.reason,
    )


@operations_router.post("/manager/employees/{department_id}/recover-blocked-cases")
def manager_recover_blocked_cases(
    department_id: uuid.UUID,
    payload: _RecoverBlockedBody,
    actor: Actor,
    settings: Config,
    operations: Annotated[DepartmentOperationsService, Depends(get_department_operations_service)],
) -> dict:
    return employee_onboarding.recover_cases_blocked_by_missing_employee(
        actor,
        settings,
        operations,
        department_id,
        reason=payload.reason,
    )


@operations_router.post("/manager/tasks/run")
def manager_run_task(
    payload: manager_agent.ManagerTaskRequest, actor: Actor, settings: Config
) -> dict:
    return manager_agent.run_manager_task(actor, settings, payload)


@operations_router.get("/manager/tasks")
def manager_list_tasks(
    actor: Actor, settings: Config, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> dict:
    return manager_agent.list_manager_tasks_and_diagnoses(actor, settings, limit=limit)


# --- Conversational Bounded Manager Agent Endpoints (Platform Admin Only) ---


class _ChatSessionCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=100)
    selected_department_id: str | None = Field(default=None, max_length=80)


class _ChatContextUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected_department_id: str | None = Field(default=None, max_length=80)


class _ChatMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=4000)
    selected_department_id: str | None = Field(default=None, max_length=80)
    turn_id: uuid.UUID | None = None


@operations_router.get("/manager/chat/tools")
def manager_chat_tools(actor: Actor, settings: Config) -> dict:
    manager_chat._require_platform_admin(actor, settings)
    return {"tools": manager_chat.list_registered_tools_metadata()}


@operations_router.get("/manager/chat/sessions")
def manager_chat_list_sessions(actor: Actor, settings: Config) -> dict:
    return manager_chat.list_chat_sessions(actor, settings)


@operations_router.post("/manager/chat/sessions", status_code=201)
def manager_chat_create_session(
    payload: _ChatSessionCreateBody, actor: Actor, settings: Config
) -> dict:
    return manager_chat.create_chat_session(
        actor,
        settings,
        title=payload.title,
        selected_department_id=payload.selected_department_id,
    )


@operations_router.get("/manager/chat/sessions/{session_id}")
def manager_chat_get_session(
    session_id: uuid.UUID, actor: Actor, settings: Config
) -> dict:
    return manager_chat.get_chat_session_detail(actor, settings, session_id)


@operations_router.patch("/manager/chat/sessions/{session_id}/context")
def manager_chat_update_context(
    session_id: uuid.UUID,
    payload: _ChatContextUpdateBody,
    actor: Actor,
    settings: Config,
) -> dict:
    return manager_chat.update_chat_session_context(
        actor,
        settings,
        session_id,
        selected_department_id=payload.selected_department_id,
    )


@operations_router.post("/manager/chat/sessions/{session_id}/messages")
def manager_chat_send_message(
    session_id: uuid.UUID,
    payload: _ChatMessageBody,
    actor: Actor,
    settings: Config,
) -> dict:
    return manager_chat.send_chat_message(
        actor,
        settings,
        session_id,
        content=payload.content,
        selected_department_id=payload.selected_department_id,
        turn_id=payload.turn_id,
    )


@operations_router.post("/manager/chat/sessions/{session_id}/turns/{turn_id}/cancel")
def manager_chat_cancel_turn(
    session_id: uuid.UUID,
    turn_id: uuid.UUID,
    actor: Actor,
    settings: Config,
) -> dict:
    return manager_chat.cancel_chat_turn(actor, settings, session_id, turn_id)


class _RecoveryDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approve|reject)$")
    reason: str = Field(min_length=3, max_length=240)
    expected_content_sha256: str = Field(min_length=8, max_length=128)


@operations_router.get("/manager/recovery-proposals")
def manager_list_recovery_proposals(actor: Actor, settings: Config) -> dict:
    return manager_workforce.list_recovery_proposals(actor, settings)


@operations_router.post("/manager/recovery-proposals/{proposal_id}/decision")
def manager_decide_recovery_proposal(
    proposal_id: uuid.UUID,
    payload: _RecoveryDecisionBody,
    actor: Actor,
    settings: Config,
    operations: Annotated[DepartmentOperationsService, Depends(get_department_operations_service)],
) -> dict:
    return manager_workforce.decide_recovery_proposal(
        actor,
        settings,
        proposal_id,
        decision=payload.decision,
        reason=payload.reason,
        expected_content_sha256=payload.expected_content_sha256,
        operations=operations,
    )
