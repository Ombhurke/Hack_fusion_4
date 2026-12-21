"""Durable proactive monitoring & workflow job dispatch service (D1 Batch A, A01/A02).

Connects `proactive_monitoring.py` directly into the existing Postgres `app.workflow_jobs`
table via `idempotency_key` (`ON CONFLICT DO NOTHING`) so deduplication survives process
restarts, concurrent monitoring cycles, and multiple workers.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    ProactiveCooldownRegistry,
    ProactiveTriggerCandidate,
    build_proactive_alert_event,
    evaluate_proactive_triggers,
)

logger = logging.getLogger("loksuno.proactive_execution")
PROACTIVE_JOB_TYPE = "proactive_agent_investigation"


@dataclass(frozen=True)
class ProactiveCycleResult:
    scanned_count: int
    eligible_count: int
    dispatched_count: int
    deduplicated_count: int
    alerts: tuple[dict[str, Any], ...]


class ProactiveJobStore(Protocol):
    """Persistence contract for durable deduplicated proactive job dispatch."""

    def load_open_case_snapshots(self, *, limit: int) -> list[ProactiveCaseSnapshot]: ...

    def enqueue_proactive_job(self, candidate: ProactiveTriggerCandidate) -> bool:
        """Return True if newly queued, False if deduplicated (already exists)."""
        ...


class PostgresProactiveJobStore:
    """Postgres-backed durable store reusing existing `app.workflow_jobs` idempotency."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def load_open_case_snapshots(self, *, limit: int = 100) -> list[ProactiveCaseSnapshot]:
        snapshots: list[ProactiveCaseSnapshot] = []
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                """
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
                    EXTRACT(EPOCH FROM (now() - g.updated_at)) / 3600.0 AS hours_since_update,
                    EXTRACT(EPOCH FROM (now() - g.created_at)) / 3600.0 AS hours_age,
                    COALESCE(g.broad_locality, '')
                FROM app.grievances g
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                ORDER BY g.updated_at ASC
                LIMIT %s
                """,
                (max(1, min(limit, 500)),),
            ).fetchall()
        for r in rows:
            assigned_id = str(r[5]) if r[5] is not None else None
            age_h = float(r[10] or 0.0)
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
                    remaining_hours=float(r[8]) if r[8] is not None else None,
                    sla_total_hours=72.0 if r[8] is not None else None,
                    hours_since_last_update=float(r[9] or 0.0),
                    hours_unassigned=age_h if assigned_id is None else 0.0,
                    locality=str(r[11] or ""),
                )
            )
        return snapshots

    def enqueue_proactive_job(self, candidate: ProactiveTriggerCandidate) -> bool:
        """Atomically enqueue one workflow_jobs row keyed by candidate.dedup_key."""
        idem_key = f"proactive:{candidate.dedup_key}"
        try:
            g_uuid = uuid.UUID(candidate.grievance_id)
        except ValueError:
            return False
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                INSERT INTO app.workflow_jobs (
                    job_type, grievance_id, idempotency_key, status, attempt_count
                )
                VALUES (%s, %s::uuid, %s, 'PENDING', 0)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """,
                (PROACTIVE_JOB_TYPE, str(g_uuid), idem_key),
            ).fetchone()
            return row is not None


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
        rank = {"CRITICAL": 0, "HIGH": 1, "UNKNOWN": 2, "MEDIUM": 2, "LOW": 3}
        eligible = [
            c
            for c in (evaluate_proactive_triggers(s) for s in snapshots)
            if c.requires_ai_investigation
        ]
        eligible.sort(key=lambda c: (rank[c.risk_level], c.grievance_id))

        dispatched = 0
        deduplicated = 0
        alerts: list[dict[str, Any]] = []
        for cand in eligible:
            if dispatched >= self._max_per_cycle:
                break
            inserted = self._store.enqueue_proactive_job(cand)
            if inserted:
                self._cooldown_cache.should_dispatch(cand, now=ts)
                dispatched += 1
                alerts.append(build_proactive_alert_event(cand))
            else:
                deduplicated += 1
        return ProactiveCycleResult(
            scanned_count=len(snapshots),
            eligible_count=len(eligible),
            dispatched_count=dispatched,
            deduplicated_count=deduplicated,
            alerts=tuple(alerts),
        )


def build_proactive_execution_service(
    settings: Settings | None = None,
) -> ProactiveExecutionService:
    return ProactiveExecutionService(store=PostgresProactiveJobStore(settings or get_settings()))
