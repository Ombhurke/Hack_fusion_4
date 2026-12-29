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
    "COMPLETION_SUBMITTED",
    "COMPLETED",
    "OVERDUE",
    "CANCELLED",
    "REASSIGNED",
]

WorkOrderPriority = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]

ContractorAvailabilityStatus = Literal["AVAILABLE", "BUSY", "ON_LEAVE", "UNAVAILABLE"]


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
    email: str | None = None
    email_valid: bool = False
    whatsapp_phone: str | None = None
    whatsapp_phone_valid: bool = False
    designation: str | None = None
    field_team: str | None = None
    responsibilities: str | None = None
    skills: list[str] = Field(default_factory=list)
    service_categories: list[str] = Field(default_factory=list)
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
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    designation: str | None = Field(default=None, max_length=120)
    field_team: str | None = Field(default=None, max_length=120)
    jurisdiction_id: uuid.UUID | None = None
    jurisdiction_label: str | None = Field(default=None, max_length=120)
    zone_or_ward: str | None = Field(default=None, max_length=120)
    skills: list[str] = Field(default_factory=list)
    service_categories: list[str] = Field(default_factory=list)
    availability_status: ContractorAvailabilityStatus = "AVAILABLE"
    max_concurrent_work_orders: int = Field(default=5, ge=1, le=100)
    notes: str = Field(default="", max_length=1000)
    is_active: bool = True


class UpdateContractorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=140)
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    designation: str | None = Field(default=None, max_length=120)
    field_team: str | None = Field(default=None, max_length=120)
    jurisdiction_id: uuid.UUID | None = None
    jurisdiction_label: str | None = Field(default=None, max_length=120)
    zone_or_ward: str | None = Field(default=None, max_length=120)
    skills: list[str] | None = None
    service_categories: list[str] | None = None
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


class WorkOrderWorkspaceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kpis: WorkOrderSummaryKPIs
    work_orders: list[WorkOrderItem] = Field(default_factory=list)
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
    note: str = Field(default="", max_length=400)


class TransitionWorkOrderStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_status: WorkOrderStatus
    reason: str = Field(default="", max_length=600)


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
