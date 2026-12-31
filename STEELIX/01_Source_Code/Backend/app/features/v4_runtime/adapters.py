"""Public C1 runtime adapters (enqueue, resume, schedule, cancel, outbox) for v4 modules."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from ._contracts_bridge import C1EventEnvelope, C1EventKind
from .schemas import (
    ActionIntentRecord,
    DurableJobRecord,
    DurableWaitRecord,
    InboundEventRecord,
    V4OutboxRecord,
    V4WaitKind,
)
from .store import InMemoryV4RuntimeStore


@dataclass(frozen=True, slots=True)
class ConsultationWakeDispatch:
    """Result returned when a scheduled consultation timer wakes an isolated B05 cycle."""

    case_id: str
    cycle_id: str | None
    event: C1EventEnvelope
    handler_result: dict[str, Any]
    ai_provider_calls: int = 0


class C1OutboxAdapter:
    """Outbox query & delivery adapter backed by the durable runtime store."""

    def __init__(self, store: InMemoryV4RuntimeStore) -> None:
        self._store = store

    def list_events(self, *, case_id: str | None = None) -> list[V4OutboxRecord]:
        return self._store.list_outbox(case_id=case_id)

    def mark_published(self, idempotency_key: str) -> V4OutboxRecord:
        with self._store._queue_lock:
            rec = self._store._outbox.get(idempotency_key)
            if rec is None:
                raise KeyError(f"Unknown outbox idempotency_key '{idempotency_key}'.")
            rec.delivery_status = "PUBLISHED"
            rec.published_at = self._store.now()
            return rec


class C1RuntimeAdapters:
    """Unified C1 adapter facade exported by A02 for B01-B10 and A03-A10 modules."""

    def __init__(self, store: InMemoryV4RuntimeStore) -> None:
        self._store = store
        self.outbox = C1OutboxAdapter(store)
        self._b05_wake_handlers: dict[str, Callable[[C1EventEnvelope], dict[str, Any]]] = {}

    @property
    def store(self) -> InMemoryV4RuntimeStore:
        return self._store

    def enqueue(
        self,
        *,
        case_id: str,
        pinned_graph_revision: str,
        idempotency_key: str,
        department_code: str = "UNASSIGNED",
        provider_name: str = "deterministic",
        incident_id: str | None = None,
        checkpoint_cursor: str | None = None,
        payload: dict[str, Any] | None = None,
        event: C1EventEnvelope | None = None,
        max_attempts: int = 5,
    ) -> tuple[DurableJobRecord, bool]:
        """Enqueue durable execution for a case, optionally recording its triggering C1 event."""
        self._store.ensure_thread(
            case_id=case_id,
            pinned_graph_revision=pinned_graph_revision,
            department_code=department_code,
            incident_id=incident_id,
        )
        if event is not None:
            self._store.record_inbound_event(event)
        return self._store.enqueue_job(
            case_id=case_id,
            job_type="v4_durable_workflow_step",
            idempotency_key=idempotency_key,
            pinned_graph_revision=pinned_graph_revision,
            department_code=department_code,
            provider_name=provider_name,
            incident_id=incident_id,
            checkpoint_cursor=checkpoint_cursor,
            payload=payload,
            max_attempts=max_attempts,
        )

    def resume(
        self, event: C1EventEnvelope
    ) -> tuple[InboundEventRecord, bool, DurableWaitRecord | None]:
        """Ingest a validated C1 event, waking any compatible wait or buffering early replies."""
        return self._store.record_inbound_event(event)

    def schedule(
        self,
        *,
        case_id: str,
        wake_at: datetime,
        pinned_graph_revision: str,
        wait_kind: V4WaitKind = "TIMER",
        resume_event_kind: C1EventKind | None = "consultation.timer_expired",
        cycle_id: str | None = None,
        incident_id: str | None = None,
        active_job: DurableJobRecord | None = None,
        checkpoint_cursor: str | None = None,
        checkpoint_payload: dict[str, Any] | None = None,
    ) -> tuple[DurableWaitRecord, InboundEventRecord | None]:
        """Persist a timer/event wait; releases the active job lease when waiting mid-step."""
        if active_job is not None:
            return self._store.persist_wait_and_release_lease(
                active_job,
                wait_kind=wait_kind,
                resume_event_kind=resume_event_kind,
                wake_at=wake_at,
                cycle_id=cycle_id,
                checkpoint_cursor=checkpoint_cursor,
                checkpoint_payload=checkpoint_payload,
            )

        thread = self._store.ensure_thread(
            case_id=case_id,
            pinned_graph_revision=pinned_graph_revision,
            incident_id=incident_id,
        )
        now = self._store.now()
        with self._store._locks.acquire(case_id=case_id, incident_id=incident_id):
            with self._store._queue_lock:
                wait = DurableWaitRecord(
                    wait_id=uuid4(),
                    thread_id=thread.thread_id,
                    case_id=case_id,
                    incident_id=incident_id,
                    cycle_id=cycle_id,
                    wait_kind=wait_kind,
                    resume_event_kind=resume_event_kind,
                    pinned_epoch=thread.epoch,
                    pinned_graph_revision=pinned_graph_revision,
                    wake_at=wake_at,
                    status="WAITING",
                    woke_by_event_id=None,
                    created_at=now,
                )
                self._store._waits[wait.wait_id] = wait
                thread.status = "WAITING"
                thread.updated_at = now
                early_ev = self._store.find_buffered_reply_locked(thread, wait)
                if early_ev is not None:
                    self._store._wake_matching_wait_locked(thread, early_ev)
                return wait, early_ev

    def cancel(
        self,
        *,
        case_id: str,
        job_id: UUID | None = None,
        actor_id: str = "operator",
        reason: str = "operator_cancelled",
    ) -> int:
        """Cancel pending/active durable jobs and waits cleanly for a case or job."""
        return self._store.cancel_case_or_job(
            case_id=case_id,
            job_id=job_id,
            actor_id=actor_id,
            reason=reason,
        )

    def poll_due_timers(self) -> list[DurableWaitRecord]:
        """Promote any due durable waits whose wake_at <= clock.now() to ready wake jobs."""
        return self._store.poll_due_timers(at_time=self._store.now())

    def register_b05_wake_handler(
        self,
        name: str,
        handler: Callable[[C1EventEnvelope], dict[str, Any]],
    ) -> None:
        """Register an isolated B05 consultation timer callback (zero AI calls required)."""
        self._b05_wake_handlers[name] = handler

    def dispatch_consultation_wake(
        self,
        job: DurableJobRecord,
        *,
        handler_name: str = "b05_consultation_timer",
    ) -> ConsultationWakeDispatch:
        """Emit canonical C1 timer_expired envelope and invoke B05 without an AI provider."""
        thread = self._store.get_thread(job.case_id)
        if thread is None:
            raise KeyError(f"Unknown case thread '{job.case_id}'.")
        now = self._store.now()
        cycle_id = str(job.payload.get("cycle_id") or f"cycle:{job.case_id}")
        event = C1EventEnvelope(
            event_id=f"evt-timer-{job.job_id}",
            kind="consultation.timer_expired",
            case_id=job.case_id,
            epoch=job.workflow_epoch,
            revision=max(1, thread.revision),
            occurred_at=now,
            received_at=now,
            correlation_id=f"corr:{job.job_id}",
            policy_version="v4-a02",
            department_code=job.department_code,
            incident_id=job.incident_id,
            cycle_id=cycle_id,
            idempotency_key=f"timer-expired:{job.job_id}",
        )
        handler = self._b05_wake_handlers.get(handler_name)
        handler_result = handler(event) if handler is not None else {"woken": True}
        return ConsultationWakeDispatch(
            case_id=job.case_id,
            cycle_id=cycle_id,
            event=event,
            handler_result=handler_result,
            ai_provider_calls=0,
        )

    def recover_dead_letter(
        self,
        job_id: UUID,
        *,
        actor_id: str = "operator",
        bump_epoch: bool = False,
        reset_attempts: bool = True,
    ) -> DurableJobRecord:
        """Operator recovery helper to re-queue a dead-lettered durable job."""
        return self._store.recover_dead_letter_job(
            job_id,
            actor_id=actor_id,
            bump_epoch=bump_epoch,
            reset_attempts=reset_attempts,
        )

    def reconcile_checkpoint(
        self,
        *,
        stable_action_key: str,
        checkpoint_cursor: str,
        event_type: str,
        correlation_id: str,
        safe_payload: dict[str, Any] | None = None,
        provider_receipt: dict[str, Any] | None = None,
    ) -> tuple[ActionIntentRecord, V4OutboxRecord | None]:
        """Reconcile an external checkpoint recorded outside a DB transaction."""
        return self._store.reconcile_external_checkpoint(
            stable_action_key=stable_action_key,
            checkpoint_cursor=checkpoint_cursor,
            event_type=event_type,
            correlation_id=correlation_id,
            safe_payload=safe_payload,
            provider_receipt=provider_receipt,
        )
