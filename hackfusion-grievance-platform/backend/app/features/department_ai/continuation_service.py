"""Event-driven Investigation Continuation Service (D1 Batch C -> Final D1 lifecycle fix).

Connects `evaluate_investigation_continuation()` to concrete D1/D2/D3 event payloads
with explicit lifecycle states so failed executions can be retried cleanly, concurrent
duplicates are rejected, preview calls never consume event IDs, and completed events
remain idempotent.
"""

from __future__ import annotations

import hashlib
import json
import logging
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


@dataclass(frozen=True)
class ReassessmentJob:
    id: str
    status: str


def _try_append_continuation_audit(
    conn: Any,
    *,
    grievance_id: str,
    action: str,
    target_table: str,
    outcome: str,
    metadata: dict[str, Any],
    actor_user_id: Any = None,
) -> None:
    """Safely record an optional continuation audit event inside a savepoint.

    Never impersonates an admin/staff actor when `actor_user_id` is absent (since
    `app.append_audit_event()` requires `app.current_actor_id()`), and uses a
    PostgreSQL savepoint (`conn.transaction()`) so any SQL failure never aborts
    the outer workflow_jobs transaction.
    """
    if actor_user_id is None:
        logging.getLogger(__name__).info(
            "Skipping append_audit_event(%s) for unattributed system enqueue on %s",
            action,
            grievance_id,
        )
        return
    try:
        with conn.transaction():
            conn.execute(
                """
                SELECT app.append_audit_event(
                    %s::uuid, 'system', %s, %s, %s, 'continuation-v2', %s, %s::jsonb
                )
                """,
                (
                    grievance_id,
                    action,
                    target_table,
                    grievance_id,
                    outcome,
                    json.dumps(metadata),
                ),
            )
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "Continuation audit event %s skipped safely via savepoint (%s)",
            action,
            type(exc).__name__,
        )


def enqueue_continuation_job(
    *,
    event_id: str,
    grievance_id: str,
    trigger: ReassessmentTrigger,
    work_item_id: str | None = None,
    workflow_run_id: str | None = None,
    settings: Any = None,
    actor_user_id: Any = None,
) -> ReassessmentJob | None:
    """Atomically create a fresh read-only investigation, preserving closed history."""
    from app.core.config import get_settings
    from app.core.database import open_backend_service_transaction

    digest = hashlib.sha256(f"{grievance_id}:{event_id}".encode()).hexdigest()
    key = f"cont:v2:{trigger}:{digest}"
    cfg = settings or get_settings()
    tx = (
        open_backend_service_transaction(cfg, actor_user_id=actor_user_id)
        if actor_user_id is not None
        else open_backend_service_transaction(cfg)
    )
    with tx as conn:
        # A duplicate may already be terminal, even after the API process restarts.
        def existing() -> ReassessmentJob | None:
            row = conn.execute(
                "SELECT id, status FROM app.workflow_jobs "
                "WHERE idempotency_key = %s AND grievance_id = %s",
                (key, grievance_id),
            ).fetchone()
            return ReassessmentJob(str(row[0]), row[1]) if row else None

        prior = existing()
        if prior:
            return prior
        # Reject ambiguous cross-department and stale case links. A general case
        # event belongs to the current owner, never the most recent child agent.
        source = conn.execute(
            """
            SELECT wi.id, g.department_id, da.id, da.active_published_revision_id,
                   g.jurisdiction_id, wi.priority, wi.status,
                   EXISTS (
                       SELECT 1 FROM app.ai_action_approvals a
                       WHERE a.grievance_id = g.id AND a.status IN ('PENDING', 'APPROVED')
                   ) AS has_active_approval
            FROM app.grievances g
            JOIN app.department_ai_work_items wi
              ON wi.grievance_id = g.id AND wi.department_id = g.department_id
            JOIN app.department_agents da ON da.department_id = g.department_id
            WHERE g.id = %s AND da.status = 'active'
              AND da.active_published_revision_id IS NOT NULL
              AND (da.scope_mode = 'department_all' OR
                   (da.scope_mode = 'selected_jurisdictions'
                    AND g.jurisdiction_id = ANY(da.jurisdiction_ids)))
              AND (%s::uuid IS NULL OR wi.id = %s)
              AND (%s::uuid IS NULL OR wi.workflow_run_id = %s)
              AND g.status NOT IN ('CLOSED', 'REJECTED')
            ORDER BY wi.created_at DESC, wi.id DESC LIMIT 1 FOR UPDATE OF g
            """,
            (grievance_id, work_item_id, work_item_id, workflow_run_id, workflow_run_id),
        ).fetchone()
        if not source:
            # No active eligible AI employee — record an observable intervention event so
            # human staff see the update instead of silently dropping it.
            _try_append_continuation_audit(
                conn,
                grievance_id=grievance_id,
                action="continuation.needs_human_review",
                target_table="app.grievances",
                outcome="BLOCKED",
                metadata={"trigger": trigger, "reason": "no_eligible_ai_employee"},
                actor_user_id=actor_user_id,
            )
            return existing()

        wi_status = str(source[6])
        has_active_approval = bool(source[7]) if len(source) > 7 else False
        defer_seconds = 0
        if has_active_approval:
            # Never silently execute a stale approval after material updates: record an
            # observable audit event flagging pending approval(s) for human re-review, and
            # defer reassessment briefly so human review sees both facts cleanly.
            _try_append_continuation_audit(
                conn,
                grievance_id=grievance_id,
                action="approval.evidence_updated_while_pending",
                target_table="app.ai_action_approvals",
                outcome="PENDING_REVIEW",
                metadata={"trigger": trigger, "event_id": event_id},
                actor_user_id=actor_user_id,
            )
            defer_seconds = 60
        elif wi_status in {"RUNNING", "QUEUED_FOR_EMPLOYEE", "WAITING_FOR_REVIEW"}:
            # Retain material updates received mid-flight in a deferred durable job
            # (using existing workflow_jobs.next_retry_at — zero parallel queue).
            defer_seconds = 30
        elif wi_status not in {"COMPLETED", "HANDLED"}:
            return existing()

        job = conn.execute(
            """
            INSERT INTO app.workflow_jobs (job_type, grievance_id, idempotency_key, next_retry_at)
            VALUES (
                'execute_department_ai_work_item', %s, %s,
                now() + (%s || ' seconds')::interval
            )
            ON CONFLICT (idempotency_key) DO NOTHING RETURNING id
            """,
            (grievance_id, key, str(defer_seconds)),
        ).fetchone()
        if not job:
            return existing()
        run = conn.execute(
            """
            INSERT INTO app.workflow_runs (grievance_id, workflow_name, status, correlation_id)
            VALUES (%s, 'investigation_reassessment', 'PENDING', gen_random_uuid()) RETURNING id
            """,
            (grievance_id,),
        ).fetchone()
        if not run:
            raise RuntimeError("Reassessment run was not created")
        conn.execute(
            "UPDATE app.workflow_jobs SET workflow_run_id = %s WHERE id = %s", (run[0], job[0])
        )
        conn.execute(
            """
            INSERT INTO app.department_ai_work_items
            (grievance_id, department_id, department_agent_id, pinned_revision_id,
             jurisdiction_id, priority, workflow_run_id, workflow_job_id, status,
             safe_summary, idempotency_key)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'QUEUED_FOR_EMPLOYEE',%s,%s)
            """,
            (
                grievance_id,
                *source[1:6],
                run[0],
                job[0],
                f"Reassessment: {trigger}",
                f"review:{source[0]}:{digest}",
            ),
        )
        return ReassessmentJob(str(job[0]), "PENDING")


def notify_case_update(
    grievance_id: Any,
    trigger: ReassessmentTrigger,
    source_id: Any,
    settings: Any,
    *,
    actor_user_id: Any = None,
) -> None:
    """A committed reply/upload need not increment the grievance version."""
    from app.core.database import open_backend_service_transaction

    try:
        with open_backend_service_transaction(settings) as conn:
            row = conn.execute(
                "SELECT version FROM app.grievances WHERE id = %s", (grievance_id,)
            ).fetchone()
        if row:
            record_domain_continuation(
                event_id=f"{trigger}:{source_id}",
                grievance_id=str(grievance_id),
                trigger=trigger,
                previous_version=row[0],
                current_version=row[0],
                settings=settings,
                actor_user_id=actor_user_id,
            )
    except Exception:
        logging.getLogger(__name__).warning("Unable to schedule committed %s", trigger)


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
    settings: Any = None,
    durable_enqueue: bool = True,
    enqueue_fn: Any | None = None,
    work_item_id: str | None = None,
    workflow_run_id: str | None = None,
    actor_user_id: Any = None,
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
                    **(
                        {}
                        if enqueue_fn
                        else {
                            "trigger": trigger,
                            "settings": settings,
                            "actor_user_id": actor_user_id,
                        }
                    ),
                    event_id=event_id,
                    grievance_id=grievance_id,
                    work_item_id=work_item_id,
                    workflow_run_id=workflow_run_id,
                )
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Reassessment enqueue failed for %s (%s)", trigger, type(exc).__name__
                )
                status = svc.mark_failed(event_id, "Durable enqueue failed", retryable=True)
            else:
                if isinstance(job_id, ReassessmentJob):
                    if job_id.status == "COMPLETED":
                        status = svc.mark_completed(event_id)
                    elif job_id.status in {"PENDING", "LEASED"}:
                        status = svc.mark_queued(event_id, job_id=job_id.id)
                    else:
                        status = svc.mark_failed(
                            event_id, "Existing workflow job failed", retryable=False
                        )
                elif job_id:
                    status = svc.mark_queued(event_id, job_id=str(job_id))
                else:
                    status = svc.mark_waiting(event_id, for_info=False)
        else:
            status = svc.mark_waiting(event_id, for_info=False)
    return decision, should_exec, status
