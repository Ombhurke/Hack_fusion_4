"""Scope resolution and read queries. Only the incident ledger is ever written."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import psycopg
from fastapi import HTTPException, status
from psycopg.rows import dict_row

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.operations_intelligence.detection import Row, Snapshot
from app.features.operations_intelligence.ledger import (
    EVENT_PREFIX,
    LedgerIncident,
    LedgerWrite,
    fold,
)

logger = logging.getLogger("loksuno.operations_intelligence")

# shortcut: one read covers at most 5000 grievances, page the scope when a deployment exceeds it.
SCOPE_LIMIT = 5000
_LEDGER_LOCK = "loksuno.manager_incident_ledger"
# Incidents, channel controls and configuration proposals share one append-only event family.
MANAGER_PREFIX = "manager."


@dataclass(frozen=True)
class Scope:
    is_platform_admin: bool
    is_department_admin: bool
    department_ids: tuple[str, ...]
    grievance_ids: tuple[str, ...]
    truncated: bool = False

    @property
    def params(self) -> dict[str, Any]:
        return {
            "ids": list(self.grievance_ids),
            "depts": list(self.department_ids),
            "all": self.is_platform_admin,
        }


@dataclass
class Loaded:
    rows: dict[str, list[Row]] = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)


def resolve_scope(actor: AuthenticatedCitizen, settings: Settings) -> Scope:
    """Resolve visible grievances under the caller's own RLS identity, or raise 403."""
    from app.features.officer_dashboard.service import resolve_staff_scopes
    from app.services.officer_queue_service import (
        _build_scope_predicates,
        _load_active_staff_scope,
    )

    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operations data is unavailable because no database is configured.",
        )
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        row = conn.execute("SELECT app.is_platform_admin(%s)", (actor.user_id,)).fetchone()
        if not (row and row[0]):
            scopes = resolve_staff_scopes(conn, actor.user_id)
            permitted = _load_active_staff_scope(conn, actor.user_id)
            predicate, params = _build_scope_predicates(actor.user_id, permitted, None)
            ids = conn.execute(
                f"SELECT g.id FROM app.grievances g WHERE {predicate} "  # noqa: S608
                "ORDER BY g.updated_at DESC LIMIT %s",
                (*params, SCOPE_LIMIT + 1),
            ).fetchall()
            return Scope(
                is_platform_admin=False,
                is_department_admin=any(s.role == "admin" for s in scopes),
                department_ids=tuple(sorted({str(s.department_id) for s in scopes})),
                grievance_ids=tuple(str(r[0]) for r in ids[:SCOPE_LIMIT]),
                truncated=len(ids) > SCOPE_LIMIT,
            )
    return system_scope(settings)


def system_scope(settings: Settings) -> Scope:
    """Whole-platform scope for verified platform administrators and the worker."""
    with open_backend_service_transaction(settings) as conn:
        ids = conn.execute(
            "SELECT id FROM app.grievances ORDER BY updated_at DESC LIMIT %s", (SCOPE_LIMIT + 1,)
        ).fetchall()
        depts = conn.execute("SELECT id FROM app.departments WHERE is_active").fetchall()
    return Scope(
        is_platform_admin=True,
        is_department_admin=False,
        department_ids=tuple(str(d[0]) for d in depts),
        grievance_ids=tuple(str(r[0]) for r in ids[:SCOPE_LIMIT]),
        truncated=len(ids) > SCOPE_LIMIT,
    )


def _query(
    conn: psycopg.Connection[Any],
    loaded: Loaded,
    name: str,
    sql: str,
    params: Mapping[str, Any],
) -> list[Row]:
    """Run one source in its own savepoint so a missing table never hides the others."""
    try:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(sql, params).fetchall()
    except (
        psycopg.errors.UndefinedTable,
        psycopg.errors.UndefinedColumn,
        psycopg.errors.UndefinedFunction,
        psycopg.errors.UndefinedObject,
        psycopg.errors.InvalidSchemaName,
        psycopg.errors.InsufficientPrivilege,
    ) as exc:
        logger.warning("Operations source %s unavailable: %s", name, type(exc).__name__)
        loaded.unavailable.append(name)
        rows = []
    loaded.rows[name] = rows
    return rows


_IN_SCOPE = "= ANY(%(ids)s::uuid[])"
_DEPT_SCOPE = "= ANY(%(depts)s::uuid[])"

_SNAPSHOT_SQL: dict[str, str] = {
    "grievances": f"""
        SELECT g.id, g.id AS grievance_id, g.tracking_ref, g.department_id, g.status, g.priority,
               g.category_id, g.sla_due_at, g.resolved_at, g.created_at,
               g.updated_at AS activity_at, g.assigned_officer_id, d.department_name,
               d.source_department_id AS department_code,
               -- Read through JSON, so a database without the policy migration still works.
               to_jsonb(g)->>'policy_version' AS policy_version,
               (to_jsonb(g)->>'escalation_supervisor_hours')::int AS escalation_first_hours,
               (to_jsonb(g)->>'escalation_senior_hours')::int AS escalation_final_hours
        FROM app.grievances g JOIN app.departments d ON d.id = g.department_id
        WHERE g.id {_IN_SCOPE}""",
    "jobs": f"""
        SELECT j.id, j.job_type, j.grievance_id, j.workflow_run_id, j.status, j.attempt_count,
               j.lease_until, j.next_retry_at, j.last_error_code, j.heartbeat_at, j.created_at,
               j.updated_at, COALESCE(j.department_id, g.department_id) AS department_id,
               CASE WHEN j.status = 'COMPLETED' THEN j.updated_at ELSE j.heartbeat_at END
                   AS activity_at
        FROM app.workflow_jobs j LEFT JOIN app.grievances g ON g.id = j.grievance_id
        WHERE j.grievance_id {_IN_SCOPE}
           OR (j.grievance_id IS NULL AND (%(all)s OR j.department_id {_DEPT_SCOPE}))""",
    "workflows": f"""
        SELECT w.id, w.grievance_id, w.workflow_name, w.status, w.started_at, w.completed_at,
               w.created_at, w.updated_at
        FROM app.workflow_runs w
        WHERE w.grievance_id {_IN_SCOPE} OR (w.grievance_id IS NULL AND %(all)s)""",
    "runs": f"""
        SELECT r.id, r.department_id, r.department_agent_id, r.workflow_run_id, r.status,
               r.model_provider, r.error_code, 'app.department_ai_runs' AS source_table,
               COALESCE(r.completed_at, r.started_at, r.created_at) AS activity_at,
               COALESCE(t.grievance_id, wi.grievance_id) AS grievance_id
        FROM app.department_ai_runs r
        LEFT JOIN app.department_ai_threads t ON t.id = r.thread_id
        LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
        WHERE COALESCE(t.grievance_id, wi.grievance_id) {_IN_SCOPE}
           OR (COALESCE(t.grievance_id, wi.grievance_id) IS NULL AND r.department_id {_DEPT_SCOPE})
        """,
    "agents": f"""
        SELECT a.id, a.department_id, a.employee_name, a.status,
               a.active_published_revision_id IS NOT NULL AS published,
               (SELECT max(r.completed_at) FROM app.department_ai_runs r
                WHERE r.department_agent_id = a.id AND r.status = 'completed') AS last_success_at
        FROM app.department_agents a WHERE a.department_id {_DEPT_SCOPE}""",
    "assignments": f"""
        SELECT a.id, a.grievance_id, a.department_id, a.contractor_contact_id,
               a.assignment_status, a.confirmation_deadline, a.confirmed_at, a.created_at,
               a.updated_at AS activity_at, a.phone_fallback_attempts,
               a.phone_fallback_last_status, wo.id AS work_order_id
        FROM app.contractor_assignments a
        LEFT JOIN app.work_orders wo ON wo.contractor_assignment_id = a.id
        WHERE a.grievance_id {_IN_SCOPE}""",
    "work_orders": f"""
        SELECT wo.id, wo.work_order_number, wo.grievance_id, wo.department_id, wo.status,
               wo.priority, wo.contractor_contact_id, wo.contractor_assignment_id,
               wo.resolution_deadline, wo.created_at, wo.completed_at,
               wo.updated_at AS activity_at, d.department_name
        FROM app.work_orders wo JOIN app.departments d ON d.id = wo.department_id
        WHERE wo.grievance_id {_IN_SCOPE}""",
    "evidence": f"""
        SELECT e.id, e.assignment_id, e.grievance_id, e.verification_status, e.submitted_at,
               e.reviewed_at, COALESCE(e.reviewed_at, e.submitted_at) AS activity_at,
               a.department_id
        FROM app.contractor_completion_evidence e
        JOIN app.contractor_assignments a ON a.id = e.assignment_id
        WHERE e.grievance_id {_IN_SCOPE}""",
    "approvals": f"""
        SELECT id, grievance_id, department_id, action_type, status, created_at, expires_at,
               COALESCE(decided_at, created_at) AS activity_at
        FROM app.ai_action_approvals WHERE grievance_id {_IN_SCOPE}""",
    "communication_logs": f"""
        SELECT l.id, l.grievance_id, g.department_id, l.channel, l.delivery_status AS status,
               l.error_code, l.attempted_at AS activity_at, l.assignment_id,
               CASE WHEN l.delivery_status = 'RECEIVED' THEN 'in' ELSE 'out' END AS direction,
               'app.contractor_communication_logs' AS source_table
        FROM app.contractor_communication_logs l JOIN app.grievances g ON g.id = l.grievance_id
        WHERE l.grievance_id {_IN_SCOPE}""",
    "whatsapp_dispatches": f"""
        SELECT w.id, w.grievance_id, w.department_id, 'WHATSAPP' AS channel, w.status,
               w.provider_error_code AS error_code, w.updated_at AS activity_at,
               'out' AS direction, 'app.whatsapp_dispatches' AS source_table
        FROM app.whatsapp_dispatches w
        WHERE w.grievance_id {_IN_SCOPE}
          AND NOT EXISTS (SELECT 1 FROM app.contractor_communication_logs l
                          WHERE l.provider_message_sid = w.provider_message_sid)""",
    "department_email": f"""
        SELECT m.id, m.grievance_id, m.department_id, 'EMAIL' AS channel, m.send_status AS status,
               m.error_code, m.updated_at AS activity_at, 'out' AS direction,
               'app.department_email_outbound' AS source_table
        FROM app.department_email_outbound m
        WHERE m.send_status IN ('SENDING', 'SENT', 'FAILED', 'UNCERTAIN')
          AND (m.grievance_id {_IN_SCOPE}
               OR (m.grievance_id IS NULL AND m.department_id {_DEPT_SCOPE}))""",
    "uncertain_tools": f"""
        SELECT i.run_id, i.call_id, i.tool_name, i.updated_at AS activity_at, r.department_id,
               r.workflow_run_id, COALESCE(t.grievance_id, wi.grievance_id) AS grievance_id
        FROM app.department_ai_tool_invocations i
        JOIN app.department_ai_runs r ON r.id = i.run_id
        LEFT JOIN app.department_ai_threads t ON t.id = r.thread_id
        LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
        WHERE i.status = 'uncertain'
          AND (COALESCE(t.grievance_id, wi.grievance_id) {_IN_SCOPE}
               OR (COALESCE(t.grievance_id, wi.grievance_id) IS NULL
                   AND r.department_id {_DEPT_SCOPE}))""",
    "domain_events": f"""
        SELECT id, grievance_id, assignment_id, event_type, occurred_at AS activity_at
        FROM app.work_order_domain_events WHERE grievance_id {_IN_SCOPE}""",
    "departments": f"""
        SELECT id, department_name FROM app.departments WHERE id {_DEPT_SCOPE}""",
    "mailboxes": f"""
        SELECT id, department_id, status, last_sync_at, last_sync_error IS NOT NULL AS failing
        FROM app.department_mailbox_connections WHERE department_id {_DEPT_SCOPE}""",
    "whatsapp_media": f"""
        SELECT m.id, m.grievance_id, g.department_id, m.validation_status,
               m.created_at AS activity_at
        FROM app.whatsapp_inbound_attachments m
        LEFT JOIN app.grievances g ON g.id = m.grievance_id
        WHERE m.created_at > now() - interval '8 days'
          AND (m.grievance_id {_IN_SCOPE} OR (m.grievance_id IS NULL AND %(all)s))""",
    # Provider limits belong to the whole platform, so only platform administrators see them.
    "provider_budgets": """
        SELECT w.provider_name, w.requests_used, w.tokens_used, w.throttled_count,
               w.timeout_count, w.budget_blocked_count, p.daily_request_limit, p.max_concurrency
        FROM app.provider_budget_windows w
        LEFT JOIN app.provider_rate_policies p ON p.provider_name = w.provider_name
        WHERE %(all)s AND w.window_kind = 'day'
          AND w.window_start >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""",
    "contractors": f"""
        SELECT c.id, c.full_name, c.max_concurrent_work_orders
        FROM app.field_contacts c WHERE c.department_id {_DEPT_SCOPE} AND c.is_active""",
}


def load_snapshot(
    conn: psycopg.Connection[Any], scope: Scope, *, only: Sequence[str] | None = None
) -> tuple[Snapshot, Loaded]:
    loaded = Loaded()
    for name, sql in _SNAPSHOT_SQL.items():
        if only is None or name in only:
            _query(conn, loaded, name, sql, scope.params)
    rows = loaded.rows
    return (
        Snapshot(
            grievances=rows.get("grievances", []),
            jobs=rows.get("jobs", []),
            runs=rows.get("runs", []),
            agents=rows.get("agents", []),
            assignments=rows.get("assignments", []),
            work_orders=rows.get("work_orders", []),
            evidence=rows.get("evidence", []),
            approvals=rows.get("approvals", []),
            communications=[
                *rows.get("communication_logs", []),
                *rows.get("whatsapp_dispatches", []),
                *rows.get("department_email", []),
            ],
            uncertain_tools=rows.get("uncertain_tools", []),
            domain_events=rows.get("domain_events", []),
            mailboxes=rows.get("mailboxes", []),
            media=rows.get("whatsapp_media", []),
            provider_budgets=rows.get("provider_budgets", []),
        ),
        loaded,
    )


def _ledger_filter(alias: str, prefix: str = EVENT_PREFIX) -> str:
    return f"""({alias}.event_type LIKE '{prefix}%%' AND (
        %(all)s
        OR {alias}.safe_payload->>'grievance_id' = ANY(%(ids)s::text[])
        OR ({alias}.safe_payload->>'grievance_id' IS NULL
            AND {alias}.safe_payload->>'department_id' = ANY(%(depts)s::text[]))))"""


def load_ledger(
    conn: psycopg.Connection[Any], scope: Scope, incident_id: str | None = None
) -> dict[str, LedgerIncident]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""
            SELECT e.seq_id, e.event_type, e.correlation_id, e.actor_kind, e.safe_payload,
                   e.occurred_at
            FROM app.execution_events e
            WHERE {_ledger_filter("e")}
              AND (%(incident)s::uuid IS NULL OR e.correlation_id = %(incident)s::uuid)
            ORDER BY e.seq_id
            """,
            {**scope.params, "incident": incident_id},
        ).fetchall()
    return fold(rows)


def load_voice_bridge_channel_rows(scope: Scope) -> list[Row]:
    """Read privacy-safe terminal voice outcomes from the local voice_bridge SQLite store.

    Projects ONLY status/timestamp/channel metadata — ZERO transcripts, phone numbers, or
    secrets. Missing/unknown terminal outcomes are mapped to `UNKNOWN` (never fabricated
    as successful calls). Officers see only rows matching their authorized departments.
    """
    import sqlite3

    from app.features.voice_bridge.store import DEFAULT_VOICE_BRIDGE_DB

    db_path = DEFAULT_VOICE_BRIDGE_DB
    if not db_path.exists():
        return []
    allowed_depts = set(scope.department_ids)
    out: list[Row] = []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            cur = conn.execute(
                """
                SELECT department_id, call_outcome, received_at
                FROM voice_provider_callbacks
                ORDER BY received_at DESC
                LIMIT 200
                """
            )
            for dept_id, call_outcome, received_at in cur.fetchall():
                if not scope.is_platform_admin and str(dept_id or "") not in allowed_depts:
                    continue
                low = str(call_outcome or "").strip().lower()
                if low in {"completed", "answered", "success", "delivered"}:
                    status = "DELIVERED"
                elif low in {"failed", "busy", "no-answer", "no_answer", "canceled", "cancelled", "error"}:
                    status = "FAILED"
                else:
                    status = "UNKNOWN"
                out.append(
                    {
                        "channel": "PHONE_CALL",
                        "status": status,
                        "activity_at": received_at,
                        "source_table": "voice_bridge.voice_provider_callbacks",
                    }
                )
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("Voice bridge projection unavailable: %s", type(exc).__name__)
    return out


def lock_ledger(conn: psycopg.Connection[Any]) -> None:
    """Serialise ledger writers so two checks cannot both record the same incident."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (_LEDGER_LOCK,))


def append_ledger(
    conn: psycopg.Connection[Any], write: LedgerWrite, *, actor_kind: str, actor_id: str
) -> datetime:
    # grievance_id stays NULL: row policies would otherwise expose fault details to the citizen.
    row = conn.execute(
        """
        INSERT INTO app.execution_events (
            grievance_id, event_type, schema_version, actor_kind, actor_id, correlation_id,
            safe_payload
        ) VALUES (NULL, %s, 1, %s, %s, %s, %s::jsonb)
        RETURNING occurred_at
        """,
        (
            write.event_type,
            actor_kind,
            actor_id,
            write.incident_id,
            json.dumps(write.payload, default=str),
        ),
        # A check writes many rows, and transaction poolers reject named prepared statements.
        prepare=False,
    ).fetchone()
    return row[0] if row else datetime.now(UTC)


_EVENT_COLUMNS = (
    "event_id, event_type, category, source_group, source_table, occurred_at, grievance_id, "
    "department_id, workflow_id, work_order_id, assignment_id, contractor_id, correlation_id, "
    "status, delivery_status, contractor_response, severity, payload"
)
_NONE = "NULL::text"

_EVENT_SQL: dict[str, str] = {
    "grievances": f"""
        SELECT g.id::text || ':received' AS event_id, 'grievance.received' AS event_type,
               'grievance' AS category, 'core_grievance' AS source_group,
               'app.grievances' AS source_table, g.created_at AS occurred_at, g.id AS grievance_id,
               NULL::uuid AS department_id, {_NONE} AS workflow_id, {_NONE} AS work_order_id,
               {_NONE} AS assignment_id, {_NONE} AS contractor_id, g.id::text AS correlation_id,
               'recorded' AS status, {_NONE} AS delivery_status, {_NONE} AS contractor_response,
               {_NONE} AS severity, '{{}}'::jsonb AS payload
        FROM app.grievances g WHERE g.id {_IN_SCOPE}""",
    "status_history": f"""
        SELECT h.id::text, 'grievance.status_changed', 'grievance', 'core_grievance',
               'app.grievance_status_history', h.created_at, h.grievance_id, NULL::uuid, {_NONE},
               {_NONE}, {_NONE}, {_NONE}, h.grievance_id::text, h.to_status, {_NONE}, {_NONE},
               {_NONE}, jsonb_build_object('from_status', h.from_status, 'actor', h.actor_kind,
                                           'reason_code', h.reason_code)
        FROM app.grievance_status_history h WHERE h.grievance_id {_IN_SCOPE}""",
    "execution_events": f"""
        SELECT e.event_id::text, e.event_type,
               CASE WHEN e.event_type LIKE 'grievance.%%' THEN 'grievance' ELSE 'ai_execution' END,
               'group3_agent', 'app.execution_events', e.occurred_at, e.grievance_id, NULL::uuid,
               e.workflow_run_id::text, {_NONE}, {_NONE}, {_NONE}, e.correlation_id::text,
               COALESCE(e.safe_payload->>'status', 'recorded'), {_NONE}, {_NONE}, {_NONE},
               e.safe_payload
        FROM app.execution_events e
        WHERE e.grievance_id {_IN_SCOPE}
          AND e.event_type NOT LIKE '{MANAGER_PREFIX}%%'
          AND e.event_type NOT IN ('department_ai.run_started', 'department_ai.run_completed',
                                   'department_ai.run_failed')""",
    "incident_ledger": f"""
        SELECT e.event_id::text, e.event_type, 'incident', 'manager_agent',
               'app.execution_events', e.occurred_at, (e.safe_payload->>'grievance_id')::uuid,
               (e.safe_payload->>'department_id')::uuid, e.safe_payload->>'workflow_id',
               e.safe_payload->>'work_order_id', {_NONE}, {_NONE}, e.correlation_id::text,
               COALESCE(e.safe_payload->>'outcome', 'recorded'), {_NONE}, {_NONE},
               e.safe_payload->>'severity',
               e.safe_payload - ARRAY['fingerprint', 'grievance_id', 'department_id', 'packet',
                                      'changes', 'before']
        FROM app.execution_events e WHERE {_ledger_filter("e", MANAGER_PREFIX)}""",
    "ai_runs": f"""
        SELECT r.id::text || ':' || phase.name, 'agent.execution.' || phase.name, 'ai_execution',
               'group3_agent', 'app.department_ai_runs', phase.at,
               COALESCE(t.grievance_id, wi.grievance_id), r.department_id,
               r.workflow_run_id::text, {_NONE}, {_NONE}, {_NONE}, r.correlation_id::text,
               phase.name, {_NONE}, {_NONE}, {_NONE},
               jsonb_build_object('run_kind', r.run_kind, 'error_code', r.error_code,
                                  'execution_id', r.id)
        FROM app.department_ai_runs r
        LEFT JOIN app.department_ai_threads t ON t.id = r.thread_id
        LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
        CROSS JOIN LATERAL (VALUES
            ('started', r.started_at),
            (CASE WHEN r.status IN ('completed', 'failed') THEN r.status END, r.completed_at)
        ) AS phase(name, at)
        WHERE phase.name IS NOT NULL AND phase.at IS NOT NULL
          AND COALESCE(t.grievance_id, wi.grievance_id) {_IN_SCOPE}""",
    "ai_tools": f"""
        SELECT i.run_id::text || ':' || i.call_id, 'agent.tool.' || i.status, 'tool',
               'group3_agent', 'app.department_ai_tool_invocations', i.updated_at,
               COALESCE(t.grievance_id, wi.grievance_id), r.department_id,
               r.workflow_run_id::text, {_NONE}, {_NONE}, {_NONE}, r.correlation_id::text,
               i.status, {_NONE}, {_NONE}, {_NONE},
               jsonb_build_object('tool_name', i.tool_name, 'read_only', i.is_read_only,
                                  'execution_id', r.id)
        FROM app.department_ai_tool_invocations i
        JOIN app.department_ai_runs r ON r.id = i.run_id
        LEFT JOIN app.department_ai_threads t ON t.id = r.thread_id
        LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
        WHERE COALESCE(t.grievance_id, wi.grievance_id) {_IN_SCOPE}""",
    "approvals": f"""
        SELECT a.id::text || ':' || phase.name, 'agent.approval.' || phase.name, 'approval',
               'group2_approval', 'app.ai_action_approvals', phase.at, a.grievance_id,
               a.department_id, {_NONE}, {_NONE}, {_NONE}, {_NONE}, a.id::text,
               CASE WHEN phase.name = 'requested' THEN 'PENDING' ELSE a.status END, {_NONE},
               {_NONE}, {_NONE}, jsonb_build_object('action_type', a.action_type)
        FROM app.ai_action_approvals a
        CROSS JOIN LATERAL (VALUES ('requested', a.created_at), ('completed', a.decided_at))
            AS phase(name, at)
        WHERE phase.at IS NOT NULL AND a.grievance_id {_IN_SCOPE}""",
    "contractor_discovery": f"""
        SELECT d.id::text, 'contractor.discovery.completed', 'contractor', 'group4_work_order',
               'app.work_order_discovery_logs', d.created_at, d.grievance_id, d.department_id,
               {_NONE}, d.work_order_id::text, {_NONE}, d.recommended_contractor_id::text,
               d.grievance_id::text, 'completed', {_NONE}, {_NONE}, {_NONE},
               jsonb_build_object('evaluated', d.total_evaluated, 'eligible', d.eligible_count)
        FROM app.work_order_discovery_logs d WHERE d.grievance_id {_IN_SCOPE}""",
    "work_order_events": f"""
        SELECT w.id::text, w.event_type, 'contractor', 'group4_work_order',
               'app.work_order_domain_events', w.occurred_at, w.grievance_id, w.department_id,
               {_NONE}, w.work_order_id::text, w.assignment_id::text,
               w.contractor_contact_id::text, w.correlation_id,
               COALESCE(w.contractor_response, w.delivery_status, 'recorded'), w.delivery_status,
               w.contractor_response, {_NONE}, w.payload
        FROM app.work_order_domain_events w WHERE w.grievance_id {_IN_SCOPE}""",
    "work_order_history": f"""
        SELECT h.id::text, 'work_order.' || lower(h.event_type), 'work_order',
               'group4_work_order', 'app.work_order_history', h.created_at, h.grievance_id,
               NULL::uuid, {_NONE}, h.work_order_id::text, {_NONE}, h.new_contractor_id::text,
               h.work_order_id::text, COALESCE(h.to_status, 'recorded'), {_NONE}, {_NONE},
               {_NONE}, jsonb_build_object('from_status', h.from_status, 'to_status', h.to_status,
                                           'actor', h.actor_role)
        FROM app.work_order_history h WHERE h.grievance_id {_IN_SCOPE}""",
    "communication_logs": f"""
        SELECT l.id::text, l.event_stage, 'communication', 'group4_work_order',
               'app.contractor_communication_logs', l.attempted_at, l.grievance_id, NULL::uuid,
               {_NONE}, {_NONE}, l.assignment_id::text, {_NONE},
               COALESCE(l.assignment_id, l.grievance_id)::text, l.delivery_status,
               l.delivery_status, {_NONE}, {_NONE},
               jsonb_build_object('channel', l.channel, 'audience', l.audience,
                                  'retry_count', l.retry_count, 'error_code', l.error_code)
        FROM app.contractor_communication_logs l WHERE l.grievance_id {_IN_SCOPE}""",
    "whatsapp_dispatches": f"""
        SELECT w.id::text, 'WHATSAPP_DISPATCH', 'communication', 'group4_work_order',
               'app.whatsapp_dispatches', w.updated_at, w.grievance_id, w.department_id, {_NONE},
               {_NONE}, {_NONE}, w.contact_id::text, w.grievance_id::text, w.status, w.status,
               {_NONE}, {_NONE},
               jsonb_build_object('channel', 'WHATSAPP', 'flow', w.flow_kind,
                                  'audience', CASE WHEN w.recipient_user_id IS NULL
                                                   THEN 'CONTRACTOR' ELSE 'CITIZEN' END,
                                  'retry_count', w.attempt_count,
                                  'error_code', w.provider_error_code)
        FROM app.whatsapp_dispatches w
        WHERE w.grievance_id {_IN_SCOPE}
          AND NOT EXISTS (SELECT 1 FROM app.contractor_communication_logs l
                          WHERE l.provider_message_sid = w.provider_message_sid)""",
    "department_email": f"""
        SELECT m.id::text, 'DEPARTMENT_EMAIL', 'communication', 'group3_agent',
               'app.department_email_outbound', m.updated_at, m.grievance_id, m.department_id,
               {_NONE}, {_NONE}, {_NONE}, {_NONE}, m.grievance_id::text, m.send_status,
               m.send_status, {_NONE}, {_NONE},
               jsonb_build_object('channel', 'EMAIL', 'error_code', m.error_code)
        FROM app.department_email_outbound m
        WHERE m.send_status IN ('SENDING', 'SENT', 'FAILED', 'UNCERTAIN')
          AND m.grievance_id {_IN_SCOPE}""",
    "completion_evidence": f"""
        SELECT e.id::text || ':' || phase.name, 'EVIDENCE_' || phase.name, 'evidence',
               'group4_work_order', 'app.contractor_completion_evidence', phase.at,
               e.grievance_id, NULL::uuid, {_NONE}, {_NONE}, e.assignment_id::text, {_NONE},
               e.assignment_id::text, phase.name, {_NONE}, {_NONE}, {_NONE},
               jsonb_build_object('media_type', e.verified_mime_type)
        FROM app.contractor_completion_evidence e
        CROSS JOIN LATERAL (VALUES
            ('SUBMITTED', e.submitted_at),
            (NULLIF(e.verification_status, 'PENDING_REVIEW'), e.reviewed_at)
        ) AS phase(name, at)
        WHERE phase.name IS NOT NULL AND phase.at IS NOT NULL AND e.grievance_id {_IN_SCOPE}""",
    "resolution_attempts": f"""
        SELECT r.id::text, 'resolution.attempt_recorded', 'approval', 'core_grievance',
               'app.grievance_resolution_attempts', r.created_at, r.grievance_id, NULL::uuid,
               {_NONE}, {_NONE}, {_NONE}, {_NONE}, r.grievance_id::text, r.review_outcome,
               {_NONE}, {_NONE}, {_NONE},
               jsonb_build_object('attempt', r.attempt_number, 'target_status', r.target_status)
        FROM app.grievance_resolution_attempts r WHERE r.grievance_id {_IN_SCOPE}""",
}

# The service role has no grant or policy on these tables, so the caller's own access applies.
_CALLER_EVENT_SQL: dict[str, str] = {
    "assignments": f"""
        SELECT a.id::text AS event_id, 'grievance.assigned' AS event_type,
               'grievance' AS category, 'core_grievance' AS source_group,
               'app.grievance_assignments' AS source_table, a.effective_from AS occurred_at,
               a.grievance_id, a.department_id, {_NONE} AS workflow_id, {_NONE} AS work_order_id,
               {_NONE} AS assignment_id, {_NONE} AS contractor_id,
               a.grievance_id::text AS correlation_id, 'recorded' AS status,
               {_NONE} AS delivery_status, {_NONE} AS contractor_response, {_NONE} AS severity,
               jsonb_build_object('officer_assigned', a.assigned_officer_id IS NOT NULL) AS payload
        FROM app.grievance_assignments a WHERE a.grievance_id {_IN_SCOPE}""",
    "citizen_feedback": f"""
        SELECT f.id::text, 'community.feedback_submitted', 'community', 'core_grievance',
               'app.grievance_resolution_feedback', f.created_at, f.grievance_id, NULL::uuid,
               {_NONE}, {_NONE}, {_NONE}, {_NONE}, f.grievance_id::text,
               CASE WHEN f.resolution_confirmed THEN 'CONFIRMED' ELSE 'NOT_CONFIRMED' END,
               {_NONE}, {_NONE}, {_NONE}, jsonb_build_object('rating', f.rating)
        FROM app.grievance_resolution_feedback f WHERE f.grievance_id {_IN_SCOPE}""",
    "citizen_disputes": f"""
        SELECT d.id::text, 'community.dispute_opened', 'community', 'core_grievance',
               'app.grievance_disputes', d.created_at, d.grievance_id, NULL::uuid, {_NONE},
               {_NONE}, {_NONE}, {_NONE}, d.grievance_id::text, d.review_status, {_NONE}, {_NONE},
               {_NONE}, '{{}}'::jsonb
        FROM app.grievance_disputes d WHERE d.grievance_id {_IN_SCOPE}""",
}


@dataclass(frozen=True)
class EventFilter:
    department_id: uuid.UUID | None = None
    event_type: str | None = None
    category: str | None = None
    status: str | None = None
    severity: str | None = None
    correlation_id: str | None = None
    workflow_id: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    before: tuple[datetime, str] | None = None
    after: tuple[datetime, str] | None = None

    def params(self) -> dict[str, Any]:
        return {
            "f_dept": self.department_id,
            "f_type": self.event_type,
            "f_category": self.category,
            "f_status": self.status,
            "f_severity": self.severity,
            "f_correlation": self.correlation_id,
            "f_workflow": self.workflow_id,
            "f_from": self.date_from,
            "f_to": self.date_to,
            "before_at": self.before[0] if self.before else None,
            "before_id": self.before[1] if self.before else None,
            "after_at": self.after[0] if self.after else None,
            "after_id": self.after[1] if self.after else None,
        }


_EVENT_WHERE = """
    (%(f_dept)s::uuid IS NULL OR COALESCE(e.department_id, g.department_id) = %(f_dept)s::uuid)
    AND (%(f_type)s::text IS NULL OR e.event_type = %(f_type)s)
    AND (%(f_category)s::text IS NULL OR e.category = %(f_category)s)
    AND (%(f_status)s::text IS NULL OR upper(e.status) = upper(%(f_status)s))
    AND (%(f_severity)s::text IS NULL OR e.severity = %(f_severity)s)
    AND (%(f_correlation)s::text IS NULL OR e.correlation_id = %(f_correlation)s)
    AND (%(f_workflow)s::text IS NULL OR e.workflow_id = %(f_workflow)s)
    AND (%(f_from)s::timestamptz IS NULL OR e.occurred_at >= %(f_from)s)
    AND (%(f_to)s::timestamptz IS NULL OR e.occurred_at < %(f_to)s)
    AND (%(before_at)s::timestamptz IS NULL
         OR (e.occurred_at, e.event_id COLLATE "C") < (%(before_at)s, %(before_id)s COLLATE "C"))
    AND (%(after_at)s::timestamptz IS NULL
         OR (e.occurred_at, e.event_id COLLATE "C") > (%(after_at)s, %(after_id)s COLLATE "C"))
"""


def _event_query(body: str, oldest_first: bool) -> str:
    direction = "ASC" if oldest_first else "DESC"
    # g columns stay NULL for the caller's tables when row policies hide the grievance itself.
    return f"""
        SELECT e.*, g.tracking_ref,
               COALESCE(e.department_id, g.department_id) AS resolved_department_id
        FROM ({body}) AS e({_EVENT_COLUMNS})
        LEFT JOIN app.grievances g ON g.id = e.grievance_id
        WHERE {_EVENT_WHERE}
        ORDER BY e.occurred_at {direction}, e.event_id COLLATE "C" {direction}
        LIMIT %(limit)s"""  # noqa: S608


def load_events(
    actor: AuthenticatedCitizen,
    settings: Settings,
    scope: Scope,
    filters: EventFilter,
    *,
    limit: int,
    oldest_first: bool,
) -> tuple[list[Row], list[str]]:
    """Merge all event sources. Returns up to `limit` rows in the requested order."""
    params = {**scope.params, **filters.params(), "limit": limit}
    loaded = Loaded()
    with open_backend_service_transaction(settings) as conn:
        rows = _query(
            conn,
            loaded,
            "all_events",
            _event_query(" UNION ALL ".join(_EVENT_SQL.values()), oldest_first),
            params,
        )
        if loaded.unavailable:
            loaded.unavailable.clear()
            rows = []
            for name, sql in _EVENT_SQL.items():
                rows += _query(conn, loaded, name, _event_query(sql, oldest_first), params)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        for name, sql in _CALLER_EVENT_SQL.items():
            rows += _query(conn, loaded, name, _event_query(sql, oldest_first), params)
    if scope.is_platform_admin and not any(
        loaded.rows.get(name) for name in ("assignments", "citizen_feedback", "citizen_disputes")
    ):
        # Row policies give platform administrators no access here, so silence is not absence.
        loaded.unavailable.append("routing_feedback_and_disputes")
    rows.sort(key=lambda r: (r["occurred_at"], r["event_id"]), reverse=not oldest_first)
    return rows[:limit], loaded.unavailable


def load_recent_events_by_case(
    conn: psycopg.Connection[Any], ids: list[str], per_case: int
) -> tuple[list[Row], list[str]]:
    """Newest lifecycle events for each listed grievance, oldest first."""
    names = (
        "ai_runs",
        "approvals",
        "contractor_discovery",
        "work_order_events",
        "work_order_history",
        "communication_logs",
        "completion_evidence",
    )
    loaded = Loaded()
    sql = f"""
        SELECT * FROM (
            SELECT e.*, g.tracking_ref,
                   COALESCE(e.department_id, g.department_id) AS resolved_department_id,
                   row_number() OVER (PARTITION BY e.grievance_id
                                      ORDER BY e.occurred_at DESC, e.event_id DESC) AS position
            FROM ({" UNION ALL ".join(_EVENT_SQL[n] for n in names)}) AS e({_EVENT_COLUMNS})
            JOIN app.grievances g ON g.id = e.grievance_id
        ) ranked WHERE position <= %(per_case)s ORDER BY occurred_at, event_id"""  # noqa: S608
    rows = _query(
        conn,
        loaded,
        "lifecycle_events",
        sql,
        {"ids": ids, "depts": [], "all": False, "per_case": per_case},
    )
    return rows, loaded.unavailable


EXECUTION_SQL: dict[str, str] = {
    "runs": f"""
        SELECT r.id, r.workflow_run_id, r.status, r.run_kind, r.started_at, r.completed_at,
               r.duration_ms, r.error_code, r.error_detail, r.correlation_id,
               r.published_revision_number, a.employee_name, d.department_name,
               COALESCE(t.grievance_id, wi.grievance_id) AS grievance_id,
               COALESCE(wi.attempt_count, 1) AS attempts
        FROM app.department_ai_runs r
        JOIN app.department_agents a ON a.id = r.department_agent_id
        JOIN app.departments d ON d.id = r.department_id
        LEFT JOIN app.department_ai_threads t ON t.id = r.thread_id
        LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
        WHERE COALESCE(t.grievance_id, wi.grievance_id) {_IN_SCOPE}
        ORDER BY r.created_at DESC LIMIT 100""",
    "jobs": f"""
        SELECT j.id, j.workflow_run_id, j.job_type, j.status, j.attempt_count, j.last_error_code,
               j.grievance_id, j.created_at, j.updated_at, w.started_at, w.completed_at,
               w.correlation_id, d.department_name
        FROM app.workflow_jobs j
        LEFT JOIN app.workflow_runs w ON w.id = j.workflow_run_id
        LEFT JOIN app.grievances g ON g.id = j.grievance_id
        LEFT JOIN app.departments d ON d.id = COALESCE(j.department_id, g.department_id)
        WHERE j.grievance_id {_IN_SCOPE} ORDER BY j.created_at DESC LIMIT 100""",
    "tools": f"""
        SELECT i.run_id, i.call_id, i.tool_name, i.is_read_only, i.status, i.receipt_json,
               i.created_at, i.updated_at, r.workflow_run_id,
               COALESCE(t.grievance_id, wi.grievance_id) AS grievance_id
        FROM app.department_ai_tool_invocations i
        JOIN app.department_ai_runs r ON r.id = i.run_id
        LEFT JOIN app.department_ai_threads t ON t.id = r.thread_id
        LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
        WHERE COALESCE(t.grievance_id, wi.grievance_id) {_IN_SCOPE}
        ORDER BY i.created_at DESC LIMIT 200""",
}


def load_execution(conn: psycopg.Connection[Any], grievance_id: str) -> Loaded:
    loaded = Loaded()
    for name, sql in EXECUTION_SQL.items():
        _query(conn, loaded, name, sql, {"ids": [grievance_id]})
    return loaded


def load_city(conn: psycopg.Connection[Any], scope: Scope, limit: int) -> tuple[int, Loaded]:
    """Open grievances first by urgency, then cases resolved in the last seven days."""
    loaded = Loaded()
    current = f"""g.id {_IN_SCOPE} AND g.status <> 'DRAFT'
        AND (g.status NOT IN ('RESOLVED', 'CLOSED') OR g.updated_at > now() - interval '7 days')"""
    total = conn.execute(
        f"SELECT count(*) FROM app.grievances g WHERE {current}",  # noqa: S608
        scope.params,
    ).fetchone()
    _query(
        conn,
        loaded,
        "cases",
        f"""
        SELECT g.id, g.tracking_ref, g.title, g.category_id, c.category_name, g.department_id,
               d.department_name, g.priority, g.status,
               (COALESCE(g.is_sensitive, false) OR COALESCE(c.sensitive, false)) AS is_sensitive,
               (COALESCE(g.identity_hiding, false) OR COALESCE(c.identity_hiding, false)) AS identity_hiding,
               g.sla_due_at,
               g.created_at, g.updated_at, g.broad_locality, g.broad_taluka,
               to_jsonb(g)->>'policy_version' AS policy_version,
               (SELECT l.incident_id FROM app.incident_grievance_links l
                JOIN app.incidents i ON i.id = l.incident_id
                WHERE l.grievance_id = g.id AND l.link_status = 'LINKED'
                  AND i.status IN ('OPEN', 'MONITORING')
                ORDER BY l.updated_at DESC LIMIT 1) AS shared_incident_id,
               wo.id AS work_order_id, wo.work_order_number, wo.status AS work_order_status,
               wo.visit_date, wo.resolution_deadline, a.assignment_status,
               fc.full_name AS contractor_name, fc.organization_name,
               (SELECT count(*) FROM app.grievance_attachments ga
                WHERE ga.grievance_id = g.id AND ga.deleted_at IS NULL) AS citizen_attachments,
               ev.items, ev.pending, ev.approved, ev.rejected, ev.last_submitted_at,
               (SELECT count(*) FROM app.ai_action_approvals ap
                WHERE ap.grievance_id = g.id AND ap.status = 'PENDING') AS pending_approvals
        FROM app.grievances g
        JOIN app.departments d ON d.id = g.department_id
        LEFT JOIN app.category_master c ON c.category_id = g.category_id
        LEFT JOIN LATERAL (SELECT * FROM app.work_orders w WHERE w.grievance_id = g.id
                           ORDER BY w.created_at DESC LIMIT 1) wo ON true
        LEFT JOIN LATERAL (SELECT * FROM app.contractor_assignments ca
                           WHERE ca.grievance_id = g.id
                           ORDER BY ca.created_at DESC LIMIT 1) a ON true
        LEFT JOIN app.field_contacts fc
               ON fc.id = COALESCE(a.contractor_contact_id, wo.contractor_contact_id)
        LEFT JOIN LATERAL (
            SELECT count(*) AS items,
                   count(*) FILTER (WHERE verification_status = 'PENDING_REVIEW') AS pending,
                   count(*) FILTER (WHERE verification_status = 'APPROVED') AS approved,
                   count(*) FILTER (WHERE verification_status = 'REJECTED') AS rejected,
                   max(submitted_at) AS last_submitted_at
            FROM app.contractor_completion_evidence x WHERE x.grievance_id = g.id) ev ON true
        WHERE {current}
        ORDER BY (g.status IN ('RESOLVED', 'CLOSED')),
                 array_position(ARRAY['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'], g.priority),
                 g.updated_at DESC
        LIMIT %(limit)s""",  # noqa: S608
        {**scope.params, "limit": limit},
    )
    # A source of its own, so a database without map support still shows every case.
    from app.features.versioned_policy.evaluator import get_authoritative_protected_category_ids

    from app.services.policy_update_service import OPERATIONAL_CATEGORY_POLICY_OVERRIDES

    _operational_unlocked = {
        cid.upper()
        for cid, ov in OPERATIONAL_CATEGORY_POLICY_OVERRIDES.items()
        if ov.get("sensitive") is False and ov.get("identity_hiding") is False
    }
    _protected_cats = sorted(
        cid for cid in get_authoritative_protected_category_ids("V4")
        if cid not in _operational_unlocked
    )
    _query(
        conn,
        loaded,
        "exact_locations",
        """
        SELECT l.grievance_id, extensions.ST_Y(l.exact_point::extensions.geometry) AS latitude,
               extensions.ST_X(l.exact_point::extensions.geometry) AS longitude, l.accuracy_metres
        FROM app.grievance_locations l
        JOIN app.grievances g ON g.id = l.grievance_id
        LEFT JOIN app.category_master c ON c.category_id = g.category_id
        WHERE l.grievance_id = ANY(%(shown)s::uuid[]) AND l.exact_point IS NOT NULL
          AND l.confirmed_by_citizen_at IS NOT NULL
          AND l.location_source IN ('BROWSER_GPS_CONFIRMED', 'GEOCODED_SEARCH_CONFIRMED',
                                    'MANUAL_MAP_PIN_CONFIRMED')
          AND NOT COALESCE(g.is_sensitive, false)
          AND NOT COALESCE(g.identity_hiding, false)
          AND NOT COALESCE(c.sensitive, false)
          AND NOT COALESCE(c.identity_hiding, false)
          AND NOT (UPPER(COALESCE(g.category_id, '')) = ANY(%(protected_cats)s))""",
        {
            "shown": [str(r["id"]) for r in loaded.rows["cases"]],
            "protected_cats": _protected_cats,
        },
    )
    return int(total[0]) if total else 0, loaded


def append_manager_event(
    conn: psycopg.Connection[Any],
    event_type: str,
    correlation_id: uuid.UUID,
    payload: dict[str, Any],
    *,
    actor_kind: str,
    actor_id: str,
) -> datetime:
    return append_ledger(
        conn,
        LedgerWrite(event_type, str(correlation_id), payload),
        actor_kind=actor_kind,
        actor_id=actor_id,
    )


def load_manager_events(
    conn: psycopg.Connection[Any], prefix: str, *, correlation_id: uuid.UUID | None = None
) -> list[Row]:
    """Rows of one manager event family, oldest first. The caller applies its own scope."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            SELECT seq_id, event_type, correlation_id, actor_kind, actor_id, safe_payload,
                   occurred_at
            FROM app.execution_events
            WHERE event_type LIKE %s
              AND (%s::uuid IS NULL OR correlation_id = %s::uuid)
            ORDER BY seq_id
            """,
            (f"{MANAGER_PREFIX}{prefix}.%", correlation_id, correlation_id),
        ).fetchall()


def load_reviewers(conn: psycopg.Connection[Any], department_id: str) -> list[Row]:
    """Active staff who could review a case of this department, platform administrators last."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            SELECT s.user_id::text AS user_id, s.role
            FROM app.staff_assignments s
            WHERE s.department_id = %s AND s.is_active AND s.availability_status = 'AVAILABLE'
              AND (s.expires_at IS NULL OR s.expires_at > now())
            UNION
            SELECT p.user_id::text, 'platform_admin' FROM app.platform_admins p WHERE p.is_active
            ORDER BY 2, 1
            """,
            (department_id,),
        ).fetchall()


COST_SQL: dict[str, str] = {
    "ai_usage": """
        SELECT w.provider_name, sum(w.requests_used)::bigint AS requests,
               sum(w.tokens_used)::bigint AS tokens, sum(w.throttled_count)::bigint AS throttled,
               sum(w.timeout_count)::bigint AS timeouts,
               sum(w.budget_blocked_count)::bigint AS blocked,
               max(p.daily_request_limit) AS daily_request_limit
        FROM app.provider_budget_windows w
        LEFT JOIN app.provider_rate_policies p ON p.provider_name = w.provider_name
        WHERE w.window_kind = 'day' AND w.window_start >= %(start)s
        GROUP BY w.provider_name ORDER BY w.provider_name""",
    "whatsapp_costs": """
        SELECT count(*) FILTER (WHERE status = 'committed') AS messages,
               count(*) FILTER (WHERE status = 'committed' AND actual_usd IS NULL) AS unpriced,
               COALESCE(sum(actual_usd) FILTER (WHERE status = 'committed'), 0) AS actual_usd,
               COALESCE(sum(reserved_usd) FILTER (WHERE status = 'reserved'), 0) AS reserved_usd
        FROM app.whatsapp_budget_ledger WHERE created_at >= %(start)s""",
    "calls": """
        SELECT count(*) AS calls FROM app.contractor_communication_logs
        WHERE channel = 'PHONE_CALL' AND delivery_status <> 'PROVIDER_NOT_CONFIGURED'
          AND attempted_at >= %(start)s""",
}


def load_costs(conn: psycopg.Connection[Any], start: datetime) -> Loaded:
    loaded = Loaded()
    for name, sql in COST_SQL.items():
        _query(conn, loaded, name, sql, {"start": start})
    return loaded
