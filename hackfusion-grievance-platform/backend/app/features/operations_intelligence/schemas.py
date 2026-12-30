"""Contracts for operational incidents, timeline, metrics and the city read model."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.department_ai.integration_bridge import SharedDomainEvent

IncidentCategory = Literal[
    "STALLED_WORKFLOW",
    "EMPLOYEE_UNAVAILABLE",
    "REPEATED_EXECUTION_FAILURE",
    "PROVIDER_UNAVAILABLE",
    "CONTRACTOR_RESPONSE_TIMEOUT",
    "WORK_ORDER_OVERDUE",
    "EVIDENCE_MISSING",
    "VERIFICATION_DELAYED",
    "APPROVAL_OVERDUE",
    "REPEATED_ASSIGNMENT_FAILURE",
    "EVENT_SYNC_FAILURE",
    "INCONSISTENT_PROJECTION",
    "MAILBOX_UNAVAILABLE",
    "MEDIA_PROCESSING_FAILED",
    "CALL_OUTCOME_UNCERTAIN",
    "CHANNEL_CREDENTIAL_FAILURE",
    "MESSAGE_NOT_DELIVERED",
]
Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
IncidentStatus = Literal["OPEN", "ACKNOWLEDGED", "RECOVERY_REQUESTED", "ESCALATED", "RESOLVED"]
SyncStatus = Literal["live", "delayed", "stale", "unavailable", "failed"]
RecoveryOperation = Literal["RETRY_JOB", "STOP_JOB", "PAUSE_CHANNEL", "LOWER_CONCURRENCY"]
OperationName = Literal[
    "ACKNOWLEDGE",
    "RETRY_JOB",
    "STOP_JOB",
    "PAUSE_CHANNEL",
    "LOWER_CONCURRENCY",
    "ESCALATE",
    "RESOLVE",
]
ControlTarget = Literal["EMAIL", "WHATSAPP", "VOICE", "AI_JOBS"]
EventCategory = Literal[
    "grievance",
    "ai_execution",
    "tool",
    "contractor",
    "work_order",
    "communication",
    "evidence",
    "approval",
    "community",
    "incident",
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceFact(_Model):
    label: str
    value: str


class IncidentHistoryEntry(_Model):
    sequence: int
    event_type: str
    occurred_at: datetime
    actor_kind: str
    status: IncidentStatus
    note: str | None = None
    operation: str | None = None
    outcome: str | None = None
    audit_reference: str | None = None


class Incident(_Model):
    incident_id: uuid.UUID
    dedup_key: str
    category: IncidentCategory
    severity: Severity
    status: IncidentStatus
    title: str
    grievance_id: str | None = None
    tracking_ref: str | None = None
    department_id: str | None = None
    department_name: str | None = None
    workflow_id: str | None = None
    work_order_id: str | None = None
    source_table: str
    source_record_id: str
    source_event: str
    detected_at: datetime
    last_successful_activity_at: datetime | None = None
    evidence: list[EvidenceFact] = Field(default_factory=list)
    recommended_action: str
    authority_level: Literal[1, 2, 3]
    recovery_operation: RecoveryOperation | None = None
    recovery_target_id: str | None = None
    condition_active: bool = True
    escalation_level: int = Field(default=0, description="0 when not escalated, 2 is the highest.")
    review_due_at: datetime | None = None
    assigned_reviewer_role: str | None = None
    human_intervention_required: bool = Field(
        default=False, description="The highest review level passed its deadline or has nobody."
    )
    recorded: bool = Field(description="False when detected now but not yet written to the ledger.")
    history: list[IncidentHistoryEntry] = Field(default_factory=list)


class IncidentListResponse(_Model):
    generated_at: datetime
    total: int
    items: list[Incident]
    unavailable_sources: list[str] = Field(default_factory=list)
    scope_truncated: bool = False


class ReconcileResponse(_Model):
    generated_at: datetime
    detected: int
    updated: int
    reopened: int
    resolved: int
    unchanged: int
    auto_resolution_skipped: bool = Field(
        description="True when a source was unreadable, so cleared faults could not be confirmed."
    )


class IncidentActionRequest(_Model):
    operation: OperationName
    reason: str = Field(min_length=3, max_length=240)
    minutes: int = Field(default=60, ge=15, le=240, description="For a pause or lower concurrency.")


class ControlRequest(_Model):
    operation: Literal["PAUSE_CHANNEL", "LOWER_CONCURRENCY", "LIFT"]
    target: ControlTarget
    reason: str = Field(min_length=3, max_length=240)
    minutes: int = Field(default=60, ge=15, le=240)
    concurrency_limit: int | None = Field(default=None, ge=1, le=32)


class ActiveControl(_Model):
    target: ControlTarget
    operation: Literal["PAUSE_CHANNEL", "LOWER_CONCURRENCY"]
    concurrency_limit: int | None = None
    started_at: datetime
    expires_at: datetime
    reason: str
    audit_reference: str | None = None


class ControlListResponse(_Model):
    generated_at: datetime
    items: list[ActiveControl]
    may_change: bool
    configured_concurrency: int


class ControlResponse(_Model):
    target: ControlTarget
    operation: str
    expires_at: datetime | None
    audit_reference: str | None
    message: str


class ConfigLimits(_Model):
    """Only the limits to change. The bounds are those of the AI employee settings."""

    max_steps_per_run: int | None = Field(default=None, ge=1, le=25)
    max_tool_calls_per_run: int | None = Field(default=None, ge=1, le=50)
    max_daily_runs: int | None = Field(default=None, ge=1, le=5000)
    max_tokens_per_run: int | None = Field(default=None, ge=512, le=64000)
    timeout_seconds: int | None = Field(default=None, ge=5, le=300)


class ConfigChanges(_Model):
    model_provider: str | None = Field(default=None, max_length=40)
    model_name: str | None = Field(default=None, min_length=1, max_length=120)
    instructions: str | None = Field(default=None, max_length=24576)
    remove_tools: list[str] = Field(default_factory=list, max_length=50)
    limits: ConfigLimits | None = None


class ConfigProposalRequest(_Model):
    department_id: uuid.UUID
    changes: ConfigChanges
    reason: str = Field(min_length=10, max_length=500)


class ConfigDecisionRequest(_Model):
    decision: Literal["approve", "reject", "rollback"]
    reason: str = Field(min_length=3, max_length=240)


class ConfigDiff(_Model):
    field: str
    before: str
    after: str


class ConfigProposal(_Model):
    proposal_id: uuid.UUID
    department_id: str
    department_name: str | None
    status: Literal["PENDING", "APPROVED", "REJECTED", "FAILED", "ROLLED_BACK"]
    reason: str
    differences: list[ConfigDiff]
    base_draft_version: int
    previous_revision: int | None
    published_revision: int | None = None
    proposed_at: datetime
    decided_at: datetime | None = None
    decision_note: str | None = None
    audit_reference: str | None = None


class ConfigEmployee(_Model):
    department_id: str
    department_name: str
    employee_name: str
    model_provider: str
    model_name: str
    instructions: str
    tools: list[str]
    limits: dict[str, int]
    draft_version: int
    published_revision: int | None


class ConfigProposalListResponse(_Model):
    generated_at: datetime
    items: list[ConfigProposal]
    employees: list[ConfigEmployee]
    may_propose: bool
    may_decide: bool


class CostLine(_Model):
    key: str
    label: str
    value: float | None
    unit: Literal["requests", "tokens", "usd", "calls", "messages", "count"]
    limit: float | None = None
    note: str


class CostResponse(_Model):
    generated_at: datetime
    period_start: datetime
    period_days: int
    items: list[CostLine]
    unavailable_sources: list[str] = Field(default_factory=list)


class IncidentActionResponse(_Model):
    incident_id: uuid.UUID
    operation: OperationName
    authority_level: Literal[1, 2, 3]
    authorization_result: Literal["ALLOWED"]
    execution_result: Literal["SUCCEEDED"]
    target: str
    occurred_at: datetime
    audit_reference: str | None
    message: str
    next_step_path: str | None = None
    escalation_packet: dict[str, Any] | None = Field(
        default=None, description="Escalations only: the evidence recorded at that moment."
    )


class SourceFreshness(_Model):
    source: str
    status: SyncStatus
    last_record_at: datetime | None = None
    note: str


class LiveMetric(_Model):
    key: str
    label: str
    value: int | None
    source: str
    status: SyncStatus


class ChannelHealth(_Model):
    channel: str
    status: SyncStatus
    note: str
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    uncertain_count: int = 0


class ContractorLoad(_Model):
    contractor_id: str
    name: str
    active_work_orders: int
    overdue_work_orders: int
    capacity: int | None = None


class OverviewResponse(_Model):
    generated_at: datetime
    scope: Literal["platform_admin", "department_staff"]
    metrics: list[LiveMetric]
    channels: list[ChannelHealth]
    contractors: list[ContractorLoad]
    sources: list[SourceFreshness]
    scope_truncated: bool = False


class AnalyticMetric(_Model):
    key: str
    label: str
    value: float | None
    unit: Literal["percent", "hours", "minutes", "count", "per_run"]
    denominator: int
    denominator_label: str
    note: str | None = None
    breakdown: list[dict[str, Any]] = Field(default_factory=list)


class MetricsResponse(_Model):
    generated_at: datetime
    period_start: datetime
    period_end: datetime
    period_days: int
    metrics: list[AnalyticMetric]
    unavailable_sources: list[str] = Field(default_factory=list)
    scope_truncated: bool = False


class Bottleneck(_Model):
    label: str
    count: int
    oldest_at: datetime | None
    incident_ids: list[uuid.UUID]


class SlaRiskItem(_Model):
    grievance_id: str
    tracking_ref: str
    priority: str
    risk: Literal["HIGH", "CRITICAL"]
    remaining_hours: float
    factors: list[str]


class Recommendation(_Model):
    rank: int
    incident_id: uuid.UUID
    title: str
    action: str
    authority_level: Literal[1, 2, 3]
    score: int
    score_factors: list[str]


class BriefingResponse(_Model):
    generated_at: datetime
    method: Literal["deterministic_rules"] = "deterministic_rules"
    summary: list[str]
    bottlenecks: list[Bottleneck]
    sla_risks: list[SlaRiskItem]
    sla_unknown_count: int
    recommendations: list[Recommendation]
    unavailable_sources: list[str] = Field(default_factory=list)


class OperationsEvent(SharedDomainEvent):
    """The shared envelope plus the attributes needed to filter a multi-source timeline."""

    source_group: Literal[  # type: ignore[assignment]
        "group2_approval", "group3_agent", "group4_work_order", "core_grievance", "manager_agent"
    ]
    category: EventCategory
    severity: Severity | None = None
    tracking_ref: str | None = None
    department_id: str | None = None
    workflow_id: str | None = None
    source_table: str


class TimelineResponse(_Model):
    generated_at: datetime
    order: Literal["newest_first", "oldest_first"]
    events: list[OperationsEvent]
    next_cursor: str | None = None
    has_more: bool = False
    unavailable_sources: list[str] = Field(default_factory=list)
    scope_truncated: bool = False


class ExecutionStage(_Model):
    order: int
    key: str
    label: str
    state: Literal["recorded", "in_progress", "failed", "no_record"]
    first_at: datetime | None = None
    last_at: datetime | None = None
    event_ids: list[str] = Field(default_factory=list)


class ExecutionTrace(_Model):
    execution_id: str
    kind: Literal["ai_run", "workflow_job"]
    grievance_id: str | None
    workflow_id: str | None
    department_name: str | None
    employee_name: str | None
    event_type: str
    tool_names: list[str]
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: int | None
    result: str
    retry_count: int
    error_code: str | None
    error_detail: str | None
    correlation_id: str | None
    authorization_context: str


class ToolReceipt(_Model):
    tool_name: str
    call_id: str
    execution_id: str
    invoked_at: datetime
    result_at: datetime | None
    operation_category: Literal["read_only", "state_changing"]
    result_status: Literal["started", "succeeded", "denied", "failed", "uncertain"]
    error_detail: str | None
    retry_history: list[str]
    grievance_id: str | None
    workflow_id: str | None
    authorization_status: str


class ExecutionResponse(_Model):
    generated_at: datetime
    grievance_id: str
    tracking_ref: str
    status: str
    policy_version: str | None = None
    stages: list[ExecutionStage]
    traces: list[ExecutionTrace]
    receipts: list[ToolReceipt]
    events: list[OperationsEvent]
    history_truncated: bool
    unavailable_sources: list[str] = Field(default_factory=list)


class CityContractor(_Model):
    name: str
    organization: str | None = None
    response: str
    work_order_id: str | None = None
    work_order_number: str | None = None
    work_order_status: str | None = None
    visit_date: str | None = None
    resolution_deadline: datetime | None = None


class CityEvidence(_Model):
    citizen_attachments: int
    completion_items: int
    pending_review: int
    approved: int
    rejected: int
    last_submitted_at: datetime | None = None


class CityPosition(_Model):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_metres: float | None = None


class CityGrievance(_Model):
    grievance_id: str
    tracking_ref: str
    title: str
    category_id: str
    category_name: str
    department_id: str
    department_name: str
    priority: str
    status: str
    is_sensitive: bool
    area_label: str | None
    taluka: str | None = None
    policy_version: str | None = None
    shared_incident_id: str | None = Field(
        default=None, description="Set only for a link that a person confirmed."
    )
    location_basis: Literal["confirmed_point", "assignment_location", "area_only", "unavailable"]
    position: CityPosition | None = Field(
        default=None,
        description="Only a point that the citizen confirmed. Never for a sensitive or "
        "identity-hidden case.",
    )
    sla_due_at: datetime | None
    created_at: datetime
    updated_at: datetime
    contractor: CityContractor | None
    evidence: CityEvidence
    pending_approvals: int
    incident_severity: Severity | None = None
    incident_count: int = 0
    next_permitted_action: str
    recent_events: list[OperationsEvent] = Field(default_factory=list)


class CityResponse(_Model):
    generated_at: datetime
    total_in_scope: int
    returned: int
    grievances: list[CityGrievance]
    unavailable_sources: list[str] = Field(default_factory=list)
    scope_truncated: bool = False
