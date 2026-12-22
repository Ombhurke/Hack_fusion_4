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
from typing import Literal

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
                if existing.status in {"completed", "terminal_failure", "processing"}:
                    return existing.decision, False, existing.status
                if existing.status in {
                    "queued_for_reassessment",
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

    def mark_queued(self, event_id: str) -> ContinuationLifecycleStatus:
        with self._lock:
            rec = self._records.get(event_id)
            if rec is None:
                raise KeyError(f"Unknown continuation event_id '{event_id}'.")
            rec.status = "queued_for_reassessment"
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
) -> tuple[ContinuationDecision, bool, ContinuationLifecycleStatus]:
    """Trusted backend producer helper used by approval, dispute & intake services.

    Honesty invariant: never marks an event ``completed`` unless ``execution_completed=True``;
    accepted but unexecuted events transition to ``queued_for_reassessment``.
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
        status = svc.mark_completed(event_id) if execution_completed else svc.mark_queued(event_id)
    return decision, should_exec, status
