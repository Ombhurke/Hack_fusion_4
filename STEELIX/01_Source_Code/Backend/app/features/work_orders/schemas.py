"""Pydantic v2 DTOs for Group 4 Work Orders & Contractor Management."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

WorkOrderStatus = Literal[
    "DRAFT",
    "READY_FOR_ASSIGNMENT",
    "ASSIGNED",
    "AWAITING_CONFIRMATION",
    "ACCEPTED",
    "REJECTED",
    "IN_PROGRESS",
    "ON_HOLD",
    "COMPLETION_SUBMITTED",
    "COMPLETED",
    "OVERDUE",
    "CANCELLED",
    "REASSIGNED",
]

WorkOrderPriority = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]

ContractorAvailabilityStatus = Literal["AVAILABLE", "BUSY", "ON_LEAVE", "UNAVAILABLE"]

ContractorVerificationStatus = Literal["UNVERIFIED", "PENDING", "VERIFIED", "REJECTED"]

WorkOrderDomainEventType = Literal[
    "contractor.assignment.created",
    "contractor.assignment.updated",
    "contractor.acknowledgement.requested",
    "contractor.acknowledgement.received",
    "contractor.assignment.accepted",
    "contractor.assignment.declined",
    "contractor.assignment.timeout",
]


class DirectoryDepartmentOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: uuid.UUID
    department_name: str
    service_scope: str = ""


class DirectoryJurisdictionOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction_id: uuid.UUID
    name: str
    jurisdiction_code: str = ""
    jurisdiction_level: str = ""


class DirectoryCategoryOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: str
    category_name: str
    subcategory: str = ""
    department_id: uuid.UUID


class ContractorDirectoryRecord(BaseModel):
    """Centralized contractor/worker entry with computed real workload & eligibility."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    department_id: uuid.UUID
    department_name: str
    jurisdiction_id: uuid.UUID | None = None
    jurisdiction_label: str | None = None
    zone_or_ward: str | None = None
    full_name: str
    organization_name: str | None = None
    email: str | None = None
    email_valid: bool = False
    whatsapp_phone: str | None = None
    whatsapp_phone_valid: bool = False
    designation: str | None = None
    field_team: str | None = None
    responsibilities: str | None = None
    skills: list[str] = Field(default_factory=list)
    service_categories: list[str] = Field(default_factory=list)
    service_areas: list[str] = Field(default_factory=list)
    base_latitude: float | None = None
    base_longitude: float | None = None
    service_radius_km: float | None = None
    verification_status: ContractorVerificationStatus = "VERIFIED"
    availability_status: ContractorAvailabilityStatus = "AVAILABLE"
    max_concurrent_work_orders: int = 5
    is_active: bool = True
    notes: str = ""
    # Live database-computed workload & assignment state
    active_work_orders_count: int = 0
    active_assignments_count: int = 0
    scheduled_visits_count: int = 0
    current_assignment_statuses: list[str] = Field(default_factory=list)
    capacity_utilization_pct: float = 0.0
    is_over_capacity: bool = False
    is_eligible_for_assignment: bool = True
    eligibility_blockers: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ContractorDirectoryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contractors: list[ContractorDirectoryRecord] = Field(default_factory=list)
    departments: list[DirectoryDepartmentOption] = Field(default_factory=list)
    jurisdictions: list[DirectoryJurisdictionOption] = Field(default_factory=list)
    categories: list[DirectoryCategoryOption] = Field(default_factory=list)


class CreateContractorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: uuid.UUID
    full_name: str = Field(..., min_length=2, max_length=140)
    organization_name: str | None = Field(default=None, max_length=160)
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    designation: str | None = Field(default=None, max_length=120)
    field_team: str | None = Field(default=None, max_length=120)
    jurisdiction_id: uuid.UUID | None = None
    jurisdiction_label: str | None = Field(default=None, max_length=120)
    zone_or_ward: str | None = Field(default=None, max_length=120)
    skills: list[str] = Field(default_factory=list)
    service_categories: list[str] = Field(default_factory=list)
    service_areas: list[str] = Field(default_factory=list)
    base_latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    base_longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    service_radius_km: float | None = Field(default=None, gt=0.0, le=500.0)
    verification_status: ContractorVerificationStatus = "VERIFIED"
    availability_status: ContractorAvailabilityStatus = "AVAILABLE"
    max_concurrent_work_orders: int = Field(default=5, ge=1, le=100)
    notes: str = Field(default="", max_length=1000)
    is_active: bool = True


class UpdateContractorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=140)
    organization_name: str | None = Field(default=None, max_length=160)
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    designation: str | None = Field(default=None, max_length=120)
    field_team: str | None = Field(default=None, max_length=120)
    jurisdiction_id: uuid.UUID | None = None
    jurisdiction_label: str | None = Field(default=None, max_length=120)
    zone_or_ward: str | None = Field(default=None, max_length=120)
    skills: list[str] | None = None
    service_categories: list[str] | None = None
    service_areas: list[str] | None = None
    base_latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    base_longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    service_radius_km: float | None = Field(default=None, gt=0.0, le=500.0)
    verification_status: ContractorVerificationStatus | None = None
    availability_status: ContractorAvailabilityStatus | None = None
    max_concurrent_work_orders: int | None = Field(default=None, ge=1, le=100)
    notes: str | None = Field(default=None, max_length=1000)


class ToggleContractorStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool
    reason: str = Field(default="", max_length=300)


class ContractorSuitabilityItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contractor: ContractorDirectoryRecord
    suitability_score: int
    eligible: bool
    schedule_conflict: bool = False
    match_reasons: list[str] = Field(default_factory=list)
    blocking_reasons: list[str] = Field(default_factory=list)
    reliability_score: float | None = None


class WorkOrderHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    work_order_id: uuid.UUID
    grievance_id: uuid.UUID
    event_type: str
    from_status: str | None = None
    to_status: str | None = None
    previous_contractor_id: uuid.UUID | None = None
    previous_contractor_name: str | None = None
    new_contractor_id: uuid.UUID | None = None
    new_contractor_name: str | None = None
    actor_user_id: uuid.UUID | None = None
    actor_role: str
    reason: str = ""
    created_at: datetime


class WorkOrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    work_order_number: str
    grievance_id: uuid.UUID
    tracking_ref: str
    grievance_status: str
    department_id: uuid.UUID
    department_name: str
    jurisdiction_id: uuid.UUID | None = None
    jurisdiction_name: str | None = None
    contractor_contact_id: uuid.UUID | None = None
    contractor_name: str | None = None
    contractor_field_team: str | None = None
    field_visit_schedule_id: uuid.UUID | None = None
    contractor_assignment_id: uuid.UUID | None = None
    contractor_assignment_status: str | None = None
    status: WorkOrderStatus
    priority: WorkOrderPriority
    title: str
    issue_description: str
    location_label: str
    service_category: str | None = None
    required_skills: list[str] = Field(default_factory=list)
    work_instructions: str
    visit_date: date | None = None
    visit_window_start: time | None = None
    visit_window_end: time | None = None
    confirmation_deadline: datetime | None = None
    resolution_deadline: datetime | None = None
    is_overdue: bool = False
    accepted_at: datetime | None = None
    started_at: datetime | None = None
    completion_submitted_at: datetime | None = None
    completed_at: datetime | None = None
    cancelled_at: datetime | None = None
    reassigned_from_id: uuid.UUID | None = None
    reassignment_reason: str | None = None
    cancellation_reason: str | None = None
    correlation_id: str | None = None
    allowed_next_statuses: list[WorkOrderStatus] = Field(default_factory=list)
    history: list[WorkOrderHistoryItem] = Field(default_factory=list)
    version: int = 1
    created_at: datetime
    updated_at: datetime


class EligibleGrievanceForWorkOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: uuid.UUID
    tracking_ref: str
    title: str
    status: str
    priority: WorkOrderPriority
    department_id: uuid.UUID
    department_name: str
    category_id: str | None = None
    category_name: str | None = None
    location_label: str = ""
    sla_resolution_due_at: datetime | None = None
    has_active_work_order: bool = False


class WorkOrderSummaryKPIs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_work_orders: int = 0
    draft_or_ready: int = 0
    assigned_or_awaiting: int = 0
    accepted_or_in_progress: int = 0
    completion_submitted: int = 0
    completed: int = 0
    overdue: int = 0
    rejected_or_reassigned: int = 0
    active_contractors: int = 0


class V4ActiveWorkOrderSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    task_id: str
    case_id: str
    tracking_ref: str | None = None
    title: str
    department_id: uuid.UUID | None = None
    department_name: str | None = None
    priority: WorkOrderPriority | None = None
    status: str
    responsible_label: str | None = None
    task_revision: int = 1
    due_at: datetime | None = None
    is_overdue: bool = False
    updated_at: datetime | None = None


class WorkOrderWorkspaceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kpis: WorkOrderSummaryKPIs
    work_orders: list[WorkOrderItem] = Field(default_factory=list)
    v4_tasks: list[V4ActiveWorkOrderSummary] = Field(default_factory=list)
    eligible_grievances: list[EligibleGrievanceForWorkOrder] = Field(default_factory=list)
    contractors: list[ContractorDirectoryRecord] = Field(default_factory=list)


class CreateWorkOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_ref_or_id: str = Field(..., min_length=3, max_length=120)
    work_instructions: str = Field(..., min_length=5, max_length=2000)
    required_skills: list[str] = Field(default_factory=list)
    initial_status: Literal["DRAFT", "READY_FOR_ASSIGNMENT"] = "READY_FOR_ASSIGNMENT"
    contractor_contact_id: uuid.UUID | None = None
    visit_date: date | None = None
    visit_window_start: time | None = None
    visit_window_end: time | None = None
    confirmation_deadline: datetime | None = None
    resolution_deadline: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=120)
    correlation_id: str | None = Field(default=None, max_length=120)


class AssignWorkOrderContractorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contractor_contact_id: uuid.UUID
    visit_date: date
    visit_window_start: time
    visit_window_end: time
    resolution_deadline: datetime
    confirmation_deadline: datetime | None = None
    work_instructions: str | None = Field(default=None, min_length=5, max_length=2000)
    await_confirmation: bool = True
    waiver_policy_authorized: bool = False
    waiver_reason: str | None = Field(default=None, max_length=400)
    note: str = Field(default="", max_length=400)
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=120)
    correlation_id: str | None = Field(default=None, max_length=120)


class TransitionWorkOrderStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_status: WorkOrderStatus
    reason: str = Field(default="", max_length=600)
    expected_version: int | None = Field(default=None, ge=1)
    correlation_id: str | None = Field(default=None, max_length=120)


class ReassignWorkOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_contractor_contact_id: uuid.UUID
    reason: str = Field(..., min_length=5, max_length=600)
    visit_date: date | None = None
    visit_window_start: time | None = None
    visit_window_end: time | None = None
    confirmation_deadline: datetime | None = None
    resolution_deadline: datetime | None = None
    work_instructions: str | None = Field(default=None, min_length=5, max_length=2000)
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=120)
    correlation_id: str | None = Field(default=None, max_length=120)


class ContractorPerformanceItem(BaseModel):
    """Strict DB-computed contractor KPIs; NULL when insufficient historical outcomes."""

    model_config = ConfigDict(extra="forbid")

    contractor_id: uuid.UUID
    contractor_name: str
    department_id: uuid.UUID
    department_name: str
    field_team: str | None = None
    is_active: bool
    availability_status: ContractorAvailabilityStatus
    total_assigned: int = 0
    accepted_count: int = 0
    rejected_count: int = 0
    completed_count: int = 0
    overdue_count: int = 0
    reassigned_count: int = 0
    average_resolution_hours: float | None = None
    on_time_completion_rate_pct: float | None = None
    reassignment_frequency_pct: float | None = None
    reliability_score: float | None = None
    data_status: Literal["SUFFICIENT_DATA", "INSUFFICIENT_HISTORY"] = "INSUFFICIENT_HISTORY"


class ContractorPerformanceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ContractorPerformanceItem] = Field(default_factory=list)
    generated_at: datetime


class ContractorAssignmentHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_order_id: uuid.UUID
    work_order_number: str
    grievance_id: uuid.UUID
    tracking_ref: str
    title: str
    status: str
    priority: str
    visit_date: date | None = None
    resolution_deadline: datetime | None = None
    accepted_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


class ContractorDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contractor: ContractorDirectoryRecord
    performance: ContractorPerformanceItem | None = None
    recent_work_orders: list[ContractorAssignmentHistoryItem] = Field(default_factory=list)


class ContractorDiscoveryFactor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    factor: Literal[
        "verification_and_active",
        "department_scope",
        "skill_category",
        "service_area",
        "distance",
        "availability_and_schedule",
        "workload_capacity",
        "performance_history",
    ]
    status: Literal["MATCHED", "MISMATCH", "BLOCKED", "UNAVAILABLE_DATA", "ADVISORY"]
    detail: str


class ContractorDiscoveryCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contractor: ContractorDirectoryRecord
    eligible: bool
    eligibility_result: Literal["ELIGIBLE", "INELIGIBLE"]
    suitability_score: int
    distance_km: float | None = None
    distance_status: Literal["COMPUTED", "UNAVAILABLE"] = "UNAVAILABLE"
    skill_match: Literal["MATCHED", "MISMATCH", "UNSPECIFIED"] = "UNSPECIFIED"
    service_area_match: Literal["MATCHED", "OUT_OF_AREA", "UNAVAILABLE_DATA"] = "UNAVAILABLE_DATA"
    availability_match: Literal["AVAILABLE", "BUSY", "UNAVAILABLE", "SCHEDULE_CONFLICT"] = (
        "AVAILABLE"
    )
    workload_summary: str
    schedule_conflict: bool = False
    reliability_score: float | None = None
    matching_explanation: list[str] = Field(default_factory=list)
    blocking_reasons: list[str] = Field(default_factory=list)
    unavailable_fields: list[str] = Field(default_factory=list)
    factors: list[ContractorDiscoveryFactor] = Field(default_factory=list)


class ContractorDiscoveryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: uuid.UUID
    tracking_ref: str
    department_id: uuid.UUID
    department_name: str
    jurisdiction_id: uuid.UUID | None = None
    jurisdiction_name: str | None = None
    location_label: str = ""
    required_service_category: str | None = None
    required_skills: list[str] = Field(default_factory=list)
    location_available: bool = False
    grievance_latitude: float | None = None
    grievance_longitude: float | None = None
    location_source: str | None = None
    location_accuracy_metres: float | None = None
    location_unavailable_reason: str | None = None
    total_evaluated: int = 0
    eligible_count: int = 0
    recommended_contractor_id: uuid.UUID | None = None
    advisory_notice: str = (
        "Intelligence is not Authority: discovery ranking is advisory only; "
        "authorized officer selection and confirmation are required."
    )
    discovery_log_id: uuid.UUID | None = None
    unavailable_fields: list[str] = Field(default_factory=list)
    candidates: list[ContractorDiscoveryCandidate] = Field(default_factory=list)
    evaluated_at: datetime


class WorkOrderDomainEventItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    event_type: WorkOrderDomainEventType
    work_order_id: uuid.UUID | None = None
    work_order_number: str | None = None
    assignment_id: uuid.UUID | None = None
    grievance_id: uuid.UUID
    department_id: uuid.UUID
    contractor_contact_id: uuid.UUID | None = None
    correlation_id: str
    idempotency_key: str | None = None
    delivery_status: str | None = None
    contractor_response: str | None = None
    payload: dict[str, object] = Field(default_factory=dict)
    occurred_at: datetime


class WorkOrderEventsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[WorkOrderDomainEventItem] = Field(default_factory=list)


class RecordContractorAcknowledgementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["ACCEPTED", "DECLINED"]
    channel: Literal["PORTAL", "EMAIL", "WHATSAPP", "PHONE_CALL", "OFFICER_RECORDED"] = "PORTAL"
    note: str = Field(default="", max_length=500)
    correlation_id: str | None = Field(default=None, max_length=120)
