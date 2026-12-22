"""Event-driven Investigation Continuation Service (D1 Batch C -> Final D1 lifecycle fix).

Connects `evaluate_investigation_continuation()` to concrete D1/D2/D3 event payloads
with explicit lifecycle states so failed executions can be retried cleanly, concurrent
duplicates are rejected, preview calls never consume event IDs, and completed events
remain idempotent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import Any, Literal

from app.features.department_ai.agent_memory import (
    ContinuationDecision,
    ReassessmentTrigger,
    evaluate_investigation_continuation,
)

ContinuationLifecycleStatus = Literal[
    "received",
    "validated",
    "queued_for_reassessment",
    "processing",
    "completed",
    "retryable_failure",
    "terminal_failure",
    "waiting_for_info",
    "waiting_for_intervention",
]


@dataclass(frozen=True)
class ContinuationEvent:
    event_id: str
    grievance_id: str
    trigger: ReassessmentTrigger
    previous_version: int
    current_version: int
    previous_revision: int = 1
    completed_tool_ids: tuple[str, ...] = ()
    consequential_tool_ids: tuple[str, ...] = ()
    provider_available: bool = True
    received_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass
class ContinuationRecord:
    event_id: str
    status: ContinuationLifecycleStatus
    decision: ContinuationDecision
    attempts: int = 0
    job_id: str | None = None
    last_error: str | None = None
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


class InvestigationContinuationService:
    """Lifecycle-aware idempotent receiver for workflow/D2/D3 continuation events."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._records: dict[str, ContinuationRecord] = {}

    def begin_event(
        self,
        event: ContinuationEvent,
        *,
        preview: bool = False,
    ) -> tuple[ContinuationDecision, bool, ContinuationLifecycleStatus]:
        """Validate and claim an event for execution.

        Returns `(decision, should_execute_now, lifecycle_status)`.
        - `preview=True` evaluates without consuming `event_id`.
        - `completed` returns cached decision with `should_execute_now=False`.
        - `processing` returns cached decision with `should_execute_now=False` (concurrent guard).
        - `retryable_failure` permits a legitimate retry (`should_execute_now=True`).
        """
        if not event.event_id or not event.event_id.strip():
            raise ValueError("Continuation event_id is required.")
        if event.current_version < event.previous_version:
            raise ValueError("Stale continuation event: current_version < previous_version.")

        if preview:
            decision = evaluate_investigation_continuation(
                grievance_id=event.grievance_id,
                previous_version=event.previous_version,
                current_version=event.current_version,
                previous_revision=event.previous_revision,
                trigger=event.trigger,
                completed_tool_ids=event.completed_tool_ids,
                consequential_tool_ids=event.consequential_tool_ids,
                provider_available=event.provider_available,
            )
            return decision, False, "validated"

        with self._lock:
            existing = self._records.get(event.event_id)
            if existing is not None:
                if existing.status in {
                    "completed",
                    "terminal_failure",
                    "processing",
                    "queued_for_reassessment",
                }:
                    return existing.decision, False, existing.status
                if existing.status in {
                    "retryable_failure",
                    "waiting_for_info",
                    "waiting_for_intervention",
                }:
                    existing.status = "processing"
                    existing.attempts += 1
                    existing.updated_at = datetime.now(UTC).isoformat()
                    return existing.decision, existing.decision.should_continue, "processing"

            decision = evaluate_investigation_continuation(
                grievance_id=event.grievance_id,
                previous_version=event.previous_version,
                current_version=event.current_version,
                previous_revision=event.previous_revision,
                trigger=event.trigger,
                completed_tool_ids=event.completed_tool_ids,
                consequential_tool_ids=event.consequential_tool_ids,
                provider_available=event.provider_available,
            )
            if not decision.should_continue:
                initial_status: ContinuationLifecycleStatus = (
                    "waiting_for_info"
                    if decision.wait_state == "waiting_for_citizen"
                    else "waiting_for_intervention"
                )
                self._records[event.event_id] = ContinuationRecord(
                    event_id=event.event_id,
                    status=initial_status,
                    decision=decision,
                    attempts=1,
                )
                return decision, False, initial_status

            self._records[event.event_id] = ContinuationRecord(
                event_id=event.event_id,
                status="processing",
                decision=decision,
                attempts=1,
            )
            return decision, True, "processing"

    def mark_completed(self, event_id: str) -> ContinuationLifecycleStatus:
        with self._lock:
            rec = self._records.get(event_id)
            if rec is None:
                raise KeyError(f"Unknown continuation event_id '{event_id}'.")
            rec.status = "completed"
            rec.last_error = None
            rec.updated_at = datetime.now(UTC).isoformat()
            return rec.status

    def mark_queued(
        self, event_id: str, *, job_id: str | None = None
    ) -> ContinuationLifecycleStatus:
        with self._lock:
            rec = self._records.get(event_id)
            if rec is None:
                raise KeyError(f"Unknown continuation event_id '{event_id}'.")
            rec.status = "queued_for_reassessment"
            if job_id is not None:
                rec.job_id = job_id
            rec.last_error = None
            rec.updated_at = datetime.now(UTC).isoformat()
            return rec.status

    def mark_waiting(self, event_id: str, *, for_info: bool = False) -> ContinuationLifecycleStatus:
        with self._lock:
            rec = self._records.get(event_id)
            if rec is None:
                raise KeyError(f"Unknown continuation event_id '{event_id}'.")
            rec.status = "waiting_for_info" if for_info else "waiting_for_intervention"
            rec.updated_at = datetime.now(UTC).isoformat()
            return rec.status

    def mark_failed(
        self, event_id: str, error_detail: str, *, retryable: bool = True
    ) -> ContinuationLifecycleStatus:
        with self._lock:
            rec = self._records.get(event_id)
            if rec is None:
                raise KeyError(f"Unknown continuation event_id '{event_id}'.")
            rec.status = "retryable_failure" if retryable else "terminal_failure"
            rec.last_error = (error_detail or "")[:400]
            rec.updated_at = datetime.now(UTC).isoformat()
            return rec.status

    def get_record(self, event_id: str) -> ContinuationRecord | None:
        with self._lock:
            return self._records.get(event_id)

    def handle_event(self, event: ContinuationEvent) -> tuple[ContinuationDecision, bool]:
        """Backward-compatible helper returning `(decision, is_new)` and marking completed."""
        decision, should_exec, status = self.begin_event(event)
        if should_exec:
            self.mark_completed(event.event_id)
            return decision, True
        return decision, status in {"waiting_for_info", "waiting_for_intervention"} and (
            self._records[event.event_id].attempts == 1
        )

    def processed_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._records.values() if r.status == "completed")


_SHARED_CONTINUATION_SERVICE = InvestigationContinuationService()


def get_continuation_service() -> InvestigationContinuationService:
    """Return the shared in-process continuation lifecycle ledger (no internal HTTP needed)."""
    return _SHARED_CONTINUATION_SERVICE


def enqueue_continuation_job(
    *,
    event_id: str,
    grievance_id: str,
    work_item_id: str | None = None,
    workflow_run_id: str | None = None,
) -> str | None:
    """Persist an idempotent `execute_department_ai_work_item` row in `app.workflow_jobs`.

    Returns the real persisted job UUID string (or existing queued job UUID on duplicate),
    or ``None`` if no eligible department AI work item exists for the grievance.
    """
    from app.core.config import get_settings
    from app.core.database import open_backend_service_transaction

    idem_key = f"cont:{event_id}"[:160]
    with open_backend_service_transaction(get_settings()) as conn:
        existing = conn.execute(
            "SELECT id FROM app.workflow_jobs WHERE idempotency_key = %s LIMIT 1",
            (idem_key,),
        ).fetchone()
        if existing is not None:
            return str(existing[0])

        resolved_wf_run_id = workflow_run_id
        if resolved_wf_run_id is None:
            if work_item_id is not None:
                wi_row = conn.execute(
                    "SELECT workflow_run_id FROM app.department_ai_work_items "
                    "WHERE id = %s LIMIT 1",
                    (work_item_id,),
                ).fetchone()
            else:
                wi_row = conn.execute(
                    """
                    SELECT workflow_run_id
                    FROM app.department_ai_work_items
                    WHERE grievance_id = %s
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (grievance_id,),
                ).fetchone()
            if wi_row is None or wi_row[0] is None:
                return None
            resolved_wf_run_id = str(wi_row[0])

        inserted = conn.execute(
            """
            INSERT INTO app.workflow_jobs (
                job_type, grievance_id, workflow_run_id, idempotency_key,
                status, attempt_count, next_retry_at
            )
            VALUES (
                'execute_department_ai_work_item', %s::uuid, %s::uuid, %s,
                'PENDING', 0, now()
            )
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING id
            """,
            (grievance_id, resolved_wf_run_id, idem_key),
        ).fetchone()
        if inserted is not None:
            return str(inserted[0])
        fallback = conn.execute(
            "SELECT id FROM app.workflow_jobs WHERE idempotency_key = %s LIMIT 1",
            (idem_key,),
        ).fetchone()
        return str(fallback[0]) if fallback is not None else None


def record_domain_continuation(
    *,
    event_id: str,
    grievance_id: str,
    trigger: ReassessmentTrigger,
    previous_version: int,
    current_version: int,
    previous_revision: int = 1,
    completed_tool_ids: tuple[str, ...] = (),
    consequential_tool_ids: tuple[str, ...] = (),
    provider_available: bool = True,
    execution_completed: bool = False,
    durable_enqueue: bool = True,
    enqueue_fn: Any | None = None,
    work_item_id: str | None = None,
    workflow_run_id: str | None = None,
) -> tuple[ContinuationDecision, bool, ContinuationLifecycleStatus]:
    """Trusted backend producer helper used by approval, dispute & intake services.

    Honesty invariants:
    - Never marks an event ``completed`` unless ``execution_completed=True``.
    - Never marks an event ``queued_for_reassessment`` unless a real durable job ID
      is returned by ``enqueue_fn`` / ``enqueue_continuation_job()``.
    - On enqueue failure, records ``retryable_failure`` so a retry can re-attempt cleanly.
    """
    svc = get_continuation_service()
    ev = ContinuationEvent(
        event_id=event_id,
        grievance_id=grievance_id,
        trigger=trigger,
        previous_version=max(1, previous_version),
        current_version=max(max(1, previous_version), current_version),
        previous_revision=max(1, previous_revision),
        completed_tool_ids=completed_tool_ids,
        consequential_tool_ids=consequential_tool_ids,
        provider_available=provider_available,
    )
    decision, should_exec, status = svc.begin_event(ev, preview=False)
    if should_exec:
        if execution_completed:
            status = svc.mark_completed(event_id)
        elif durable_enqueue:
            fn = enqueue_fn or enqueue_continuation_job
            try:
                job_id = fn(
                    event_id=event_id,
                    grievance_id=grievance_id,
                    work_item_id=work_item_id,
                    workflow_run_id=workflow_run_id,
                )
            except Exception as exc:
                status = svc.mark_failed(event_id, f"Durable enqueue failed: {exc}", retryable=True)
            else:
                if job_id:
                    status = svc.mark_queued(event_id, job_id=str(job_id))
                else:
                    status = svc.mark_waiting(event_id, for_info=False)
        else:
            status = svc.mark_waiting(event_id, for_info=False)
    return decision, should_exec, status
