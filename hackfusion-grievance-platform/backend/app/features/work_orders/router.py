"""API routes for Group 4 Work Orders & Centralized Contractor Directory."""

from __future__ import annotations

import uuid
from datetime import date, time

from fastapi import APIRouter, Depends, Query, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.work_orders import service
from app.features.work_orders.schemas import (
    AssignWorkOrderContractorRequest,
    ContractorDetailResponse,
    ContractorDirectoryRecord,
    ContractorDirectoryResponse,
    ContractorDiscoveryResponse,
    ContractorPerformanceResponse,
    ContractorSuitabilityItem,
    CreateContractorRequest,
    CreateWorkOrderRequest,
    ReassignWorkOrderRequest,
    RecordContractorAcknowledgementRequest,
    ToggleContractorStatusRequest,
    TransitionWorkOrderStatusRequest,
    UpdateContractorRequest,
    WorkOrderEventsResponse,
    WorkOrderItem,
    WorkOrderWorkspaceResponse,
)

router = APIRouter(tags=["work-orders"])


# === Centralized Contractor & Worker Directory ===


@router.get("/officer/contractors", response_model=ContractorDirectoryResponse)
def list_contractors_route(
    department_id: uuid.UUID | None = Query(default=None),
    include_inactive: bool = Query(default=True),
    availability: str | None = Query(default=None),
    skill: str | None = Query(default=None),
    search: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorDirectoryResponse:
    return service.list_contractor_directory(
        actor,
        settings,
        department_id=department_id,
        include_inactive=include_inactive,
        availability=availability,
        skill=skill,
        search=search,
    )


@router.post(
    "/officer/contractors",
    response_model=ContractorDirectoryRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_contractor_route(
    payload: CreateContractorRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorDirectoryRecord:
    return service.create_contractor(actor, payload, settings)


@router.patch("/officer/contractors/{contractor_id}", response_model=ContractorDirectoryRecord)
def update_contractor_route(
    contractor_id: uuid.UUID,
    payload: UpdateContractorRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorDirectoryRecord:
    return service.update_contractor(actor, contractor_id, payload, settings)


@router.post(
    "/officer/contractors/{contractor_id}/status",
    response_model=ContractorDirectoryRecord,
)
def toggle_contractor_status_route(
    contractor_id: uuid.UUID,
    payload: ToggleContractorStatusRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorDirectoryRecord:
    return service.toggle_contractor_status(actor, contractor_id, payload, settings)


@router.get("/officer/contractors/performance", response_model=ContractorPerformanceResponse)
def contractor_performance_route(
    department_id: uuid.UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorPerformanceResponse:
    return service.get_contractor_performance_metrics(actor, settings, department_id=department_id)


@router.get("/officer/contractors/{contractor_id}", response_model=ContractorDetailResponse)
def contractor_detail_route(
    contractor_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorDetailResponse:
    return service.get_contractor_detail(actor, contractor_id, settings)


# === Structured Work Orders & Lifecycle ===


@router.get("/officer/work-orders", response_model=WorkOrderWorkspaceResponse)
def list_work_orders_route(
    department_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    priority: str | None = Query(default=None),
    overdue_only: bool = Query(default=False),
    search: str | None = Query(default=None),
    grievance_ref_or_id: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderWorkspaceResponse:
    return service.get_work_orders_workspace(
        actor,
        settings,
        department_id=department_id,
        status_filter=status_filter,
        priority=priority,
        overdue_only=overdue_only,
        search=search,
        grievance_ref_or_id=grievance_ref_or_id,
    )


@router.get("/officer/work-orders/candidates", response_model=list[ContractorSuitabilityItem])
def suitable_contractors_route(
    department_id: uuid.UUID = Query(...),
    grievance_ref_or_id: str | None = Query(default=None),
    visit_date: date | None = Query(default=None),
    visit_window_start: time | None = Query(default=None),
    visit_window_end: time | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[ContractorSuitabilityItem]:
    return service.get_suitable_contractors(
        actor,
        settings,
        department_id=department_id,
        grievance_ref_or_id=grievance_ref_or_id,
        visit_date=visit_date,
        visit_window_start=visit_window_start,
        visit_window_end=visit_window_end,
    )


@router.get("/officer/work-orders/discover", response_model=ContractorDiscoveryResponse)
def discover_contractors_route(
    grievance_ref_or_id: str = Query(..., min_length=3),
    department_id: uuid.UUID | None = Query(default=None),
    required_skills: list[str] | None = Query(default=None),
    service_category: str | None = Query(default=None),
    visit_date: date | None = Query(default=None),
    visit_window_start: time | None = Query(default=None),
    visit_window_end: time | None = Query(default=None),
    max_distance_km: float | None = Query(default=None, gt=0.0, le=500.0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorDiscoveryResponse:
    return service.discover_contractors_for_work_order(
        actor,
        settings,
        grievance_ref_or_id=grievance_ref_or_id,
        department_id=department_id,
        required_skills=required_skills,
        service_category=service_category,
        visit_date=visit_date,
        visit_window_start=visit_window_start,
        visit_window_end=visit_window_end,
        max_distance_km=max_distance_km,
    )


@router.get("/officer/work-order-events", response_model=WorkOrderEventsResponse)
def list_work_order_events_route(
    work_order_id: uuid.UUID | None = Query(default=None),
    grievance_ref_or_id: str | None = Query(default=None),
    correlation_id: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderEventsResponse:
    return service.list_work_order_events(
        actor,
        settings,
        work_order_id=work_order_id,
        grievance_ref_or_id=grievance_ref_or_id,
        correlation_id=correlation_id,
        event_type=event_type,
    )


@router.post(
    "/officer/work-orders",
    response_model=WorkOrderItem,
    status_code=status.HTTP_201_CREATED,
)
def create_work_order_route(
    payload: CreateWorkOrderRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderItem:
    return service.create_work_order(actor, payload, settings)


@router.get("/officer/work-orders/{work_order_id}", response_model=WorkOrderItem)
def get_work_order_detail_route(
    work_order_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderItem:
    return service.get_work_order_detail(actor, work_order_id, settings)


@router.post("/officer/work-orders/{work_order_id}/assign", response_model=WorkOrderItem)
def assign_work_order_route(
    work_order_id: uuid.UUID,
    payload: AssignWorkOrderContractorRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderItem:
    return service.assign_contractor_to_work_order(actor, work_order_id, payload, settings)


@router.post("/officer/work-orders/{work_order_id}/transition", response_model=WorkOrderItem)
def transition_work_order_route(
    work_order_id: uuid.UUID,
    payload: TransitionWorkOrderStatusRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderItem:
    return service.transition_work_order_status(actor, work_order_id, payload, settings)


@router.post("/officer/work-orders/{work_order_id}/reassign", response_model=WorkOrderItem)
def reassign_work_order_route(
    work_order_id: uuid.UUID,
    payload: ReassignWorkOrderRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderItem:
    return service.reassign_work_order(actor, work_order_id, payload, settings)


@router.post(
    "/officer/work-orders/{work_order_id}/acknowledgement",
    response_model=WorkOrderItem,
)
def record_acknowledgement_route(
    work_order_id: uuid.UUID,
    payload: RecordContractorAcknowledgementRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderItem:
    return service.record_contractor_acknowledgement(actor, work_order_id, payload, settings)


@router.get("/officer/work-orders/{work_order_id}/events", response_model=WorkOrderEventsResponse)
def work_order_events_detail_route(
    work_order_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkOrderEventsResponse:
    return service.list_work_order_events(actor, settings, work_order_id=work_order_id)
