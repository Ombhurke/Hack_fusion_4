"""Staff-only routes for the Manager Agent, Execution Explorer and civic city."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.department_ai.dependencies import (
    get_department_ai_service,
    get_department_operations_service,
)
from app.features.department_ai.operations_service import DepartmentOperationsService
from app.features.department_ai.service import DepartmentAiService
from app.features.operations_intelligence import config_proposals, controls, service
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
