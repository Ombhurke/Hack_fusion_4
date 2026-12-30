"""Pydantic schemas for O1 Officer Dashboard Foundation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

StaffRole = Literal["officer", "admin"]


class StaffScopeItem(BaseModel):
    """Active department and optional jurisdiction assignment for a staff member."""

    assignment_id: uuid.UUID
    role: StaffRole
    department_id: uuid.UUID | None
    department_code: str | None
    department_name: str | None
    jurisdiction_id: uuid.UUID | None
    jurisdiction_name: str | None
    is_active: bool


class OfficerContextResponse(BaseModel):
    """Authenticated staff workspace context and workload counters."""

    user_id: uuid.UUID
    display_name: str | None
    email: str | None
    primary_role: StaffRole
    assignments: list[StaffScopeItem]
    assigned_open_count: int
    assigned_overdue_count: int


class OfficerCaseSummary(BaseModel):
    """Safe assigned grievance card item without citizen PII."""

    id: uuid.UUID
    tracking_ref: str
    title: str
    canonical_status: str
    status_label: str
    priority: str
    category_name: str
    department_id: uuid.UUID | None
    department_name: str | None
    jurisdiction_id: uuid.UUID | None
    taluka_name: str | None
    locality: str
    is_sensitive: bool
    identity_hiding: bool
    sla_due_at: datetime | None
    critical_ack_due_at: datetime | None
    updated_at: datetime


class OfficerAssignedCasesResponse(BaseModel):
    """Paginated list of cases assigned to the current officer."""

    items: list[OfficerCaseSummary]
    total: int
    limit: int
    offset: int


class OfficerPrivateDetailsProjection(BaseModel):
    """Restricted fields returned only to the assigned officer when permitted."""

    raw_complaint_text: str | None
    reporter_display_name: str | None
    reporter_contact_hint: str | None


class OfficerGrievanceDetailResponse(BaseModel):
    """Detail projection for officer/admin case review."""

    id: uuid.UUID
    tracking_ref: str
    title: str
    description: str
    canonical_status: str
    status_label: str
    priority: str
    version: int
    category_id: str
    category_name: str
    subcategory: str | None
    department_id: uuid.UUID | None
    department_name: str | None
    jurisdiction_id: uuid.UUID | None
    taluka_name: str | None
    locality: str
    assigned_officer_id: uuid.UUID | None
    is_sensitive: bool
    identity_hiding: bool
    sla_due_at: datetime | None
    critical_ack_due_at: datetime | None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
    incident_date: str | None = None
    incident_duration: str | None = None
    reference_number: str | None = None
    desired_outcome: str | None = None
    private_details: OfficerPrivateDetailsProjection | None = None
    # D3 operational enrichment (nullable; never fabricated when upstream D1 data is absent)
    sla_risk_level: str | None = None
    sla_risk_basis: str | None = None
    sla_risk_explanation: str | None = None
    policy_outcome: str | None = None
    policy_rule_code: str | None = None
    policy_review_reason: str | None = None
    accountable_queue: str | None = None
    has_active_dispute: bool | None = None
    ai_confidence: float | None = None
    ai_sentiment: str | None = None
    ai_summary: str | None = None
    related_grievances: list[RelatedGrievanceLinkItem] = []


class RelatedGrievanceLinkItem(BaseModel):
    """Summary of a verified linked or historically related grievance."""

    grievance_id: uuid.UUID
    tracking_ref: str
    title: str
    canonical_status: str
    priority: str | None = None
    link_reason: str
    updated_at: datetime | None = None


class CommandCenterMetrics(BaseModel):
    """Exact SQL-backed Command Center metrics scoped to logged-in officer."""

    total_assigned: int = 0
    total_in_scope: int = 0
    newly_received: int = 0
    pending_review: int = 0
    high_priority: int = 0
    critical_public_safety: int = 0
    in_progress: int = 0
    overdue: int = 0
    resolved: int = 0
    awaiting_verification: int = 0


class CommandCenterDepartmentWorkloadItem(BaseModel):
    """Scoped per-department workload breakdown."""

    department_id: uuid.UUID
    department_name: str
    total_count: int = 0
    active_count: int = 0
    overdue_count: int = 0
    critical_high_count: int = 0
    unassigned_count: int = 0
    resolved_count: int = 0


class CommandCenterSlaOverview(BaseModel):
    """Scoped operational SLA compliance summary."""

    on_track: int = 0
    due_soon_24h: int = 0
    overdue: int = 0
    critical_ack_overdue: int = 0
    no_sla: int = 0
    escalations_open: int = 0
    on_track_pct: float | None = None


class CommandCenterPriorityItem(BaseModel):
    """Priority tier count for chart & breakdown rendering."""

    priority: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "UNSPECIFIED"]
    total_count: int = 0
    active_count: int = 0


class CommandCenterRecentActivityItem(BaseModel):
    """Recent status transition or audit event across scoped grievances."""

    event_id: uuid.UUID
    grievance_id: uuid.UUID
    tracking_ref: str
    title: str
    event_type: str
    actor_kind: str
    summary: str
    occurred_at: datetime


class CommandCenterPendingActionItem(BaseModel):
    """High-attention case requiring officer action."""

    action_id: str
    grievance_id: uuid.UUID
    tracking_ref: str
    title: str
    department_name: str | None = None
    priority: str | None = None
    canonical_status: str
    action_kind: Literal[
        "CRITICAL_SAFETY",
        "OVERDUE_SLA",
        "AWAITING_VERIFICATION",
        "PENDING_REVIEW",
        "UNASSIGNED",
        "SLA_DUE_SOON",
    ]
    action_label: str
    due_at: datetime | None = None
    hours_delta: float | None = None


class OfficerCommandCenterResponse(BaseModel):
    """Group 2 Officer Command Center overview strictly scoped to staff authorization."""

    actor_user_id: uuid.UUID
    actor_display_name: str | None = None
    primary_role: StaffRole
    selected_department_id: uuid.UUID | None = None
    permitted_departments: list[StaffScopeItem]
    metrics: CommandCenterMetrics
    department_workload: list[CommandCenterDepartmentWorkloadItem]
    sla_overview: CommandCenterSlaOverview
    priority_distribution: list[CommandCenterPriorityItem]
    recent_activity: list[CommandCenterRecentActivityItem]
    pending_actions: list[CommandCenterPendingActionItem]
    generated_at: datetime


class RejectGrievanceRequest(BaseModel):
    """Authorized request to reject an invalid grievance with mandatory rationale."""

    reason: str = Field(..., min_length=10, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)


class ForwardDepartmentRequest(BaseModel):
    """Authorized request to forward/re-route grievance to another department."""

    target_department_id: uuid.UUID
    target_category_id: str | None = Field(default=None, max_length=64)
    target_jurisdiction_id: uuid.UUID | None = None
    reason: str = Field(..., min_length=5, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)


class OfficerDecisionResult(BaseModel):
    """Audited result of officer reject or forward-department review action."""

    grievance_id: uuid.UUID
    tracking_ref: str
    action: Literal["REJECTED_INVALID", "FORWARDED_DEPARTMENT"]
    canonical_status: str
    status_label: str
    department_id: uuid.UUID | None = None
    department_name: str | None = None
    category_id: str
    version: int
    audit_event_id: uuid.UUID | None = None
    updated_at: datetime


