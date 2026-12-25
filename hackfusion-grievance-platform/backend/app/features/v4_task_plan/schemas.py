"""Schemas & fail-closed errors for A06 Work Orders and Dependencies."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ._contracts_bridge import C2CaseTaskPacket

WorkOrderStatus = Literal[
    "PLANNED",
    "READY",
    "BLOCKED",
    "APPROVED_FOR_DISPATCH",
    "DISPATCHED",
    "ACKNOWLEDGED",
    "IN_PROGRESS",
    "DELAYED",
    "COMPLETED_MANUAL",
    "COMPLETED",
    "FAILED",
    "REWORK_REQUIRED",
    "CANCELLED",
]

TaskLifecycleAction = Literal[
    "acknowledge",
    "start_work",
    "delay_progress",
    "manual_complete",
    "verify_complete",
    "fail_check",
    "request_rework",
    "correction",
    "decline",
    "cancel",
]


class PrerequisiteBlockedError(RuntimeError):
    """Raised when downstream work or dispatch starts without valid predecessor completion."""


class OfficerReviewRequiredError(RuntimeError):
    """Raised when dispatch is attempted before officer task/recipient/message review."""


class LifecycleMilestones(BaseModel):
    """Explicit separation between receipt, acceptance, promise, and verified completion."""

    model_config = ConfigDict(extra="forbid")

    receipt_at: datetime | None = None
    accepted_at: datetime | None = None
    promised_completion_at: datetime | None = None
    actual_completed_at: datetime | None = None


class TaskHistoryEntry(BaseModel):
    """Immutable work-order event timeline entry."""

    model_config = ConfigDict(extra="forbid")

    event_kind: str
    actor_id: str
    note: str
    occurred_at: datetime
    details: dict[str, Any] = Field(default_factory=dict)


class TaskExceptionRecord(BaseModel):
    """Authorized exception allowing continuation over an invalid/incomplete prerequisite."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str
    task_id: str
    predecessor_task_id: str
    predecessor_revision: int = Field(ge=1)
    authority_ref: str
    granted_by: str
    reason: str
    granted_at: datetime


class WorkOrderTaskSpecInput(BaseModel):
    """Caller input defining one work-order node inside a C2 dependency DAG."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=200)
    work_code: str = Field(min_length=2, max_length=64)
    owning_officer_id: str = Field(min_length=2, max_length=128)
    responsible_party_id: str | None = None
    rubric_id: str = Field(min_length=2, max_length=64)
    asset_id: str | None = None
    attempt_reference: str = "att-1"
    due_at: datetime
    depends_on_task_ids: list[str] = Field(default_factory=list, max_length=12)
    mandatory: bool = True


class WorkOrderTaskNode(BaseModel):
    """Full versioned work-order task record supporting DAG gating, review, and B02 evidence."""

    model_config = ConfigDict(extra="forbid")

    work_order_id: str
    plan_id: str
    task_id: str
    case_id: str
    incident_id: str | None = None
    department_id: str
    attempt_reference: str
    title: str
    work_code: str
    owning_officer_id: str
    responsible_party_id: str | None = None
    rubric_id: str
    asset_id: str | None = None
    due_at: datetime
    task_revision: int = Field(default=1, ge=1)
    depends_on_task_ids: list[str] = Field(default_factory=list)
    prerequisite_revisions: dict[str, int] = Field(default_factory=dict)
    mandatory: bool = True
    status: WorkOrderStatus = "PLANNED"
    milestones: LifecycleMilestones = Field(default_factory=LifecycleMilestones)
    officer_reviewed: bool = False
    reviewed_by_officer_id: str | None = None
    reviewed_message_version: str | None = None
    dispatch_dedup_key: str | None = None
    blocker_reasons: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    history: list[TaskHistoryEntry] = Field(default_factory=list)


class DispatchRequestPacket(BaseModel):
    """Approved work-order dispatch payload exported cleanly by A06 to A07."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str
    work_order_id: str
    task_id: str
    case_id: str
    incident_id: str | None = None
    department_id: str
    responsible_party_id: str
    rubric_id: str
    message_version: str
    attempt_reference: str
    task_revision: int
    due_at: datetime
    dispatch_dedup_key: str
    deduplicated_common_incident_mail: bool = False


class MandatoryTaskCompletionStatus(BaseModel):
    """Summary exported cleanly by A06 to A08 decision engine."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str
    case_id: str
    all_mandatory_completed: bool
    incomplete_mandatory_task_ids: list[str] = Field(default_factory=list)
    failed_or_rework_task_ids: list[str] = Field(default_factory=list)
    actual_completed_count: int = 0


class TaskPlanSnapshot(BaseModel):
    """Complete versioned DAG plan emitted with updated C2CaseTaskPacket."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str
    case_id: str
    incident_id: str | None = None
    department_id: str
    epoch: int = Field(ge=1)
    plan_revision: int = Field(ge=1)
    topological_order: list[str] = Field(default_factory=list)
    parallel_waves: list[list[str]] = Field(default_factory=list)
    tasks: list[WorkOrderTaskNode] = Field(default_factory=list)
    exceptions: list[TaskExceptionRecord] = Field(default_factory=list)
    active_blockers: dict[str, list[str]] = Field(default_factory=dict)
    all_mandatory_completed: bool = False
    c2_packet: C2CaseTaskPacket
