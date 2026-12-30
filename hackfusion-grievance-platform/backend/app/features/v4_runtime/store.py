"""Durable storage backends and canonical lock ordering for v4 workflow runtime."""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets

from ._contracts_bridge import C1ConsumerGuard, C1EventEnvelope, VirtualClock
from .schemas import (
    ActionIntentRecord,
    AuthorityCheckContext,
    AuthorityCheckFailedError,
    DurableJobRecord,
    DurableWaitRecord,
    InboundEventRecord,
    LockOrderingViolationError,
    RuntimeWorkerMetrics,
    StaleWorkerFenceError,
    V4JobKind,
    V4OutboxRecord,
    V4WaitKind,
    WorkflowThreadState,
    make_uuid,
)

LOCK_TIER_ORDER: dict[str, int] = {
    "case": 1,
    "incident": 2,
    "task": 3,
    "outbox": 4,
}


class CanonicalLockManager:
    """Enforces deterministic ``case -> incident -> task -> outbox`` lock ordering."""

    def __init__(self) -> None:
        self._meta_lock = threading.Lock()
        self._locks: dict[tuple[str, str], threading.RLock] = {}
        self._thread_local = threading.local()

    def _get_lock(self, key: tuple[str, str]) -> threading.RLock:
        with self._meta_lock:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._locks[key] = lock
            return lock

    def _held_stack(self) -> list[tuple[int, str, str]]:
        stack = getattr(self._thread_local, "held_stack", None)
        if stack is None:
            stack = []
            self._thread_local.held_stack = stack
        return stack

    @staticmethod
    def canonicalize_targets(
        *,
        case_id: str | None = None,
        incident_id: str | None = None,
        task_id: str | None = None,
        outbox_key: str | None = None,
    ) -> list[tuple[str, str]]:
        targets: list[tuple[str, str]] = []
        if case_id:
            targets.append(("case", case_id))
        if incident_id:
            targets.append(("incident", incident_id))
        if task_id:
            targets.append(("task", task_id))
        if outbox_key:
            targets.append(("outbox", outbox_key))
        return targets

    @contextlib.contextmanager
    def acquire_many(self, targets: list[tuple[str, str]]) -> Iterator[None]:
        """Acquire normalized targets in strict rank order, validating no out-of-order nesting."""
        stack = self._held_stack()
        normalized: list[tuple[int, str, str]] = []
        for tier, resource_id in targets:
            rank = LOCK_TIER_ORDER.get(tier)
            if rank is None:
                raise LockOrderingViolationError(f"Unsupported lock tier '{tier}'.")
            normalized.append((rank, tier, resource_id))

        # Validate caller-supplied explicit list preserves monotonic rank ordering.
        for prev, curr in zip(normalized, normalized[1:], strict=False):
            if (curr[0], curr[2]) < (prev[0], prev[2]):
                raise LockOrderingViolationError(
                    f"Lock target ({curr[1]}:{curr[2]}) cannot follow ({prev[1]}:{prev[2]})."
                )

        if stack:
            current_top = stack[-1]
            for item in normalized:
                if (item[0], item[2]) < (current_top[0], current_top[2]):
                    raise LockOrderingViolationError(
                        f"Cannot acquire ({item[1]}:{item[2]}) while holding "
                        f"({current_top[1]}:{current_top[2]}); expected case -> incident -> "
                        "task -> outbox order."
                    )

        acquired: list[tuple[threading.RLock, tuple[int, str, str]]] = []
        try:
            for item in normalized:
                lock = self._get_lock((item[1], item[2]))
                lock.acquire()
                stack.append(item)
                acquired.append((lock, item))
            yield
        finally:
            for lock, _item in reversed(acquired):
                if stack:
                    stack.pop()
                lock.release()

    @contextlib.contextmanager
    def acquire(
        self,
        *,
        case_id: str | None = None,
        incident_id: str | None = None,
        task_id: str | None = None,
        outbox_key: str | None = None,
    ) -> Iterator[None]:
        targets = self.canonicalize_targets(
            case_id=case_id,
            incident_id=incident_id,
            task_id=task_id,
            outbox_key=outbox_key,
        )
        with self.acquire_many(targets):
            yield


@dataclass(frozen=True, slots=True)
class CapacityLimits:
    """Worker capacity & fair scheduling thresholds matching workflow_worker settings."""

    max_concurrency: int = 4
    per_department_concurrency: int = 2
    per_provider_concurrency: int = 2
    aging_priority_boost_seconds: float = 300.0


class V4RuntimeStore(Protocol):
    """Unified durable state interface implemented by InMemory and Postgres backends."""

    def now(self) -> datetime: ...

    def ensure_thread(
        self,
        *,
        case_id: str,
        pinned_graph_revision: str,
        department_code: str = "UNASSIGNED",
        incident_id: str | None = None,
        grievance_id: UUID | None = None,
        authority_version: int = 1,
    ) -> WorkflowThreadState: ...

    def get_thread(self, case_id: str) -> WorkflowThreadState | None: ...

    def update_authority_state(
        self,
        case_id: str,
        *,
        authority_version: int | None = None,
        department_code: str | None = None,
        revision: int | None = None,
        epoch: int | None = None,
    ) -> WorkflowThreadState: ...

    def record_inbound_event(
        self, event: C1EventEnvelope
    ) -> tuple[InboundEventRecord, bool, DurableWaitRecord | None]: ...

    def enqueue_job(
        self,
        *,
        case_id: str,
        job_type: V4JobKind,
        idempotency_key: str,
        pinned_graph_revision: str,
        department_code: str = "UNASSIGNED",
        provider_name: str = "deterministic",
        incident_id: str | None = None,
        workflow_epoch: int | None = None,
        checkpoint_cursor: str | None = None,
        wake_at: datetime | None = None,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 5,
    ) -> tuple[DurableJobRecord, bool]: ...

    def claim_next_job(
        self,
        worker_id: str,
        *,
        lease_seconds: int = 120,
        limits: CapacityLimits | None = None,
        target_case_id: str | None = None,
        target_job_id: UUID | None = None,
    ) -> DurableJobRecord | None: ...

    def renew_lease(
        self,
        job_id: UUID,
        worker_id: str,
        *,
        expected_attempt: int,
        lease_seconds: int = 120,
    ) -> DurableJobRecord: ...

    def expire_stale_leases(self, *, at_time: datetime | None = None) -> int: ...

    def verify_authority_and_lease(
        self,
        job: DurableJobRecord,
        authority_ctx: AuthorityCheckContext | None = None,
    ) -> WorkflowThreadState: ...

    def persist_wait_and_release_lease(
        self,
        job: DurableJobRecord,
        *,
        wait_kind: V4WaitKind,
        resume_event_kind: str | None = None,
        wake_at: datetime | None = None,
        cycle_id: str | None = None,
        checkpoint_cursor: str | None = None,
        checkpoint_payload: dict[str, Any] | None = None,
    ) -> tuple[DurableWaitRecord, InboundEventRecord | None]: ...

    def poll_due_timers(self, *, at_time: datetime | None = None) -> list[DurableWaitRecord]: ...

    def record_action_intent(
        self,
        *,
        case_id: str,
        stable_action_key: str,
        action_kind: str,
        epoch: int,
        worker_id: str,
        job_id: UUID,
        expected_attempt: int,
        incident_id: str | None = None,
        task_id: str | None = None,
        checkpoint_cursor: str | None = None,
    ) -> tuple[ActionIntentRecord, bool]: ...

    def mark_uncertain_receipt(
        self,
        *,
        stable_action_key: str,
        receipt: dict[str, Any],
        error_code: str,
        error_detail: str,
        incident_id: str | None = None,
        task_id: str | None = None,
    ) -> ActionIntentRecord: ...

    def commit_action_intent_and_outbox(
        self,
        *,
        stable_action_key: str,
        worker_id: str,
        job_id: UUID,
        expected_attempt: int,
        event_type: str,
        correlation_id: str,
        safe_payload: dict[str, Any],
        provider_receipt: dict[str, Any] | None = None,
        checkpoint_cursor: str | None = None,
        incident_id: str | None = None,
        task_id: str | None = None,
    ) -> tuple[ActionIntentRecord, V4OutboxRecord]: ...

    def reconcile_external_checkpoint(
        self,
        *,
        stable_action_key: str,
        checkpoint_cursor: str,
        event_type: str,
        correlation_id: str,
        safe_payload: dict[str, Any] | None = None,
        provider_receipt: dict[str, Any] | None = None,
        incident_id: str | None = None,
        task_id: str | None = None,
    ) -> tuple[ActionIntentRecord, V4OutboxRecord | None]: ...

    def complete_job(
        self,
        job: DurableJobRecord,
        *,
        next_cursor: str | None = None,
        checkpoint_payload: dict[str, Any] | None = None,
    ) -> DurableJobRecord: ...

    def fail_or_dead_letter_job(
        self,
        job: DurableJobRecord,
        *,
        error_code: str,
        error_detail: str,
        retryable: bool,
        base_backoff_seconds: float = 2.0,
    ) -> DurableJobRecord: ...

    def cancel_case_or_job(
        self,
        *,
        case_id: str,
        job_id: UUID | None = None,
        actor_id: str = "operator",
        reason: str = "operator_cancelled",
    ) -> int: ...

    def recover_dead_letter_job(
        self,
        job_id: UUID,
        *,
        actor_id: str = "operator",
        bump_epoch: bool = False,
        reset_attempts: bool = True,
    ) -> DurableJobRecord: ...


class InMemoryV4RuntimeStore:
    """Thread-safe, lock-ordered durable runtime store with cold-restart serialization."""

    def __init__(self, *, clock: VirtualClock | None = None) -> None:
        self._clock = clock
        self._locks = CanonicalLockManager()
        self._queue_lock = threading.RLock()
        self._threads: dict[str, WorkflowThreadState] = {}
        self._threads_by_id: dict[UUID, WorkflowThreadState] = {}
        self._inbox_by_event_id: dict[str, InboundEventRecord] = {}
        self._inbox_by_idem: dict[str, InboundEventRecord] = {}
        self._consumer_guards: dict[str, C1ConsumerGuard] = {}
        self._waits: dict[UUID, DurableWaitRecord] = {}
        self._intents: dict[str, ActionIntentRecord] = {}
        self._outbox: dict[str, V4OutboxRecord] = {}
        self._jobs: dict[UUID, DurableJobRecord] = {}
        self._jobs_by_idem: dict[str, DurableJobRecord] = {}
        self.metrics = RuntimeWorkerMetrics()

    def now(self) -> datetime:
        return self._clock.now() if self._clock is not None else datetime.now(UTC)

    @property
    def lock_manager(self) -> CanonicalLockManager:
        return self._locks

    def _guard_for(self, case_id: str) -> C1ConsumerGuard:
        guard = self._consumer_guards.get(case_id)
        if guard is None:
            guard = C1ConsumerGuard()
            self._consumer_guards[case_id] = guard
        return guard

    def ensure_thread(
        self,
        *,
        case_id: str,
        pinned_graph_revision: str,
        department_code: str = "UNASSIGNED",
        incident_id: str | None = None,
        grievance_id: UUID | None = None,
        authority_version: int = 1,
    ) -> WorkflowThreadState:
        with self._locks.acquire(case_id=case_id, incident_id=incident_id):
            existing = self._threads.get(case_id)
            if existing is not None:
                return existing
            now = self.now()
            thread = WorkflowThreadState(
                thread_id=make_uuid(),
                case_id=case_id,
                grievance_id=grievance_id,
                incident_id=incident_id,
                department_code=department_code,
                epoch=1,
                revision=0,
                pinned_graph_revision=pinned_graph_revision,
                authority_version=authority_version,
                checkpoint_cursor=None,
                checkpoint_payload={},
                active_lease_owner=None,
                active_lease_epoch=0,
                lease_until=None,
                status="READY",
                created_at=now,
                updated_at=now,
            )
            self._threads[case_id] = thread
            self._threads_by_id[thread.thread_id] = thread
            return thread

    def get_thread(self, case_id: str) -> WorkflowThreadState | None:
        with self._locks.acquire(case_id=case_id):
            return self._threads.get(case_id)

    def get_job(self, job_id: UUID) -> DurableJobRecord | None:
        with self._queue_lock:
            return self._jobs.get(job_id)

    def list_jobs(self, *, case_id: str | None = None) -> list[DurableJobRecord]:
        with self._queue_lock:
            jobs = list(self._jobs.values())
            if case_id is not None:
                jobs = [j for j in jobs if j.case_id == case_id]
            return sorted(jobs, key=lambda j: j.created_at)

    def list_outbox(self, *, case_id: str | None = None) -> list[V4OutboxRecord]:
        with self._queue_lock:
            items = list(self._outbox.values())
            if case_id is not None:
                items = [o for o in items if o.aggregate_id == case_id]
            return sorted(items, key=lambda o: o.created_at)

    def get_intent(self, stable_action_key: str) -> ActionIntentRecord | None:
        with self._queue_lock:
            return self._intents.get(stable_action_key)

    def update_authority_state(
        self,
        case_id: str,
        *,
        authority_version: int | None = None,
        department_code: str | None = None,
        revision: int | None = None,
        epoch: int | None = None,
    ) -> WorkflowThreadState:
        with self._locks.acquire(case_id=case_id):
            thread = self._threads.get(case_id)
            if thread is None:
                raise KeyError(f"Unknown workflow thread for case '{case_id}'.")
            if authority_version is not None:
                thread.authority_version = authority_version
            if department_code is not None:
                thread.department_code = department_code
            if revision is not None:
                thread.revision = revision
            if epoch is not None:
                if epoch < thread.epoch:
                    raise StaleWorkerFenceError(
                        f"Cannot regress case '{case_id}' epoch from {thread.epoch} to {epoch}."
                    )
                thread.epoch = epoch
            thread.updated_at = self.now()
            return thread

    def find_buffered_reply_locked(
        self, thread: WorkflowThreadState, wait: DurableWaitRecord
    ) -> InboundEventRecord | None:
        """Return oldest compatible buffered inbound event for a newly persisted wait."""
        buffered = [
            ev
            for ev in self._inbox_by_event_id.values()
            if ev.case_id == thread.case_id
            and ev.processing_status == "BUFFERED"
            and ev.epoch >= wait.pinned_epoch
            and (wait.resume_event_kind is None or wait.resume_event_kind == ev.kind)
            and (wait.cycle_id is None or ev.cycle_id is None or wait.cycle_id == ev.cycle_id)
        ]
        return sorted(buffered, key=lambda e: e.received_at)[0] if buffered else None

    def _wake_matching_wait_locked(
        self,
        thread: WorkflowThreadState,
        inbound: InboundEventRecord,
    ) -> DurableWaitRecord | None:
        candidates = [
            w
            for w in self._waits.values()
            if w.thread_id == thread.thread_id
            and w.status == "WAITING"
            and inbound.epoch >= w.pinned_epoch
            and (w.resume_event_kind is None or w.resume_event_kind == inbound.kind)
            and (w.cycle_id is None or inbound.cycle_id is None or w.cycle_id == inbound.cycle_id)
        ]
        if not candidates:
            return None
        wait = sorted(candidates, key=lambda w: w.created_at)[0]
        now = self.now()
        wait.status = "WOKEN_BY_EVENT"
        wait.woke_by_event_id = inbound.event_id
        wait.woken_at = now
        inbound.processing_status = "CONSUMED"
        inbound.consumed_at = now
        thread.revision = max(thread.revision, inbound.revision)
        thread.status = "READY"
        thread.updated_at = now
        self._enqueue_job_locked(
            case_id=thread.case_id,
            job_type="v4_durable_workflow_step",
            idempotency_key=f"v4:resume:{wait.wait_id}:{inbound.event_id}",
            pinned_graph_revision=wait.pinned_graph_revision,
            department_code=thread.department_code,
            provider_name="deterministic",
            incident_id=wait.incident_id or inbound.incident_id,
            workflow_epoch=thread.epoch,
            checkpoint_cursor=thread.checkpoint_cursor,
            wake_at=None,
            payload={
                "resume_trigger": "event",
                "woke_by_event_id": inbound.event_id,
                "event_kind": inbound.kind,
                "cycle_id": wait.cycle_id or inbound.cycle_id,
                "event_payload": dict(inbound.payload),
            },
            max_attempts=5,
        )
        return wait

    def record_inbound_event(
        self, event: C1EventEnvelope
    ) -> tuple[InboundEventRecord, bool, DurableWaitRecord | None]:
        with self._locks.acquire(
            case_id=event.case_id,
            incident_id=event.incident_id,
            task_id=event.task_id,
        ):
            existing = self._inbox_by_event_id.get(event.event_id) or self._inbox_by_idem.get(
                event.idempotency_key
            )
            if existing is not None:
                with self._queue_lock:
                    self.metrics.duplicate_attempts += 1
                return existing, True, None

            thread = self._threads.get(event.case_id)
            min_epoch = thread.epoch if thread is not None else 1
            min_rev = thread.revision if thread is not None else 0
            allowed_dept = (
                thread.department_code
                if (thread is not None and thread.department_code != "UNASSIGNED")
                else None
            )
            guard = self._guard_for(event.case_id)
            guard.validate_and_record(
                event,
                expected_case_id=event.case_id,
                min_epoch=min_epoch,
                min_revision=min_rev,
                allowed_department_code=allowed_dept,
            )

            now = self.now()
            inbound = InboundEventRecord(
                record_id=make_uuid(),
                event_id=event.event_id,
                idempotency_key=event.idempotency_key,
                kind=event.kind,
                case_id=event.case_id,
                epoch=event.epoch,
                revision=event.revision,
                incident_id=event.incident_id,
                task_id=event.task_id,
                cycle_id=event.cycle_id,
                correlation_id=event.correlation_id,
                policy_version=event.policy_version,
                department_code=event.department_code or "UNASSIGNED",
                payload=event.model_dump(mode="json"),
                occurred_at=event.occurred_at,
                received_at=now,
                processing_status="BUFFERED",
            )
            self._inbox_by_event_id[event.event_id] = inbound
            self._inbox_by_idem[event.idempotency_key] = inbound

            woken_wait = None
            if thread is not None:
                with self._queue_lock:
                    woken_wait = self._wake_matching_wait_locked(thread, inbound)
            return inbound, False, woken_wait

    def _enqueue_job_locked(
        self,
        *,
        case_id: str,
        job_type: V4JobKind,
        idempotency_key: str,
        pinned_graph_revision: str,
        department_code: str,
        provider_name: str,
        incident_id: str | None,
        workflow_epoch: int,
        checkpoint_cursor: str | None,
        wake_at: datetime | None,
        payload: dict[str, Any] | None,
        max_attempts: int,
    ) -> tuple[DurableJobRecord, bool]:
        existing = self._jobs_by_idem.get(idempotency_key)
        if existing is not None:
            self.metrics.duplicate_attempts += 1
            return existing, True

        thread = self._threads.get(case_id)
        if thread is None:
            now = self.now()
            thread = WorkflowThreadState(
                thread_id=make_uuid(),
                case_id=case_id,
                grievance_id=None,
                incident_id=incident_id,
                department_code=department_code,
                epoch=workflow_epoch,
                revision=0,
                pinned_graph_revision=pinned_graph_revision,
                authority_version=1,
                checkpoint_cursor=checkpoint_cursor,
                checkpoint_payload={},
                active_lease_owner=None,
                active_lease_epoch=0,
                lease_until=None,
                status="READY",
                created_at=now,
                updated_at=now,
            )
            self._threads[case_id] = thread
            self._threads_by_id[thread.thread_id] = thread

        now = self.now()
        job = DurableJobRecord(
            job_id=make_uuid(),
            job_type=job_type,
            case_id=case_id,
            thread_id=thread.thread_id,
            incident_id=incident_id or thread.incident_id,
            department_code=department_code or thread.department_code,
            provider_name=provider_name,
            workflow_epoch=workflow_epoch,
            pinned_graph_revision=pinned_graph_revision,
            checkpoint_cursor=checkpoint_cursor,
            idempotency_key=idempotency_key,
            payload=dict(payload or {}),
            status="PENDING",
            attempt_count=0,
            max_attempts=max(1, max_attempts),
            lease_owner=None,
            lease_until=None,
            heartbeat_at=None,
            wake_at=wake_at,
            next_retry_at=now,
            created_at=now,
            updated_at=now,
        )
        self._jobs[job.job_id] = job
        self._jobs_by_idem[idempotency_key] = job
        return job, False

    def enqueue_job(
        self,
        *,
        case_id: str,
        job_type: V4JobKind,
        idempotency_key: str,
        pinned_graph_revision: str,
        department_code: str = "UNASSIGNED",
        provider_name: str = "deterministic",
        incident_id: str | None = None,
        workflow_epoch: int | None = None,
        checkpoint_cursor: str | None = None,
        wake_at: datetime | None = None,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 5,
    ) -> tuple[DurableJobRecord, bool]:
        with self._locks.acquire(case_id=case_id, incident_id=incident_id):
            thread = self._threads.get(case_id)
            if thread is None:
                thread = self.ensure_thread(
                    case_id=case_id,
                    pinned_graph_revision=pinned_graph_revision,
                    department_code=department_code,
                    incident_id=incident_id,
                )
            resolved_epoch = workflow_epoch if workflow_epoch is not None else thread.epoch
            with self._queue_lock:
                return self._enqueue_job_locked(
                    case_id=case_id,
                    job_type=job_type,
                    idempotency_key=idempotency_key,
                    pinned_graph_revision=pinned_graph_revision,
                    department_code=department_code or thread.department_code,
                    provider_name=provider_name,
                    incident_id=incident_id,
                    workflow_epoch=resolved_epoch,
                    checkpoint_cursor=(
                        checkpoint_cursor
                        if checkpoint_cursor is not None
                        else thread.checkpoint_cursor
                    ),
                    wake_at=wake_at,
                    payload=payload,
                    max_attempts=max_attempts,
                )

    def _expire_stale_leases_locked(self, now: datetime) -> int:
        expired = 0
        for job in self._jobs.values():
            if job.status == "LEASED" and job.lease_until is not None and job.lease_until <= now:
                thread = self._threads_by_id.get(job.thread_id)
                if thread is not None and thread.active_lease_owner == job.lease_owner:
                    thread.active_lease_owner = None
                    thread.lease_until = None
                    if thread.status == "RUNNING":
                        thread.status = "READY"
                    thread.updated_at = now
                job.status = "FAILED" if job.attempt_count < job.max_attempts else "DEAD_LETTER"
                job.lease_owner = None
                job.lease_until = None
                job.next_retry_at = now
                job.last_error_code = "LEASE_EXPIRED"
                job.last_error_detail = f"Worker lease expired at {job.updated_at.isoformat()}."
                job.updated_at = now
                expired += 1
                self.metrics.expired_leases_recovered += 1
                if job.started_at is not None:
                    elapsed_ms = max(0.0, (now - job.started_at).total_seconds() * 1000.0)
                    self.metrics.recovery_times_ms.append(elapsed_ms)
        return expired

    def expire_stale_leases(self, *, at_time: datetime | None = None) -> int:
        now = at_time or self.now()
        with self._queue_lock:
            return self._expire_stale_leases_locked(now)

    def claim_next_job(
        self,
        worker_id: str,
        *,
        lease_seconds: int = 120,
        limits: CapacityLimits | None = None,
        target_case_id: str | None = None,
        target_job_id: UUID | None = None,
    ) -> DurableJobRecord | None:
        cfg = limits or CapacityLimits()
        now = self.now()
        with self._queue_lock:
            self._expire_stale_leases_locked(now)

            active_leased = [j for j in self._jobs.values() if j.status == "LEASED"]
            if len(active_leased) >= cfg.max_concurrency:
                return None

            dept_counts: dict[str, int] = {}
            prov_counts: dict[str, int] = {}
            active_case_ids: set[str] = set()
            for aj in active_leased:
                active_case_ids.add(aj.case_id)
                dept_counts[aj.department_code] = dept_counts.get(aj.department_code, 0) + 1
                prov_counts[aj.provider_name] = prov_counts.get(aj.provider_name, 0) + 1

            candidates: list[tuple[float, datetime, DurableJobRecord]] = []
            for job in self._jobs.values():
                if job.status not in {"PENDING", "FAILED"}:
                    continue
                if target_case_id is not None and job.case_id != target_case_id:
                    continue
                if target_job_id is not None and job.job_id != target_job_id:
                    continue
                if job.next_retry_at > now:
                    continue
                if job.wake_at is not None and job.wake_at > now:
                    continue
                # Enforce single active writer per case
                if job.case_id in active_case_ids:
                    continue
                if dept_counts.get(job.department_code, 0) >= cfg.per_department_concurrency:
                    continue
                if prov_counts.get(job.provider_name, 0) >= cfg.per_provider_concurrency:
                    continue
                age_s = max(0.0, (now - job.created_at).total_seconds())
                priority_score = age_s / max(1.0, cfg.aging_priority_boost_seconds)
                candidates.append((-priority_score, job.created_at, job))

            if not candidates:
                return None

            candidates.sort(key=lambda item: (item[0], item[1]))
            chosen = candidates[0][2]

        # Acquire canonical lock hierarchy before committing lease on case thread & job
        with self._locks.acquire(case_id=chosen.case_id, incident_id=chosen.incident_id):
            with self._queue_lock:
                # Re-validate eligibility inside case lock
                if chosen.status not in {"PENDING", "FAILED"}:
                    return None
                thread = self._threads_by_id[chosen.thread_id]
                if thread.status == "CANCELLED" or chosen.cancelled_at is not None:
                    return None
                if thread.active_lease_owner is not None and (
                    thread.lease_until is not None and thread.lease_until > now
                ):
                    return None

                chosen.status = "LEASED"
                chosen.attempt_count += 1
                chosen.lease_owner = worker_id
                chosen.lease_until = now + timedelta(seconds=max(1, lease_seconds))
                chosen.heartbeat_at = now
                if chosen.started_at is None:
                    chosen.started_at = now
                chosen.updated_at = now

                thread.active_lease_owner = worker_id
                thread.active_lease_epoch = chosen.attempt_count
                thread.lease_until = chosen.lease_until
                thread.status = "RUNNING"
                thread.updated_at = now

                queue_age_ms = max(0.0, (now - chosen.created_at).total_seconds() * 1000.0)
                self.metrics.jobs_claimed += 1
                self.metrics.queue_ages_ms.append(queue_age_ms)
                return chosen

    def _assert_active_lease_locked(
        self,
        job_id: UUID,
        worker_id: str,
        *,
        expected_attempt: int,
        expected_epoch: int | None = None,
    ) -> tuple[DurableJobRecord, WorkflowThreadState]:
        now = self.now()
        job = self._jobs.get(job_id)
        if job is None:
            raise StaleWorkerFenceError(f"Job '{job_id}' does not exist.")
        if job.status != "LEASED":
            raise StaleWorkerFenceError(
                f"Job '{job_id}' is in status '{job.status}', expected 'LEASED'."
            )
        if job.lease_owner != worker_id or job.attempt_count != expected_attempt:
            raise StaleWorkerFenceError(
                f"Worker '{worker_id}' (attempt={expected_attempt}) fenced by "
                f"'{job.lease_owner}' (attempt={job.attempt_count})."
            )
        if job.lease_until is not None and job.lease_until <= now:
            raise StaleWorkerFenceError(
                f"Worker '{worker_id}' lease on job '{job_id}' expired at "
                f"{job.lease_until.isoformat()}."
            )
        if job.cancelled_at is not None:
            raise StaleWorkerFenceError(f"Job '{job_id}' was cancelled.")
        thread = self._threads_by_id[job.thread_id]
        if thread.status == "CANCELLED":
            raise StaleWorkerFenceError(f"Case '{thread.case_id}' was cancelled.")
        if expected_epoch is not None and thread.epoch != expected_epoch:
            raise StaleWorkerFenceError(
                f"Job '{job_id}' epoch {expected_epoch} stale against thread epoch {thread.epoch}."
            )
        return job, thread

    def renew_lease(
        self,
        job_id: UUID,
        worker_id: str,
        *,
        expected_attempt: int,
        lease_seconds: int = 120,
    ) -> DurableJobRecord:
        with self._queue_lock:
            existing = self._jobs.get(job_id)
            if existing is None:
                raise StaleWorkerFenceError(f"Job '{job_id}' not found.")
            case_id = existing.case_id
            incident_id = existing.incident_id
        with self._locks.acquire(case_id=case_id, incident_id=incident_id):
            with self._queue_lock:
                job, thread = self._assert_active_lease_locked(
                    job_id,
                    worker_id,
                    expected_attempt=expected_attempt,
                )
                now = self.now()
                new_until = now + timedelta(seconds=max(1, lease_seconds))
                job.lease_until = new_until
                job.heartbeat_at = now
                job.updated_at = now
                thread.lease_until = new_until
                thread.updated_at = now
                self.metrics.lease_renewals += 1
                return job

    def verify_authority_and_lease(
        self,
        job: DurableJobRecord,
        authority_ctx: AuthorityCheckContext | None = None,
    ) -> WorkflowThreadState:
        with self._locks.acquire(case_id=job.case_id, incident_id=job.incident_id):
            with self._queue_lock:
                _live_job, thread = self._assert_active_lease_locked(
                    job.job_id,
                    job.lease_owner or "",
                    expected_attempt=job.attempt_count,
                    expected_epoch=job.workflow_epoch,
                )
                if authority_ctx is not None:
                    if not authority_ctx.active_authority:
                        raise AuthorityCheckFailedError(
                            f"Authority revoked for case '{thread.case_id}'."
                        )
                    if thread.authority_version < authority_ctx.required_authority_version:
                        raise AuthorityCheckFailedError(
                            f"Authority version {thread.authority_version} < required "
                            f"{authority_ctx.required_authority_version}."
                        )
                    if thread.epoch != authority_ctx.expected_epoch:
                        raise AuthorityCheckFailedError(
                            f"Epoch mismatch for case '{thread.case_id}': "
                            f"thread={thread.epoch}, expected={authority_ctx.expected_epoch}."
                        )
                    if (
                        authority_ctx.expected_case_revision is not None
                        and thread.revision != authority_ctx.expected_case_revision
                    ):
                        raise AuthorityCheckFailedError(
                            f"Case revision mismatch for '{thread.case_id}': "
                            f"thread={thread.revision}, "
                            f"expected={authority_ctx.expected_case_revision}."
                        )
                    if (
                        authority_ctx.allowed_department_codes
                        and thread.department_code not in authority_ctx.allowed_department_codes
                    ):
                        raise AuthorityCheckFailedError(
                            f"Department '{thread.department_code}' not permitted for case "
                            f"'{thread.case_id}'."
                        )
                return thread

    def persist_wait_and_release_lease(
        self,
        job: DurableJobRecord,
        *,
        wait_kind: V4WaitKind,
        resume_event_kind: str | None = None,
        wake_at: datetime | None = None,
        cycle_id: str | None = None,
        checkpoint_cursor: str | None = None,
        checkpoint_payload: dict[str, Any] | None = None,
    ) -> tuple[DurableWaitRecord, InboundEventRecord | None]:
        with self._locks.acquire(case_id=job.case_id, incident_id=job.incident_id):
            with self._queue_lock:
                live_job, thread = self._assert_active_lease_locked(
                    job.job_id,
                    job.lease_owner or "",
                    expected_attempt=job.attempt_count,
                    expected_epoch=job.workflow_epoch,
                )
                now = self.now()
                if checkpoint_cursor is not None:
                    thread.checkpoint_cursor = checkpoint_cursor
                    live_job.checkpoint_cursor = checkpoint_cursor
                if checkpoint_payload:
                    thread.checkpoint_payload.update(checkpoint_payload)

                wait = DurableWaitRecord(
                    wait_id=make_uuid(),
                    thread_id=thread.thread_id,
                    case_id=thread.case_id,
                    incident_id=live_job.incident_id,
                    cycle_id=cycle_id,
                    wait_kind=wait_kind,
                    resume_event_kind=resume_event_kind,  # type: ignore[arg-type]
                    pinned_epoch=thread.epoch,
                    pinned_graph_revision=live_job.pinned_graph_revision,
                    wake_at=wake_at,
                    status="WAITING",
                    woke_by_event_id=None,
                    created_at=now,
                )
                self._waits[wait.wait_id] = wait

                # Release the lease completely so workers never block waiting for external signals.
                live_job.status = "COMPLETED"
                live_job.lease_owner = None
                live_job.lease_until = None
                live_job.completed_at = now
                live_job.updated_at = now
                thread.active_lease_owner = None
                thread.lease_until = None
                thread.status = "WAITING"
                thread.updated_at = now
                self.metrics.jobs_waited += 1

                # Recover any early reply that arrived before this wait commit completed.
                early_ev = self.find_buffered_reply_locked(thread, wait)
                if early_ev is not None:
                    self._wake_matching_wait_locked(thread, early_ev)
                return wait, early_ev

    def poll_due_timers(self, *, at_time: datetime | None = None) -> list[DurableWaitRecord]:
        now = at_time or self.now()
        with self._queue_lock:
            due_ids = [
                w.wait_id
                for w in self._waits.values()
                if w.status == "WAITING" and w.wake_at is not None and w.wake_at <= now
            ]
        woken: list[DurableWaitRecord] = []
        for wait_id in due_ids:
            with self._queue_lock:
                wait = self._waits.get(wait_id)
                if wait is None or wait.status != "WAITING":
                    continue
                case_id = wait.case_id
                incident_id = wait.incident_id
            with self._locks.acquire(case_id=case_id, incident_id=incident_id):
                with self._queue_lock:
                    wait = self._waits.get(wait_id)
                    if wait is None or wait.status != "WAITING":
                        continue
                    thread = self._threads_by_id[wait.thread_id]
                    if thread.status == "CANCELLED":
                        wait.status = "CANCELLED"
                        continue
                    wait.status = "WOKEN_BY_TIMER"
                    wait.woken_at = now
                    thread.status = "READY"
                    thread.updated_at = now
                    self._enqueue_job_locked(
                        case_id=thread.case_id,
                        job_type="v4_scheduled_wake",
                        idempotency_key=f"v4:timer-wake:{wait.wait_id}",
                        pinned_graph_revision=wait.pinned_graph_revision,
                        department_code=thread.department_code,
                        provider_name="deterministic",
                        incident_id=wait.incident_id,
                        workflow_epoch=wait.pinned_epoch,
                        checkpoint_cursor=thread.checkpoint_cursor,
                        wake_at=None,
                        payload={
                            "resume_trigger": "timer",
                            "wait_id": str(wait.wait_id),
                            "cycle_id": wait.cycle_id,
                            "wake_at": wait.wake_at.isoformat() if wait.wake_at else None,
                            "resume_event_kind": wait.resume_event_kind,
                        },
                        max_attempts=5,
                    )
                    woken.append(wait)
        return woken

    def record_action_intent(
        self,
        *,
        case_id: str,
        stable_action_key: str,
        action_kind: str,
        epoch: int,
        worker_id: str,
        job_id: UUID,
        expected_attempt: int,
        incident_id: str | None = None,
        task_id: str | None = None,
        checkpoint_cursor: str | None = None,
    ) -> tuple[ActionIntentRecord, bool]:
        with self._locks.acquire(
            case_id=case_id,
            incident_id=incident_id,
            task_id=task_id,
            outbox_key=stable_action_key,
        ):
            with self._queue_lock:
                _live_job, thread = self._assert_active_lease_locked(
                    job_id,
                    worker_id,
                    expected_attempt=expected_attempt,
                    expected_epoch=epoch,
                )
                existing = self._intents.get(stable_action_key)
                if existing is not None:
                    if existing.intent_status == "COMMITTED":
                        self.metrics.duplicate_attempts += 1
                        return existing, False
                    if existing.intent_status == "DISPATCHED_UNCERTAIN":
                        return existing, False
                    existing.attempt_count += 1
                    existing.intent_status = "INTENT_RECORDED"
                    existing.updated_at = self.now()
                    return existing, True

                now = self.now()
                intent = ActionIntentRecord(
                    intent_id=make_uuid(),
                    thread_id=thread.thread_id,
                    case_id=case_id,
                    incident_id=incident_id,
                    task_id=task_id,
                    stable_action_key=stable_action_key,
                    action_kind=action_kind,
                    epoch=epoch,
                    checkpoint_cursor=checkpoint_cursor,
                    intent_status="INTENT_RECORDED",
                    attempt_count=1,
                    provider_receipt=None,
                    checkpoint_reconciled_at=None,
                    outbox_event_id=None,
                    last_error_code=None,
                    last_error_detail=None,
                    created_at=now,
                    updated_at=now,
                )
                self._intents[stable_action_key] = intent
                return intent, True

    def mark_uncertain_receipt(
        self,
        *,
        stable_action_key: str,
        receipt: dict[str, Any],
        error_code: str,
        error_detail: str,
        incident_id: str | None = None,
        task_id: str | None = None,
    ) -> ActionIntentRecord:
        intent = self._intents.get(stable_action_key)
        if intent is None:
            raise KeyError(f"Unknown stable_action_key '{stable_action_key}'.")
        with self._locks.acquire(
            case_id=intent.case_id,
            incident_id=incident_id or intent.incident_id,
            task_id=task_id or intent.task_id,
            outbox_key=stable_action_key,
        ):
            with self._queue_lock:
                intent.intent_status = "DISPATCHED_UNCERTAIN"
                intent.provider_receipt = dict(receipt)
                intent.last_error_code = redact_secrets(error_code)[:80]
                intent.last_error_detail = redact_secrets(error_detail)[:400]
                intent.updated_at = self.now()
                return intent

    def _emit_outbox_locked(
        self,
        *,
        case_id: str,
        stable_action_key: str,
        event_type: str,
        correlation_id: str,
        safe_payload: dict[str, Any],
    ) -> V4OutboxRecord:
        outbox_idem = f"v4-outbox:{stable_action_key}"
        existing = self._outbox.get(outbox_idem)
        if existing is not None:
            return existing
        rec = V4OutboxRecord(
            outbox_id=make_uuid(),
            aggregate_type="v4_case",
            aggregate_id=case_id,
            event_type=event_type,
            correlation_id=correlation_id,
            actor_kind="system",
            actor_id="v4-durable-worker",
            safe_payload=dict(safe_payload),
            idempotency_key=outbox_idem,
            delivery_status="PENDING",
            created_at=self.now(),
        )
        self._outbox[outbox_idem] = rec
        return rec

    def commit_action_intent_and_outbox(
        self,
        *,
        stable_action_key: str,
        worker_id: str,
        job_id: UUID,
        expected_attempt: int,
        event_type: str,
        correlation_id: str,
        safe_payload: dict[str, Any],
        provider_receipt: dict[str, Any] | None = None,
        checkpoint_cursor: str | None = None,
        incident_id: str | None = None,
        task_id: str | None = None,
    ) -> tuple[ActionIntentRecord, V4OutboxRecord]:
        intent_preview = self._intents.get(stable_action_key)
        if intent_preview is None:
            raise KeyError(f"Unknown stable_action_key '{stable_action_key}'.")
        with self._locks.acquire(
            case_id=intent_preview.case_id,
            incident_id=incident_id or intent_preview.incident_id,
            task_id=task_id or intent_preview.task_id,
            outbox_key=stable_action_key,
        ):
            with self._queue_lock:
                _live_job, thread = self._assert_active_lease_locked(
                    job_id,
                    worker_id,
                    expected_attempt=expected_attempt,
                    expected_epoch=intent_preview.epoch,
                )
                intent = self._intents[stable_action_key]
                outbox = self._emit_outbox_locked(
                    case_id=intent.case_id,
                    stable_action_key=stable_action_key,
                    event_type=event_type,
                    correlation_id=correlation_id,
                    safe_payload=safe_payload,
                )
                now = self.now()
                if intent.intent_status != "COMMITTED":
                    intent.intent_status = "COMMITTED"
                    intent.committed_at = now
                    self.metrics.effective_action_count += 1
                if provider_receipt is not None:
                    intent.provider_receipt = dict(provider_receipt)
                if checkpoint_cursor is not None:
                    intent.checkpoint_cursor = checkpoint_cursor
                    thread.checkpoint_cursor = checkpoint_cursor
                intent.outbox_event_id = outbox.outbox_id
                intent.last_error_code = None
                intent.last_error_detail = None
                intent.updated_at = now
                thread.updated_at = now
                return intent, outbox

    def reconcile_external_checkpoint(
        self,
        *,
        stable_action_key: str,
        checkpoint_cursor: str,
        event_type: str,
        correlation_id: str,
        safe_payload: dict[str, Any] | None = None,
        provider_receipt: dict[str, Any] | None = None,
        incident_id: str | None = None,
        task_id: str | None = None,
    ) -> tuple[ActionIntentRecord, V4OutboxRecord | None]:
        """Reconcile an external checkpoint stored outside the DB transaction using action_key."""
        intent = self._intents.get(stable_action_key)
        if intent is None:
            raise KeyError(f"Unknown stable_action_key '{stable_action_key}'.")
        with self._locks.acquire(
            case_id=intent.case_id,
            incident_id=incident_id or intent.incident_id,
            task_id=task_id or intent.task_id,
            outbox_key=stable_action_key,
        ):
            with self._queue_lock:
                now = self.now()
                outbox: V4OutboxRecord | None = None
                if intent.intent_status != "COMMITTED":
                    outbox = self._emit_outbox_locked(
                        case_id=intent.case_id,
                        stable_action_key=stable_action_key,
                        event_type=event_type,
                        correlation_id=correlation_id,
                        safe_payload=dict(safe_payload or {}),
                    )
                    intent.intent_status = "COMMITTED"
                    intent.committed_at = now
                    intent.outbox_event_id = outbox.outbox_id
                    self.metrics.effective_action_count += 1
                else:
                    outbox = self._outbox.get(f"v4-outbox:{stable_action_key}")
                if provider_receipt is not None:
                    intent.provider_receipt = dict(provider_receipt)
                intent.checkpoint_cursor = checkpoint_cursor
                intent.checkpoint_reconciled_at = now
                intent.last_error_code = None
                intent.last_error_detail = None
                intent.updated_at = now
                thread = (
                    self._threads_by_id.get(intent.thread_id)
                    if intent.thread_id is not None
                    else self._threads.get(intent.case_id)
                )
                if thread is not None:
                    thread.checkpoint_cursor = checkpoint_cursor
                    thread.updated_at = now
                return intent, outbox

    def complete_job(
        self,
        job: DurableJobRecord,
        *,
        next_cursor: str | None = None,
        checkpoint_payload: dict[str, Any] | None = None,
    ) -> DurableJobRecord:
        with self._locks.acquire(case_id=job.case_id, incident_id=job.incident_id):
            with self._queue_lock:
                live_job, thread = self._assert_active_lease_locked(
                    job.job_id,
                    job.lease_owner or "",
                    expected_attempt=job.attempt_count,
                    expected_epoch=job.workflow_epoch,
                )
                now = self.now()
                live_job.status = "COMPLETED"
                live_job.lease_owner = None
                live_job.lease_until = None
                live_job.last_error_code = None
                live_job.last_error_detail = None
                live_job.completed_at = now
                live_job.updated_at = now
                if next_cursor is not None:
                    live_job.checkpoint_cursor = next_cursor
                    thread.checkpoint_cursor = next_cursor
                if checkpoint_payload:
                    thread.checkpoint_payload.update(checkpoint_payload)
                thread.active_lease_owner = None
                thread.lease_until = None
                thread.status = "COMPLETED"
                thread.updated_at = now
                self.metrics.jobs_completed += 1
                return live_job

    def fail_or_dead_letter_job(
        self,
        job: DurableJobRecord,
        *,
        error_code: str,
        error_detail: str,
        retryable: bool,
        base_backoff_seconds: float = 2.0,
    ) -> DurableJobRecord:
        with self._locks.acquire(case_id=job.case_id, incident_id=job.incident_id):
            with self._queue_lock:
                live_job, thread = self._assert_active_lease_locked(
                    job.job_id,
                    job.lease_owner or "",
                    expected_attempt=job.attempt_count,
                    expected_epoch=job.workflow_epoch,
                )
                now = self.now()
                terminal = (not retryable) or (live_job.attempt_count >= live_job.max_attempts)
                live_job.status = "DEAD_LETTER" if terminal else "FAILED"
                live_job.lease_owner = None
                live_job.lease_until = None
                live_job.last_error_code = redact_secrets(error_code)[:80] or "WORKER_ERROR"
                live_job.last_error_detail = redact_secrets(error_detail)[:500]
                if not terminal:
                    backoff = min(
                        300.0,
                        base_backoff_seconds * (2 ** max(0, live_job.attempt_count - 1)),
                    )
                    live_job.next_retry_at = now + timedelta(seconds=backoff)
                    thread.status = "FAILED"
                    self.metrics.jobs_failed_retryable += 1
                else:
                    thread.status = "DEAD_LETTER"
                    self.metrics.jobs_dead_lettered += 1
                live_job.updated_at = now
                thread.active_lease_owner = None
                thread.lease_until = None
                thread.updated_at = now
                return live_job

    def cancel_case_or_job(
        self,
        *,
        case_id: str,
        job_id: UUID | None = None,
        actor_id: str = "operator",
        reason: str = "operator_cancelled",
    ) -> int:
        with self._locks.acquire(case_id=case_id):
            with self._queue_lock:
                now = self.now()
                cancelled = 0
                thread = self._threads.get(case_id)
                if job_id is None and thread is not None:
                    thread.status = "CANCELLED"
                    thread.active_lease_owner = None
                    thread.lease_until = None
                    thread.updated_at = now
                    for wait in self._waits.values():
                        if wait.thread_id == thread.thread_id and wait.status == "WAITING":
                            wait.status = "CANCELLED"
                            wait.woken_at = now
                for job in self._jobs.values():
                    if job.case_id != case_id:
                        continue
                    if job_id is not None and job.job_id != job_id:
                        continue
                    if job.status in {"PENDING", "LEASED", "FAILED", "DEAD_LETTER"}:
                        job.status = "CANCELLED"
                        job.lease_owner = None
                        job.lease_until = None
                        job.cancelled_at = now
                        job.cancelled_by = actor_id
                        job.cancel_reason = reason
                        job.updated_at = now
                        cancelled += 1
                        self.metrics.jobs_cancelled += 1
                return cancelled

    def recover_dead_letter_job(
        self,
        job_id: UUID,
        *,
        actor_id: str = "operator",
        bump_epoch: bool = False,
        reset_attempts: bool = True,
    ) -> DurableJobRecord:
        with self._queue_lock:
            existing = self._jobs.get(job_id)
            if existing is None:
                raise KeyError(f"Unknown job_id '{job_id}'.")
            case_id = existing.case_id
            incident_id = existing.incident_id
        with self._locks.acquire(case_id=case_id, incident_id=incident_id):
            with self._queue_lock:
                job = self._jobs[job_id]
                if job.status != "DEAD_LETTER":
                    raise ValueError(
                        f"Job '{job_id}' has status '{job.status}', expected 'DEAD_LETTER'."
                    )
                now = self.now()
                thread = self._threads_by_id[job.thread_id]
                if bump_epoch:
                    thread.epoch += 1
                    job.workflow_epoch = thread.epoch
                if reset_attempts:
                    job.attempt_count = 0
                job.status = "PENDING"
                job.lease_owner = None
                job.lease_until = None
                job.next_retry_at = now
                job.last_error_code = None
                job.last_error_detail = None
                job.payload["recovered_by"] = actor_id
                job.payload["recovered_at"] = now.isoformat()
                job.updated_at = now
                thread.status = "READY"
                thread.updated_at = now
                return job

    def orphaned_running_job_count(self) -> int:
        now = self.now()
        with self._queue_lock:
            return sum(
                1
                for j in self._jobs.values()
                if j.status == "LEASED" and (j.lease_until is None or j.lease_until <= now)
            )

    def export_snapshot(self) -> dict[str, Any]:
        """Serialize all durable runtime state for cold-restart persistence tests."""
        with self._queue_lock:
            return {
                "threads": [t.to_dict() for t in self._threads.values()],
                "inbox": [e.to_dict() for e in self._inbox_by_event_id.values()],
                "waits": [w.to_dict() for w in self._waits.values()],
                "intents": [i.to_dict() for i in self._intents.values()],
                "outbox": [o.to_dict() for o in self._outbox.values()],
                "jobs": [j.to_dict() for j in self._jobs.values()],
                "metrics": {
                    "jobs_claimed": self.metrics.jobs_claimed,
                    "jobs_completed": self.metrics.jobs_completed,
                    "jobs_waited": self.metrics.jobs_waited,
                    "jobs_failed_retryable": self.metrics.jobs_failed_retryable,
                    "jobs_dead_lettered": self.metrics.jobs_dead_lettered,
                    "jobs_cancelled": self.metrics.jobs_cancelled,
                    "lease_renewals": self.metrics.lease_renewals,
                    "duplicate_attempts": self.metrics.duplicate_attempts,
                    "expired_leases_recovered": self.metrics.expired_leases_recovered,
                    "effective_action_count": self.metrics.effective_action_count,
                    "provider_calls_while_waiting": self.metrics.provider_calls_while_waiting,
                    "recovery_times_ms": list(self.metrics.recovery_times_ms),
                    "queue_ages_ms": list(self.metrics.queue_ages_ms),
                },
            }

    @classmethod
    def from_snapshot(
        cls,
        snapshot: dict[str, Any],
        *,
        clock: VirtualClock | None = None,
    ) -> InMemoryV4RuntimeStore:
        """Rehydrate a brand-new runtime store instance simulating a cold process restart."""
        store = cls(clock=clock)
        for t_data in snapshot.get("threads", []):
            thread = WorkflowThreadState.from_dict(t_data)
            store._threads[thread.case_id] = thread
            store._threads_by_id[thread.thread_id] = thread
        for e_data in snapshot.get("inbox", []):
            ev = InboundEventRecord.from_dict(e_data)
            store._inbox_by_event_id[ev.event_id] = ev
            store._inbox_by_idem[ev.idempotency_key] = ev
            guard = store._guard_for(ev.case_id)
            guard._seen_event_ids.add(ev.event_id)
            guard._seen_idempotency_keys.add(ev.idempotency_key)
        for w_data in snapshot.get("waits", []):
            w = DurableWaitRecord.from_dict(w_data)
            store._waits[w.wait_id] = w
        for i_data in snapshot.get("intents", []):
            i = ActionIntentRecord.from_dict(i_data)
            store._intents[i.stable_action_key] = i
        for o_data in snapshot.get("outbox", []):
            o = V4OutboxRecord.from_dict(o_data)
            store._outbox[o.idempotency_key] = o
        for j_data in snapshot.get("jobs", []):
            j = DurableJobRecord.from_dict(j_data)
            store._jobs[j.job_id] = j
            store._jobs_by_idem[j.idempotency_key] = j
        m_data = snapshot.get("metrics") or {}
        store.metrics = RuntimeWorkerMetrics(
            jobs_claimed=int(m_data.get("jobs_claimed", 0)),
            jobs_completed=int(m_data.get("jobs_completed", 0)),
            jobs_waited=int(m_data.get("jobs_waited", 0)),
            jobs_failed_retryable=int(m_data.get("jobs_failed_retryable", 0)),
            jobs_dead_lettered=int(m_data.get("jobs_dead_lettered", 0)),
            jobs_cancelled=int(m_data.get("jobs_cancelled", 0)),
            lease_renewals=int(m_data.get("lease_renewals", 0)),
            duplicate_attempts=int(m_data.get("duplicate_attempts", 0)),
            expired_leases_recovered=int(m_data.get("expired_leases_recovered", 0)),
            effective_action_count=int(m_data.get("effective_action_count", 0)),
            provider_calls_while_waiting=int(m_data.get("provider_calls_while_waiting", 0)),
            recovery_times_ms=list(m_data.get("recovery_times_ms", [])),
            queue_ages_ms=list(m_data.get("queue_ages_ms", [])),
        )
        return store


class PostgresV4RuntimeStore:
    """PostgreSQL durable runtime store matching migration 20261226000100."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @staticmethod
    def _acquire_pg_locks(
        conn: Any,
        *,
        case_id: str | None = None,
        incident_id: str | None = None,
        task_id: str | None = None,
        outbox_key: str | None = None,
    ) -> None:
        conn.execute(
            "SELECT app.v4_acquire_ordered_locks(%s, %s, %s, %s)",
            (case_id, incident_id, task_id, outbox_key),
        )

    def ensure_thread(
        self,
        *,
        case_id: str,
        pinned_graph_revision: str,
        department_code: str = "UNASSIGNED",
        incident_id: str | None = None,
        grievance_id: UUID | None = None,
        authority_version: int = 1,
    ) -> dict[str, Any]:
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(conn, case_id=case_id, incident_id=incident_id)
            row = conn.execute(
                """
                INSERT INTO app.v4_workflow_threads (
                    case_id, grievance_id, incident_id, department_code,
                    pinned_graph_revision, authority_version
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (case_id) DO UPDATE
                SET updated_at = now()
                RETURNING id, case_id, epoch, revision, pinned_graph_revision,
                          authority_version, checkpoint_cursor, status
                """,
                (
                    case_id,
                    str(grievance_id) if grievance_id else None,
                    incident_id,
                    department_code,
                    pinned_graph_revision,
                    authority_version,
                ),
            ).fetchone()
            return {
                "thread_id": row[0],
                "case_id": row[1],
                "epoch": int(row[2]),
                "revision": int(row[3]),
                "pinned_graph_revision": row[4],
                "authority_version": int(row[5]),
                "checkpoint_cursor": row[6],
                "status": row[7],
            }

    def record_inbound_event(self, event: C1EventEnvelope) -> tuple[str, bool]:
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(
                conn,
                case_id=event.case_id,
                incident_id=event.incident_id,
                task_id=event.task_id,
            )
            existing = conn.execute(
                """
                SELECT event_id FROM app.v4_event_inbox
                WHERE event_id = %s OR idempotency_key = %s
                LIMIT 1
                """,
                (event.event_id, event.idempotency_key),
            ).fetchone()
            if existing is not None:
                return str(existing[0]), True
            conn.execute(
                """
                INSERT INTO app.v4_event_inbox (
                    event_id, idempotency_key, kind, case_id, epoch, revision,
                    incident_id, task_id, cycle_id, correlation_id, policy_version,
                    department_code, payload, occurred_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """,
                (
                    event.event_id,
                    event.idempotency_key,
                    event.kind,
                    event.case_id,
                    event.epoch,
                    event.revision,
                    event.incident_id,
                    event.task_id,
                    event.cycle_id,
                    event.correlation_id,
                    event.policy_version,
                    event.department_code or "UNASSIGNED",
                    json.dumps(event.model_dump(mode="json")),
                    event.occurred_at,
                ),
            )
            return event.event_id, False

    def poll_due_timers(self) -> int:
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                """
                WITH due AS (
                    SELECT w.id, w.thread_id, w.case_id, w.incident_id, w.cycle_id,
                           w.pinned_epoch, w.pinned_graph_revision, t.department_code,
                           t.checkpoint_cursor
                    FROM app.v4_workflow_waits w
                    JOIN app.v4_workflow_threads t ON t.id = w.thread_id
                    WHERE w.status = 'WAITING'
                      AND w.wake_at IS NOT NULL
                      AND w.wake_at <= now()
                      AND t.status <> 'CANCELLED'
                    ORDER BY w.wake_at ASC
                    LIMIT 50
                    FOR UPDATE OF w SKIP LOCKED
                ),
                woken AS (
                    UPDATE app.v4_workflow_waits w
                    SET status = 'WOKEN_BY_TIMER',
                        woken_at = now()
                    FROM due
                    WHERE w.id = due.id
                    RETURNING due.*
                )
                INSERT INTO app.workflow_jobs (
                    job_type, workflow_thread_id, workflow_epoch, pinned_graph_revision,
                    checkpoint_cursor, incident_id, idempotency_key, status, wake_at
                )
                SELECT
                    'v4_scheduled_wake',
                    woken.thread_id,
                    woken.pinned_epoch,
                    woken.pinned_graph_revision,
                    woken.checkpoint_cursor,
                    CASE WHEN woken.incident_id ~* '^[0-9a-f-]{36}$'
                         THEN woken.incident_id::uuid ELSE NULL END,
                    'v4:timer-wake:' || woken.id::text,
                    'PENDING',
                    now()
                FROM woken
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """
            ).fetchall()
            return len(rows)

    def reconcile_action_intent(
        self,
        *,
        case_id: str,
        stable_action_key: str,
        checkpoint_cursor: str,
        event_type: str,
        correlation_id: str,
        safe_payload: dict[str, Any],
        incident_id: str | None = None,
        task_id: str | None = None,
    ) -> bool:
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(
                conn,
                case_id=case_id,
                incident_id=incident_id,
                task_id=task_id,
                outbox_key=stable_action_key,
            )
            outbox_row = conn.execute(
                """
                INSERT INTO app.outbox_events (
                    aggregate_type, aggregate_id, event_type, schema_version,
                    correlation_id, actor_kind, actor_id, safe_payload,
                    idempotency_key, delivery_status
                )
                VALUES (
                    'v4_case',
                    COALESCE(NULLIF(%s, '')::uuid, gen_random_uuid()),
                    %s, 1, %s::uuid, 'system', 'v4-durable-worker', %s::jsonb, %s, 'PENDING'
                )
                ON CONFLICT (idempotency_key) DO UPDATE
                SET delivery_status = app.outbox_events.delivery_status
                RETURNING id
                """,
                (
                    case_id if len(case_id) == 36 else "",
                    event_type,
                    correlation_id,
                    json.dumps(safe_payload),
                    f"v4-outbox:{stable_action_key}",
                ),
            ).fetchone()
            outbox_id = outbox_row[0]
            upd = conn.execute(
                """
                UPDATE app.v4_action_intents
                SET intent_status = 'COMMITTED',
                    checkpoint_cursor = %s,
                    checkpoint_reconciled_at = now(),
                    outbox_event_id = %s,
                    committed_at = COALESCE(committed_at, now()),
                    updated_at = now()
                WHERE stable_action_key = %s
                  AND intent_status <> 'COMMITTED'
                RETURNING id
                """,
                (checkpoint_cursor, str(outbox_id), stable_action_key),
            ).fetchone()
            return upd is not None

    @staticmethod
    def enqueue_durable_step_in_tx(
        conn: Any,
        *,
        case_id: str,
        grievance_id: UUID | None,
        pinned_graph_revision: str,
        department_code: str,
        idempotency_key: str,
        incident_id: str | None = None,
        checkpoint_cursor: str | None = "intake_submitted",
    ) -> tuple[UUID, UUID]:
        """Idempotently create a v4 thread and enqueue its durable workflow step in tx."""
        PostgresV4RuntimeStore._acquire_pg_locks(
            conn, case_id=case_id, incident_id=incident_id
        )
        t_row = conn.execute(
            """
            INSERT INTO app.v4_workflow_threads (
                case_id, grievance_id, incident_id, department_code,
                pinned_graph_revision, checkpoint_cursor, status
            )
            VALUES (%s, %s, %s, %s, %s, %s, 'READY')
            ON CONFLICT (case_id) DO UPDATE
            SET updated_at = now()
            RETURNING id, epoch
            """,
            (
                case_id,
                str(grievance_id) if grievance_id else None,
                incident_id,
                department_code or "UNASSIGNED",
                pinned_graph_revision,
                checkpoint_cursor,
            ),
        ).fetchone()
        thread_id = UUID(str(t_row[0]))
        epoch = int(t_row[1])
        j_row = conn.execute(
            """
            INSERT INTO app.workflow_jobs (
                job_type, grievance_id, workflow_thread_id, workflow_epoch,
                pinned_graph_revision, checkpoint_cursor, idempotency_key, status
            )
            VALUES ('v4_durable_workflow_step', %s, %s, %s, %s, %s, %s, 'PENDING')
            ON CONFLICT (idempotency_key) DO UPDATE
            SET updated_at = now()
            RETURNING id
            """,
            (
                str(grievance_id) if grievance_id else None,
                str(thread_id),
                epoch,
                pinned_graph_revision,
                checkpoint_cursor,
                idempotency_key,
            ),
        ).fetchone()
        return thread_id, UUID(str(j_row[0]))

    def reconcile_missing_v4_workflow_step(
        self,
        *,
        grievance_id: UUID,
        idempotency_key: str | None = None,
    ) -> dict[str, Any] | None:
        """Idempotently ensure a canonical grievance has a V4 thread & durable workflow step."""
        key = idempotency_key or f"v4:intake:{grievance_id}:e1"
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT thread_id, workflow_job_id, workflow_epoch, department_code,
                       pinned_graph_revision, published_revision_id, was_enqueued
                FROM app.enqueue_v4_workflow_step(%s::uuid, %s)
                """,
                (str(grievance_id), key),
            ).fetchone()
        if row is None:
            return None
        return {
            "thread_id": UUID(str(row[0])),
            "workflow_job_id": UUID(str(row[1])),
            "workflow_epoch": int(row[2]),
            "department_code": str(row[3]),
            "pinned_graph_revision": str(row[4]),
            "published_revision_id": str(row[5]) if row[5] is not None else None,
            "was_enqueued": bool(row[6]),
        }

    def load_thread_and_job(
        self,
        job_id: UUID,
    ) -> tuple[DurableJobRecord, WorkflowThreadState, dict[str, Any] | None] | None:
        """Load persisted job, thread state, and latest buffered inbound event if any."""
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT wj.id, wj.job_type, wj.workflow_thread_id, wj.workflow_epoch,
                       wj.pinned_graph_revision, wj.checkpoint_cursor, wj.incident_id,
                       wj.idempotency_key, wj.status, wj.attempt_count, wj.lease_owner,
                       wj.lease_until, wj.wake_at, wj.next_retry_at,
                       t.case_id, t.grievance_id, t.department_code, t.epoch, t.revision,
                       t.authority_version, t.checkpoint_cursor, t.checkpoint_payload,
                       t.status, t.active_lease_owner, t.active_lease_epoch,
                       t.lease_until, t.created_at, t.updated_at
                FROM app.workflow_jobs wj
                JOIN app.v4_workflow_threads t ON t.id = wj.workflow_thread_id
                WHERE wj.id = %s
                """,
                (str(job_id),),
            ).fetchone()
            if row is None:
                return None

            thread_id = UUID(str(row[2]))
            case_id = str(row[14])
            ev_row = conn.execute(
                """
                SELECT event_id, payload
                FROM app.v4_event_inbox
                WHERE case_id = %s AND processing_status = 'BUFFERED'
                ORDER BY received_at ASC
                LIMIT 1
                """,
                (case_id,),
            ).fetchone()
            buffered_event: dict[str, Any] | None = None
            if ev_row is not None:
                raw_ev = ev_row[1]
                if isinstance(raw_ev, str):
                    raw_ev = json.loads(raw_ev)
                buffered_event = {
                    "event_id": str(ev_row[0]),
                    "payload": raw_ev if isinstance(raw_ev, dict) else {},
                }

            checkpoint_payload = row[21]
            if isinstance(checkpoint_payload, str):
                checkpoint_payload = json.loads(checkpoint_payload)
            if not isinstance(checkpoint_payload, dict):
                checkpoint_payload = {}

            job_payload: dict[str, Any] = dict(checkpoint_payload)
            if buffered_event is not None:
                job_payload["inbound_event"] = buffered_event["payload"]
                job_payload["inbound_event_id"] = buffered_event["event_id"]

            now_utc = datetime.now(UTC)
            job_rec = DurableJobRecord(
                job_id=UUID(str(row[0])),
                job_type=str(row[1]),  # type: ignore[arg-type]
                case_id=case_id,
                thread_id=thread_id,
                incident_id=str(row[6]) if row[6] is not None else None,
                department_code=str(row[16] or "UNASSIGNED"),
                provider_name="gemini",
                workflow_epoch=int(row[3] or 1),
                pinned_graph_revision=str(row[4] or ""),
                checkpoint_cursor=str(row[5]) if row[5] is not None else None,
                idempotency_key=str(row[7]),
                payload=job_payload,
                status=str(row[8]),  # type: ignore[arg-type]
                attempt_count=int(row[9] or 0),
                max_attempts=5,
                lease_owner=str(row[10]) if row[10] is not None else None,
                lease_until=row[11],
                heartbeat_at=None,
                wake_at=row[12],
                next_retry_at=row[13] or now_utc,
            )
            thread_state = WorkflowThreadState(
                thread_id=thread_id,
                case_id=case_id,
                grievance_id=UUID(str(row[15])) if row[15] is not None else None,
                incident_id=str(row[6]) if row[6] is not None else None,
                department_code=str(row[16] or "UNASSIGNED"),
                epoch=int(row[17] or 1),
                revision=int(row[18] or 0),
                pinned_graph_revision=str(row[4] or ""),
                authority_version=int(row[19] or 1),
                checkpoint_cursor=str(row[20]) if row[20] is not None else None,
                checkpoint_payload=checkpoint_payload,
                active_lease_owner=str(row[23]) if row[23] is not None else None,
                active_lease_epoch=int(row[24] or 0),
                lease_until=row[25],
                status=str(row[22] or "READY"),  # type: ignore[arg-type]
                created_at=row[26] or now_utc,
                updated_at=row[27] or now_utc,
            )
            return job_rec, thread_state, buffered_event

    def persist_wait_and_release_lease(
        self,
        *,
        thread_id: UUID,
        case_id: str,
        incident_id: str | None,
        epoch: int,
        pinned_graph_revision: str,
        wait_kind: str,
        resume_event_kind: str | None,
        wake_at: datetime | None,
        cycle_id: str | None,
        checkpoint_cursor: str,
        checkpoint_payload: dict[str, Any] | None = None,
        consumed_event_id: str | None = None,
    ) -> None:
        """Persist wait row, update thread checkpoint, release lease, and mark event consumed."""
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(conn, case_id=case_id, incident_id=incident_id)
            task_id = dispatch_id = None
            if checkpoint_payload and checkpoint_payload.get("autonomous_policy_version") and (
                checkpoint_cursor in ("a07:DISPATCH_PENDING_ACCEPTANCE", "a07:AWAITING_FIELD_RESPONSE")
            ):
                dispatch_id = checkpoint_payload["dispatch_id"]
                pinned_graph_revision = "v4-a07-dispatch-prep-v1"
                receipt = conn.execute(
                    """
                    SELECT task_id, send_status, ack_due_at FROM app.v4_dispatch_records
                    WHERE id = %s::uuid AND case_id = %s AND pinned_epoch = %s
                    FOR UPDATE
                    """, (dispatch_id, case_id, epoch),
                ).fetchone()
                if not receipt:
                    raise ValueError("Missing current dispatch receipt")
                task_id, delivery, wake_at = receipt
                if delivery in ("SENT", "DELIVERED", "READ", "RECONCILED_ALREADY_SENT"):
                    checkpoint_cursor = "a07:AWAITING_FIELD_RESPONSE"
                    checkpoint_payload.update(
                        dispatch_state="AWAITING_FIELD_RESPONSE", work_order_status="DISPATCHED",
                        next_permitted_action="AWAIT_FIELD_REPLY_AND_EVIDENCE",
                    )
                elif delivery in ("FAILED", "UNDELIVERED", "UNKNOWN", "UNCERTAIN"):
                    checkpoint_cursor = "a07:DISPATCH_FAILED"
                    checkpoint_payload.update(
                        dispatch_state="DISPATCH_FAILED", next_permitted_action="OFFICER_REVIEW_ACTION",
                    )
                    resume_event_kind = "OFFICER_REVIEW_ACTION"
                    wait_kind = "EVENT"
                    wake_at = None
            conn.execute(
                """
                INSERT INTO app.v4_workflow_waits (
                    thread_id, case_id, incident_id, cycle_id, wait_kind,
                    resume_event_kind, pinned_epoch, pinned_graph_revision,
                    wake_at, status, task_id, dispatch_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'WAITING', %s, %s::uuid)
                ON CONFLICT DO NOTHING
                """,
                (
                    str(thread_id),
                    case_id,
                    incident_id,
                    cycle_id,
                    wait_kind,
                    resume_event_kind,
                    epoch,
                    pinned_graph_revision,
                    wake_at, task_id, dispatch_id,
                ),
            )
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET status = 'WAITING', pinned_graph_revision = %s,
                    checkpoint_cursor = %s,
                    checkpoint_payload = COALESCE(%s::jsonb, checkpoint_payload),
                    revision = revision + 1,
                    active_lease_owner = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE id = %s AND status <> 'CANCELLED'
                """,
                (
                    pinned_graph_revision, checkpoint_cursor,
                    json.dumps(checkpoint_payload) if checkpoint_payload is not None else None,
                    str(thread_id),
                ),
            )
            if consumed_event_id:
                conn.execute(
                    """
                    UPDATE app.v4_event_inbox
                    SET processing_status = 'CONSUMED', consumed_at = now()
                    WHERE event_id = %s AND processing_status = 'BUFFERED'
                    """,
                    (consumed_event_id,),
                )

    def advance_thread_to_next_step(
        self,
        *,
        thread_id: UUID,
        case_id: str,
        grievance_id: UUID | None,
        department_id: UUID | None,
        incident_id: str | None,
        epoch: int,
        next_graph_revision: str,
        checkpoint_cursor: str,
        checkpoint_payload: dict[str, Any] | None = None,
        idempotency_key: str,
        consumed_event_id: str | None = None,
    ) -> UUID:
        """Advance thread checkpoint WITHOUT marking COMPLETED and enqueue next durable step."""
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(conn, case_id=case_id, incident_id=incident_id)
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET status = 'READY',
                    pinned_graph_revision = %s,
                    checkpoint_cursor = %s,
                    checkpoint_payload = COALESCE(%s::jsonb, checkpoint_payload),
                    revision = revision + 1,
                    active_lease_owner = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE id = %s AND status <> 'CANCELLED'
                """,
                (
                    next_graph_revision,
                    checkpoint_cursor,
                    json.dumps(checkpoint_payload) if checkpoint_payload is not None else None,
                    str(thread_id),
                ),
            )
            j_row = conn.execute(
                """
                INSERT INTO app.workflow_jobs (
                    job_type, grievance_id, department_id, workflow_thread_id,
                    workflow_epoch, pinned_graph_revision, checkpoint_cursor,
                    idempotency_key, status, attempt_count
                )
                VALUES ('v4_durable_workflow_step', %s, %s, %s, %s, %s, %s, %s, 'PENDING', 0)
                ON CONFLICT (idempotency_key) DO UPDATE
                SET updated_at = now()
                RETURNING id
                """,
                (
                    str(grievance_id) if grievance_id else None,
                    str(department_id) if department_id else None,
                    str(thread_id),
                    epoch,
                    next_graph_revision,
                    checkpoint_cursor,
                    idempotency_key,
                ),
            ).fetchone()
            if consumed_event_id:
                conn.execute(
                    """
                    UPDATE app.v4_event_inbox
                    SET processing_status = 'CONSUMED', consumed_at = now()
                    WHERE event_id = %s AND processing_status = 'BUFFERED'
                    """,
                    (consumed_event_id,),
                )
            return UUID(str(j_row[0]))

    def complete_thread_step(
        self,
        *,
        thread_id: UUID,
        case_id: str,
        incident_id: str | None,
        checkpoint_cursor: str,
        checkpoint_payload: dict[str, Any] | None = None,
        consumed_event_id: str | None = None,
    ) -> None:
        """Persist completed step checkpoint on thread and mark buffered event consumed."""
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(conn, case_id=case_id, incident_id=incident_id)
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET status = 'COMPLETED',
                    checkpoint_cursor = %s,
                    checkpoint_payload = COALESCE(%s::jsonb, checkpoint_payload),
                    revision = revision + 1,
                    active_lease_owner = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE id = %s AND status <> 'CANCELLED'
                """,
                (
                    checkpoint_cursor,
                    json.dumps(checkpoint_payload) if checkpoint_payload is not None else None,
                    str(thread_id),
                ),
            )
            if consumed_event_id:
                conn.execute(
                    """
                    UPDATE app.v4_event_inbox
                    SET processing_status = 'CONSUMED', consumed_at = now()
                    WHERE event_id = %s AND processing_status = 'BUFFERED'
                    """,
                    (consumed_event_id,),
                )

    def fail_thread_step(
        self,
        *,
        thread_id: UUID,
        case_id: str,
        dead_letter: bool,
    ) -> None:
        """Persist failed or terminal DEAD_LETTER state on thread cleanly."""
        next_status = "DEAD_LETTER" if dead_letter else "FAILED"
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(conn, case_id=case_id)
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET status = %s,
                    active_lease_owner = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE id = %s AND status <> 'CANCELLED'
                """,
                (next_status, str(thread_id)),
            )

    def record_verified_timer_wake(
        self,
        *,
        thread_id: UUID,
        case_id: str,
        wake_job_id: UUID,
        epoch: int,
    ) -> str | None:
        """Confirm a persisted woken timer row exists and emit idempotent outbox audit."""
        with open_backend_service_transaction(self._settings) as conn:
            self._acquire_pg_locks(conn, case_id=case_id)
            w_row = conn.execute(
                """
                SELECT id::text, cycle_id, wait_kind
                FROM app.v4_workflow_waits
                WHERE thread_id = %s
                  AND status IN ('WOKEN_BY_TIMER', 'WOKEN_BY_EVENT')
                ORDER BY woken_at DESC NULLS LAST, created_at DESC
                LIMIT 1
                """,
                (str(thread_id),),
            ).fetchone()
            if w_row is None:
                return None
            wait_id = str(w_row[0])
            cursor = f"woken:{w_row[1] or wait_id}"
            corr_uuid = str(uuid5(NAMESPACE_URL, f"v4-wake:{wake_job_id}"))
            agg_uuid = (
                case_id
                if len(case_id) == 36
                else str(uuid5(NAMESPACE_URL, f"v4-case:{case_id}"))
            )
            conn.execute(
                """
                INSERT INTO app.outbox_events (
                    aggregate_type, aggregate_id, event_type, schema_version,
                    correlation_id, actor_kind, actor_id, safe_payload,
                    idempotency_key, delivery_status
                )
                VALUES (
                    'v4_case', %s::uuid, 'v4.timer_wake_processed', 1,
                    %s::uuid, 'system', 'v4-durable-worker', %s::jsonb, %s, 'PENDING'
                )
                ON CONFLICT (idempotency_key) DO NOTHING
                """,
                (
                    agg_uuid,
                    corr_uuid,
                    json.dumps(
                        {
                            "wait_id": wait_id,
                            "cycle_id": w_row[1],
                            "wait_kind": str(w_row[2]),
                            "epoch": epoch,
                        }
                    ),
                    f"v4-wake-outbox:{wake_job_id}",
                ),
            )
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET status = 'READY',
                    checkpoint_cursor = %s,
                    revision = revision + 1,
                    active_lease_owner = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE id = %s AND status <> 'CANCELLED'
                """,
                (cursor, str(thread_id)),
            )
            return cursor
