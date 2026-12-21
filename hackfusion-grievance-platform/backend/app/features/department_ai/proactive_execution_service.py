"""Durable proactive monitoring & workflow job dispatch service (D1 Batch A/B).

Connects `proactive_monitoring.py` directly into the existing Postgres `app.workflow_jobs`
and `app.department_ai_work_items` tables via `idempotency_key` (`ON CONFLICT DO NOTHING`)
so deduplication and investigation state survive process restarts, concurrent monitoring
cycles, and multiple workers.

Key Batch B guarantees:
- A-02: Every enqueued proactive job atomically creates its own `app.workflow_runs` +
  `app.department_ai_work_items` record linked via `workflow_job_id` (no WORK_ITEM_NOT_FOUND
  and no reuse of unrelated historical work items).
- A-03: Removes hard-coded 72-hour SLA assumption; joins `app.category_master.sla_days`.
- A-04: Calls `assess_sla_risk()` (with `case_age_hours`) and `detect_recurring_patterns()`.
- A-05: Supports `(after_updated_at, after_id)` cursor pagination with wrap-around so
  newer open cases are never starved behind the oldest 100 rows.
- A-06: Populates real authorized signals and explicitly records unavailable signals.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    ProactiveCooldownRegistry,
    ProactiveTriggerCandidate,
    assess_sla_risk,
    build_proactive_alert_event,
    detect_recurring_patterns,
    evaluate_proactive_triggers,
)

logger = logging.getLogger("loksuno.proactive_execution")
PROACTIVE_JOB_TYPE = "proactive_agent_investigation"


@dataclass(frozen=True)
class ProactiveScanCursor:
    updated_at: datetime
    grievance_id: str


@dataclass(frozen=True)
class ProactiveCycleResult:
    scanned_count: int
    eligible_count: int
    dispatched_count: int
    deduplicated_count: int
    alerts: tuple[dict[str, Any], ...]
    next_cursor: ProactiveScanCursor | None = None
    sla_assessments: dict[str, dict[str, Any]] | None = None


class ProactiveJobStore(Protocol):
    """Persistence contract for durable deduplicated proactive job dispatch."""

    def load_open_case_snapshots(
        self,
        *,
        limit: int,
        cursor: ProactiveScanCursor | None = None,
    ) -> list[ProactiveCaseSnapshot]: ...

    def enqueue_proactive_job(self, candidate: ProactiveTriggerCandidate) -> bool:
        """Return True if newly queued with linked work item, False if deduplicated."""
        ...


class PostgresProactiveJobStore:
    """Postgres-backed durable store reusing existing workflow_jobs & department_ai_work_items."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._last_cursor: ProactiveScanCursor | None = None
        self._cursor_repo_ready = True

    def _try_load_durable_cursor(self) -> ProactiveScanCursor | None:
        if not self._cursor_repo_ready:
            return self._last_cursor
        try:
            from app.features.department_ai.agent_memory_repository import (
                PostgresProactiveScanCursorRepository,
            )

            ts, gid = PostgresProactiveScanCursorRepository(self._settings).load_cursor("default")
            if ts is not None and gid:
                return ProactiveScanCursor(updated_at=ts, grievance_id=gid)
            return None
        except Exception as exc:
            logger.debug(
                "Durable proactive cursor table unavailable (%s); using process cursor.",
                type(exc).__name__,
            )
            self._cursor_repo_ready = False
            return self._last_cursor

    def _try_save_durable_cursor(
        self, cursor: ProactiveScanCursor | None, *, scanned_count: int
    ) -> None:
        if not self._cursor_repo_ready:
            return
        try:
            from app.features.department_ai.agent_memory_repository import (
                PostgresProactiveScanCursorRepository,
            )

            PostgresProactiveScanCursorRepository(self._settings).save_cursor(
                scanner_key="default",
                cursor_updated_at=cursor.updated_at if cursor else None,
                cursor_grievance_id=cursor.grievance_id if cursor else None,
                scanned_count=scanned_count,
                dispatched_count=0,
            )
        except Exception as exc:
            logger.debug("Could not persist proactive cursor (%s).", type(exc).__name__)
            self._cursor_repo_ready = False

    def load_open_case_snapshots(
        self,
        *,
        limit: int = 100,
        cursor: ProactiveScanCursor | None = None,
    ) -> list[ProactiveCaseSnapshot]:
        effective_cursor = cursor if cursor is not None else self._try_load_durable_cursor()
        capped = max(1, min(limit, 500))
        snapshots: list[ProactiveCaseSnapshot] = []
        cursor_rows: list[tuple[Any, ...]] = []
        unavailable_base = (
            "related_incident_cross_service",
            "unanswered_request_thread",
        )
        with open_backend_service_transaction(self._settings) as conn:
            params: tuple[Any, ...]
            if effective_cursor is not None:
                where_cursor = "AND (g.updated_at, g.id) > (%s, %s::uuid)"
                params = (effective_cursor.updated_at, effective_cursor.grievance_id, capped)
            else:
                where_cursor = ""
                params = (capped,)
            rows = conn.execute(
                f"""
                SELECT
                    g.id,
                    COALESCE(g.version, 1),
                    COALESCE(d.source_department_id, g.department_id::text),
                    g.category_id,
                    g.status,
                    g.assigned_officer_id,
                    COALESCE(g.is_sensitive, false),
                    COALESCE(g.identity_hiding, false),
                    CASE
                        WHEN g.sla_due_at IS NOT NULL
                        THEN EXTRACT(EPOCH FROM (g.sla_due_at - now())) / 3600.0
                        ELSE NULL
                    END AS remaining_hours,
                    CASE
                        WHEN cm.sla_days IS NOT NULL AND cm.sla_days > 0
                        THEN cm.sla_days * 24.0
                        ELSE NULL
                    END AS sla_total_hours,
                    EXTRACT(EPOCH FROM (now() - g.updated_at)) / 3600.0 AS hours_since_update,
                    EXTRACT(EPOCH FROM (now() - g.created_at)) / 3600.0 AS hours_age,
                    COALESCE(g.broad_locality, ''),
                    g.updated_at,
                    (
                        SELECT COUNT(*)::int
                        FROM app.department_ai_work_items wi
                        WHERE wi.grievance_id = g.id
                          AND wi.status = 'BLOCKED_EMPLOYEE_UNAVAILABLE'
                    ) AS employee_unavail_count,
                    (
                        SELECT COUNT(*)::int
                        FROM app.ai_action_approvals ap
                        WHERE ap.grievance_id = g.id
                          AND ap.status = 'PENDING'
                    ) AS pending_approvals_count,
                    (
                        SELECT COUNT(*)::int
                        FROM app.grievance_attachments ga
                        WHERE ga.grievance_id = g.id
                    ) AS attachment_count
                FROM app.grievances g
                LEFT JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
                WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                {where_cursor}
                ORDER BY g.updated_at ASC, g.id ASC
                LIMIT %s
                """,
                params,
            ).fetchall()
            # Wrap-around fairness: reset cursor once the tail is exhausted
            if effective_cursor is not None and len(rows) < capped:
                self._last_cursor = None
            elif rows:
                last_row = rows[-1]
                self._last_cursor = ProactiveScanCursor(
                    updated_at=last_row[13],
                    grievance_id=str(last_row[0]),
                )
            cursor_rows = rows
        self._try_save_durable_cursor(self._last_cursor, scanned_count=len(cursor_rows))

        for r in cursor_rows:
            assigned_id = str(r[5]) if r[5] is not None else None
            age_h = float(r[11] or 0.0)
            remaining_h = float(r[8]) if r[8] is not None else None
            sla_total_h = float(r[9]) if r[9] is not None else None
            unavail_flags = list(unavailable_base)
            if remaining_h is None or sla_total_h is None:
                unavail_flags.append("authoritative_sla_window")
            snapshots.append(
                ProactiveCaseSnapshot(
                    grievance_id=str(r[0]),
                    grievance_version=int(r[1] or 1),
                    department_id=str(r[2] or ""),
                    category_id=str(r[3] or ""),
                    status=str(r[4] or ""),
                    assigned_officer_id=assigned_id,
                    is_sensitive=bool(r[6]),
                    identity_hiding=bool(r[7]),
                    remaining_hours=remaining_h,
                    sla_total_hours=sla_total_h,
                    hours_since_last_update=float(r[10] or 0.0),
                    hours_unassigned=age_h if assigned_id is None else 0.0,
                    has_missing_evidence=int(r[16] or 0) == 0,
                    employee_unavailable=int(r[14] or 0) > 0,
                    locality=str(r[12] or ""),
                    case_age_hours=age_h,
                    pending_approvals_count=int(r[15] or 0),
                    unavailable_signals=tuple(unavail_flags),
                )
            )
        return snapshots

    def enqueue_proactive_job(self, candidate: ProactiveTriggerCandidate) -> bool:
        """Atomically enqueue workflow_run + workflow_job + linked department_ai_work_item."""
        idem_key = f"proactive:{candidate.dedup_key}"
        try:
            g_uuid = uuid.UUID(candidate.grievance_id)
        except ValueError:
            return False
        priority = (
            candidate.risk_level
            if candidate.risk_level in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
            else "MEDIUM"
        )
        summary = (
            f"Proactive investigation ({', '.join(candidate.triggers)}): "
            f"{candidate.recommended_intervention}"
        )[:300]
        with open_backend_service_transaction(self._settings) as conn:
            g_row = conn.execute(
                """
                SELECT g.department_id, g.jurisdiction_id
                FROM app.grievances g
                WHERE g.id = %s::uuid
                """,
                (str(g_uuid),),
            ).fetchone()
            if g_row is None or g_row[0] is None:
                logger.warning(
                    "Skipping proactive enqueue for grievance %s: missing department_id.",
                    candidate.grievance_id,
                )
                return False
            dept_uuid, juris_uuid = g_row[0], g_row[1]

            # Resolve active published AI employee & pinned revision before creating runnable job.
            agent_row = conn.execute(
                """
                SELECT id, status, active_published_revision_id
                FROM app.department_agents
                WHERE department_id = %s::uuid
                LIMIT 1
                """,
                (str(dept_uuid),),
            ).fetchone()
            agent_id = agent_row[0] if agent_row is not None else None
            agent_status = str(agent_row[1]) if agent_row is not None else None
            pinned_rev_id = agent_row[2] if agent_row is not None else None
            if agent_row is None:
                wi_status = "BLOCKED_EMPLOYEE_UNAVAILABLE"
                blocked_reason: str | None = "EMPLOYEE_MISSING"
            elif agent_status != "active":
                wi_status = "BLOCKED_EMPLOYEE_UNAVAILABLE"
                blocked_reason = f"EMPLOYEE_{agent_status.upper()}"
            elif pinned_rev_id is None:
                wi_status = "BLOCKED_EMPLOYEE_UNAVAILABLE"
                blocked_reason = "EMPLOYEE_UNPUBLISHED"
            else:
                wi_status = "QUEUED_FOR_EMPLOYEE"
                blocked_reason = None

            # B-01: workflow_runs requires `workflow_name` and `correlation_id` (NOT workflow_type).
            correlation_id = uuid.uuid4()
            run_status = "RUNNING" if wi_status == "QUEUED_FOR_EMPLOYEE" else "WAITING_HUMAN"

            job_row = conn.execute(
                """
                INSERT INTO app.workflow_jobs (
                    job_type, grievance_id, idempotency_key, status, attempt_count
                )
                VALUES (%s, %s::uuid, %s, %s, 0)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """,
                (
                    PROACTIVE_JOB_TYPE,
                    str(g_uuid),
                    idem_key,
                    "PENDING" if wi_status == "QUEUED_FOR_EMPLOYEE" else "DEAD_LETTER",
                ),
            ).fetchone()
            if job_row is None:
                return False
            job_id = job_row[0]

            run_row = conn.execute(
                """
                INSERT INTO app.workflow_runs (
                    grievance_id, workflow_name, status, correlation_id
                )
                VALUES (%s::uuid, %s, %s, %s::uuid)
                RETURNING id
                """,
                (str(g_uuid), PROACTIVE_JOB_TYPE, run_status, str(correlation_id)),
            ).fetchone()
            run_id = run_row[0] if run_row is not None else None
            if run_id is not None:
                conn.execute(
                    """
                    UPDATE app.workflow_jobs
                    SET workflow_run_id = %s::uuid
                    WHERE id = %s::uuid
                    """,
                    (str(run_id), str(job_id)),
                )
                conn.execute(
                    """
                    INSERT INTO app.department_ai_work_items (
                        grievance_id,
                        department_id,
                        department_agent_id,
                        pinned_revision_id,
                        workflow_run_id,
                        workflow_job_id,
                        jurisdiction_id,
                        priority,
                        status,
                        blocked_reason,
                        safe_summary,
                        idempotency_key
                    )
                    VALUES (
                        %s::uuid,
                        %s::uuid,
                        %s::uuid,
                        %s::uuid,
                        %s::uuid,
                        %s::uuid,
                        %s::uuid,
                        %s,
                        %s,
                        %s,
                        %s,
                        %s
                    )
                    ON CONFLICT (idempotency_key) DO NOTHING
                    """,
                    (
                        str(g_uuid),
                        str(dept_uuid),
                        str(agent_id) if agent_id else None,
                        str(pinned_rev_id) if pinned_rev_id else None,
                        str(run_id),
                        str(job_id),
                        str(juris_uuid) if juris_uuid else None,
                        priority,
                        wi_status,
                        blocked_reason,
                        summary,
                        f"proactive-wi:{candidate.dedup_key}",
                    ),
                )
            return True


class ProactiveExecutionService:
    """Deterministic proactive cycle runner backed by durable workflow job deduplication."""

    def __init__(
        self,
        store: ProactiveJobStore,
        *,
        max_per_cycle: int = 5,
        cooldown_seconds: float = 900.0,
        scan_limit: int = 100,
    ) -> None:
        self._store = store
        self._max_per_cycle = max(1, max_per_cycle)
        self._scan_limit = max(1, scan_limit)
        # In-memory cache is strictly an optimization; Postgres idempotency_key is authoritative.
        self._cooldown_cache = ProactiveCooldownRegistry(
            cooldown_seconds=cooldown_seconds,
            max_per_cycle=self._max_per_cycle,
        )

    def run_cycle(self, *, now: datetime | None = None) -> ProactiveCycleResult:
        ts = now or datetime.now(UTC)
        snapshots = self._store.load_open_case_snapshots(limit=self._scan_limit)

        # A-04: Enrich recurring pattern counts per unique department in batch (deterministic)
        dept_patterns: dict[str, dict[tuple[str, str], int]] = {}
        for dept in {s.department_id for s in snapshots if s.department_id}:
            patterns = detect_recurring_patterns(department_id=dept)
            dept_patterns[dept] = {
                (p["category_id"], p["locality"]): int(p["frequency"]) for p in patterns
            }

        enriched: list[ProactiveCaseSnapshot] = []
        for s in snapshots:
            count = dept_patterns.get(s.department_id, {}).get((s.category_id, s.locality), 0)
            enriched.append(
                replace(s, recurring_pattern_count=max(s.recurring_pattern_count, count))
            )

        rank = {"CRITICAL": 0, "HIGH": 1, "UNKNOWN": 2, "MEDIUM": 2, "LOW": 3}
        eligible = [
            c
            for c in (evaluate_proactive_triggers(s) for s in enriched)
            if c.requires_ai_investigation
        ]
        snap_by_id = {s.grievance_id: s for s in enriched}
        eligible.sort(key=lambda c: (rank[c.risk_level], c.grievance_id))

        dispatched = 0
        deduplicated = 0
        alerts: list[dict[str, Any]] = []
        assessments: dict[str, dict[str, Any]] = {}
        for cand in eligible:
            if dispatched >= self._max_per_cycle:
                break
            inserted = self._store.enqueue_proactive_job(cand)
            if inserted:
                self._cooldown_cache.should_dispatch(cand, now=ts)
                dispatched += 1
                snap = snap_by_id.get(cand.grievance_id)
                sla_info = None
                if snap is not None:
                    a = assess_sla_risk(
                        department_id=snap.department_id,
                        category_id=snap.category_id,
                        remaining_hours=snap.remaining_hours,
                        sla_total_hours=snap.sla_total_hours,
                        case_age_hours=snap.case_age_hours,
                    )
                    sla_info = {
                        "risk_level": a.risk_level,
                        "historical_sample_count": a.historical_sample_count,
                        "historical_avg_resolution_days": a.historical_avg_resolution_days,
                        "historical_evidence_sufficient": a.historical_evidence_sufficient,
                        "evidence_limitations": a.evidence_limitations,
                        "unavailable_signals": list(snap.unavailable_signals),
                    }
                    assessments[cand.grievance_id] = sla_info
                alert = build_proactive_alert_event(cand)
                if sla_info is not None:
                    alert["sla_assessment"] = sla_info
                alerts.append(alert)
            else:
                deduplicated += 1
        next_cursor = getattr(self._store, "_last_cursor", None)
        return ProactiveCycleResult(
            scanned_count=len(snapshots),
            eligible_count=len(eligible),
            dispatched_count=dispatched,
            deduplicated_count=deduplicated,
            alerts=tuple(alerts),
            next_cursor=next_cursor,
            sla_assessments=assessments,
        )


def build_proactive_execution_service(
    settings: Settings | None = None,
) -> ProactiveExecutionService:
    cfg = settings or get_settings()
    return ProactiveExecutionService(
        store=PostgresProactiveJobStore(cfg),
        max_per_cycle=cfg.proactive_max_cases_per_cycle,
        cooldown_seconds=cfg.proactive_cooldown_seconds,
        scan_limit=cfg.proactive_scan_batch_size,
    )
