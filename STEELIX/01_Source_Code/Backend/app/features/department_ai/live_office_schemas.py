"""Read-only typed schemas for Admin Live Office & Grievance Digital Twin projections."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CapabilityAvailability = Literal["ready", "not_configured", "not_available", "degraded"]

StationId = Literal[
    "intake",
    "evidence",
    "memory",
    "contacts",
    "field_ops",
    "comms",
    "queue",
    "feedback",
    "officer_review",
    "avatar",
]

WorkerFreshness = Literal["active", "idle", "stale", "offline", "unknown"]


class CapabilityAdapterDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability_id: str
    station_id: StationId
    label: str
    contract_version: str = "1.0.0"
    availability: CapabilityAvailability
    reason: str | None = None
    channel: str | None = None
    provider: str | None = None


class ProviderNeutralCommunicationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str
    case_id: str | None = None
    tracking_ref: str | None = None
    department_id: str
    epoch: int | None = None
    dispatch_id: str | None = None
    work_order_id: str | None = None
    attempt: int | None = None
    channel: str
    provider: str
    direction: Literal["outbound", "inbound", "draft"]
    message_id: str | None = None
    receipt_id: str | None = None
    status: str
    timestamp: datetime | None = None
    sent_at: datetime | None = None
    recipient_masked: str | None = None
    subject: str | None = None
    assessment_ref: str | None = None
    interpretation: str | None = None
    interpretation_summary: str | None = None
    attachment_refs: list[str] = Field(default_factory=list)
    blocker: str | None = None
    next_wake_condition: str | None = None
    source_table: str


class LiveOfficeDepartmentOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str
    department_code: str
    department_name: str
    service_scope: str | None = None
    is_active: bool = True
    employee_name: str | None = None
    employee_status: str = "unconfigured"
    active_revision_number: int | None = None
    grievance_count: int = 0
    active_task_count: int = 0
    waiting_count: int = 0
    officer_review_count: int = 0


class LiveOfficeDepartmentsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[LiveOfficeDepartmentOption] = Field(default_factory=list)
    snapshot_watermark: datetime


class LiveOfficeSpecialistDescriptor(BaseModel):
    """Real registered contract descriptor for each of LokSuno's 7 specialists."""

    model_config = ConfigDict(extra="forbid")

    specialist_id: str
    display_name: str
    capability_code: str
    station_id: StationId
    memory_scope: str
    allowed_tools: list[str] = Field(default_factory=list)
    uses_llm_on_tick: bool = False
    can_auto_reject: bool = False
    runtime_entrypoint: str
    job_type: str
    pinned_revision: str


SpecialistExecutionStatus = Literal[
    "no_data",
    "unavailable",
    "queued",
    "running",
    "completed",
    "waiting",
    "held",
    "failed",
    "replayed",
]


class LiveOfficeSpecialistActivityItem(BaseModel):
    """Real persisted execution state for one specialist receipt (zero synthetic events)."""

    model_config = ConfigDict(extra="forbid")

    receipt_id: str
    idempotency_key: str | None = None
    specialist_id: str
    specialist_role: str
    specialist_revision: str | None = None
    station_id: StationId
    status: SpecialistExecutionStatus
    case_id: str
    department_id: str
    epoch: int | None = None
    version: int | None = None
    model: str | None = None
    confidence: float | None = None
    policy_gate: str | None = None
    retrieval_mode: str | None = None
    trace_delivered: bool | None = None
    source_ids: list[str] = Field(default_factory=list)
    tools_invoked: list[str] = Field(default_factory=list)
    summary: str
    timestamp: datetime | None = None
    source_table: str = "app.v4_workflow_threads"


class LiveOfficeSpecialistsResponse(BaseModel):
    """Read-only projection of real specialist contracts + dynamic DB-discovered employees."""

    model_config = ConfigDict(extra="forbid")

    specialists: list[LiveOfficeSpecialistDescriptor] = Field(default_factory=list)
    parallel_controller_registered: bool = False
    configured_department_codes: list[str] = Field(default_factory=list)
    configured_departments_source: str
    snapshot_watermark: datetime


class LiveOfficeGrievanceRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    tracking_ref: str
    title: str
    priority: str
    canonical_status: str
    workflow_phase: str | None = None
    workflow_status: str | None = None
    epoch: int | None = None
    worker_job_state: str | None = None
    activity_label: str
    station_id: StationId
    sla_due_at: datetime | None = None
    is_sensitive: bool = False
    identity_hiding: bool = False
    updated_at: datetime | None = None


class LiveOfficeStationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    station_id: StationId
    label: str
    availability: CapabilityAvailability
    unavailable_reason: str | None = None
    active_count: int = 0
    queue_count: int = 0
    waiting_count: int = 0
    history_count: int = 0
    archived_count: int = 0
    is_employee_here: bool = False
    current_activity_label: str = "Idle"
    active_tracking_ref: str | None = None
    capabilities: list[CapabilityAdapterDescriptor] = Field(default_factory=list)


class LiveOfficeActiveTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str
    job_type: str
    case_id: str | None = None
    tracking_ref: str | None = None
    station_id: StationId
    activity_label: str
    worker_job_state: str
    lease_owner: str | None = None
    heartbeat_at: datetime | None = None
    lease_until: datetime | None = None
    attempt_count: int = 0
    started_at: datetime | None = None


class LiveOfficeActivityStripItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    timestamp: datetime
    station_id: StationId
    activity_label: str
    actor_kind: str
    tracking_ref: str | None = None
    case_id: str | None = None
    run_id: str | None = None
    status: str | None = None
    summary: str
    tool_name: str | None = None
    call_id: str | None = None
    is_tool_receipt: bool = False
    source_table: str
    source_id: str


class LiveOfficeEmployeeState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employee_id: str | None = None
    employee_name: str
    status: str
    model_provider: str | None = None
    model_name: str | None = None
    active_revision_id: str | None = None
    active_revision_number: int | None = None
    worker_freshness: WorkerFreshness
    daemon_heartbeat_available: bool = False
    last_heartbeat_at: datetime | None = None
    heartbeat_age_seconds: float | None = None
    last_job_activity_at: datetime | None = None
    job_activity_age_seconds: float | None = None
    current_station_id: StationId
    current_activity_label: str
    current_case_id: str | None = None
    current_tracking_ref: str | None = None
    active_tasks: list[LiveOfficeActiveTask] = Field(default_factory=list)
    instrumentation_note: str | None = None


class LiveOfficeCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_grievances: int = 0
    active_tasks: int = 0
    queued_jobs: int = 0
    deferred_retry_jobs: int = 0
    failed_or_dlq_jobs: int = 0
    closed_case_failed_jobs: int = 0
    waiting_cases: int = 0
    armed_waits: int = 0
    officer_review_cases: int = 0
    pending_approvals: int = 0
    trusted_memories: int = 0
    pending_memories: int = 0
    active_knowledge_docs: int = 0


class LiveOfficeSnapshotResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str
    department_code: str
    department_name: str
    service_scope: str | None = None
    employee: LiveOfficeEmployeeState
    counts: LiveOfficeCounts
    stations: list[LiveOfficeStationSummary] = Field(default_factory=list)
    capabilities: list[CapabilityAdapterDescriptor] = Field(default_factory=list)
    grievances: list[LiveOfficeGrievanceRow] = Field(default_factory=list)
    grievances_total: int = 0
    recent_activity: list[LiveOfficeActivityStripItem] = Field(default_factory=list)
    snapshot_watermark: datetime
    read_only: bool = True


class StationLiveEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    title: str
    case_id: str | None = None
    tracking_ref: str | None = None
    canonical_status: str | None = None
    workflow_phase: str | None = None
    epoch: int | None = None
    worker_job_state: str | None = None
    activity_label: str
    status: str
    started_at: datetime | None = None
    updated_at: datetime | None = None
    blocker: str | None = None
    source_table: str
    source_id: str
    link_path: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class StationDecisionEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: str
    case_id: str | None = None
    tracking_ref: str | None = None
    explanation: str
    summary_excerpt: str | None = None
    is_markdown: bool = False
    evidence_summary: str | None = None
    source_refs: list[str] = Field(default_factory=list)
    uncertainty: str | None = None
    policy_result: str | None = None
    recommended_next_action: str | None = None
    timestamp: datetime | None = None
    source_table: str
    source_id: str
    link_path: str | None = None


class StationQueueEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    kind: str
    title: str
    case_id: str | None = None
    tracking_ref: str | None = None
    priority: str | None = None
    status: str
    dependency: str | None = None
    attempt_count: int = 0
    next_wake_at: datetime | None = None
    sla_due_at: datetime | None = None
    blocker: str | None = None
    is_archived: bool = False
    canonical_status: str | None = None
    source_table: str
    source_id: str


class StationHistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    action: str
    status: str
    case_id: str | None = None
    tracking_ref: str | None = None
    actor_kind: str
    timestamp: datetime | None = None
    duration_ms: int | None = None
    summary: str
    tool_name: str | None = None
    call_id: str | None = None
    is_tool_receipt: bool = False
    source_table: str
    source_id: str
    link_path: str | None = None


class StationDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str
    department_code: str
    station_id: StationId
    label: str
    availability: CapabilityAvailability
    unavailable_reason: str | None = None
    capabilities: list[CapabilityAdapterDescriptor] = Field(default_factory=list)
    live: list[StationLiveEntry] = Field(default_factory=list)
    decisions: list[StationDecisionEntry] = Field(default_factory=list)
    queue: list[StationQueueEntry] = Field(default_factory=list)
    history: list[StationHistoryEntry] = Field(default_factory=list)
    communications: list[ProviderNeutralCommunicationRecord] = Field(default_factory=list)
    history_total: int = 0
    limit: int = 20
    offset: int = 0
    snapshot_watermark: datetime
    read_only: bool = True


class DigitalTwinEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    timestamp: datetime
    epoch: int | None = None
    execution_group: str
    station_id: StationId
    activity_label: str
    category: Literal[
        "status",
        "workflow",
        "investigation",
        "tool",
        "memory",
        "evidence",
        "assignment",
        "schedule",
        "communication",
        "approval",
        "consultation",
        "notification",
        "job",
        "wait",
        "work_order",
        "audit",
    ]
    actor_kind: str
    status: str
    title: str
    summary: str
    memory_kind: Literal["recall", "proposal", "approved", "other"] | None = None
    memory_review_status: str | None = None
    retrieved_count: int | None = None
    tool_name: str | None = None
    call_id: str | None = None
    is_tool_receipt: bool = False
    source_table: str
    source_id: str
    duration_ms: int | None = None
    source_refs: list[str] = Field(default_factory=list)
    link_path: str | None = None
    is_replay_safe: bool = True


class CaseEpochGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    epoch: int | None = None
    label: str
    event_count: int = 0
    first_at: datetime | None = None
    last_at: datetime | None = None


class CaseTimelineResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str
    department_code: str
    case_id: str
    tracking_ref: str
    title: str
    priority: str
    canonical_status: str
    workflow_phase: str | None = None
    workflow_status: str | None = None
    epoch: int | None = None
    worker_job_state: str | None = None
    activity_label: str
    sla_due_at: datetime | None = None
    is_sensitive: bool = False
    identity_hiding: bool = False
    effective_citizen_outcome: str | None = None
    epoch_groups: list[CaseEpochGroup] = Field(default_factory=list)
    events: list[DigitalTwinEvent] = Field(default_factory=list)
    events_total: int = 0
    latest_cursor: str | None = None
    has_more: bool = False
    truncated_sources: list[str] = Field(default_factory=list)
    active_wait_summary: str | None = None
    communications: list[ProviderNeutralCommunicationRecord] = Field(default_factory=list)
    specialist_activity: list[LiveOfficeSpecialistActivityItem] = Field(default_factory=list)
    specialist_activity_status: SpecialistExecutionStatus = "no_data"
    sla_risk_assessment: dict[str, Any] | None = None
    snapshot_watermark: datetime
    read_only: bool = True
    missing_instrumentation: list[str] = Field(default_factory=list)
