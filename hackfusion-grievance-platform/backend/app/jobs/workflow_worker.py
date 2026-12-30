"""Standalone Postgres-backed worker for durable `app.workflow_jobs` execution.

Run locally or as a dedicated container process:
    python -m app.jobs.workflow_worker
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import json
import logging
import os
import signal
import socket
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg.errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets

logger = logging.getLogger("loksuno.workflow_worker")

WORK_ITEM_JOB_TYPES = frozenset(
    {
        "department_employee_handle_grievance",
        "execute_department_ai_work_item",
        "department_ai.work_execution",
    }
)

V4_RUNTIME_JOB_TYPES = frozenset(
    {
        "v4_durable_workflow_step",
        "v4_scheduled_wake",
    }
)
WHATSAPP_JOB_TYPES = frozenset({"process_whatsapp_inbound"})
VOICE_FALLBACK_JOB_TYPES = frozenset({"contractor_voice_fallback_intent"})
SUPPORTED_BACKGROUND_JOB_TYPES = (
    frozenset(
        {
            "classify_and_route_grievance",
            "proactive_agent_investigation",
        }
    )
    | WORK_ITEM_JOB_TYPES
    | V4_RUNTIME_JOB_TYPES
    | WHATSAPP_JOB_TYPES
    | VOICE_FALLBACK_JOB_TYPES
)
V4JobRunner = Callable[["ClaimedWorkflowJob"], None]


@dataclass(frozen=True)
class ClaimedWorkflowJob:
    id: UUID
    job_type: str
    grievance_id: UUID | None
    workflow_run_id: UUID | None
    idempotency_key: str
    attempt_count: int
    lease_owner: str
    lease_until: datetime | None
    department_id: UUID | None = None
    provider_name: str | None = None


class WorkflowJobExecutionError(RuntimeError):
    """Structured failure emitted by job handlers for retry / dead-letter handling."""

    def __init__(self, error_code: str, detail: str, *, retryable: bool = True) -> None:
        super().__init__(detail)
        self.error_code = error_code[:80]
        self.detail = detail
        self.retryable = retryable


ClassificationJobRunner = Callable[[ClaimedWorkflowJob], None]
WorkItemJobRunner = Callable[[ClaimedWorkflowJob], None]


class PostgresWorkflowWorker:
    """Fenced SKIP LOCKED Postgres worker executing durable workflow jobs."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        worker_id: str | None = None,
        lease_seconds: int | None = None,
        heartbeat_interval_seconds: float | None = None,
        max_concurrency: int | None = None,
        per_department_concurrency: int | None = None,
        per_provider_concurrency: int | None = None,
        aging_priority_boost_seconds: float | None = None,
        max_attempts: int = 5,
        base_backoff_seconds: float = 5.0,
        poll_interval_seconds: float = 1.0,
        min_job_interval_seconds: float | None = None,
        staged_cleanup_interval_seconds: float | None = None,
        proactive_interval_seconds: float | None = None,
        classification_runner: ClassificationJobRunner | None = None,
        work_item_runner: WorkItemJobRunner | None = None,
        v4_job_runner: V4JobRunner | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        host = socket.gethostname()[:32] or "worker"
        self._worker_id = worker_id or f"loksuno-worker:{host}:{os.getpid()}:{uuid4().hex[:8]}"
        resolved_lease = (
            self._settings.workflow_worker_lease_seconds if lease_seconds is None else lease_seconds
        )
        self._lease_seconds = max(1, int(resolved_lease))
        raw_hb = (
            self._settings.workflow_worker_heartbeat_interval_seconds
            if heartbeat_interval_seconds is None
            else heartbeat_interval_seconds
        )
        self._heartbeat_interval_seconds = max(
            0.05, min(float(raw_hb), max(0.05, self._lease_seconds / 3.0))
        )
        self._max_concurrency = max(
            1,
            int(
                self._settings.workflow_worker_max_concurrency
                if max_concurrency is None
                else max_concurrency
            ),
        )
        self._per_department_concurrency = max(
            1,
            int(
                self._settings.workflow_worker_per_department_concurrency
                if per_department_concurrency is None
                else per_department_concurrency
            ),
        )
        self._per_provider_concurrency = max(
            1,
            int(
                self._settings.workflow_worker_per_provider_concurrency
                if per_provider_concurrency is None
                else per_provider_concurrency
            ),
        )
        self._aging_priority_boost_seconds = max(
            1.0,
            float(
                self._settings.workflow_worker_aging_priority_boost_seconds
                if aging_priority_boost_seconds is None
                else aging_priority_boost_seconds
            ),
        )
        self._max_attempts = max(1, max_attempts)
        self._base_backoff_seconds = max(0.05, base_backoff_seconds)
        self._poll_interval_seconds = max(0.05, poll_interval_seconds)
        configured_pacing = (
            self._settings.workflow_worker_min_job_interval_seconds
            if min_job_interval_seconds is None
            else min_job_interval_seconds
        )
        self._min_job_interval_seconds = max(0.0, float(configured_pacing))
        self._staged_cleanup_interval_seconds = (
            max(0.0, float(staged_cleanup_interval_seconds))
            if staged_cleanup_interval_seconds is not None
            else None
        )
        self._last_staged_cleanup_monotonic: float | None = None
        if proactive_interval_seconds is not None:
            self._proactive_interval_seconds: float | None = max(
                0.0, float(proactive_interval_seconds)
            )
        elif (
            self._settings.proactive_monitoring_enabled
            and self._settings.proactive_interval_seconds is not None
            and self._settings.proactive_interval_seconds > 0
        ):
            self._proactive_interval_seconds = float(self._settings.proactive_interval_seconds)
        else:
            self._proactive_interval_seconds = None
        self._last_proactive_monotonic: float | None = None
        self._last_mailbox_poll_monotonic: float | None = None
        self._last_manager_check_monotonic: float | None = None
        # The configured value, or a lower one while a Manager control is active.
        self._concurrency_limit = self._max_concurrency
        self._mailbox_poll_backoff_until: dict[str, float] = {}
        self._mailbox_poll_failures: dict[str, int] = {}
        self._proactive_service: Any | None = None
        self._stop_event = threading.Event()
        self._classification_runner = classification_runner
        self._work_item_runner = work_item_runner
        self._v4_job_runner = v4_job_runner
        self._active_job_actors: dict[UUID, UUID] = {}
        self._active_job_abort_events: dict[UUID, threading.Event] = {}

    @property
    def max_concurrency(self) -> int:
        return self._max_concurrency

    @property
    def per_department_concurrency(self) -> int:
        return self._per_department_concurrency

    @property
    def per_provider_concurrency(self) -> int:
        return self._per_provider_concurrency

    def renew_job_lease(self, job: ClaimedWorkflowJob) -> bool:
        """Atomically renew an active job lease; return False if lost, cancelled, or superseded."""
        with open_backend_service_transaction(self._settings) as conn:
            upd = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET lease_until = now() + (%s * interval '1 second'),
                    updated_at = now()
                WHERE id = %s
                  AND status = 'LEASED'
                  AND lease_owner = %s
                  AND attempt_count = %s
                RETURNING id
                """,
                (self._lease_seconds, str(job.id), job.lease_owner, job.attempt_count),
            ).fetchone()
            return upd is not None

    def _start_lease_heartbeat(
        self, job: ClaimedWorkflowJob
    ) -> tuple[threading.Event, threading.Event, threading.Thread]:
        stop_hb = threading.Event()
        abort_evt = threading.Event()
        self._active_job_abort_events[job.id] = abort_evt

        def _beat() -> None:
            while not stop_hb.wait(self._heartbeat_interval_seconds):
                try:
                    renewed = self.renew_job_lease(job)
                except Exception as exc:
                    logger.warning(
                        "Lease heartbeat error for job %s: %s",
                        job.id,
                        redact_secrets(str(exc))[:160],
                    )
                    continue
                if not renewed:
                    logger.warning(
                        "Lease lost or superseded during active run for job %s; signaling abort.",
                        job.id,
                    )
                    abort_evt.set()
                    return

        thread = threading.Thread(
            target=_beat,
            name=f"wf-heartbeat-{str(job.id)[:8]}",
            daemon=True,
        )
        thread.start()
        return stop_hb, abort_evt, thread

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def request_stop(self) -> None:
        """Signal the worker loop to exit cleanly after the current job finishes."""
        self._stop_event.set()

    def claim_next_job(
        self,
        *,
        target_grievance_id: UUID | None = None,
        target_job_id: UUID | None = None,
    ) -> ClaimedWorkflowJob | None:
        """Atomically claim one eligible job respecting global & per-department limits.

        Uses a transaction-scoped advisory lock (`loksuno:workflow_jobs:claim`) so concurrent
        worker replicas enforce `max_concurrency` and `per_department_concurrency` atomically
        without duplicate active execution. Priority ordering balances sensitive, CRITICAL/HIGH,
        and imminent SLA deadlines against aging boost so lower-priority jobs never starve.
        """
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('loksuno:workflow_jobs:claim'))")
            row = conn.execute(
                """
                WITH active_leases AS (
                    SELECT
                        aj.id,
                        COALESCE(aj.department_id, ag.department_id) AS department_id,
                        LOWER(COALESCE(aj.provider_name, '')) AS provider_name
                    FROM app.workflow_jobs aj
                    LEFT JOIN app.grievances ag ON ag.id = aj.grievance_id
                    WHERE aj.status = 'LEASED'
                      AND aj.lease_until IS NOT NULL
                      AND aj.lease_until > now()
                ),
                candidate AS (
                    SELECT j.id
                    FROM app.workflow_jobs j
                    LEFT JOIN app.grievances g ON g.id = j.grievance_id
                    LEFT JOIN app.provider_rate_policies prp
                      ON LOWER(prp.provider_name) = LOWER(COALESCE(j.provider_name, ''))
                    WHERE (
                        (
                            j.status = 'PENDING'
                            AND (j.next_retry_at IS NULL OR j.next_retry_at <= now())
                        )
                        OR (
                            j.status = 'FAILED'
                            AND j.attempt_count < %s
                            AND (j.next_retry_at IS NULL OR j.next_retry_at <= now())
                        )
                        OR (
                            j.status = 'LEASED'
                            AND j.attempt_count < %s
                            AND j.lease_until IS NOT NULL
                            AND j.lease_until <= now()
                        )
                    )
                      AND j.job_type <> 'department_ai_turn'
                      AND j.job_type = ANY(%s::text[])
                      AND (g.id IS NULL OR g.status NOT IN ('CLOSED', 'REJECTED'))
                      AND (SELECT COUNT(*) FROM active_leases) < %s
                      AND (
                          COALESCE(j.department_id, g.department_id) IS NULL
                          OR (
                              SELECT COUNT(*)
                              FROM active_leases al
                              WHERE al.department_id = COALESCE(j.department_id, g.department_id)
                          ) < %s
                      )
                      AND (
                          j.provider_name IS NULL
                          OR btrim(j.provider_name) = ''
                          OR (
                              SELECT COUNT(*)
                              FROM active_leases al
                              WHERE al.provider_name = LOWER(j.provider_name)
                          ) < LEAST(%s, COALESCE(prp.max_concurrency, %s))
                      )
                      AND (%s::uuid IS NULL OR j.grievance_id = %s::uuid)
                      AND (%s::uuid IS NULL OR j.id = %s::uuid)
                      AND NOT EXISTS (
                          SELECT 1
                          FROM app.workflow_runs wr
                          WHERE wr.id = j.workflow_run_id
                            AND wr.status = 'CANCELLED'
                      )
                    ORDER BY
                        CASE WHEN COALESCE(g.is_sensitive, false) THEN 0 ELSE 1 END ASC,
                        (
                            CASE COALESCE(g.priority, 'MEDIUM')
                                WHEN 'CRITICAL' THEN 0
                                WHEN 'HIGH' THEN 1
                                WHEN 'MEDIUM' THEN 2
                                ELSE 3
                            END
                            - LEAST(
                                4.0,
                                GREATEST(
                                    0.0,
                                    EXTRACT(
                                        EPOCH FROM (now() - COALESCE(j.next_retry_at, j.created_at))
                                    ) / %s
                                )
                            )
                        ) ASC,
                        (
                            SELECT COUNT(*)
                            FROM active_leases al
                            WHERE COALESCE(j.department_id, g.department_id) IS NOT NULL
                              AND al.department_id = COALESCE(j.department_id, g.department_id)
                        ) ASC,
                        COALESCE(g.sla_due_at, 'infinity'::timestamptz) ASC,
                        COALESCE(j.next_retry_at, j.created_at) ASC,
                        j.created_at ASC
                    LIMIT 1
                    FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE app.workflow_jobs j
                SET status = 'LEASED',
                    lease_owner = %s,
                    lease_until = now() + (%s * interval '1 second'),
                    attempt_count = j.attempt_count + 1,
                    updated_at = now()
                FROM candidate
                WHERE j.id = candidate.id
                RETURNING j.id, j.job_type, j.grievance_id, j.workflow_run_id,
                          j.idempotency_key, j.attempt_count, j.lease_owner, j.lease_until,
                          j.department_id, j.provider_name
                """,
                (
                    self._max_attempts,
                    self._max_attempts,
                    sorted(SUPPORTED_BACKGROUND_JOB_TYPES),
                    self._concurrency_limit,
                    self._per_department_concurrency,
                    self._per_provider_concurrency,
                    self._per_provider_concurrency,
                    str(target_grievance_id) if target_grievance_id else None,
                    str(target_grievance_id) if target_grievance_id else None,
                    str(target_job_id) if target_job_id else None,
                    str(target_job_id) if target_job_id else None,
                    self._aging_priority_boost_seconds,
                    self._worker_id,
                    self._lease_seconds,
                ),
            ).fetchone()
            if row is None:
                return None
            return ClaimedWorkflowJob(
                id=row[0],
                job_type=str(row[1]),
                grievance_id=row[2],
                workflow_run_id=row[3],
                idempotency_key=str(row[4]),
                attempt_count=int(row[5]),
                lease_owner=str(row[6]),
                lease_until=row[7],
                department_id=row[8] if len(row) > 8 else None,
                provider_name=str(row[9]) if len(row) > 9 and row[9] is not None else None,
            )

    def _check_not_cancelled_or_stolen(
        self, conn: Any, job: ClaimedWorkflowJob
    ) -> tuple[bool, str | None]:
        row = conn.execute(
            """
            SELECT j.status, j.lease_owner, j.attempt_count, wr.status
            FROM app.workflow_jobs j
            LEFT JOIN app.workflow_runs wr ON wr.id = j.workflow_run_id
            WHERE j.id = %s
            FOR UPDATE OF j
            """,
            (str(job.id),),
        ).fetchone()
        if row is None:
            return False, "Workflow job deleted."
        j_status, owner, attempt, wf_status = (
            str(row[0]),
            row[1],
            int(row[2]),
            str(row[3] or ""),
        )
        if j_status == "CANCELLED" or wf_status == "CANCELLED":
            return False, "Workflow job or run was cancelled."
        if j_status != "LEASED" or owner != job.lease_owner or attempt != job.attempt_count:
            return False, f"Lease lost or superseded (status={j_status}, owner={owner})."
        return True, None

    def _complete_job(self, job: ClaimedWorkflowJob) -> str:
        with open_backend_service_transaction(self._settings) as conn:
            ok, reason = self._check_not_cancelled_or_stolen(conn, job)
            if not ok:
                logger.info("Skipping completion for job %s: %s", job.id, reason)
                return "skipped"
            upd = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET status = 'COMPLETED',
                    lease_owner = NULL,
                    lease_until = NULL,
                    last_error_code = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'LEASED'
                  AND lease_owner = %s
                  AND attempt_count = %s
                RETURNING id
                """,
                (str(job.id), job.lease_owner, job.attempt_count),
            ).fetchone()
            return "completed" if upd is not None else "skipped"

    def _fail_job(
        self,
        job: ClaimedWorkflowJob,
        *,
        error_code: str,
        error_detail: str,
        retryable: bool,
        actor_user_id: UUID | None = None,
    ) -> str:
        terminal = (not retryable) or (job.attempt_count >= self._max_attempts)
        new_status = "DEAD_LETTER" if terminal else "FAILED"
        safe_code = redact_secrets(error_code)[:80] or "WORKER_ERROR"
        safe_detail = redact_secrets(error_detail)[:500]
        is_rate_limit = (
            "429" in safe_detail
            or "rate_limit" in safe_code.lower()
            or "rate limit" in safe_detail.lower()
            or safe_code
            in {
                "PROVIDER_UNAVAILABLE",
                "PROVIDER_RATE_LIMITED",
                "CLASSIFICATION_RATE_LIMITED",
            }
        )
        from app.jobs.provider_budget import compute_jittered_backoff_seconds

        effective_base = (
            max(15.0, self._base_backoff_seconds) if is_rate_limit else self._base_backoff_seconds
        )
        backoff_s = compute_jittered_backoff_seconds(
            job.attempt_count,
            base_seconds=effective_base,
            cap_seconds=300.0,
        )
        resolved_actor_id = actor_user_id or self._active_job_actors.get(job.id)
        with open_backend_service_transaction(
            self._settings, actor_user_id=resolved_actor_id
        ) as conn:
            ok, reason = self._check_not_cancelled_or_stolen(conn, job)
            if not ok:
                logger.info("Skipping failure update for job %s: %s", job.id, reason)
                return "skipped"
            upd = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET status = %s,
                    lease_owner = NULL,
                    lease_until = NULL,
                    next_retry_at = CASE
                        WHEN %s = 'FAILED' THEN now() + (%s * interval '1 second')
                        ELSE next_retry_at
                    END,
                    last_error_code = %s,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'LEASED'
                  AND lease_owner = %s
                  AND attempt_count = %s
                RETURNING id
                """,
                (
                    new_status,
                    new_status,
                    backoff_s,
                    safe_code,
                    str(job.id),
                    job.lease_owner,
                    job.attempt_count,
                ),
            ).fetchone()
            if upd is None:
                return "skipped"
            if new_status == "DEAD_LETTER":
                self._reconcile_terminal_linked_rows(
                    conn,
                    job_id=job.id,
                    workflow_run_id=job.workflow_run_id,
                    terminal_run_status="failed",
                    terminal_wf_status="FAILED",
                    terminal_wi_status="FAILED",
                    error_code=safe_code,
                    error_detail=safe_detail,
                )
            if self._active_job_actors.get(job.id) is None and job.grievance_id is None:
                logger.info(
                    "Skipping append_audit_event for unattributed workflow job %s (%s, %s); "
                    "authoritative status persisted on app.workflow_jobs.",
                    job.id,
                    job.job_type,
                    new_status,
                )
            else:
                try:
                    tx_ctx = (
                        conn.transaction()
                        if callable(getattr(conn, "transaction", None))
                        else contextlib.nullcontext()
                    )
                    with tx_ctx:
                        conn.execute(
                            """
                            SELECT app.append_audit_event(
                                %s::uuid, 'system', %s, 'app.workflow_jobs', %s,
                                'workflow-worker-v1', 'FAILED', %s::jsonb
                            )
                            """,
                            (
                                str(job.grievance_id) if job.grievance_id else None,
                                "workflow_job.dead_lettered"
                                if new_status == "DEAD_LETTER"
                                else "workflow_job.retry_scheduled",
                                str(job.id),
                                json.dumps(
                                    {
                                        "job_type": job.job_type,
                                        "attempt_count": job.attempt_count,
                                        "error_code": safe_code,
                                        "detail": safe_detail,
                                    }
                                ),
                            ),
                        )
                except psycopg.errors.InsufficientPrivilege as audit_exc:
                    logger.warning(
                        "Audit event skipped for workflow job %s (%s): %s",
                        job.id,
                        new_status,
                        redact_secrets(str(audit_exc))[:200],
                    )
        return "dead_lettered" if new_status == "DEAD_LETTER" else "failed_retry_scheduled"

    @staticmethod
    def _reconcile_terminal_linked_rows(
        conn: Any,
        *,
        job_id: UUID,
        workflow_run_id: UUID | None,
        terminal_run_status: str,
        terminal_wf_status: str,
        terminal_wi_status: str,
        error_code: str,
        error_detail: str,
    ) -> None:
        """Transactionally align linked AI runs, work items, and workflow runs on terminal job."""
        conn.execute(
            """
            UPDATE app.department_ai_runs
            SET status = %s,
                error_code = COALESCE(error_code, %s),
                error_detail = COALESCE(error_detail, %s),
                completed_at = COALESCE(completed_at, now())
            WHERE status IN ('queued', 'running')
              AND (workflow_job_id = %s OR (%s::uuid IS NOT NULL AND workflow_run_id = %s::uuid))
            """,
            (
                terminal_run_status,
                error_code,
                error_detail[:400],
                str(job_id),
                str(workflow_run_id) if workflow_run_id else None,
                str(workflow_run_id) if workflow_run_id else None,
            ),
        )
        if workflow_run_id is not None:
            conn.execute(
                """
                UPDATE app.workflow_runs
                SET status = %s,
                    completed_at = COALESCE(completed_at, now()),
                    updated_at = now()
                WHERE id = %s AND status IN ('QUEUED', 'RUNNING')
                """,
                (terminal_wf_status, str(workflow_run_id)),
            )
        conn.execute(
            """
            UPDATE app.department_ai_work_items
            SET status = %s,
                error_code = COALESCE(error_code, %s),
                error_detail = COALESCE(error_detail, %s),
                updated_at = now()
            WHERE workflow_job_id = %s
              AND status IN ('QUEUED_FOR_EMPLOYEE', 'RUNNING')
            """,
            (terminal_wi_status, error_code, error_detail[:400], str(job_id)),
        )

    def reconcile_stale_inline_turn_jobs(self) -> int:
        """Expire orphaned inline `department_ai_turn` leases without retrying them.

        `department_ai_turn` jobs are created and executed synchronously by
        `app.start_department_ai_run` / `app.finish_department_ai_run`. If a request
        process crashes and the lease expires, reconcile the job and linked run/workflow
        to terminal failure transparently without claiming the job is unsupported.
        """
        reconciled = 0
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET status = 'DEAD_LETTER',
                    lease_owner = NULL,
                    lease_until = NULL,
                    last_error_code = 'INLINE_TURN_INTERRUPTED',
                    updated_at = now()
                WHERE job_type = 'department_ai_turn'
                  AND status = 'LEASED'
                  AND lease_until IS NOT NULL
                  AND lease_until <= now()
                RETURNING id, workflow_run_id
                """
            ).fetchall()
            for jid, wr_id in rows:
                self._reconcile_terminal_linked_rows(
                    conn,
                    job_id=jid,
                    workflow_run_id=wr_id,
                    terminal_run_status="failed",
                    terminal_wf_status="FAILED",
                    terminal_wi_status="FAILED",
                    error_code="INLINE_TURN_INTERRUPTED",
                    error_detail="Inline conversation turn lease expired before completion.",
                )
                reconciled += 1
        if reconciled:
            logger.info("Reconciled %d expired inline department_ai_turn lease(s).", reconciled)
        return reconciled

    def reconcile_obsolete_closed_case_jobs(self) -> int:
        """Cancel queued/failed jobs on CLOSED or REJECTED grievances without rerunning them."""
        cancelled = 0
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                """
                UPDATE app.workflow_jobs j
                SET status = 'CANCELLED',
                    lease_owner = NULL,
                    lease_until = NULL,
                    last_error_code = 'GRIEVANCE_ALREADY_CLOSED',
                    updated_at = now()
                FROM app.grievances g
                WHERE j.grievance_id = g.id
                  AND g.status IN ('CLOSED', 'REJECTED')
                  AND j.status IN ('PENDING', 'FAILED')
                  AND j.job_type <> 'department_ai_turn'
                RETURNING j.id, j.workflow_run_id
                """
            ).fetchall()
            for jid, wr_id in rows:
                self._reconcile_terminal_linked_rows(
                    conn,
                    job_id=jid,
                    workflow_run_id=wr_id,
                    terminal_run_status="cancelled",
                    terminal_wf_status="CANCELLED",
                    terminal_wi_status="HANDLED",
                    error_code="GRIEVANCE_ALREADY_CLOSED",
                    error_detail="Skipped obsolete queued job because grievance is already closed.",
                )
                cancelled += 1
        if cancelled:
            logger.info("Cancelled %d obsolete job(s) on closed/rejected grievances.", cancelled)
        return cancelled

    def _run_classification_job(self, job: ClaimedWorkflowJob) -> None:
        if self._classification_runner is not None:
            self._classification_runner(job)
            return
        if job.grievance_id is None:
            raise WorkflowJobExecutionError(
                "MISSING_GRIEVANCE_ID",
                f"Classification job {job.id} has no grievance_id.",
                retryable=False,
            )
        from app.features.department_ai.classification_service import (
            build_grievance_classification_service,
        )

        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT g.citizen_user_id, g.tracking_ref, g.title,
                       COALESCE(pd.raw_complaint_text, g.public_summary),
                       g.broad_taluka, g.broad_locality, g.category_id,
                       g.department_id, g.jurisdiction_id, g.is_sensitive,
                       g.identity_hiding, g.preferred_language
                FROM app.grievances g
                LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                WHERE g.id = %s
                LIMIT 1
                """,
                (str(job.grievance_id),),
            ).fetchone()
        if row is None:
            raise WorkflowJobExecutionError(
                "GRIEVANCE_NOT_FOUND",
                f"Grievance {job.grievance_id} no longer exists.",
                retryable=False,
            )
        actor = AuthenticatedCitizen(user_id=row[0], email="")
        if isinstance(row[0], UUID):
            self._active_job_actors[job.id] = row[0]
        service = build_grievance_classification_service(self._settings)
        try:
            triage = service.classify_grievance_after_intake(
                actor=actor,
                grievance_id=job.grievance_id,
                tracking_ref=str(row[1]),
                title=str(row[2]),
                description=str(row[3] or ""),
                broad_taluka=row[4],
                broad_locality=row[5],
                submitted_category_id=str(row[6]),
                submitted_department_id=row[7],
                submitted_jurisdiction_id=row[8],
                is_sensitive=bool(row[9]),
                identity_hiding=bool(row[10]),
                preferred_language=str(row[11] or "en"),
                attempt_number=job.attempt_count,
                raise_on_db_constraint=True,
            )
        except psycopg.errors.CheckViolation as exc:
            # Deterministic DB CHECK mismatch (e.g., MANAGED_BY_V4_WORKFLOW missing from
            # grievance_triage_runs_dispatch_status_check). Never retry into Gemini quota/429s!
            raise WorkflowJobExecutionError(
                "TRIAGE_PERSISTENCE_CONSTRAINT_VIOLATION",
                f"Triage persistence rejected by DB constraint: {exc.diag.constraint_name or 'CheckViolation'}",
                retryable=False,
            ) from exc
        if triage is None:
            raise WorkflowJobExecutionError(
                "CLASSIFICATION_RUN_FAILED",
                f"Classification failed for grievance {job.grievance_id}.",
                retryable=True,
            )
        if triage.classification_status == "FAILED":
            err_code = str(getattr(triage, "error_code", "") or "")
            err_text = " ".join(str(v) for v in (triage.validation_errors or ()))
            permanent = err_code in {"INPUT_GUARDRAIL_BLOCKED"}
            is_rate_limit = "429" in err_text or "rate limit" in err_text.lower()
            raise WorkflowJobExecutionError(
                "INPUT_GUARDRAIL_BLOCKED"
                if permanent
                else (
                    "CLASSIFICATION_RATE_LIMITED"
                    if is_rate_limit
                    else "CLASSIFICATION_PROVIDER_FAILURE"
                ),
                err_text[:400] or f"Classification failed for grievance {job.grievance_id}.",
                retryable=not permanent,
            )
        self._maybe_trigger_supervisor_coordination(actor, job, triage)
        self._reconcile_v4_workflow_step(job)

    def _reconcile_v4_workflow_step(self, job: ClaimedWorkflowJob) -> None:
        """Idempotently ensure the classified grievance has its V4 thread & durable job."""
        if job.grievance_id is None:
            return
        try:
            from app.features.v4_runtime.store import PostgresV4RuntimeStore

            res = PostgresV4RuntimeStore(self._settings).reconcile_missing_v4_workflow_step(
                grievance_id=job.grievance_id
            )
            if res is not None:
                logger.info(
                    "V4 workflow step reconciled after classification for grievance %s: "
                    "thread=%s job=%s enqueued=%s dept=%s",
                    job.grievance_id,
                    res["thread_id"],
                    res["workflow_job_id"],
                    res["was_enqueued"],
                    res["department_code"],
                )
        except Exception as exc:
            logger.warning(
                "V4 workflow reconciliation skipped after classification for grievance %s: %s",
                job.grievance_id,
                type(exc).__name__,
            )

    def _maybe_trigger_supervisor_coordination(
        self, actor: AuthenticatedCitizen, job: ClaimedWorkflowJob, triage: Any
    ) -> None:
        """Trusted system-workflow multi-department supervisor coordination after classification.

        Never impersonates a citizen as supervisor/admin; passes `is_system_orchestrator=True`
        with version-bound idempotency and sanitized classification facts.
        """
        try:
            from app.features.department_ai.classification_service import (
                should_escalate_to_supervisor,
            )

            if not should_escalate_to_supervisor(triage):
                return
            from app.features.department_ai.phase4_schemas import SupervisorCoordinateRequest
            from app.features.department_ai.supervisor_coordination_service import (
                build_supervisor_coordination_service,
            )

            g_version = int(getattr(triage, "grievance_version", 1) or 1)
            g_title = str(getattr(triage, "grievance_title", "") or "").strip()
            g_cat = str(getattr(triage, "current_category_id", "") or "").strip()
            outcome = str(getattr(triage, "validation_outcome", "") or "").strip()
            rationale = redact_secrets(str(getattr(triage, "rationale", "") or "")).strip()[:400]
            uncertainties = ", ".join(
                str(u) for u in (getattr(triage, "uncertainty_reasons", None) or ())
            )[:240]

            objective_parts = [
                f"Evaluate department ownership and cross-department coordination for "
                f"{triage.tracking_ref} (v{g_version}).",
            ]
            if g_title:
                objective_parts.append(f"Issue: {redact_secrets(g_title)[:200]}.")
            if g_cat or outcome:
                objective_parts.append(
                    f"Initial classification category={g_cat or 'unset'}, "
                    f"outcome={outcome or 'unset'}."
                )
            if rationale:
                objective_parts.append(f"Classifier rationale: {rationale}")
            if uncertainties:
                objective_parts.append(f"Uncertainty signals: {uncertainties}")

            sup = build_supervisor_coordination_service(self._settings)
            resp = sup.coordinate_task(
                actor,
                SupervisorCoordinateRequest(
                    grievance_ref_or_id=str(job.grievance_id),
                    idempotency_key=f"auto-sup:{job.grievance_id}:v{g_version}",
                    objective=" ".join(objective_parts)[:1800],
                ),
                is_system_orchestrator=True,
            )
            if resp.root_assignment.status in {"failed", "blocked"}:
                self._record_worker_audit(
                    job,
                    "workflow_job.supervisor_coordination_attention_needed",
                    "FAILED" if resp.root_assignment.status == "failed" else "BLOCKED",
                    {
                        "assignment_id": str(resp.root_assignment.id),
                        "status": resp.root_assignment.status,
                        "outcome": resp.root_assignment.outcome,
                    },
                )
        except Exception as exc:
            logger.warning(
                "Automatic supervisor coordination failed for job %s: %s",
                job.id,
                redact_secrets(str(exc))[:200],
            )
            self._record_worker_audit(
                job,
                "workflow_job.supervisor_coordination_failed",
                "FAILED",
                {"error_type": type(exc).__name__},
            )

    def _record_worker_audit(
        self,
        job: ClaimedWorkflowJob,
        event_type: str,
        outcome: str,
        details: dict[str, Any],
    ) -> None:
        """Best-effort audit event write matching audit_events CHECK constraints."""
        actor_uid = self._active_job_actors.get(job.id)
        if job.grievance_id is None or actor_uid is None:
            logger.info(
                "Skipping append_audit_event(%s) for unattributed worker job %s",
                event_type,
                job.id,
            )
            return
        try:
            with open_backend_service_transaction(self._settings, actor_user_id=actor_uid) as conn:
                with conn.transaction():
                    conn.execute(
                        """
                        SELECT app.append_audit_event(
                            %s::uuid, 'system', %s, 'app.workflow_jobs', %s,
                            'workflow-worker-v1', %s, %s::jsonb
                        )
                        """,
                        (
                            str(job.grievance_id),
                            event_type,
                            str(job.id),
                            outcome,
                            json.dumps(details),
                        ),
                    )
        except Exception as audit_exc:
            logger.debug(
                "Worker audit write skipped for %s (%s): %s",
                event_type,
                job.id,
                redact_secrets(str(audit_exc))[:160],
            )

    def _run_work_item_job(self, job: ClaimedWorkflowJob) -> str | None:
        if self._work_item_runner is not None:
            self._work_item_runner(job)
            return None
        from app.features.department_ai.work_execution_service import build_work_execution_service

        with open_backend_service_transaction(self._settings) as conn:
            strict_link = job.idempotency_key.startswith(("cont:", "job:work-item-resume:"))
            if strict_link:
                row = conn.execute(
                    """
                    SELECT wi.id, wi.status, g.citizen_user_id,
                           COALESCE((r.checkpoint_state->>'has_remaining_steps')::boolean, false)
                    FROM app.department_ai_work_items wi
                    JOIN app.grievances g ON g.id = wi.grievance_id
                    LEFT JOIN app.department_ai_runs r ON r.id = wi.employee_run_id
                    WHERE wi.workflow_job_id = %s AND wi.workflow_run_id = %s
                      AND wi.grievance_id = %s AND (%s OR wi.department_id = g.department_id)
                    """,
                    (
                        job.id,
                        job.workflow_run_id,
                        job.grievance_id,
                        job.idempotency_key.startswith("job:work-item-resume:"),
                    ),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT wi.id, wi.status, g.citizen_user_id,
                           COALESCE((r.checkpoint_state->>'has_remaining_steps')::boolean, false)
                    FROM app.department_ai_work_items wi
                    JOIN app.grievances g ON g.id = wi.grievance_id
                    LEFT JOIN app.department_ai_runs r ON r.id = wi.employee_run_id
                    WHERE wi.workflow_job_id = %s
                       OR (%s::uuid IS NOT NULL AND wi.workflow_run_id = %s::uuid)
                       OR (
                           %s::uuid IS NOT NULL
                           AND wi.grievance_id = %s::uuid
                           AND wi.status IN ('QUEUED_FOR_EMPLOYEE', 'BLOCKED_EMPLOYEE_UNAVAILABLE',
                               'FAILED')
                       )
                    ORDER BY wi.created_at DESC
                    LIMIT 1
                    """,
                    (
                        str(job.id),
                        str(job.workflow_run_id) if job.workflow_run_id else None,
                        str(job.workflow_run_id) if job.workflow_run_id else None,
                        str(job.grievance_id) if job.grievance_id else None,
                        str(job.grievance_id) if job.grievance_id else None,
                    ),
                ).fetchone()
        if row is None:
            raise WorkflowJobExecutionError(
                "WORK_ITEM_NOT_FOUND",
                f"No department work item found for workflow job {job.id}.",
                retryable=False,
            )
        work_item_id, wi_status, citizen_user_id = row[0], str(row[1]), row[2]
        if isinstance(citizen_user_id, UUID):
            self._active_job_actors[job.id] = citizen_user_id
        should_resume = bool(row[3]) if len(row) > 3 else False
        if wi_status in {"COMPLETED", "HANDLED"}:
            return
        # Avoid duplicate legacy execution when a V4 durable thread owns the grievance
        # (including intake_submitted). Strict reassessments/resumes & legacy-only cases
        # are never suppressed. Commit CANCELLED/HANDLED explicitly and return "superseded"
        # instead of raising WorkflowJobExecutionError (which rolled back & mapped to DEAD_LETTER).
        if (
            not strict_link
            and job.grievance_id is not None
            and job.idempotency_key.startswith("dept-dispatch:")
        ):
            with open_backend_service_transaction(self._settings) as conn:
                ok, reason = self._check_not_cancelled_or_stolen(conn, job)
                if not ok:
                    logger.info("Skipping legacy work-item job %s: %s", job.id, reason)
                    return "superseded"
                v4_owner = conn.execute(
                    """
                    SELECT id, checkpoint_cursor, status
                    FROM app.v4_workflow_threads
                    WHERE grievance_id = %s::uuid
                      AND status IN ('READY', 'RUNNING', 'WAITING', 'COMPLETED')
                    LIMIT 1
                    """,
                    (str(job.grievance_id),),
                ).fetchone()
                if v4_owner is not None:
                    upd_job = conn.execute(
                        """
                        UPDATE app.workflow_jobs
                        SET status = 'CANCELLED',
                            lease_owner = NULL,
                            lease_until = NULL,
                            last_error_code = 'SUPERSEDED_BY_V4_WORKFLOW',
                            cancelled_at = COALESCE(cancelled_at, now()),
                            cancel_reason = %s,
                            updated_at = now()
                        WHERE id = %s
                          AND status = 'LEASED'
                          AND lease_owner = %s
                          AND attempt_count = %s
                        RETURNING id
                        """,
                        (
                            (
                                f"Superseded by V4 workflow thread {v4_owner[0]} "
                                f"({v4_owner[1] or v4_owner[2]}); duplicate legacy turn skipped."
                            ),
                            str(job.id),
                            job.lease_owner,
                            job.attempt_count,
                        ),
                    ).fetchone()
                    if upd_job is not None:
                        conn.execute(
                            """
                            UPDATE app.department_ai_work_items
                            SET status = 'HANDLED',
                                error_code = 'SUPERSEDED_BY_V4_WORKFLOW',
                                error_detail = %s,
                                updated_at = now()
                            WHERE id = %s
                              AND status IN ('QUEUED_FOR_EMPLOYEE', 'RUNNING')
                            """,
                            (
                                (
                                    f"Superseded by V4 workflow thread {v4_owner[0]} "
                                    f"({v4_owner[1] or v4_owner[2]})."
                                ),
                                str(work_item_id),
                            ),
                        )
                    return "superseded"
        executor = build_work_execution_service(self._settings)
        out = executor.execute_work_item(
            AuthenticatedCitizen(user_id=citizen_user_id, email=""),
            work_item_id,
            idempotency_key=f"worker:{job.id}:a{job.attempt_count}",
            force_retry=job.attempt_count > 1,
            is_system_worker=True,
            resume_from_checkpoint=should_resume,
        )
        final_wi_status = out.work_item.status
        if final_wi_status == "RUNNING":
            # Prevent retrying an unclaimable RUNNING work item 5x into DLQ.
            raise WorkflowJobExecutionError(
                "STALE_RUNNING_WORK_ITEM",
                (
                    f"Work item {work_item_id} remained RUNNING after claim attempt "
                    f"(attempt {job.attempt_count}); refusing blind retry to avoid duplicates."
                ),
                retryable=False,
            )
        if final_wi_status == "QUEUED_FOR_EMPLOYEE":
            raise WorkflowJobExecutionError(
                "WORK_ITEM_INCOMPLETE",
                f"Work item {work_item_id} remained {final_wi_status} after execution attempt.",
                retryable=True,
            )
        if strict_link and final_wi_status not in {
            "COMPLETED",
            "HANDLED",
            "WAITING_FOR_REVIEW",
            "FAILED",
        }:
            raise WorkflowJobExecutionError(
                "REASSESSMENT_BLOCKED",
                f"Work remains {final_wi_status}",
                retryable=final_wi_status in {"RUNNING", "QUEUED_FOR_EMPLOYEE"},
            )
        if final_wi_status == "BLOCKED_EMPLOYEE_UNAVAILABLE":
            raise WorkflowJobExecutionError(
                "EMPLOYEE_BLOCKED",
                out.work_item.blocked_reason
                or "Department AI employee is missing, paused, unpublished, or out of scope.",
                retryable=False,
            )
        if final_wi_status == "FAILED":
            err_code = out.error_code or "WORK_ITEM_FAILED"
            retryable = err_code not in {"UNCERTAIN_WRITE_INTERRUPTED", "RUN_REVOKED_OR_CANCELLED"}
            raise WorkflowJobExecutionError(
                err_code,
                out.error_detail or "Department employee execution failed.",
                retryable=retryable,
            )

    def _run_proactive_investigation_job(self, job: ClaimedWorkflowJob) -> None:
        """Execute a proactive job strictly against its own linked work item (no stale reuse)."""
        if self._work_item_runner is not None:
            self._work_item_runner(job)
            return
        from app.features.department_ai.work_execution_service import build_work_execution_service

        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT wi.id, wi.status, g.citizen_user_id,
                       COALESCE((r.checkpoint_state->>'has_remaining_steps')::boolean, false)
                FROM app.department_ai_work_items wi
                JOIN app.grievances g ON g.id = wi.grievance_id
                LEFT JOIN app.department_ai_runs r ON r.id = wi.employee_run_id
                WHERE wi.workflow_job_id = %s
                LIMIT 1
                """,
                (str(job.id),),
            ).fetchone()
        if row is None:
            raise WorkflowJobExecutionError(
                "PROACTIVE_WORK_ITEM_NOT_FOUND",
                f"No dedicated proactive work item linked to workflow job {job.id}.",
                retryable=False,
            )
        work_item_id, wi_status, citizen_user_id = row[0], str(row[1]), row[2]
        if isinstance(citizen_user_id, UUID):
            self._active_job_actors[job.id] = citizen_user_id
        should_resume = bool(row[3]) if len(row) > 3 else False
        if wi_status in {"COMPLETED", "HANDLED"}:
            return
        executor = build_work_execution_service(self._settings)
        out = executor.execute_work_item(
            AuthenticatedCitizen(user_id=citizen_user_id, email=""),
            work_item_id,
            idempotency_key=f"proactive-worker:{job.id}:a{job.attempt_count}",
            force_retry=job.attempt_count > 1,
            is_system_worker=True,
            resume_from_checkpoint=should_resume,
        )
        if out.work_item.status == "FAILED":
            err_code = out.error_code or "WORK_ITEM_FAILED"
            retryable = err_code not in {"UNCERTAIN_WRITE_INTERRUPTED", "RUN_REVOKED_OR_CANCELLED"}
            raise WorkflowJobExecutionError(
                err_code,
                out.error_detail or "Proactive department investigation failed.",
                retryable=retryable,
            )

    def _run_v4_runtime_job(self, job: ClaimedWorkflowJob) -> str | None:
        """Execute durable v4 continuation or scheduled wake jobs under active lease fencing."""
        if self._v4_job_runner is not None:
            self._v4_job_runner(job)
            return

        from app.features.v4_runtime.adapters import C1RuntimeAdapters
        from app.features.v4_runtime.runner import (
            DurableExecutionContext,
            get_v4_worker_handler,
        )
        from app.features.v4_runtime.schemas import AuthorityCheckContext, V4RuntimeError
        from app.features.v4_runtime.store import PostgresV4RuntimeStore

        pg_store = PostgresV4RuntimeStore(self._settings)
        loaded = pg_store.load_thread_and_job(job.id)
        if loaded is None:
            raise WorkflowJobExecutionError(
                "V4_JOB_NOT_FOUND",
                f"Workflow job {job.id} or linked v4 thread no longer exists.",
                retryable=False,
            )

        dur_job, thread, buffered_event = loaded
        if thread.status == "CANCELLED":
            logger.info("Skipping v4 job %s for cancelled thread case=%s", job.id, thread.case_id)
            return
        if dur_job.workflow_epoch != thread.epoch:
            pg_store.fail_thread_step(
                thread_id=thread.thread_id, case_id=thread.case_id, dead_letter=True
            )
            raise WorkflowJobExecutionError(
                "V4_EPOCH_MISMATCH",
                (
                    f"Job epoch {dur_job.workflow_epoch} does not match live thread epoch "
                    f"{thread.epoch}."
                ),
                retryable=False,
            )

        pinned_revision = dur_job.pinned_graph_revision.strip()
        if pinned_revision == "v4-a03-investigation-v1" and thread.grievance_id is not None:
            # Coordinate with classification: wait cleanly without burning retry budget while
            # `classify_and_route_grievance` for this grievance is still PENDING or LEASED.
            with open_backend_service_transaction(self._settings) as conn:
                pending_cls = conn.execute(
                    """
                    SELECT 1
                    FROM app.workflow_jobs
                    WHERE grievance_id = %s::uuid
                      AND job_type = 'classify_and_route_grievance'
                      AND status IN ('PENDING', 'LEASED')
                    LIMIT 1
                    """,
                    (str(thread.grievance_id),),
                ).fetchone()
                if pending_cls is not None:
                    conn.execute(
                        """
                        UPDATE app.workflow_jobs
                        SET status = 'PENDING',
                            attempt_count = GREATEST(attempt_count - 1, 0),
                            lease_owner = NULL,
                            lease_until = NULL,
                            heartbeat_at = NULL,
                            next_retry_at = now() + interval '5 seconds',
                            last_error_code = 'V4_AWAITING_CLASSIFICATION',
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (str(job.id),),
                    )
                    logger.info(
                        "Deferring v4 job %s for grievance %s until classification completes.",
                        job.id,
                        thread.grievance_id,
                    )
                    return "deferred"
        if pinned_revision == "v4-a03-investigation-v1":
            from app.features.v4_investigation.service import (
                register_default_v4_a03_postgres_handler,
            )

            register_default_v4_a03_postgres_handler(self._settings)
        elif pinned_revision == "v4-a04-a05-plan-v1":
            from app.features.v4_investigation.service import (
                register_default_v4_a04_a05_plan_handler,
            )

            register_default_v4_a04_a05_plan_handler(self._settings)
        elif pinned_revision == "v4-a07-dispatch-prep-v1":
            from app.features.v4_investigation.service import (
                register_default_v4_a07_dispatch_prep_handler,
            )

            register_default_v4_a07_dispatch_prep_handler(self._settings)
        handler = get_v4_worker_handler(pinned_revision) if pinned_revision else None

        # Handle durable B05 citizen consultation timeout wakes cleanly.
        if (
            handler is None
            and job.job_type == "v4_scheduled_wake"
            and pinned_revision == "v4-b05-consultation-wait-v1"
        ):
            from app.features.v4_workspace.consultation_lifecycle import (
                handle_consultation_timeout_wake,
            )

            with open_backend_service_transaction(self._settings) as conn:
                w_row = conn.execute(
                    """
                    SELECT w.cycle_id
                    FROM app.v4_workflow_waits w
                    JOIN app.workflow_jobs j ON j.id = %s
                    WHERE w.thread_id = %s::uuid
                      AND w.cycle_id IS NOT NULL
                      AND w.pinned_epoch = j.workflow_epoch
                      AND j.idempotency_key = 'v4:timer-wake:' || w.id::text
                    ORDER BY w.wake_at DESC
                    LIMIT 1
                    """,
                    (job.id, thread.thread_id),
                ).fetchone()
            cycle_id = str(w_row[0]) if w_row else None
            if not cycle_id:
                pg_store.fail_thread_step(
                    thread_id=thread.thread_id, case_id=thread.case_id, dead_letter=True
                )
                raise WorkflowJobExecutionError(
                    "V4_CONSULTATION_WAIT_MISSING_CYCLE",
                    f"Consultation wake job {job.id} has no linked cycle_id.",
                    retryable=False,
                )
            handle_consultation_timeout_wake(
                thread_id=thread.thread_id,
                case_id=thread.case_id,
                cycle_id=cycle_id,
                epoch=thread.epoch,
                settings=self._settings,
            )
            return

        # Never silently acknowledge an unregistered scheduled wake as success.
        if handler is None and job.job_type == "v4_scheduled_wake":
            cursor = pg_store.record_verified_timer_wake(
                thread_id=thread.thread_id,
                case_id=thread.case_id,
                wake_job_id=job.id,
                epoch=thread.epoch,
            )
            if cursor is None:
                pg_store.fail_thread_step(
                    thread_id=thread.thread_id, case_id=thread.case_id, dead_letter=True
                )
                raise WorkflowJobExecutionError(
                    "V4_UNREGISTERED_WAKE_WITHOUT_WAIT",
                    (
                        f"Scheduled wake job {job.id} has no registered handler for "
                        f"'{pinned_revision or 'unset'}' and no woken persisted wait row."
                    ),
                    retryable=False,
                )
            return

        if handler is None:
            pg_store.fail_thread_step(
                thread_id=thread.thread_id, case_id=thread.case_id, dead_letter=True
            )
            raise WorkflowJobExecutionError(
                "V4_PINNED_REVISION_NOT_FOUND",
                f"No pinned v4 handler registered for revision '{pinned_revision or 'unset'}'.",
                retryable=False,
            )

        ctx = DurableExecutionContext(
            store=pg_store,  # type: ignore[arg-type]
            adapters=C1RuntimeAdapters(pg_store),  # type: ignore[arg-type]
            job=dur_job,
            thread=thread,
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
            authority_context=AuthorityCheckContext(
                expected_epoch=thread.epoch,
                required_authority_version=thread.authority_version,
            ),
        )
        try:
            outcome = handler(ctx)
        except V4RuntimeError as exc:
            is_dead = (not exc.retryable) or (job.attempt_count >= self._max_attempts)
            pg_store.fail_thread_step(
                thread_id=thread.thread_id, case_id=thread.case_id, dead_letter=is_dead
            )
            raise WorkflowJobExecutionError(
                exc.error_code,
                exc.detail,
                retryable=exc.retryable,
            ) from exc

        consumed_event_id = buffered_event["event_id"] if buffered_event is not None else None
        if outcome.outcome_kind == "WAIT":
            pg_store.persist_wait_and_release_lease(
                thread_id=thread.thread_id,
                case_id=thread.case_id,
                incident_id=thread.incident_id,
                epoch=thread.epoch,
                pinned_graph_revision=pinned_revision,
                wait_kind=outcome.wait_kind or "EVENT_OR_TIMER",
                resume_event_kind=outcome.resume_event_kind,
                wake_at=outcome.wake_at,
                cycle_id=outcome.cycle_id,
                checkpoint_cursor=outcome.next_cursor,
                checkpoint_payload=outcome.checkpoint_payload,
                consumed_event_id=consumed_event_id,
            )
            return

        next_graph_rev = (
            str(outcome.checkpoint_payload.get("advance_to_graph_revision") or "").strip()
            if outcome.checkpoint_payload
            else ""
        )
        if next_graph_rev:
            pg_store.advance_thread_to_next_step(
                thread_id=thread.thread_id,
                case_id=thread.case_id,
                grievance_id=thread.grievance_id,
                department_id=job.department_id,
                incident_id=thread.incident_id,
                epoch=thread.epoch,
                next_graph_revision=next_graph_rev,
                checkpoint_cursor=outcome.next_cursor,
                checkpoint_payload=outcome.checkpoint_payload,
                idempotency_key=(
                    f"v4:{next_graph_rev}:{thread.grievance_id or thread.case_id}:e{thread.epoch}"
                ),
                consumed_event_id=consumed_event_id,
            )
            return

        pg_store.complete_thread_step(
            thread_id=thread.thread_id,
            case_id=thread.case_id,
            incident_id=thread.incident_id,
            checkpoint_cursor=outcome.next_cursor,
            checkpoint_payload=outcome.checkpoint_payload,
            consumed_event_id=consumed_event_id,
        )

    def run_v4_due_timer_sweep(self) -> int:
        """Recover missing consultation waits and promote due persisted waits into wake jobs."""
        try:
            from app.features.v4_workspace.consultation_lifecycle import (
                recover_missing_consultation_waits,
            )

            recover_missing_consultation_waits(self._settings)
        except Exception as exc:  # pragma: no cover - non-fatal when v4 tables/DB absent
            logger.debug("Skipping consultation wait recovery: %s", exc)
        try:
            from app.features.v4_runtime.store import PostgresV4RuntimeStore

            return PostgresV4RuntimeStore(self._settings).poll_due_timers()
        except Exception as exc:  # pragma: no cover - non-fatal when v4 tables/DB absent
            logger.debug("Skipping v4 due timer sweep: %s", exc)
            return 0

    def run_mailbox_reply_poll_cycle(self) -> int:
        """Bounded durable thread-scoped reply polling & AI assessment (no Pub/Sub required).

        For each mailbox with active dispatched outbound emails:
        1. Processes already-staged matched replies FIRST even if Gmail fetching fails.
        2. Fetches only exact dispatched provider threads (no mailbox-wide scan).
        3. Applies per-mailbox exponential backoff on transient failures.
        """
        interval = float(getattr(self._settings, "mailbox_poll_interval_seconds", 60.0) or 0.0)
        if interval <= 0:
            return 0
        now_mono = time.monotonic()
        if (
            self._last_mailbox_poll_monotonic is not None
            and (now_mono - self._last_mailbox_poll_monotonic) < interval
        ):
            return 0
        self._last_mailbox_poll_monotonic = now_mono

        max_threads = max(
            1, int(getattr(self._settings, "mailbox_poll_max_threads_per_cycle", 10) or 10)
        )
        try:
            from app.features.v4_workspace.reply_lifecycle import (
                correlate_and_process_mailbox_replies,
            )

            with open_backend_service_transaction(self._settings) as conn:
                mb_rows = conn.execute(
                    """
                    SELECT DISTINCT m.id::text, m.department_id::text,
                           COALESCE(d.source_department_id, ''), m.email_address
                    FROM app.department_mailbox_connections m
                    JOIN app.departments d ON d.id = m.department_id
                    JOIN app.field_work_communications c
                      ON c.department_id = m.department_id
                     AND c.direction = 'outbound'
                     AND c.delivery_status IN ('SENT','RECONCILED_ALREADY_SENT')
                    WHERE m.status IN ('connected', 'error')
                      AND m.email_address IS NOT NULL
                    LIMIT 10
                    """
                ).fetchall()
        except Exception as exc:
            logger.debug("Skipping mailbox reply poll cycle: %s", exc)
            return 0

        total_updates = 0
        for mb_id, dept_id, dept_code, mb_email in mb_rows:
            mb_id_s = str(mb_id)
            if now_mono < self._mailbox_poll_backoff_until.get(mb_id_s, 0.0):
                continue
            try:
                res = correlate_and_process_mailbox_replies(
                    mailbox_id=mb_id_s,
                    department_id=str(dept_id),
                    department_code=str(dept_code),
                    mailbox_email=str(mb_email),
                    settings=self._settings,
                    fetch_from_gmail=True,
                    max_threads=max_threads,
                )
                total_updates += res.correlated + res.reassessed
                if res.fetch_errors:
                    fails = self._mailbox_poll_failures.get(mb_id_s, 0) + 1
                    self._mailbox_poll_failures[mb_id_s] = fails
                    delay = min(300.0, 60.0 * (2 ** min(fails - 1, 3)))
                    self._mailbox_poll_backoff_until[mb_id_s] = time.monotonic() + delay
                    logger.warning(
                        "Mailbox reply poll %s had fetch error(s) (backoff %.0fs): %s",
                        mb_id_s,
                        delay,
                        "; ".join(res.fetch_errors)[:240],
                    )
                else:
                    self._mailbox_poll_failures.pop(mb_id_s, None)
                    self._mailbox_poll_backoff_until.pop(mb_id_s, None)
                if res.correlated or res.reassessed or res.newly_staged:
                    logger.info(
                        "Mailbox reply poll %s: threads=%d staged=%d correlated=%d reassessed=%d "
                        "woken=%d dedup=%d",
                        mb_id_s,
                        res.fetched_threads,
                        res.newly_staged,
                        res.correlated,
                        res.reassessed,
                        res.woken_threads,
                        res.deduplicated,
                    )
            except Exception as exc:
                fails = self._mailbox_poll_failures.get(mb_id_s, 0) + 1
                self._mailbox_poll_failures[mb_id_s] = fails
                delay = min(300.0, 60.0 * (2 ** min(fails - 1, 3)))
                self._mailbox_poll_backoff_until[mb_id_s] = time.monotonic() + delay
                logger.warning(
                    "Mailbox reply poll %s failed (backoff %.0fs): %s",
                    mb_id_s,
                    delay,
                    redact_secrets(str(exc))[:200],
                )
        return total_updates

    def _run_whatsapp_inbound_job(self, job: ClaimedWorkflowJob) -> None:
        """Process one durably persisted inbound Twilio WhatsApp webhook job."""
        from app.features.whatsapp.repository import process_inbound_whatsapp_job

        key = str(job.idempotency_key or "")
        msg_sid = key.split("wa-in:", 1)[1] if key.startswith("wa-in:") else key
        if not msg_sid:
            raise WorkflowJobExecutionError(
                "MISSING_WHATSAPP_MESSAGE_SID",
                "Inbound WhatsApp job is missing provider MessageSid.",
                retryable=False,
            )
        outcome = process_inbound_whatsapp_job(
            self._settings,
            message_sid=msg_sid,
            use_model_assessment=bool(self._settings.whatsapp_enabled),
        )
        logger.info("Processed inbound WhatsApp job %s (%s): %s", job.id, msg_sid, outcome.get("outcome"))

    def _run_contractor_voice_fallback_job(self, job: ClaimedWorkflowJob) -> str | None:
        """Process a durably persisted contractor confirmation voice fallback intent."""
        from app.features.contractor_automation.service import process_contractor_voice_fallback_job

        key = str(job.idempotency_key or "")
        if not key:
            raise WorkflowJobExecutionError(
                "MISSING_VOICE_FALLBACK_IDEMPOTENCY_KEY",
                "Contractor voice fallback job is missing idempotency_key.",
                retryable=False,
            )
        outcome = process_contractor_voice_fallback_job(
            self._settings,
            idempotency_key=key,
        )
        reason = outcome.get("outcome")
        logger.info("Processed contractor voice fallback job %s: %s", job.id, reason)
        if reason in {
            "DEFERRED_OUTSIDE_IST_CALLING_HOURS",
            "CHANNEL_PAUSED",
            "CONTROLS_UNAVAILABLE",
            "LAB_MOCK_ONLY_BLOCKED",
            "BLOCKED_PLANNER_UNAVAILABLE",
        }:
            # Release this lease without consuming a provider attempt. Recheck the
            # assignment, consent and policy from scratch when the job wakes.
            with open_backend_service_transaction(self._settings) as conn:
                row = conn.execute(
                    """
                    UPDATE app.workflow_jobs
                    SET status = 'PENDING', lease_owner = NULL, lease_until = NULL,
                        attempt_count = greatest(0, attempt_count - 1),
                        last_error_code = %s, updated_at = now(),
                        next_retry_at = CASE WHEN %s = 'DEFERRED_OUTSIDE_IST_CALLING_HOURS'
                            THEN (date_trunc('day', now() AT TIME ZONE 'Asia/Kolkata'
                                  + interval '4 hours') + interval '9 hours')
                                  AT TIME ZONE 'Asia/Kolkata'
                            ELSE now() + interval '5 minutes' END
                    WHERE id = %s AND status = 'LEASED' AND lease_owner = %s
                      AND attempt_count = %s AND lease_until > now()
                    RETURNING id
                    """,
                    (reason, reason, str(job.id), job.lease_owner, job.attempt_count),
                ).fetchone()
                return "deferred" if row else "skipped"
        return None

    def run_whatsapp_outbox_cycle(self) -> int:
        """Drain queued outbound WhatsApp rows ONLY when live sending is explicitly enabled."""
        if not (self._settings.whatsapp_enabled and self._settings.whatsapp_send_enabled):
            return 0
        from app.features.operations_intelligence.controls import channel_paused

        # Paused messages stay queued and are sent after the pause ends.
        if channel_paused(self._settings, "WHATSAPP"):
            return 0
        try:
            from app.features.whatsapp.repository import dispatch_queued_whatsapp_outbox

            return dispatch_queued_whatsapp_outbox(self._settings, limit=10)
        except Exception as exc:
            logger.warning(
                "WhatsApp outbox sweep error: %s",
                redact_secrets(str(exc))[:200],
            )
            return 0

    def process_job(self, job: ClaimedWorkflowJob) -> str:
        """Execute a single claimed workflow job with pre-execution & post-execution fencing."""
        with open_backend_service_transaction(self._settings) as conn:
            ok, reason = self._check_not_cancelled_or_stolen(conn, job)
            if not ok:
                logger.info("Skipping claimed job %s before execution: %s", job.id, reason)
                return "skipped"

        stop_hb, abort_evt, hb_thread = self._start_lease_heartbeat(job)
        try:
            if job.job_type == "classify_and_route_grievance":
                self._run_classification_job(job)
            elif job.job_type == "proactive_agent_investigation":
                self._run_proactive_investigation_job(job)
            elif job.job_type in WORK_ITEM_JOB_TYPES:
                wi_res = self._run_work_item_job(job)
                if wi_res == "superseded":
                    return "superseded"
            elif job.job_type in V4_RUNTIME_JOB_TYPES:
                v4_res = self._run_v4_runtime_job(job)
                if v4_res == "deferred":
                    return "deferred"
            elif job.job_type in WHATSAPP_JOB_TYPES:
                self._run_whatsapp_inbound_job(job)
            elif job.job_type in VOICE_FALLBACK_JOB_TYPES:
                voice_result = self._run_contractor_voice_fallback_job(job)
                if voice_result:
                    return voice_result
            elif job.job_type == "department_ai_turn":
                # Inline conversation-turn lease owned by app.start_department_ai_run /
                # app.finish_department_ai_run. Never blindly retry in the background worker;
                # reconcile expired leases via reconcile_stale_inline_turn_jobs().
                raise WorkflowJobExecutionError(
                    "INLINE_TURN_INTERRUPTED",
                    "Inline conversation turn 'department_ai_turn' is owned by the synchronous "
                    "conversation API and cannot be retried by the background worker.",
                    retryable=False,
                )
            else:
                raise WorkflowJobExecutionError(
                    "UNSUPPORTED_JOB_TYPE",
                    f"Unsupported workflow job_type '{job.job_type}'.",
                    retryable=False,
                )
        except WorkflowJobExecutionError as exc:
            return self._fail_job(
                job,
                error_code=exc.error_code,
                error_detail=exc.detail,
                retryable=exc.retryable,
            )
        except Exception as exc:
            # The place of the crash, not its message: a message can hold complaint text.
            at = traceback.extract_tb(exc.__traceback__)[-1]
            logger.error(
                "Job %s (%s) crashed with %s at %s:%s in %s",
                job.id, job.job_type, type(exc).__name__, at.filename, at.lineno, at.name,
            )
            return self._fail_job(
                job,
                error_code=type(exc).__name__[:80],
                error_detail=str(exc) or "Unhandled worker exception.",
                retryable=True,
            )
        finally:
            stop_hb.set()
            hb_thread.join(timeout=1.0)
            self._active_job_abort_events.pop(job.id, None)
            self._active_job_actors.pop(job.id, None)

        if abort_evt.is_set():
            logger.warning(
                "Aborting completion for job %s because lease was lost during execution.",
                job.id,
            )
            return "skipped"

        return self._complete_job(job)

    def run_staged_evidence_cleanup(self) -> int:
        """Clean expired staged lifecycle evidence while preserving holds and finalized rows."""
        try:
            from app.services.lifecycle_evidence_service import (
                cleanup_expired_staged_lifecycle_evidence,
            )

            summary = cleanup_expired_staged_lifecycle_evidence(settings=self._settings)
            if summary.cleaned_count or summary.storage_errors:
                logger.info(
                    "Staged evidence cleanup sweep: cleaned=%d skipped_hold=%d storage_errors=%d",
                    summary.cleaned_count,
                    summary.skipped_hold_count,
                    summary.storage_errors,
                )
            return summary.cleaned_count
        except Exception as exc:  # pragma: no cover - non-fatal when DB unavailable
            logger.debug("Skipping staged evidence cleanup sweep: %s", exc)
            return 0

    def run_proactive_sweep(self) -> int:
        """Run bounded deterministic proactive monitoring sweep (disabled unless configured)."""
        try:
            if self._proactive_service is None:
                from app.features.department_ai.proactive_execution_service import (
                    build_proactive_execution_service,
                )

                self._proactive_service = build_proactive_execution_service(self._settings)

            res = self._proactive_service.run_cycle()
            if res.dispatched_count:
                logger.info(
                    "Proactive monitoring sweep: scanned=%d eligible=%d dispatched=%d dedup=%d",
                    res.scanned_count,
                    res.eligible_count,
                    res.dispatched_count,
                    res.deduplicated_count,
                )
            return res.dispatched_count
        except Exception as exc:  # pragma: no cover - non-fatal when DB unavailable
            logger.debug("Skipping proactive monitoring sweep: %s", exc)
            return 0

    def run_manager_check(self) -> int:
        """Record new, changed and cleared operational incidents at most once a minute."""
        now_mono = time.monotonic()
        last = self._last_manager_check_monotonic
        if last is not None and now_mono - last < 60:
            return 0
        self._last_manager_check_monotonic = now_mono
        try:
            from app.features.operations_intelligence.service import run_system_check

            result = run_system_check(self._settings)
            return result.detected + result.updated + result.reopened + result.resolved
        except Exception as exc:  # pragma: no cover - non-fatal background check
            logger.warning("Manager Agent check failed: %s", type(exc).__name__)
            return 0

    def run_policy_monitor_cycle(self) -> int:
        """Poll registered official policy sources & publish due scheduled versions when enabled."""
        try:
            import asyncio

            from app.features.ai_support.config import get_ai_support_settings
            from app.features.public_info.dependencies import get_policy_monitor_repository
            from app.features.public_info.policy_monitor import PolicyMonitorService

            ai_cfg = get_ai_support_settings()
            if not ai_cfg.policy_monitoring_enabled and not ai_cfg.policy_publication_enabled:
                return 0
            monitor = PolicyMonitorService(
                repo=get_policy_monitor_repository(),
                settings=ai_cfg,
            )
            polled_count = 0
            if ai_cfg.policy_monitoring_enabled:
                results = asyncio.run(monitor.poll_all_enabled(only_due=True))
                polled_count += sum(1 for r in results if r.get("review_created"))
            if ai_cfg.policy_publication_enabled:
                polled_count += len(monitor.publish_due_scheduled())
            return polled_count
        except Exception as exc:  # pragma: no cover - non-fatal background sweep
            logger.debug("Skipping policy monitor sweep: %s", exc)
            return 0

    def run_once(
        self,
        *,
        max_jobs: int = 10,
        target_grievance_id: UUID | None = None,
        target_job_id: UUID | None = None,
    ) -> int:
        """Activate due scheduled splits, sweep due staged uploads, then drain ready jobs."""
        skip_sweeps = target_grievance_id is not None or target_job_id is not None
        if not skip_sweeps:
            from app.features.operations_intelligence.controls import job_concurrency

            self._concurrency_limit = job_concurrency(self._settings, self._max_concurrency)
            try:
                self.reconcile_stale_inline_turn_jobs()
            except Exception as exc:  # pragma: no cover - non-fatal during isolated mocks
                logger.debug("Skipping stale inline turn reconciliation: %s", exc)
            try:
                self.reconcile_obsolete_closed_case_jobs()
            except Exception as exc:  # pragma: no cover - non-fatal during isolated mocks
                logger.debug("Skipping obsolete closed-case job sweep: %s", exc)
            try:
                from app.features.department_ai.operations_repository import (
                    PostgresOperationsRepository,
                )

                PostgresOperationsRepository(self._settings).activate_due_department_splits()
            except Exception as exc:  # pragma: no cover - non-fatal when split table absent
                logger.debug("Skipping scheduled split activation check: %s", exc)
            try:
                from app.features.communications.outbox_publisher import OutboxEventPublisher

                OutboxEventPublisher(self._settings).publish_batch()
            except Exception as exc:  # pragma: no cover - non-fatal when outbox unavailable
                logger.debug("Skipping communication outbox publish cycle: %s", exc)

        now_mono = time.monotonic()
        if (
            not skip_sweeps
            and self._staged_cleanup_interval_seconds is not None
            and self._staged_cleanup_interval_seconds > 0
            and (
                self._last_staged_cleanup_monotonic is None
                or (now_mono - self._last_staged_cleanup_monotonic)
                >= self._staged_cleanup_interval_seconds
            )
        ):
            self._last_staged_cleanup_monotonic = now_mono
            self.run_staged_evidence_cleanup()

        if (
            not skip_sweeps
            and self._proactive_interval_seconds is not None
            and self._proactive_interval_seconds > 0
            and (
                self._last_proactive_monotonic is None
                or (now_mono - self._last_proactive_monotonic) >= self._proactive_interval_seconds
            )
        ):
            self._last_proactive_monotonic = now_mono
            self.run_proactive_sweep()

        if not skip_sweeps:
            self.run_policy_monitor_cycle()
            self.run_v4_due_timer_sweep()
            self.run_mailbox_reply_poll_cycle()
            try:
                from app.features.contractor_automation.service import (
                    sweep_confirmation_timeouts_and_calls,
                )

                sweep_confirmation_timeouts_and_calls(self._settings)
            except Exception as exc:  # pragma: no cover - non-fatal background sweep
                logger.debug("Skipping contractor timeout sweep: %s", exc)
            try:
                from app.features.work_orders.service import sweep_overdue_work_orders_system

                sweep_overdue_work_orders_system(self._settings)
            except Exception as exc:  # pragma: no cover - non-fatal background sweep
                logger.debug("Skipping work order overdue sweep: %s", exc)
            self.run_whatsapp_outbox_cycle()
            self.run_manager_check()

        processed = 0
        if self._concurrency_limit <= 1 or skip_sweeps:
            while processed < max_jobs and not self._stop_event.is_set():
                job = (
                    self.claim_next_job(
                        target_grievance_id=target_grievance_id,
                        target_job_id=target_job_id,
                    )
                    if skip_sweeps
                    else self.claim_next_job()
                )
                if job is None:
                    break
                if self._min_job_interval_seconds > 0 and processed > 0:
                    if self._stop_event.wait(self._min_job_interval_seconds):
                        break
                try:
                    outcome = self.process_job(job)
                    logger.info("Processed job %s (%s): %s", job.id, job.job_type, outcome)
                except Exception as exc:
                    logger.exception(
                        "Unexpected worker error while processing job %s (%s): %s",
                        job.id,
                        job.job_type,
                        redact_secrets(str(exc))[:300],
                    )
                processed += 1
            return processed

        # Bounded concurrent execution across departments using ThreadPoolExecutor
        # (never spawns one process per grievance).
        in_flight: dict[concurrent.futures.Future[str], ClaimedWorkflowJob] = {}
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=self._concurrency_limit,
            thread_name_prefix="loksuno-wf",
        ) as pool:
            while not self._stop_event.is_set():
                # Drain completed futures first
                done_futs = [f for f in in_flight if f.done()]
                for fut in done_futs:
                    finished_job = in_flight.pop(fut)
                    try:
                        outcome = fut.result()
                        logger.info(
                            "Processed job %s (%s): %s",
                            finished_job.id,
                            finished_job.job_type,
                            outcome,
                        )
                    except Exception as exc:
                        logger.exception(
                            "Unexpected worker error while processing job %s (%s): %s",
                            finished_job.id,
                            finished_job.job_type,
                            redact_secrets(str(exc))[:300],
                        )
                    processed += 1

                # Claim additional jobs up to max_concurrency and max_jobs budget
                while (
                    len(in_flight) < self._concurrency_limit
                    and (processed + len(in_flight)) < max_jobs
                    and not self._stop_event.is_set()
                ):
                    job = self.claim_next_job()
                    if job is None:
                        break
                    if self._min_job_interval_seconds > 0 and (processed + len(in_flight)) > 0:
                        if self._stop_event.wait(self._min_job_interval_seconds):
                            break
                    in_flight[pool.submit(self.process_job, job)] = job

                if not in_flight:
                    break
                concurrent.futures.wait(
                    in_flight.keys(),
                    timeout=0.1,
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
        return processed

    def run_forever(self, *, max_idle_cycles: int | None = None) -> int:
        """Poll for jobs until stopped via SIGINT/SIGTERM or `max_idle_cycles` reached."""
        total_processed = 0
        idle_cycles = 0
        db_error_backoff_s = 0.0
        while not self._stop_event.is_set():
            try:
                batch = self.run_once(max_jobs=10)
            except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
                db_error_backoff_s = min(30.0, max(2.0, db_error_backoff_s * 2.0))
                logger.warning(
                    "Transient DB connection error in workflow_worker poll loop; "
                    "retrying in %.1fs: %s",
                    db_error_backoff_s,
                    redact_secrets(str(exc))[:200],
                )
                self._stop_event.wait(db_error_backoff_s)
                continue
            db_error_backoff_s = 0.0
            total_processed += batch
            if batch > 0:
                idle_cycles = 0
                continue
            idle_cycles += 1
            if max_idle_cycles is not None and idle_cycles >= max_idle_cycles:
                break
            self._stop_event.wait(self._poll_interval_seconds)
        return total_processed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LokSuno durable workflow job worker")
    parser.add_argument("--once", action="store_true", help="Drain ready jobs once and exit")
    parser.add_argument(
        "--max-jobs",
        type=int,
        default=10,
        help="Maximum jobs to process during --once (use 1 for single-job verification).",
    )
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--lease-seconds", type=int, default=120)
    parser.add_argument("--max-attempts", type=int, default=5)
    parser.add_argument("--staged-cleanup-interval", type=float, default=300.0)
    parser.add_argument(
        "--proactive-interval",
        type=float,
        default=None,
        help="Optional proactive sweep interval in seconds (disabled unless enabled via env/flag).",
    )
    parser.add_argument(
        "--grievance-id",
        type=UUID,
        default=None,
        help="Optional UUID restricting execution to jobs for this grievance only.",
    )
    parser.add_argument(
        "--job-id",
        type=UUID,
        default=None,
        help="Optional UUID restricting execution to one explicit workflow job.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    worker = PostgresWorkflowWorker(
        lease_seconds=args.lease_seconds,
        max_attempts=args.max_attempts,
        poll_interval_seconds=args.poll_interval,
        staged_cleanup_interval_seconds=args.staged_cleanup_interval,
        proactive_interval_seconds=args.proactive_interval,
    )

    def _handle_sig(_signum: int, _frame: Any) -> None:
        logger.info("Shutdown signal received; draining active job...")
        worker.request_stop()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    if args.once or args.grievance_id is not None or args.job_id is not None:
        worker.run_once(
            max_jobs=max(1, args.max_jobs),
            target_grievance_id=args.grievance_id,
            target_job_id=args.job_id,
        )
        return 0
    worker.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
