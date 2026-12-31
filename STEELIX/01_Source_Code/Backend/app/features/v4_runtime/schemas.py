"""Schemas, error types, and metrics models for v4 durable workflow runtime (Ticket A02)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from ._contracts_bridge import C1EventKind

V4JobKind = Literal["v4_durable_workflow_step", "v4_scheduled_wake"]
V4ThreadStatus = Literal[
    "READY",
    "RUNNING",
    "WAITING",
    "COMPLETED",
    "FAILED",
    "DEAD_LETTER",
    "CANCELLED",
]
V4WaitKind = Literal["EVENT", "TIMER", "EVENT_OR_TIMER"]
V4WaitStatus = Literal["WAITING", "WOKEN_BY_EVENT", "WOKEN_BY_TIMER", "CANCELLED"]
V4ActionIntentStatus = Literal[
    "INTENT_RECORDED",
    "DISPATCHED_UNCERTAIN",
    "COMMITTED",
    "FAILED_RETRYABLE",
    "DEAD_LETTER",
    "CANCELLED",
]
V4JobStatus = Literal[
    "PENDING",
    "LEASED",
    "COMPLETED",
    "FAILED",
    "DEAD_LETTER",
    "CANCELLED",
]
V4InboxStatus = Literal["BUFFERED", "CONSUMED", "IGNORED_DUPLICATE"]


def parse_iso_dt(value: datetime | str | None) -> datetime | None:
    """Parse an ISO-8601 string or timezone-aware datetime to UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def fmt_iso_dt(value: datetime | None) -> str | None:
    """Format an optional UTC datetime cleanly as ISO-8601."""
    if value is None:
        return None
    aware = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    return aware.isoformat()


class V4RuntimeError(RuntimeError):
    """Base error for v4 durable workflow execution failures."""

    def __init__(
        self,
        error_code: str,
        detail: str,
        *,
        retryable: bool = False,
        uncertain_receipt: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.error_code = error_code
        self.detail = detail
        self.retryable = retryable
        self.uncertain_receipt = uncertain_receipt


class LockOrderingViolationError(V4RuntimeError):
    """Raised when locks are requested out of canonical case -> incident -> task -> outbox order."""

    def __init__(self, detail: str) -> None:
        super().__init__("V4_LOCK_ORDER_VIOLATION", detail, retryable=False)


class StaleWorkerFenceError(V4RuntimeError):
    """Raised when an expired or preempted worker attempts to mutate durable state."""

    def __init__(self, detail: str) -> None:
        super().__init__("V4_STALE_WORKER_FENCED", detail, retryable=False)


class AuthorityCheckFailedError(V4RuntimeError):
    """Raised when case authority, department ownership, or epoch/version changed before resume."""

    def __init__(self, detail: str) -> None:
        super().__init__("V4_AUTHORITY_CHECK_FAILED", detail, retryable=False)


class DuplicateEventError(V4RuntimeError):
    """Raised only when strict non-idempotent event ingestion is explicitly requested."""

    def __init__(self, detail: str) -> None:
        super().__init__("V4_DUPLICATE_EVENT", detail, retryable=False)


class UncertainReceiptError(V4RuntimeError):
    """Raised when an external provider call returned an uncertain/partial outcome."""

    def __init__(
        self,
        detail: str,
        *,
        receipt: dict[str, Any] | None = None,
        retryable: bool = True,
    ) -> None:
        super().__init__(
            "V4_UNCERTAIN_PROVIDER_RECEIPT",
            detail,
            retryable=retryable,
            uncertain_receipt=receipt,
        )


@dataclass(frozen=True, slots=True)
class AuthorityCheckContext:
    """Authority & version snapshot checked prior to resuming a pinned graph revision."""

    expected_epoch: int
    required_authority_version: int = 1
    expected_case_revision: int | None = None
    allowed_department_codes: tuple[str, ...] = ()
    active_authority: bool = True


@dataclass(slots=True)
class WorkflowThreadState:
    """Durable workflow state for one case (single logical writer per case)."""

    thread_id: UUID
    case_id: str
    grievance_id: UUID | None
    incident_id: str | None
    department_code: str
    epoch: int
    revision: int
    pinned_graph_revision: str
    authority_version: int
    checkpoint_cursor: str | None
    checkpoint_payload: dict[str, Any]
    active_lease_owner: str | None
    active_lease_epoch: int
    lease_until: datetime | None
    status: V4ThreadStatus
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "thread_id": str(self.thread_id),
            "case_id": self.case_id,
            "grievance_id": str(self.grievance_id) if self.grievance_id else None,
            "incident_id": self.incident_id,
            "department_code": self.department_code,
            "epoch": self.epoch,
            "revision": self.revision,
            "pinned_graph_revision": self.pinned_graph_revision,
            "authority_version": self.authority_version,
            "checkpoint_cursor": self.checkpoint_cursor,
            "checkpoint_payload": dict(self.checkpoint_payload),
            "active_lease_owner": self.active_lease_owner,
            "active_lease_epoch": self.active_lease_epoch,
            "lease_until": fmt_iso_dt(self.lease_until),
            "status": self.status,
            "created_at": fmt_iso_dt(self.created_at),
            "updated_at": fmt_iso_dt(self.updated_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorkflowThreadState:
        return cls(
            thread_id=UUID(str(data["thread_id"])),
            case_id=str(data["case_id"]),
            grievance_id=UUID(str(data["grievance_id"])) if data.get("grievance_id") else None,
            incident_id=data.get("incident_id"),
            department_code=str(data.get("department_code") or "UNASSIGNED"),
            epoch=int(data["epoch"]),
            revision=int(data["revision"]),
            pinned_graph_revision=str(data["pinned_graph_revision"]),
            authority_version=int(data.get("authority_version", 1)),
            checkpoint_cursor=data.get("checkpoint_cursor"),
            checkpoint_payload=dict(data.get("checkpoint_payload") or {}),
            active_lease_owner=data.get("active_lease_owner"),
            active_lease_epoch=int(data.get("active_lease_epoch", 0)),
            lease_until=parse_iso_dt(data.get("lease_until")),
            status=data["status"],
            created_at=parse_iso_dt(data["created_at"]) or datetime.now(UTC),
            updated_at=parse_iso_dt(data["updated_at"]) or datetime.now(UTC),
        )


@dataclass(slots=True)
class InboundEventRecord:
    """Persisted deduplicated C1 event record supporting early arrival buffering."""

    record_id: UUID
    event_id: str
    idempotency_key: str
    kind: C1EventKind
    case_id: str
    epoch: int
    revision: int
    incident_id: str | None
    task_id: str | None
    cycle_id: str | None
    correlation_id: str
    policy_version: str
    department_code: str
    payload: dict[str, Any]
    occurred_at: datetime
    received_at: datetime
    processing_status: V4InboxStatus
    consumed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": str(self.record_id),
            "event_id": self.event_id,
            "idempotency_key": self.idempotency_key,
            "kind": self.kind,
            "case_id": self.case_id,
            "epoch": self.epoch,
            "revision": self.revision,
            "incident_id": self.incident_id,
            "task_id": self.task_id,
            "cycle_id": self.cycle_id,
            "correlation_id": self.correlation_id,
            "policy_version": self.policy_version,
            "department_code": self.department_code,
            "payload": dict(self.payload),
            "occurred_at": fmt_iso_dt(self.occurred_at),
            "received_at": fmt_iso_dt(self.received_at),
            "processing_status": self.processing_status,
            "consumed_at": fmt_iso_dt(self.consumed_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InboundEventRecord:
        return cls(
            record_id=UUID(str(data["record_id"])),
            event_id=str(data["event_id"]),
            idempotency_key=str(data["idempotency_key"]),
            kind=data["kind"],
            case_id=str(data["case_id"]),
            epoch=int(data["epoch"]),
            revision=int(data["revision"]),
            incident_id=data.get("incident_id"),
            task_id=data.get("task_id"),
            cycle_id=data.get("cycle_id"),
            correlation_id=str(data["correlation_id"]),
            policy_version=str(data["policy_version"]),
            department_code=str(data["department_code"]),
            payload=dict(data.get("payload") or {}),
            occurred_at=parse_iso_dt(data["occurred_at"]) or datetime.now(UTC),
            received_at=parse_iso_dt(data["received_at"]) or datetime.now(UTC),
            processing_status=data["processing_status"],
            consumed_at=parse_iso_dt(data.get("consumed_at")),
        )


@dataclass(slots=True)
class DurableWaitRecord:
    """Persisted wait record stored after releasing the active worker lease."""

    wait_id: UUID
    thread_id: UUID
    case_id: str
    incident_id: str | None
    cycle_id: str | None
    wait_kind: V4WaitKind
    resume_event_kind: C1EventKind | None
    pinned_epoch: int
    pinned_graph_revision: str
    wake_at: datetime | None
    status: V4WaitStatus
    woke_by_event_id: str | None
    created_at: datetime
    woken_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "wait_id": str(self.wait_id),
            "thread_id": str(self.thread_id),
            "case_id": self.case_id,
            "incident_id": self.incident_id,
            "cycle_id": self.cycle_id,
            "wait_kind": self.wait_kind,
            "resume_event_kind": self.resume_event_kind,
            "pinned_epoch": self.pinned_epoch,
            "pinned_graph_revision": self.pinned_graph_revision,
            "wake_at": fmt_iso_dt(self.wake_at),
            "status": self.status,
            "woke_by_event_id": self.woke_by_event_id,
            "created_at": fmt_iso_dt(self.created_at),
            "woken_at": fmt_iso_dt(self.woken_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DurableWaitRecord:
        return cls(
            wait_id=UUID(str(data["wait_id"])),
            thread_id=UUID(str(data["thread_id"])),
            case_id=str(data["case_id"]),
            incident_id=data.get("incident_id"),
            cycle_id=data.get("cycle_id"),
            wait_kind=data["wait_kind"],
            resume_event_kind=data.get("resume_event_kind"),
            pinned_epoch=int(data["pinned_epoch"]),
            pinned_graph_revision=str(data["pinned_graph_revision"]),
            wake_at=parse_iso_dt(data.get("wake_at")),
            status=data["status"],
            woke_by_event_id=data.get("woke_by_event_id"),
            created_at=parse_iso_dt(data["created_at"]) or datetime.now(UTC),
            woken_at=parse_iso_dt(data.get("woken_at")),
        )


@dataclass(slots=True)
class ActionIntentRecord:
    """Transactionally stored external action intent & reconciliation record."""

    intent_id: UUID
    thread_id: UUID | None
    case_id: str
    incident_id: str | None
    task_id: str | None
    stable_action_key: str
    action_kind: str
    epoch: int
    checkpoint_cursor: str | None
    intent_status: V4ActionIntentStatus
    attempt_count: int
    provider_receipt: dict[str, Any] | None
    checkpoint_reconciled_at: datetime | None
    outbox_event_id: UUID | None
    last_error_code: str | None
    last_error_detail: str | None
    created_at: datetime
    updated_at: datetime
    committed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": str(self.intent_id),
            "thread_id": str(self.thread_id) if self.thread_id else None,
            "case_id": self.case_id,
            "incident_id": self.incident_id,
            "task_id": self.task_id,
            "stable_action_key": self.stable_action_key,
            "action_kind": self.action_kind,
            "epoch": self.epoch,
            "checkpoint_cursor": self.checkpoint_cursor,
            "intent_status": self.intent_status,
            "attempt_count": self.attempt_count,
            "provider_receipt": dict(self.provider_receipt) if self.provider_receipt else None,
            "checkpoint_reconciled_at": fmt_iso_dt(self.checkpoint_reconciled_at),
            "outbox_event_id": str(self.outbox_event_id) if self.outbox_event_id else None,
            "last_error_code": self.last_error_code,
            "last_error_detail": self.last_error_detail,
            "created_at": fmt_iso_dt(self.created_at),
            "updated_at": fmt_iso_dt(self.updated_at),
            "committed_at": fmt_iso_dt(self.committed_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ActionIntentRecord:
        return cls(
            intent_id=UUID(str(data["intent_id"])),
            thread_id=UUID(str(data["thread_id"])) if data.get("thread_id") else None,
            case_id=str(data["case_id"]),
            incident_id=data.get("incident_id"),
            task_id=data.get("task_id"),
            stable_action_key=str(data["stable_action_key"]),
            action_kind=str(data["action_kind"]),
            epoch=int(data["epoch"]),
            checkpoint_cursor=data.get("checkpoint_cursor"),
            intent_status=data["intent_status"],
            attempt_count=int(data.get("attempt_count", 0)),
            provider_receipt=(
                dict(data["provider_receipt"]) if data.get("provider_receipt") else None
            ),
            checkpoint_reconciled_at=parse_iso_dt(data.get("checkpoint_reconciled_at")),
            outbox_event_id=(
                UUID(str(data["outbox_event_id"])) if data.get("outbox_event_id") else None
            ),
            last_error_code=data.get("last_error_code"),
            last_error_detail=data.get("last_error_detail"),
            created_at=parse_iso_dt(data["created_at"]) or datetime.now(UTC),
            updated_at=parse_iso_dt(data["updated_at"]) or datetime.now(UTC),
            committed_at=parse_iso_dt(data.get("committed_at")),
        )


@dataclass(slots=True)
class V4OutboxRecord:
    """Transactional outbox message emitted alongside committed durable actions."""

    outbox_id: UUID
    aggregate_type: str
    aggregate_id: str
    event_type: str
    correlation_id: str
    actor_kind: str
    actor_id: str
    safe_payload: dict[str, Any]
    idempotency_key: str
    delivery_status: Literal["PENDING", "PUBLISHED", "FAILED"]
    created_at: datetime
    published_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "outbox_id": str(self.outbox_id),
            "aggregate_type": self.aggregate_type,
            "aggregate_id": self.aggregate_id,
            "event_type": self.event_type,
            "correlation_id": self.correlation_id,
            "actor_kind": self.actor_kind,
            "actor_id": self.actor_id,
            "safe_payload": dict(self.safe_payload),
            "idempotency_key": self.idempotency_key,
            "delivery_status": self.delivery_status,
            "created_at": fmt_iso_dt(self.created_at),
            "published_at": fmt_iso_dt(self.published_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> V4OutboxRecord:
        return cls(
            outbox_id=UUID(str(data["outbox_id"])),
            aggregate_type=str(data["aggregate_type"]),
            aggregate_id=str(data["aggregate_id"]),
            event_type=str(data["event_type"]),
            correlation_id=str(data["correlation_id"]),
            actor_kind=str(data["actor_kind"]),
            actor_id=str(data["actor_id"]),
            safe_payload=dict(data.get("safe_payload") or {}),
            idempotency_key=str(data["idempotency_key"]),
            delivery_status=data["delivery_status"],
            created_at=parse_iso_dt(data["created_at"]) or datetime.now(UTC),
            published_at=parse_iso_dt(data.get("published_at")),
        )


@dataclass(slots=True)
class DurableJobRecord:
    """Durable v4 job queue entry extending workflow_jobs semantics."""

    job_id: UUID
    job_type: V4JobKind
    case_id: str
    thread_id: UUID
    incident_id: str | None
    department_code: str
    provider_name: str
    workflow_epoch: int
    pinned_graph_revision: str
    checkpoint_cursor: str | None
    idempotency_key: str
    payload: dict[str, Any]
    status: V4JobStatus
    attempt_count: int
    max_attempts: int
    lease_owner: str | None
    lease_until: datetime | None
    heartbeat_at: datetime | None
    wake_at: datetime | None
    next_retry_at: datetime
    last_error_code: str | None = None
    last_error_detail: str | None = None
    cancelled_at: datetime | None = None
    cancelled_by: str | None = None
    cancel_reason: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": str(self.job_id),
            "job_type": self.job_type,
            "case_id": self.case_id,
            "thread_id": str(self.thread_id),
            "incident_id": self.incident_id,
            "department_code": self.department_code,
            "provider_name": self.provider_name,
            "workflow_epoch": self.workflow_epoch,
            "pinned_graph_revision": self.pinned_graph_revision,
            "checkpoint_cursor": self.checkpoint_cursor,
            "idempotency_key": self.idempotency_key,
            "payload": dict(self.payload),
            "status": self.status,
            "attempt_count": self.attempt_count,
            "max_attempts": self.max_attempts,
            "lease_owner": self.lease_owner,
            "lease_until": fmt_iso_dt(self.lease_until),
            "heartbeat_at": fmt_iso_dt(self.heartbeat_at),
            "wake_at": fmt_iso_dt(self.wake_at),
            "next_retry_at": fmt_iso_dt(self.next_retry_at),
            "last_error_code": self.last_error_code,
            "last_error_detail": self.last_error_detail,
            "cancelled_at": fmt_iso_dt(self.cancelled_at),
            "cancelled_by": self.cancelled_by,
            "cancel_reason": self.cancel_reason,
            "created_at": fmt_iso_dt(self.created_at),
            "updated_at": fmt_iso_dt(self.updated_at),
            "started_at": fmt_iso_dt(self.started_at),
            "completed_at": fmt_iso_dt(self.completed_at),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DurableJobRecord:
        return cls(
            job_id=UUID(str(data["job_id"])),
            job_type=data["job_type"],
            case_id=str(data["case_id"]),
            thread_id=UUID(str(data["thread_id"])),
            incident_id=data.get("incident_id"),
            department_code=str(data.get("department_code") or "UNASSIGNED"),
            provider_name=str(data.get("provider_name") or "deterministic"),
            workflow_epoch=int(data["workflow_epoch"]),
            pinned_graph_revision=str(data["pinned_graph_revision"]),
            checkpoint_cursor=data.get("checkpoint_cursor"),
            idempotency_key=str(data["idempotency_key"]),
            payload=dict(data.get("payload") or {}),
            status=data["status"],
            attempt_count=int(data.get("attempt_count", 0)),
            max_attempts=int(data.get("max_attempts", 5)),
            lease_owner=data.get("lease_owner"),
            lease_until=parse_iso_dt(data.get("lease_until")),
            heartbeat_at=parse_iso_dt(data.get("heartbeat_at")),
            wake_at=parse_iso_dt(data.get("wake_at")),
            next_retry_at=parse_iso_dt(data["next_retry_at"]) or datetime.now(UTC),
            last_error_code=data.get("last_error_code"),
            last_error_detail=data.get("last_error_detail"),
            cancelled_at=parse_iso_dt(data.get("cancelled_at")),
            cancelled_by=data.get("cancelled_by"),
            cancel_reason=data.get("cancel_reason"),
            created_at=parse_iso_dt(data["created_at"]) or datetime.now(UTC),
            updated_at=parse_iso_dt(data["updated_at"]) or datetime.now(UTC),
            started_at=parse_iso_dt(data.get("started_at")),
            completed_at=parse_iso_dt(data.get("completed_at")),
        )


@dataclass(frozen=True, slots=True)
class StepOutcome:
    """Result returned by a pinned workflow step handler."""

    outcome_kind: Literal["CONTINUE", "WAIT", "COMPLETED"] = "COMPLETED"
    next_cursor: str | None = None
    wait_kind: V4WaitKind | None = None
    resume_event_kind: C1EventKind | None = None
    wake_at: datetime | None = None
    cycle_id: str | None = None
    checkpoint_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RuntimeWorkerMetrics:
    """Operational telemetry required for A02 multi-worker proof and diagnostics."""

    jobs_claimed: int = 0
    jobs_completed: int = 0
    jobs_waited: int = 0
    jobs_failed_retryable: int = 0
    jobs_dead_lettered: int = 0
    jobs_cancelled: int = 0
    lease_renewals: int = 0
    duplicate_attempts: int = 0
    expired_leases_recovered: int = 0
    effective_action_count: int = 0
    provider_calls_while_waiting: int = 0
    recovery_times_ms: list[float] = field(default_factory=list)
    queue_ages_ms: list[float] = field(default_factory=list)

    @property
    def avg_recovery_time_ms(self) -> float:
        if not self.recovery_times_ms:
            return 0.0
        return round(sum(self.recovery_times_ms) / len(self.recovery_times_ms), 3)

    @property
    def max_recovery_time_ms(self) -> float:
        return round(max(self.recovery_times_ms), 3) if self.recovery_times_ms else 0.0

    @property
    def avg_queue_age_ms(self) -> float:
        if not self.queue_ages_ms:
            return 0.0
        return round(sum(self.queue_ages_ms) / len(self.queue_ages_ms), 3)

    @property
    def max_queue_age_ms(self) -> float:
        return round(max(self.queue_ages_ms), 3) if self.queue_ages_ms else 0.0

    def to_dict(self, *, orphaned_running_jobs: int = 0) -> dict[str, Any]:
        return {
            "jobs_claimed": self.jobs_claimed,
            "jobs_completed": self.jobs_completed,
            "jobs_waited": self.jobs_waited,
            "jobs_failed_retryable": self.jobs_failed_retryable,
            "jobs_dead_lettered": self.jobs_dead_lettered,
            "jobs_cancelled": self.jobs_cancelled,
            "lease_renewals": self.lease_renewals,
            "duplicate_attempts": self.duplicate_attempts,
            "expired_leases_recovered": self.expired_leases_recovered,
            "effective_action_count": self.effective_action_count,
            "provider_calls_while_waiting": self.provider_calls_while_waiting,
            "orphaned_running_jobs": orphaned_running_jobs,
            "avg_recovery_time_ms": self.avg_recovery_time_ms,
            "max_recovery_time_ms": self.max_recovery_time_ms,
            "avg_queue_age_ms": self.avg_queue_age_ms,
            "max_queue_age_ms": self.max_queue_age_ms,
        }


def make_uuid() -> UUID:
    return uuid4()
