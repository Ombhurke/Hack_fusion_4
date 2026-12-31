"""Admin AI Activity / Execution Explorer & durable trace-share persistence.

Reuses existing PostgreSQL execution tables:
- app.workflow_runs / app.workflow_jobs
- app.department_ai_runs / app.department_ai_work_items
- app.execution_events
- app.ai_action_approvals
- app.execution_trace_shares (migration 20261224000600)

Never fabricates telemetry, hidden chain-of-thought, or unrecorded tool steps.
"""

from __future__ import annotations

import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import get_settings
from app.core.database import open_backend_service_transaction
from app.features.department_ai.admin_confidence import classification_confidence
from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.department_ai.dependencies import (
    get_department_operations_service,
)
from app.features.department_ai.operations_service import DepartmentOperationsService

logger = logging.getLogger("loksuno.execution_explorer")

explorer_router = APIRouter()

_REDACTED_KEYS = {
    "api_key",
    "secret",
    "password",
    "token",
    "authorization",
    "raw_prompt",
    "system_prompt",
    "chain_of_thought",
    "thought",
    "thinking",
    "reasoning_content",
    "email_body",
    "citizen_email",
    "citizen_phone",
    "phone",
    "address",
    "signed_url",
    "storage_path",
    "credential",
    "access_token",
    "refresh_token",
}


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        return "[truncated]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return sanitize_safe_summary(value, max_len=400)
    if isinstance(value, list):
        return [_sanitize_value(v, depth=depth + 1) for v in value[:20]]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in list(value.items())[:30]:
            lk = str(k).lower()
            if lk in _REDACTED_KEYS or any(
                s in lk for s in ("secret", "password", "token", "thought", "private_note")
            ):
                cleaned[str(k)] = "[redacted]"
            else:
                cleaned[str(k)] = _sanitize_value(v, depth=depth + 1)
        return cleaned
    return sanitize_safe_summary(str(value), max_len=240)


def _is_synthetic_marker(
    *,
    tracking_ref: str | None = None,
    workflow_name: str | None = None,
    safe_payload: dict[str, Any] | None = None,
) -> bool:
    if tracking_ref and ("SYNTH" in tracking_ref.upper() or "TEST-" in tracking_ref.upper()):
        return True
    if workflow_name and ("synth" in workflow_name.lower() or "test" in workflow_name.lower()):
        return True
    if isinstance(safe_payload, dict) and safe_payload.get("is_synthetic") is True:
        return True
    return False


def _connect_db() -> psycopg.Connection[Any]:
    settings = get_settings()
    dsn = settings.database_url or settings.supabase_migration_database_url
    if not dsn:
        raise HTTPException(
            status_code=503,
            detail="Execution Explorer database connection is unavailable.",
        )
    return psycopg.connect(dsn, connect_timeout=8)


def _apply_actor_context(conn: psycopg.Connection[Any], actor_user_id: UUID) -> None:
    conn.execute("SET LOCAL ROLE authenticated")
    conn.execute(
        "SELECT set_config('request.jwt.claim.sub', %s, true), "
        "set_config('request.jwt.claim.role', 'authenticated', true)",
        (str(actor_user_id),),
    )


def _apply_anon_context(conn: psycopg.Connection[Any]) -> None:
    # anon intentionally has no USAGE on schema app; execute the narrow SECURITY DEFINER
    # public trace RPC under authenticated with empty jwt.claim.sub so RLS blocks all direct table reads.
    conn.execute("SET LOCAL ROLE authenticated")
    conn.execute(
        "SELECT set_config('request.jwt.claim.sub', '', true), "
        "set_config('request.jwt.claim.role', 'anon', true)"
    )


def _require_platform_admin(
    actor: AuthenticatedCitizen,
    ops_svc: DepartmentOperationsService,
) -> None:
    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(
            status_code=403,
            detail="Platform administrator authority is required to access Execution Explorer.",
        )


def _classification_scores(
    actor_id: UUID, workflow_ids: list[str]
) -> tuple[dict[str, float | None], dict[str, float | None]]:
    """Batch read only classifications for the admin's already-authorized workflow page."""
    latest: dict[str, float | None] = {}
    by_event: dict[str, float | None] = {}
    if not workflow_ids:
        return latest, by_event
    # Like the operations dashboard, use the restricted worker for triage rows:
    # platform administrators don't have per-department staff assignments.
    try:
        with open_backend_service_transaction(actor_user_id=actor_id) as conn:
            rows = conn.execute(
                """
                SELECT e.workflow_run_id, e.event_id, tr.provider_name, tr.model_name,
                       tr.classification_status, tr.confidence
                FROM app.execution_events e
                LEFT JOIN app.grievance_triage_runs tr
                  ON tr.workflow_run_id = e.workflow_run_id AND tr.grievance_id = e.grievance_id
                 AND tr.id::text = e.safe_payload->>'triage_run_id'
                WHERE e.workflow_run_id = ANY(%s::uuid[]) AND e.actor_kind = 'agent'
                  AND e.event_type IN ('grievance.classification_validated',
                                       'grievance.classification_needs_review',
                                       'grievance.classification_failed')
                ORDER BY e.seq_id
                """,
                (workflow_ids,),
            ).fetchall()
    except (psycopg.Error, RuntimeError) as exc:
        logger.warning("Classification scores unavailable (%s)", type(exc).__name__)
        return latest, by_event
    for workflow_id, event_id, provider, model, status, value in rows:
        score = classification_confidence(provider, model, status, value)
        # A later unscored attempt also supersedes the previous summary.
        latest[str(workflow_id)] = score
        by_event[str(event_id)] = score
    return latest, by_event


class ExecutionListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    run_source: Literal["workflow_run", "department_ai_run"]
    execution_type: Literal["grievance", "standalone"]
    workflow_name: str
    run_kind: str
    status: str
    outcome: str
    department_id: str | None = None
    department_code: str | None = None
    department_name: str | None = None
    employee_id: str | None = None
    employee_name: str | None = None
    revision_number: int | None = None
    grievance_id: str | None = None
    tracking_ref: str | None = None
    is_sensitive: bool = False
    identity_hiding: bool = False
    is_synthetic: bool = False
    model_provider: str | None = None
    model_name: str | None = None
    classification_confidence: float | None = Field(default=None, ge=0, le=1)
    steps_used: int | None = None
    tool_calls_used: int | None = None
    duration_ms: int | None = None
    attempt_count: int = 0
    event_count: int = 0
    pending_approvals: int = 0
    error_code: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    child_runs_count: int = 0


class ExecutionListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ExecutionListItem] = Field(default_factory=list)
    total_count: int = 0
    grievance_runs_count: int = 0
    standalone_runs_count: int = 0
    limit: int = 25
    offset: int = 0


class ExecutionTimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq_id: int
    event_id: str
    event_type: str
    actor_kind: str
    actor_id: str
    correlation_id: str
    causation_id: str | None = None
    occurred_at: datetime
    duration_ms: int | None = None
    status: str | None = None
    is_retry: bool = False
    classification_confidence: float | None = Field(default=None, ge=0, le=1)
    safe_payload: dict[str, Any] = Field(default_factory=dict)


class ExecutionGraphNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal[
        "workflow",
        "agent",
        "tool",
        "approval",
        "job",
        "retry",
        "checkpoint",
        "field_task",
        "communication",
    ]
    label: str
    subtitle: str | None = None
    status: str
    actor_kind: str | None = None
    timestamp: datetime | None = None
    duration_ms: int | None = None
    detail: str | None = None


class ExecutionGraphEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    target: str
    label: str | None = None
    edge_kind: Literal["causal", "retry", "delegation", "approval"] = "causal"


class ExecutionApprovalSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_id: str
    action_type: str
    tool_name: str
    status: str
    rationale: str | None = None
    created_at: datetime
    decided_at: datetime | None = None


class ExecutionChildRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    run_kind: str
    department_code: str | None = None
    department_name: str | None = None
    employee_name: str | None = None
    revision_number: int | None = None
    status: str
    model_provider: str | None = None
    model_name: str | None = None
    steps_used: int = 0
    tool_calls_used: int = 0
    duration_ms: int | None = None
    error_code: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class ExecutionReportSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: str
    findings: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    proposed_actions: list[str] = Field(default_factory=list)
    executed_actions: list[str] = Field(default_factory=list)
    approvals_summary: list[str] = Field(default_factory=list)
    result: str
    elapsed_ms: int | None = None
    limitations: list[str] = Field(default_factory=list)


class ExecutionDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run: ExecutionListItem
    child_runs: list[ExecutionChildRunSummary] = Field(default_factory=list)
    timeline: list[ExecutionTimelineEvent] = Field(default_factory=list)
    graph_nodes: list[ExecutionGraphNode] = Field(default_factory=list)
    graph_edges: list[ExecutionGraphEdge] = Field(default_factory=list)
    approvals: list[ExecutionApprovalSummary] = Field(default_factory=list)
    field_tasks: list[dict[str, Any]] = Field(default_factory=list)
    memory_receipts: list[dict[str, Any]] = Field(default_factory=list)
    decision_summaries: list[dict[str, Any]] = Field(default_factory=list)
    policy_checks: list[dict[str, Any]] = Field(default_factory=list)
    missing_telemetry: list[str] = Field(default_factory=list)
    report: ExecutionReportSummary
    share_eligible: bool = False
    share_block_reason: str | None = None


def _derive_outcome(status_val: str | None) -> str:
    s = (status_val or "").upper()
    if s in {"COMPLETED", "SUCCEEDED", "DONE"}:
        return "completed"
    if s in {"FAILED", "DEAD_LETTER", "ERROR"}:
        return "failed"
    if s in {"CANCELLED"}:
        return "cancelled"
    if s in {"INTERRUPTED", "WAITING_FOR_INPUT", "WAITING_APPROVAL"}:
        return "waiting"
    if s in {"RUNNING", "LEASED"}:
        return "running"
    return "queued"


@explorer_router.get("/admin/ai/executions", response_model=ExecutionListResponse)
def list_executions(
    department_id: UUID | None = Query(default=None),
    employee_id: UUID | None = Query(default=None),
    grievance_ref: str | None = Query(default=None, max_length=64),
    execution_type: Literal["all", "grievance", "standalone"] = Query(default="all"),
    status_filter: str | None = Query(default=None, alias="status", max_length=40),
    outcome_filter: str | None = Query(default=None, alias="outcome", max_length=40),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> ExecutionListResponse:
    """Server-side paginated Execution Explorer list with true counts from persisted tables."""
    _require_platform_admin(actor, ops_svc)

    where: list[str] = ["1=1"]
    unified_params: list[Any] = []

    if execution_type == "grievance":
        where.append("grievance_id IS NOT NULL")
    elif execution_type == "standalone":
        where.append("grievance_id IS NULL")

    if department_id is not None:
        where.append("dept_id = %s")
        unified_params.append(str(department_id))

    if employee_id is not None:
        where.append("emp_id = %s")
        unified_params.append(str(employee_id))

    if grievance_ref and grievance_ref.strip():
        where.append("UPPER(COALESCE(tracking_ref,'')) LIKE %s")
        unified_params.append(f"%{grievance_ref.strip().upper()}%")

    if status_filter and status_filter.strip() and status_filter.lower() != "all":
        where.append("UPPER(eff_status) = %s")
        unified_params.append(status_filter.strip().upper())

    if outcome_filter and outcome_filter.strip() and outcome_filter.lower() != "all":
        of = outcome_filter.strip().lower()
        if of == "completed":
            where.append("UPPER(eff_status) IN ('COMPLETED','SUCCEEDED','DONE')")
        elif of == "failed":
            where.append("UPPER(eff_status) IN ('FAILED','DEAD_LETTER','ERROR')")
        elif of == "waiting":
            where.append(
                "UPPER(eff_status) IN ('INTERRUPTED','WAITING_FOR_INPUT','WAITING_APPROVAL','WAITING_HUMAN')"
            )
        elif of == "running":
            where.append("UPPER(eff_status) IN ('RUNNING','LEASED')")
        elif of == "queued":
            where.append("UPPER(eff_status) IN ('PENDING','QUEUED')")
        elif of == "cancelled":
            where.append("UPPER(eff_status) = 'CANCELLED'")

    if since is not None:
        where.append("created_at >= %s")
        unified_params.append(since)
    if until is not None:
        where.append("created_at <= %s")
        unified_params.append(until)

    if search and search.strip():
        like = f"%{search.strip()}%"
        where.append(
            "(run_id::text ILIKE %s OR COALESCE(dar_id::text,'') ILIKE %s OR workflow_name ILIKE %s OR "
            "COALESCE(tracking_ref,'') ILIKE %s OR COALESCE(department_name,'') ILIKE %s OR "
            "COALESCE(employee_name,'') ILIKE %s)"
        )
        unified_params.extend([like, like, like, like, like, like])

    where_sql = " AND ".join(where)

    unified_cte = """
        WITH unified_runs AS (
            SELECT
                wr.id AS run_id,
                'workflow_run'::text AS run_source,
                latest_dar.id AS dar_id,
                wr.workflow_name,
                COALESCE(latest_dar.status, wr.status) AS eff_status,
                wr.grievance_id,
                COALESCE(latest_dar.started_at, wr.started_at) AS started_at,
                COALESCE(latest_dar.completed_at, wr.completed_at) AS completed_at,
                wr.created_at,
                g.tracking_ref,
                CASE
                    WHEN wr.grievance_id IS NULL THEN false
                    ELSE COALESCE(g.is_sensitive, true)
                END AS is_sensitive,
                CASE
                    WHEN wr.grievance_id IS NULL THEN false
                    ELSE COALESCE(g.identity_hiding, true)
                END AS identity_hiding,
                d.id AS dept_id,
                d.source_department_id,
                d.department_name,
                da.id AS emp_id,
                da.employee_name,
                latest_dar.run_kind,
                latest_dar.published_revision_number,
                latest_dar.model_provider,
                latest_dar.model_name,
                latest_dar.steps_used,
                latest_dar.tool_calls_used,
                latest_dar.duration_ms,
                latest_dar.error_code AS error_code,
                COALESCE(latest_wi.attempt_count, 0) AS attempt_count,
                COALESCE(ev_counts.cnt, 0) AS event_count,
                COALESCE(dar_counts.cnt, 0) AS child_runs_count,
                COALESCE(ap_counts.cnt, 0) AS pending_approvals
            FROM app.workflow_runs wr
            LEFT JOIN LATERAL (
                SELECT gm.tracking_ref, gm.department_id, gm.is_sensitive, gm.identity_hiding
                FROM app.admin_get_grievance_trace_meta(
                    CASE WHEN wr.grievance_id IS NULL THEN ARRAY[]::uuid[] ELSE ARRAY[wr.grievance_id] END
                ) gm
                LIMIT 1
            ) g ON wr.grievance_id IS NOT NULL
            LEFT JOIN LATERAL (
                SELECT dar.*
                FROM app.department_ai_runs dar
                WHERE dar.workflow_run_id = wr.id
                ORDER BY dar.created_at DESC
                LIMIT 1
            ) latest_dar ON true
            LEFT JOIN app.departments d ON d.id = COALESCE(latest_dar.department_id, g.department_id)
            LEFT JOIN app.department_agents da ON da.id = latest_dar.department_agent_id
            LEFT JOIN LATERAL (
                SELECT wi.attempt_count
                FROM app.department_ai_work_items wi
                WHERE wi.workflow_run_id = wr.id
                ORDER BY wi.updated_at DESC
                LIMIT 1
            ) latest_wi ON true
            LEFT JOIN LATERAL (
                SELECT COUNT(*)::int AS cnt
                FROM app.department_ai_runs dar2
                WHERE dar2.workflow_run_id = wr.id
            ) dar_counts ON true
            LEFT JOIN LATERAL (
                SELECT COUNT(*)::int AS cnt
                FROM app.execution_events ee
                WHERE ee.workflow_run_id = wr.id
            ) ev_counts ON true
            LEFT JOIN LATERAL (
                SELECT COUNT(*)::int AS cnt
                FROM app.ai_action_approvals ap
                WHERE wr.grievance_id IS NOT NULL
                  AND ap.grievance_id = wr.grievance_id
                  AND ap.status = 'PENDING'
            ) ap_counts ON true

            UNION ALL

            SELECT
                dar.id AS run_id,
                'department_ai_run'::text AS run_source,
                dar.id AS dar_id,
                dar.run_kind AS workflow_name,
                dar.status AS eff_status,
                NULL::uuid AS grievance_id,
                dar.started_at,
                dar.completed_at,
                dar.created_at,
                NULL::text AS tracking_ref,
                false AS is_sensitive,
                false AS identity_hiding,
                d.id AS dept_id,
                d.source_department_id,
                d.department_name,
                da.id AS emp_id,
                da.employee_name,
                dar.run_kind,
                dar.published_revision_number,
                dar.model_provider,
                dar.model_name,
                dar.steps_used,
                dar.tool_calls_used,
                dar.duration_ms,
                dar.error_code,
                1 AS attempt_count,
                0 AS event_count,
                1 AS child_runs_count,
                0 AS pending_approvals
            FROM app.department_ai_runs dar
            LEFT JOIN app.departments d ON d.id = dar.department_id
            LEFT JOIN app.department_agents da ON da.id = dar.department_agent_id
            WHERE dar.workflow_run_id IS NULL
        )
    """

    try:
        with _connect_db() as conn:
            with conn.cursor() as cur:
                _apply_actor_context(conn, actor.user_id)
                cur.execute(
                    f"""
                    {unified_cte}
                    SELECT COUNT(*)::int,
                           COUNT(*) FILTER (WHERE grievance_id IS NOT NULL)::int,
                           COUNT(*) FILTER (WHERE grievance_id IS NULL)::int
                    FROM unified_runs
                    WHERE {where_sql}
                    """,
                    unified_params,
                )
                total_count, grievance_count, standalone_count = cur.fetchone()

                cur.execute(
                    f"""
                    {unified_cte}
                    SELECT
                        run_id, run_source, workflow_name, eff_status, grievance_id,
                        started_at, completed_at, created_at, tracking_ref,
                        is_sensitive, identity_hiding, dept_id, source_department_id,
                        department_name, emp_id, employee_name, run_kind,
                        published_revision_number, model_provider, model_name,
                        steps_used, tool_calls_used, duration_ms, error_code,
                        attempt_count, event_count, child_runs_count, pending_approvals
                    FROM unified_runs
                    WHERE {where_sql}
                    ORDER BY created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    [*unified_params, limit, offset],
                )
                rows = cur.fetchall()
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Execution explorer list failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Unable to query execution history from the database.",
        ) from exc

    latest_scores, _ = _classification_scores(
        actor.user_id, [str(r[0]) for r in rows if r[1] == "workflow_run" and r[4] is not None]
    )
    items: list[ExecutionListItem] = []
    for r in rows:
        eff_status = str(r[3] or "QUEUED")
        exec_type: Literal["grievance", "standalone"] = (
            "grievance" if r[4] is not None else "standalone"
        )
        items.append(
            ExecutionListItem(
                run_id=str(r[0]),
                run_source="department_ai_run" if r[1] == "department_ai_run" else "workflow_run",
                execution_type=exec_type,
                workflow_name=str(r[2]),
                run_kind=str(r[16] or r[2]),
                status=eff_status,
                outcome=_derive_outcome(eff_status),
                department_id=str(r[11]) if r[11] else None,
                department_code=str(r[12]) if r[12] else None,
                department_name=str(r[13]) if r[13] else None,
                employee_id=str(r[14]) if r[14] else None,
                employee_name=str(r[15]) if r[15] else None,
                revision_number=int(r[17]) if r[17] is not None else None,
                grievance_id=str(r[4]) if r[4] else None,
                tracking_ref=str(r[8]) if r[8] else None,
                is_sensitive=bool(r[9]),
                identity_hiding=bool(r[10]),
                is_synthetic=_is_synthetic_marker(tracking_ref=r[8], workflow_name=r[2]),
                model_provider=str(r[18]) if r[18] else None,
                model_name=str(r[19]) if r[19] else None,
                classification_confidence=latest_scores.get(str(r[0])),
                steps_used=int(r[20]) if r[20] is not None else None,
                tool_calls_used=int(r[21]) if r[21] is not None else None,
                duration_ms=int(r[22]) if r[22] is not None else None,
                error_code=str(r[23]) if r[23] else None,
                started_at=r[5],
                completed_at=r[6],
                created_at=r[7],
                attempt_count=int(r[24] or 0),
                event_count=int(r[25] or 0),
                child_runs_count=int(r[26] or 0),
                pending_approvals=int(r[27] or 0),
            )
        )

    return ExecutionListResponse(
        items=items,
        total_count=int(total_count or 0),
        grievance_runs_count=int(grievance_count or 0),
        standalone_runs_count=int(standalone_count or 0),
        limit=limit,
        offset=offset,
    )


@explorer_router.get("/admin/ai/executions/{run_id}", response_model=ExecutionDetailResponse)
def get_execution_detail(
    run_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> ExecutionDetailResponse:
    """Detailed observed execution trace, causal graph, explainability, and redacted report."""
    _require_platform_admin(actor, ops_svc)

    try:
        with _connect_db() as conn:
            with conn.cursor() as cur:
                _apply_actor_context(conn, actor.user_id)

                # Resolve either workflow_run.id or department_ai_run.id
                cur.execute("SELECT id FROM app.workflow_runs WHERE id = %s", (str(run_id),))
                wr_row = cur.fetchone()
                resolved_wr_id: str | None = str(wr_row[0]) if wr_row else None
                if resolved_wr_id is None:
                    cur.execute(
                        "SELECT workflow_run_id FROM app.department_ai_runs WHERE id = %s",
                        (str(run_id),),
                    )
                    dar_row = cur.fetchone()
                    if dar_row:
                        resolved_wr_id = str(dar_row[0])
                if resolved_wr_id is None:
                    raise HTTPException(status_code=404, detail="Execution run not found.")

                cur.execute(
                    """
                    SELECT
                        wr.id, wr.workflow_name, wr.status, wr.grievance_id,
                        wr.started_at, wr.completed_at, wr.created_at,
                        g.tracking_ref, g.is_sensitive, g.identity_hiding,
                        d.id, d.source_department_id, d.department_name
                    FROM app.workflow_runs wr
                    LEFT JOIN LATERAL (
                        SELECT gm.tracking_ref, gm.department_id, gm.is_sensitive, gm.identity_hiding
                        FROM app.admin_get_grievance_trace_meta(
                            CASE WHEN wr.grievance_id IS NULL THEN ARRAY[]::uuid[] ELSE ARRAY[wr.grievance_id] END
                        ) gm
                        LIMIT 1
                    ) g ON wr.grievance_id IS NOT NULL
                    LEFT JOIN app.departments d ON d.id = g.department_id
                    WHERE wr.id = %s
                    """,
                    (resolved_wr_id,),
                )
                wr = cur.fetchone()
                if wr is None:
                    raise HTTPException(status_code=404, detail="Execution run not found.")

                cur.execute(
                    """
                    SELECT
                        dar.id, dar.run_kind, d.source_department_id, d.department_name,
                        da.employee_name, dar.published_revision_number, dar.status,
                        dar.model_provider, dar.model_name, dar.steps_used, dar.tool_calls_used,
                        dar.duration_ms, dar.error_code, dar.started_at, dar.completed_at,
                        dar.department_id, dar.department_agent_id, dar.tool_summary
                    FROM app.department_ai_runs dar
                    LEFT JOIN app.departments d ON d.id = dar.department_id
                    LEFT JOIN app.department_agents da ON da.id = dar.department_agent_id
                    WHERE dar.workflow_run_id = %s
                    ORDER BY dar.created_at ASC
                    """,
                    (resolved_wr_id,),
                )
                child_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT id, 'work_item_execution'::text AS job_type, status,
                           attempt_count, NULL::text AS last_error_code, updated_at,
                           result_summary, employee_run_id, pinned_revision_id
                    FROM app.department_ai_work_items
                    WHERE workflow_run_id = %s
                    ORDER BY created_at ASC
                    """,
                    (resolved_wr_id,),
                )
                job_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT seq_id, event_id, event_type, actor_kind, actor_id,
                           correlation_id, causation_id, safe_payload, occurred_at
                    FROM app.execution_events
                    WHERE workflow_run_id = %s
                    ORDER BY seq_id ASC
                    LIMIT 300
                    """,
                    (resolved_wr_id,),
                )
                event_rows = cur.fetchall()

                approvals: list[ExecutionApprovalSummary] = []
                field_tasks_out: list[dict[str, Any]] = []
                if wr[3] is not None:
                    cur.execute(
                        """
                        SELECT id, action_type, tool_name, status, rationale, created_at, decided_at
                        FROM app.ai_action_approvals
                        WHERE grievance_id = %s
                        ORDER BY created_at ASC
                        """,
                        (str(wr[3]),),
                    )
                    for ap in cur.fetchall():
                        approvals.append(
                            ExecutionApprovalSummary(
                                approval_id=str(ap[0]),
                                action_type=str(ap[1]),
                                tool_name=str(ap[2]),
                                status=str(ap[3]),
                                rationale=sanitize_safe_summary(ap[4], max_len=240)
                                if ap[4]
                                else None,
                                created_at=ap[5],
                                decided_at=ap[6],
                            )
                        )
                    # Optional Phase 2-5 fieldwork lifecycle records (fail-safe if absent)
                    try:
                        with conn.transaction():
                            cur.execute(
                                """
                                SELECT id, workflow_state, priority, action_required,
                                       owner_role, needs_recipient_review, continuation_job_id,
                                       created_at, completed_at
                                FROM app.field_work_tasks
                                WHERE grievance_id = %s
                                ORDER BY created_at ASC
                                """,
                                (str(wr[3]),),
                            )
                            ft_rows = cur.fetchall()
                            ft_ids = [str(ft[0]) for ft in ft_rows]
                            comms_by_ft: dict[str, list[dict[str, Any]]] = {}
                            if ft_ids:
                                cur.execute(
                                    """
                                    SELECT id, field_work_task_id, direction, delivery_status,
                                           interpretation, quarantine_reason, contact_sheet,
                                           contact_row_number, created_at, sent_at
                                    FROM app.field_work_communications
                                    WHERE field_work_task_id = ANY(%s::uuid[])
                                    ORDER BY created_at ASC
                                    """,
                                    (ft_ids,),
                                )
                                for fc in cur.fetchall():
                                    comms_by_ft.setdefault(str(fc[1]), []).append(
                                        {
                                            "id": str(fc[0]),
                                            "direction": str(fc[2]),
                                            "delivery_status": str(fc[3]),
                                            "interpretation": fc[4],
                                            "quarantine_reason": fc[5],
                                            "contact_provenance": (
                                                f"{fc[6]} row {fc[7]}"
                                                if fc[6] and fc[7] is not None
                                                else None
                                            ),
                                            "created_at": fc[8].isoformat() if fc[8] else None,
                                            "sent_at": fc[9].isoformat() if fc[9] else None,
                                        }
                                    )
                            for ft in ft_rows:
                                ft_id = str(ft[0])
                                field_tasks_out.append(
                                    {
                                        "id": ft_id,
                                        "workflow_state": str(ft[1]),
                                        "priority": str(ft[2]),
                                        "action_required": sanitize_safe_summary(
                                            str(ft[3] or ""), max_len=200
                                        ),
                                        "owner_role": str(ft[4]),
                                        "needs_recipient_review": bool(ft[5]),
                                        "continuation_job_id": str(ft[6]) if ft[6] else None,
                                        "created_at": ft[7].isoformat() if ft[7] else None,
                                        "completed_at": ft[8].isoformat() if ft[8] else None,
                                        "communications": comms_by_ft.get(ft_id, []),
                                    }
                                )
                    except (
                        psycopg.errors.UndefinedTable,
                        psycopg.errors.InsufficientPrivilege,
                    ):
                        field_tasks_out = []
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Execution detail fetch failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Unable to load execution detail from the database.",
        ) from exc

    # Fail closed: if a run references a grievance whose safety flags could not be
    # verified, treat it as restricted/unshareable rather than defaulting to False.
    flags_unknown = wr[3] is not None and (wr[8] is None or wr[9] is None)
    is_sensitive = bool(wr[8]) if wr[8] is not None else flags_unknown
    identity_hiding = bool(wr[9]) if wr[9] is not None else flags_unknown
    latest_child = child_rows[-1] if child_rows else None
    eff_status = str(latest_child[6] if latest_child else wr[2] or "QUEUED")
    is_synth = _is_synthetic_marker(tracking_ref=wr[7], workflow_name=wr[1])
    latest_scores, event_scores = _classification_scores(
        actor.user_id, [resolved_wr_id] if wr[3] is not None else []
    )

    run_item = ExecutionListItem(
        run_id=resolved_wr_id,
        run_source="workflow_run",
        execution_type="grievance" if wr[3] is not None else "standalone",
        workflow_name=str(wr[1]),
        run_kind=str(latest_child[1] if latest_child else wr[1]),
        status=eff_status,
        outcome=_derive_outcome(eff_status),
        department_id=str(latest_child[15] if latest_child else wr[10])
        if (latest_child or wr[10])
        else None,
        department_code=str(latest_child[2] if latest_child else wr[11])
        if ((latest_child and latest_child[2]) or wr[11])
        else None,
        department_name=str(latest_child[3] if latest_child else wr[12])
        if ((latest_child and latest_child[3]) or wr[12])
        else None,
        employee_id=str(latest_child[16]) if latest_child and latest_child[16] else None,
        employee_name=str(latest_child[4]) if latest_child and latest_child[4] else None,
        revision_number=int(latest_child[5])
        if latest_child and latest_child[5] is not None
        else None,
        grievance_id=str(wr[3]) if wr[3] else None,
        tracking_ref=str(wr[7]) if wr[7] else None,
        is_sensitive=is_sensitive,
        identity_hiding=identity_hiding,
        is_synthetic=is_synth,
        model_provider=str(latest_child[7]) if latest_child and latest_child[7] else None,
        model_name=str(latest_child[8]) if latest_child and latest_child[8] else None,
        classification_confidence=latest_scores.get(resolved_wr_id),
        steps_used=int(latest_child[9]) if latest_child else None,
        tool_calls_used=int(latest_child[10]) if latest_child else None,
        duration_ms=int(latest_child[11])
        if latest_child and latest_child[11] is not None
        else None,
        attempt_count=sum(int(j[3] or 0) for j in job_rows),
        event_count=len(event_rows),
        pending_approvals=sum(1 for a in approvals if a.status.upper() == "PENDING"),
        error_code=str(latest_child[12]) if latest_child and latest_child[12] else None,
        started_at=(latest_child[13] if latest_child else None) or wr[4],
        completed_at=(latest_child[14] if latest_child else None) or wr[5],
        created_at=wr[6],
        child_runs_count=len(child_rows),
    )

    child_runs = [
        ExecutionChildRunSummary(
            run_id=str(c[0]),
            run_kind=str(c[1]),
            department_code=str(c[2]) if c[2] else None,
            department_name=str(c[3]) if c[3] else None,
            employee_name=str(c[4]) if c[4] else None,
            revision_number=int(c[5]) if c[5] is not None else None,
            status=str(c[6]),
            model_provider=str(c[7]) if c[7] else None,
            model_name=str(c[8]) if c[8] else None,
            steps_used=int(c[9] or 0),
            tool_calls_used=int(c[10] or 0),
            duration_ms=int(c[11]) if c[11] is not None else None,
            error_code=str(c[12]) if c[12] else None,
            started_at=c[13],
            completed_at=c[14],
        )
        for c in child_rows
    ]

    # Build chronological timeline + observed graph (NO fabricated edges or nodes)
    timeline: list[ExecutionTimelineEvent] = []
    graph_nodes: list[ExecutionGraphNode] = []
    graph_edges: list[ExecutionGraphEdge] = []
    decision_summaries: list[dict[str, Any]] = []
    policy_checks: list[dict[str, Any]] = []
    findings: list[str] = []
    evidence_refs: list[str] = []
    proposed_actions: list[str] = []
    executed_actions: list[str] = []
    missing_telemetry: list[str] = []

    root_node_id = f"wr:{resolved_wr_id}"
    graph_nodes.append(
        ExecutionGraphNode(
            id=root_node_id,
            kind="workflow",
            label=str(wr[1]).replace("_", " "),
            subtitle=run_item.tracking_ref or "Standalone run",
            status=str(wr[2] or "QUEUED"),
            actor_kind="system",
            timestamp=wr[4] or wr[6],
        )
    )

    for j in job_rows:
        jid = f"job:{j[0]}"
        attempts = int(j[3] or 0)
        graph_nodes.append(
            ExecutionGraphNode(
                id=jid,
                kind="retry" if attempts > 1 else "job",
                label=str(j[1]).replace("_", " "),
                subtitle=f"Attempt {attempts}" if attempts else "Queued job",
                status=str(j[2]),
                actor_kind="system",
                timestamp=j[5],
                detail=str(j[4]) if j[4] else None,
            )
        )
        graph_edges.append(
            ExecutionGraphEdge(
                source=root_node_id,
                target=jid,
                label=f"retry x{attempts}" if attempts > 1 else "enqueued",
                edge_kind="retry" if attempts > 1 else "causal",
            )
        )

    for c in child_rows:
        cid = f"dar:{c[0]}"
        graph_nodes.append(
            ExecutionGraphNode(
                id=cid,
                kind="agent",
                label=str(c[4] or c[1]),
                subtitle=f"{c[2] or ''} · v{c[5]}" if c[5] is not None else str(c[2] or ""),
                status=str(c[6]),
                actor_kind="agent",
                timestamp=c[13],
                duration_ms=int(c[11]) if c[11] is not None else None,
                detail=f"{c[7]}/{c[8]}" if c[7] and c[8] else None,
            )
        )
        graph_edges.append(
            ExecutionGraphEdge(
                source=root_node_id,
                target=cid,
                label=str(c[1]).replace("_", " "),
                edge_kind="delegation",
            )
        )
        if isinstance(c[17], list):
            for idx, entry in enumerate(c[17][:25]):
                if isinstance(entry, dict):
                    t_name = str(entry.get("tool_name") or entry.get("name") or f"tool_{idx + 1}")
                    t_status = str(entry.get("status") or entry.get("outcome") or "recorded")
                    tid = f"tool:{c[0]}:{idx}"
                    graph_nodes.append(
                        ExecutionGraphNode(
                            id=tid,
                            kind="tool",
                            label=t_name,
                            subtitle=str(entry.get("permission_mode") or "authorized"),
                            status=t_status,
                            actor_kind="agent",
                            duration_ms=int(entry["duration_ms"])
                            if isinstance(entry.get("duration_ms"), (int, float))
                            else None,
                            detail=sanitize_safe_summary(
                                str(entry.get("safe_summary") or entry.get("summary") or ""),
                                max_len=160,
                            )
                            or None,
                        )
                    )
                    graph_edges.append(
                        ExecutionGraphEdge(
                            source=cid, target=tid, label="invoked", edge_kind="causal"
                        )
                    )

    seen_event_types: dict[str, int] = {}
    event_id_to_node: dict[str, str] = {}
    for ev in event_rows:
        seq_id, ev_id, ev_type, actor_kind, actor_id, corr_id, caus_id, raw_payload, occ = ev
        payload_dict = _sanitize_value(raw_payload) if isinstance(raw_payload, dict) else {}
        if not isinstance(payload_dict, dict):
            payload_dict = {}
        ev_type_s = str(ev_type)
        seen_event_types[ev_type_s] = seen_event_types.get(ev_type_s, 0) + 1
        is_retry = "retry" in ev_type_s.lower() or (
            isinstance(payload_dict.get("attempt"), int) and payload_dict["attempt"] > 1
        )
        ev_dur = (
            int(payload_dict["duration_ms"])
            if isinstance(payload_dict.get("duration_ms"), (int, float))
            else None
        )
        ev_status = str(payload_dict.get("status") or payload_dict.get("outcome") or "") or None
        timeline.append(
            ExecutionTimelineEvent(
                seq_id=int(seq_id),
                event_id=str(ev_id),
                event_type=ev_type_s,
                actor_kind=str(actor_kind),
                actor_id=str(actor_id),
                correlation_id=str(corr_id),
                causation_id=str(caus_id) if caus_id else None,
                occurred_at=occ,
                duration_ms=ev_dur,
                status=ev_status,
                is_retry=is_retry,
                classification_confidence=event_scores.get(str(ev_id)),
                safe_payload=payload_dict,
            )
        )
        event_id_to_node[str(ev_id)] = root_node_id
        summary_text = (
            payload_dict.get("safe_summary")
            or payload_dict.get("summary")
            or payload_dict.get("rationale")
        )
        if summary_text and isinstance(summary_text, str):
            decision_summaries.append(
                {
                    "event_type": ev_type_s,
                    "occurred_at": occ.isoformat() if occ else None,
                    "actor_kind": str(actor_kind),
                    "summary": summary_text,
                }
            )
            if len(findings) < 8:
                findings.append(summary_text)
        if any(
            k in ev_type_s.lower()
            for k in ("policy", "permission", "guard", "approval", "sensitive")
        ):
            policy_checks.append(
                {
                    "event_type": ev_type_s,
                    "status": ev_status or "recorded",
                    "detail": sanitize_safe_summary(str(summary_text or ev_type_s), max_len=200),
                }
            )
        if "propos" in ev_type_s.lower():
            proposed_actions.append(f"{ev_type_s}: {summary_text or ev_status or 'staged'}")
        elif "executed" in ev_type_s.lower() or "completed" in ev_type_s.lower():
            executed_actions.append(f"{ev_type_s}: {summary_text or ev_status or 'done'}")
        ref_val = payload_dict.get("source_ref") or payload_dict.get("citation")
        if ref_val and isinstance(ref_val, str) and ref_val not in evidence_refs:
            evidence_refs.append(ref_val)
        # Render observed tool nodes directly from persisted tool.* events when no child tool_summary node exists.
        if ev_type_s.startswith("tool.") and not any(
            n.kind == "tool" and n.label == ev_type_s[5:] for n in graph_nodes
        ):
            tid = f"evtool:{ev_id}"
            graph_nodes.append(
                ExecutionGraphNode(
                    id=tid,
                    kind="approval" if ev_type_s == "tool.assignment.propose" else "tool",
                    label=ev_type_s[5:],
                    subtitle=str(payload_dict.get("permission_mode") or "authorized"),
                    status=ev_status or "succeeded",
                    actor_kind=str(actor_kind),
                    timestamp=occ,
                    duration_ms=ev_dur,
                    detail=sanitize_safe_summary(str(summary_text or ""), max_len=160) or None,
                )
            )
            parent_nid = f"dar:{child_rows[-1][0]}" if child_rows else root_node_id
            graph_edges.append(
                ExecutionGraphEdge(
                    source=parent_nid,
                    target=tid,
                    label="approval gate" if ev_type_s == "tool.assignment.propose" else "invoked",
                    edge_kind="approval" if ev_type_s == "tool.assignment.propose" else "causal",
                )
            )

    for ap in approvals:
        aid = f"ap:{ap.approval_id}"
        graph_nodes.append(
            ExecutionGraphNode(
                id=aid,
                kind="approval",
                label=f"Approval: {ap.tool_name}",
                subtitle=ap.action_type,
                status=ap.status,
                actor_kind="officer",
                timestamp=ap.decided_at or ap.created_at,
                detail=ap.rationale,
            )
        )
        target_parent = f"dar:{child_rows[-1][0]}" if child_rows else root_node_id
        graph_edges.append(
            ExecutionGraphEdge(
                source=target_parent,
                target=aid,
                label="approval gate",
                edge_kind="approval",
            )
        )

    for ft in field_tasks_out:
        ft_nid = f"ft:{ft['id']}"
        ft_created = datetime.fromisoformat(ft["created_at"]) if ft.get("created_at") else None
        graph_nodes.append(
            ExecutionGraphNode(
                id=ft_nid,
                kind="field_task",
                label=f"Field task ({ft['owner_role']})",
                subtitle=ft["workflow_state"],
                status=ft["workflow_state"],
                actor_kind="human",
                timestamp=ft_created,
                detail=ft["action_required"],
            )
        )
        target_parent = f"dar:{child_rows[-1][0]}" if child_rows else root_node_id
        graph_edges.append(
            ExecutionGraphEdge(
                source=target_parent,
                target=ft_nid,
                label="human/field handoff",
                edge_kind="delegation",
            )
        )
        for comm in ft.get("communications", []):
            cid_n = f"fc:{comm['id']}"
            c_ts = datetime.fromisoformat(comm["created_at"]) if comm.get("created_at") else None
            graph_nodes.append(
                ExecutionGraphNode(
                    id=cid_n,
                    kind="communication",
                    label=f"{comm['direction']}: {comm['delivery_status']}",
                    subtitle=comm.get("interpretation") or comm.get("contact_provenance"),
                    status=comm["delivery_status"],
                    actor_kind="external" if comm["direction"] != "outbound" else "officer",
                    timestamp=c_ts,
                    detail=comm.get("quarantine_reason"),
                )
            )
            graph_edges.append(
                ExecutionGraphEdge(
                    source=ft_nid,
                    target=cid_n,
                    label=comm["direction"],
                    edge_kind="causal",
                )
            )

    if not event_rows:
        missing_telemetry.append("No persisted execution_events recorded for this workflow run.")
    if not child_rows:
        missing_telemetry.append("No department_ai_runs execution record attached yet.")
    if child_rows and not any(c[17] for c in child_rows):
        missing_telemetry.append(
            "Tool invocation summary receipts were not persisted on the AI run."
        )
    if not decision_summaries:
        missing_telemetry.append(
            "No structured decision rationale summaries found in safe_payload."
        )

    elapsed_ms = run_item.duration_ms
    if elapsed_ms is None and run_item.started_at and run_item.completed_at:
        elapsed_ms = max(
            0, int((run_item.completed_at - run_item.started_at).total_seconds() * 1000)
        )

    limitations = list(missing_telemetry)
    if is_synth:
        limitations.append(
            "Synthetic test trace generated for controlled verification; not a real citizen grievance."
        )
    if is_sensitive or identity_hiding:
        limitations.append(
            "Restricted/sensitive case: public trace publication is permanently blocked."
        )

    share_eligible = not is_sensitive and not identity_hiding and len(event_rows) > 0
    share_block_reason: str | None = None
    if is_sensitive or identity_hiding:
        share_block_reason = "Sensitive or identity-hiding runs cannot be publicly shared."
    elif len(event_rows) == 0:
        share_block_reason = "No persisted execution events available to project publicly."

    for j in job_rows:
        if len(j) > 6 and j[6] and str(j[6]).strip():
            # Project persisted observable work-item findings with exact run/revision provenance.
            wi_id_s = str(j[0])
            emp_run_id_s = str(j[7]) if len(j) > 7 and j[7] else None
            matched_child = next((c for c in child_rows if str(c[0]) == emp_run_id_s), None)
            rev_label = (
                f"v{matched_child[5]}" if matched_child and matched_child[5] is not None else "n/a"
            )
            prov = (
                f"[Work item {wi_id_s[:8]} · Run {(emp_run_id_s or 'n/a')[:8]} · Rev {rev_label}]"
            )
            raw_brief = sanitize_safe_summary(str(j[6]), max_len=900)
            if raw_brief:
                findings.append(f"{prov} {raw_brief}")

    report = ExecutionReportSummary(
        objective=(
            f"Workflow {wr[1]} for grievance {wr[7]}"
            if wr[7]
            else f"Standalone workflow execution: {wr[1]}"
        ),
        findings=findings or ["No textual findings were persisted in execution event summaries."],
        evidence_refs=evidence_refs,
        proposed_actions=proposed_actions
        + [f"Approval ({a.status}): {a.tool_name}" for a in approvals if a.status == "PENDING"],
        executed_actions=executed_actions,
        approvals_summary=[f"{a.tool_name} — {a.status}" for a in approvals],
        result=f"Status: {eff_status} ({run_item.outcome})",
        elapsed_ms=elapsed_ms,
        limitations=limitations,
    )

    memory_receipts_out: list[dict[str, Any]] = []
    try:
        from app.features.department_ai.scoped_memory_service import ScopedDepartmentMemoryService

        mem_svc = ScopedDepartmentMemoryService(get_settings())
        by_run = mem_svc.list_receipts(run_id=run_id, limit=20)
        if not by_run and run_item.grievance_id:
            try:
                by_run = mem_svc.list_receipts(grievance_id=UUID(str(run_item.grievance_id)), limit=20)
            except Exception:
                by_run = []
        memory_receipts_out = by_run
    except Exception:
        memory_receipts_out = []

    return ExecutionDetailResponse(
        run=run_item,
        child_runs=child_runs,
        timeline=timeline,
        graph_nodes=graph_nodes,
        graph_edges=graph_edges,
        approvals=approvals,
        field_tasks=field_tasks_out,
        memory_receipts=memory_receipts_out,
        decision_summaries=decision_summaries,
        policy_checks=policy_checks,
        missing_telemetry=missing_telemetry,
        report=report,
        share_eligible=share_eligible,
        share_block_reason=share_block_reason,
    )


# ---------------------------------------------------------------------------
# Durable Trace Share Helpers (used by agent_ops_routes.py)
# ---------------------------------------------------------------------------


def save_trace_share_durable(
    *,
    share_token: str,
    run_id: UUID | None,
    work_item_id: UUID | None,
    grievance_id: UUID | None,
    title: str,
    department_code: str | None,
    department_name: str | None,
    status: str | None,
    events: list[dict[str, Any]],
    omitted_restricted_count: int,
    is_synthetic: bool,
    published_by: UUID,
    expires_at: datetime,
) -> bool:
    """Persist a sanitized trace share to app.execution_trace_shares. Returns False if table unavailable."""
    settings = get_settings()
    dsn = settings.database_url or settings.supabase_migration_database_url
    if not dsn:
        return False
    try:
        with psycopg.connect(dsn, connect_timeout=6) as conn:
            _apply_actor_context(conn, published_by)
            conn.execute(
                """
                INSERT INTO app.execution_trace_shares (
                    share_token, run_id, work_item_id, grievance_id,
                    title, department_code, department_name, status,
                    events_json, omitted_restricted_count, is_synthetic,
                    published_by, expires_at
                )
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)
                """,
                (
                    share_token,
                    str(run_id) if run_id else None,
                    str(work_item_id) if work_item_id else None,
                    str(grievance_id) if grievance_id else None,
                    title,
                    department_code,
                    department_name,
                    status,
                    json.dumps(events, default=str),
                    omitted_restricted_count,
                    is_synthetic,
                    str(published_by),
                    expires_at,
                ),
            )
            conn.commit()
        return True
    except (
        psycopg.errors.UndefinedTable,
        psycopg.errors.UndefinedFunction,
        psycopg.errors.InsufficientPrivilege,
        psycopg.errors.ForeignKeyViolation,
        psycopg.OperationalError,
    ):
        return False


def list_trace_shares_durable(actor_user_id: UUID) -> list[dict[str, Any]] | None:
    settings = get_settings()
    dsn = settings.database_url or settings.supabase_migration_database_url
    if not dsn:
        return None
    try:
        now = datetime.now(UTC)
        with psycopg.connect(dsn, connect_timeout=6) as conn:
            _apply_actor_context(conn, actor_user_id)
            cur = conn.execute(
                """
                SELECT share_token, title, department_name, published_at, expires_at,
                       revoked_at, events_json, omitted_restricted_count, is_synthetic
                FROM app.execution_trace_shares
                ORDER BY published_at DESC
                LIMIT 100
                """
            )
            rows = cur.fetchall()
        out = []
        for r in rows:
            ev_list = r[6] if isinstance(r[6], list) else []
            out.append(
                {
                    "share_token": r[0],
                    "viewer_path": f"/trace/{r[0]}",
                    "title": r[1],
                    "department_name": r[2],
                    "published_at": r[3].isoformat() if r[3] else None,
                    "expires_at": r[4].isoformat() if r[4] else None,
                    "revoked": r[5] is not None,
                    "expired": bool(r[4] and now >= r[4]),
                    "included_events": len(ev_list),
                    "omitted_restricted_count": int(r[7] or 0),
                    "is_synthetic": bool(r[8]),
                }
            )
        return out
    except (
        psycopg.errors.UndefinedTable,
        psycopg.errors.InsufficientPrivilege,
        psycopg.OperationalError,
    ):
        return None


def revoke_trace_share_durable(actor_user_id: UUID, share_token: str) -> bool | None:
    settings = get_settings()
    dsn = settings.database_url or settings.supabase_migration_database_url
    if not dsn:
        return None
    try:
        with psycopg.connect(dsn, connect_timeout=6) as conn:
            _apply_actor_context(conn, actor_user_id)
            cur = conn.execute(
                """
                UPDATE app.execution_trace_shares
                SET revoked_at = COALESCE(revoked_at, now()),
                    revoked_by = COALESCE(revoked_by, %s)
                WHERE share_token = %s
                RETURNING share_token
                """,
                (str(actor_user_id), share_token),
            )
            found = cur.fetchone() is not None
            conn.commit()
        return found
    except (
        psycopg.errors.UndefinedTable,
        psycopg.errors.InsufficientPrivilege,
        psycopg.OperationalError,
    ):
        return None


def fetch_public_trace_share_durable(share_token: str) -> dict[str, Any] | None:
    settings = get_settings()
    dsn = settings.database_url or settings.supabase_migration_database_url
    if not dsn:
        return None
    try:
        with psycopg.connect(dsn, connect_timeout=6) as conn:
            _apply_anon_context(conn)
            cur = conn.execute(
                "SELECT * FROM app.get_public_execution_trace(%s)",
                (share_token,),
            )
            row = cur.fetchone()
            if row is None:
                return {"_not_found": True}
            return {
                "visibility": "public_redacted_trace",
                "title": row[1],
                "department_code": row[2],
                "department_name": row[3],
                "status": row[4],
                "events": row[5] if isinstance(row[5], list) else [],
                "omitted_restricted_count": int(row[6] or 0),
                "is_synthetic": bool(row[7]),
                "published_at": row[8].isoformat() if row[8] else None,
                "expires_at": row[9].isoformat() if row[9] else None,
            }
    except (
        psycopg.errors.UndefinedFunction,
        psycopg.errors.UndefinedTable,
        psycopg.errors.InsufficientPrivilege,
        psycopg.OperationalError,
    ):
        return None


class ExplorerShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=120)
    expires_in_minutes: int = Field(default=60, ge=5, le=1440)


@explorer_router.post("/admin/ai/executions/{run_id}/share")
def create_direct_explorer_share(
    run_id: UUID,
    payload: ExplorerShareRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> dict[str, Any]:
    """Publish a verified sanitized share directly from an Execution Explorer run."""
    detail = get_execution_detail(run_id, actor=actor, ops_svc=ops_svc)
    if not detail.share_eligible:
        raise HTTPException(
            status_code=403,
            detail=detail.share_block_reason or "Run is not eligible for public sharing.",
        )
    safe_events = [
        {
            "event_id": ev.event_id,
            "event_type": ev.event_type,
            "actor_kind": ev.actor_kind,
            "occurred_at": ev.occurred_at.isoformat(),
            "status": ev.status,
            "is_retry": ev.is_retry,
            "summary": ev.safe_payload.get("safe_summary")
            or ev.safe_payload.get("summary")
            or ev.event_type.replace(".", " "),
        }
        for ev in detail.timeline[:100]
    ]
    token = secrets.token_urlsafe(18)
    expires_at = datetime.now(UTC) + timedelta(minutes=payload.expires_in_minutes)
    persisted = save_trace_share_durable(
        share_token=token,
        run_id=run_id,
        work_item_id=None,
        grievance_id=UUID(detail.run.grievance_id) if detail.run.grievance_id else None,
        title=sanitize_safe_summary(payload.title, max_len=120),
        department_code=detail.run.department_code,
        department_name=detail.run.department_name,
        status=detail.run.status,
        events=safe_events,
        omitted_restricted_count=0,
        is_synthetic=detail.run.is_synthetic,
        published_by=actor.user_id,
        expires_at=expires_at,
    )
    if not persisted:
        raise HTTPException(
            status_code=503,
            detail="Durable trace-share storage unavailable (ensure migration 20261224000600 is applied).",
        )
    return {
        "share_token": token,
        "viewer_path": f"/trace/{token}",
        "public_path": f"/api/v1/public/execution-trace/{token}",
        "expires_at": expires_at.isoformat(),
        "included_events": len(safe_events),
        "is_synthetic": detail.run.is_synthetic,
        "storage": "postgres_durable",
    }


def build_unified_v4_trace_view(
    detail: ExecutionDetailResponse,
    *,
    case_id: str,
    incident_id: str | None = None,
    epoch: int = 1,
    decision_rule_id: str | None = None,
    role_scope: Literal["citizen_owner", "staff_scoped", "public_synthetic_sanitized"] = (
        "staff_scoped"
    ),
) -> dict[str, Any]:
    """Unify case, incident, epoch, workflow, run, event, and action refs in Explorer."""
    from app.features.v4_telemetry import (
        TraceCorrelationChain,
        UnifiedExecutionTraceRecord,
        redact_trace_for_role,
    )

    event_ids = [ev.event_id for ev in detail.timeline]
    action_ids = [apr.approval_id for apr in detail.approvals]
    waiting_ms = sum(
        int(ev.duration_ms or 0) for ev in detail.timeline if "wait" in ev.event_type.lower()
    )
    total_ms = int(detail.run.duration_ms or 0)
    active_ms = max(0, total_ms - waiting_ms)
    skipped = [
        ev.event_type for ev in detail.timeline if (ev.status or "").lower() in {"skipped", "na"}
    ]
    recoveries = [
        ev.event_type for ev in detail.timeline if ev.is_retry or "recover" in ev.event_type.lower()
    ]

    record = UnifiedExecutionTraceRecord(
        correlation=TraceCorrelationChain(
            case_id=case_id,
            incident_id=incident_id,
            epoch=max(1, epoch),
            workflow_id=detail.run.workflow_name,
            run_id=detail.run.run_id,
            event_ids=event_ids,
            action_ids=action_ids,
        ),
        is_synthetic=detail.run.is_synthetic,
        approved_for_external_export=bool(detail.share_eligible and detail.run.is_synthetic),
        decision_rule_id=decision_rule_id,  # type: ignore[arg-type]
        decision_sequence=[f"{ev.seq_id}:{ev.event_type}" for ev in detail.timeline[:30]],
        tool_receipts=[
            {"tool": ev.event_type, "status": str(ev.status or "unknown")} for ev in detail.timeline
        ],
        skipped_steps=skipped,
        recovery_events=recoveries,
        active_duration_ms=active_ms,
        waiting_duration_ms=waiting_ms,
        source_limitations=list(detail.report.limitations),
        evidence_coverage_ratio=1.0 if detail.report.evidence_refs else None,
        private_summary_redacted=sanitize_safe_summary(detail.report.result, max_len=320),
        executed_tools=list(detail.report.executed_actions),
        recorded_at=detail.run.completed_at or detail.run.created_at,
    )
    redacted = redact_trace_for_role(record, role_scope=role_scope)
    return redacted.model_dump(mode="json")
