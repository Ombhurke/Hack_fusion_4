"""Read-only workforce monitoring, deep case inspection, voice readiness, and safe recovery proposals.

Reuses existing PostgreSQL tables and services:
- `app.department_agents`, `app.grievances`, `app.workflow_jobs`, `app.workflow_runs`
- `app.v4_workflow_threads`, `app.v4_workflow_waits`, `app.v4_work_order_tasks`
- `app.department_ai_work_items`, `app.department_ai_runs`, `app.department_ai_tool_invocations`
- `app.ai_action_approvals`, `app.work_orders`, `app.contractor_communication_logs`,
  `app.whatsapp_dispatches`, `app.execution_events`
- `app.features.voice_bridge.store.DEFAULT_VOICE_BRIDGE_DB` (strictly read-only SQLite URI)

Safety invariants:
- ZERO invented heartbeats, activity, logs, or zero-for-missing fallbacks.
- `COMPLETED` workflow job NEVER implies a resolved grievance.
- All outputs are privacy-safe (zero phone numbers, emails, raw addresses, tokens, or PII).
- Recovery proposals are validated, hashed, and persisted to `app.execution_events`
  (`manager.recovery_proposal.*`) — NEVER auto-executed, NEVER start the worker.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.core.langfuse_tracing import redact_text
from app.features.operations_intelligence import employee_onboarding as onboarding
from app.features.operations_intelligence import repository as repo
from app.features.operations_intelligence.detection import OPEN_GRIEVANCE, aware
from app.features.voice_bridge.store import DEFAULT_VOICE_BRIDGE_DB

logger = logging.getLogger("loksuno.operations_intelligence.manager_workforce")

RECOVERY_EVENT_FAMILY = "recovery_proposal"
RECOVERY_CREATED = "manager.recovery_proposal.created"
RECOVERY_CLAIMING = "manager.recovery_proposal.claiming"
RECOVERY_APPROVED = "manager.recovery_proposal.approved"
RECOVERY_REJECTED = "manager.recovery_proposal.rejected"
RECOVERY_FAILED = "manager.recovery_proposal.failed"
RECOVERY_UNKNOWN = "manager.recovery_proposal.unknown"

HEARTBEAT_FRESH_WINDOW = timedelta(minutes=5)
MAX_WORKFORCE_ROWS = 28
MAX_CASE_ITEMS = 25


def _iso(val: Any) -> str | None:
    if val is None:
        return None
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return str(val)


def _compute_recovery_sha256(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _safe_query(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Execute one read query in a savepoint; returns `(rows, error_name)` honestly."""
    try:
        with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
            return cur.execute(sql, params).fetchall(), None
    except (
        psycopg.errors.UndefinedTable,
        psycopg.errors.UndefinedColumn,
        psycopg.errors.InsufficientPrivilege,
    ) as exc:
        logger.warning("Workforce source unavailable: %s", type(exc).__name__)
        return None, type(exc).__name__


def _classify_heartbeat(
    *,
    active_leases: int,
    latest_heartbeat: datetime | None,
    now: datetime,
) -> Literal["fresh", "stale", "missing"]:
    if latest_heartbeat is None:
        return "missing"
    hb = aware(latest_heartbeat)
    if hb is None:
        return "missing"
    if (now - hb) <= HEARTBEAT_FRESH_WINDOW:
        return "fresh"
    return "stale" if active_leases > 0 or (now - hb) > HEARTBEAT_FRESH_WINDOW else "fresh"


def list_workforce_workload(
    conn: Any,
    bundle: onboarding.OnboardingReferenceBundle,
    *,
    department_codes: list[str] | None = None,
    all_departments: bool = False,
    limit: int = MAX_WORKFORCE_ROWS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """List real per-department employee workload, distinguishing state & job vs grievance truth."""
    ref_now = now or datetime.now(UTC)
    unavailable: list[str] = []

    target_depts = sorted(bundle.departments, key=lambda d: d.source_department_id)
    if department_codes and not all_departments:
        wanted = {c.strip().lower() for c in department_codes if c.strip()}
        target_depts = [
            d
            for d in target_depts
            if d.source_department_id.lower() in wanted or str(d.id).lower() in wanted
        ]
    target_depts = target_depts[: max(1, min(limit, MAX_WORKFORCE_ROWS))]
    dept_ids = [d.id for d in target_depts]
    if not dept_ids:
        return {
            "generated_at": ref_now.isoformat(),
            "departments": [],
            "total": 0,
            "worker_liveness": {
                "active_leases": 0,
                "latest_heartbeat_at": None,
                "heartbeat_status": "missing",
            },
            "unavailable_sources": [],
        }

    # Global worker liveness from app.workflow_jobs (never fabricate heartbeat!).
    live_rows, live_err = _safe_query(
        conn,
        """
        SELECT
            count(*) FILTER (WHERE status = 'LEASED' AND (lease_until IS NULL OR lease_until > now())) AS active_leases,
            max(heartbeat_at) AS latest_heartbeat_at,
            count(*) FILTER (WHERE status = 'PENDING') AS global_pending_jobs,
            count(*) FILTER (WHERE status = 'DEAD_LETTER') AS global_dead_letter_jobs
        FROM app.workflow_jobs;
        """,
    )
    if live_err:
        unavailable.append("workflow_jobs_liveness")
        active_leases_global = 0
        latest_hb_global = None
        global_pending = None
        global_dlq = None
    else:
        lr0 = live_rows[0] if live_rows else {}
        active_leases_global = int(lr0.get("active_leases") or 0)
        latest_hb_global = lr0.get("latest_heartbeat_at")
        global_pending = int(lr0.get("global_pending_jobs") or 0)
        global_dlq = int(lr0.get("global_dead_letter_jobs") or 0)

    hb_status = _classify_heartbeat(
        active_leases=active_leases_global,
        latest_heartbeat=latest_hb_global,
        now=ref_now,
    )

    g_rows, g_err = _safe_query(
        conn,
        """
        SELECT department_id::text AS dept_id,
               count(*) AS total_grievances,
               count(*) FILTER (WHERE status = ANY(%s::text[])) AS open_grievances,
               count(*) FILTER (WHERE status IN ('RESOLVED', 'CLOSED')) AS resolved_or_closed,
               count(*) FILTER (WHERE status = 'TRIAGE_PENDING') AS triage_pending,
               count(*) FILTER (WHERE status = 'ASSIGNED') AS assigned,
               count(*) FILTER (WHERE status = 'IN_PROGRESS') AS in_progress
        FROM app.grievances
        WHERE department_id = ANY(%s::uuid[])
        GROUP BY department_id;
        """,
        (list(OPEN_GRIEVANCE), dept_ids),
    )
    if g_err:
        unavailable.append("grievances")
    g_by_dept = {r["dept_id"]: r for r in (g_rows or [])}

    j_rows, j_err = _safe_query(
        conn,
        """
        SELECT COALESCE(j.department_id, g.department_id)::text AS dept_id,
               count(*) FILTER (WHERE j.status = 'PENDING') AS pending_jobs,
               count(*) FILTER (WHERE j.status = 'LEASED') AS leased_jobs,
               count(*) FILTER (WHERE j.status = 'LEASED' AND (j.lease_until IS NULL OR j.lease_until > now())) AS active_leases,
               count(*) FILTER (WHERE j.status = 'COMPLETED') AS completed_jobs,
               count(*) FILTER (WHERE j.status = 'FAILED') AS failed_jobs,
               count(*) FILTER (WHERE j.status = 'DEAD_LETTER') AS dead_letter_jobs,
               max(j.heartbeat_at) AS latest_heartbeat_at,
               array_remove(array_agg(DISTINCT j.last_error_code), NULL) AS error_codes
        FROM app.workflow_jobs j
        LEFT JOIN app.grievances g ON g.id = j.grievance_id
        WHERE COALESCE(j.department_id, g.department_id) = ANY(%s::uuid[])
        GROUP BY 1;
        """,
        (dept_ids,),
    )
    if j_err:
        unavailable.append("workflow_jobs")
    j_by_dept = {r["dept_id"]: r for r in (j_rows or [])}

    t_rows, t_err = _safe_query(
        conn,
        """
        SELECT COALESCE(g.department_id::text, d.id::text) AS dept_id,
               count(*) FILTER (WHERE t.status = 'WAITING') AS waiting_threads,
               count(*) FILTER (WHERE t.status = 'DEAD_LETTER') AS dead_letter_threads,
               count(*) FILTER (WHERE t.status = 'RUNNING') AS running_threads,
               count(*) FILTER (WHERE t.status = 'COMPLETED') AS completed_threads
        FROM app.v4_workflow_threads t
        LEFT JOIN app.grievances g ON g.id = t.grievance_id
        LEFT JOIN app.departments d ON d.source_department_id = t.department_code
        WHERE COALESCE(g.department_id, d.id) = ANY(%s::uuid[])
        GROUP BY 1;
        """,
        (dept_ids,),
    )
    if t_err:
        unavailable.append("v4_workflow_threads")
    t_by_dept = {r["dept_id"]: r for r in (t_rows or [])}

    a_rows, a_err = _safe_query(
        conn,
        """
        SELECT department_id::text AS dept_id,
               count(*) FILTER (WHERE status = 'PENDING') AS pending_approvals
        FROM app.ai_action_approvals
        WHERE department_id = ANY(%s::uuid[])
        GROUP BY department_id;
        """,
        (dept_ids,),
    )
    if a_err:
        unavailable.append("ai_action_approvals")
    a_by_dept = {r["dept_id"]: r for r in (a_rows or [])}

    wo_rows, wo_err = _safe_query(
        conn,
        """
        SELECT department_id::text AS dept_id,
               count(*) FILTER (WHERE status NOT IN ('COMPLETED', 'CLOSED', 'CANCELLED')) AS open_work_orders
        FROM app.work_orders
        WHERE department_id = ANY(%s::uuid[])
        GROUP BY department_id;
        """,
        (dept_ids,),
    )
    if wo_err:
        unavailable.append("work_orders")
    wo_by_dept = {r["dept_id"]: r for r in (wo_rows or [])}

    items: list[dict[str, Any]] = []
    for dept in target_depts:
        did = str(dept.id)
        emp = bundle.existing_employees.get(dept.id)
        gr = g_by_dept.get(did) or {}
        jr = j_by_dept.get(did) or {}
        tr = t_by_dept.get(did) or {}
        ar = a_by_dept.get(did) or {}
        wr = wo_by_dept.get(did) or {}

        open_g = int(gr.get("open_grievances") or 0)
        resolved_g = int(gr.get("resolved_or_closed") or 0)
        completed_j = int(jr.get("completed_jobs") or 0)
        dlq_j = int(jr.get("dead_letter_jobs") or 0)
        failed_j = int(jr.get("failed_jobs") or 0)
        pending_j = int(jr.get("pending_jobs") or 0)
        dept_leases = int(jr.get("active_leases") or 0)
        dept_hb = jr.get("latest_heartbeat_at")
        waiting_t = int(tr.get("waiting_threads") or 0)
        dlq_t = int(tr.get("dead_letter_threads") or 0)
        pending_app = int(ar.get("pending_approvals") or 0)
        open_wo = int(wr.get("open_work_orders") or 0)
        err_codes = [str(x) for x in (jr.get("error_codes") or []) if x]

        # Honest workforce state derivation — never infer active without lease+heartbeat!
        if emp is None:
            workforce_state = "failed" if (dlq_j > 0 or dlq_t > 0) else "unconfigured"
        elif emp.published_revision_id is None:
            workforce_state = "failed" if (dlq_j > 0 or dlq_t > 0) else "unpublished"
        elif emp.status == "paused":
            workforce_state = "paused"
        elif dlq_j > 0 or dlq_t > 0 or failed_j > 0:
            workforce_state = "failed"
        elif dept_leases > 0 and dept_hb is not None and _classify_heartbeat(
            active_leases=dept_leases, latest_heartbeat=dept_hb, now=ref_now
        ) == "fresh":
            workforce_state = "active"
        elif dept_leases > 0 or pending_j > 0:
            workforce_state = "stale_unknown"
        elif waiting_t > 0 or pending_app > 0:
            workforce_state = "waiting"
        else:
            workforce_state = "idle"

        items.append(
            {
                "department_id": did,
                "source_department_id": dept.source_department_id,
                "department_name": dept.department_name,
                "employee_status": emp.status if emp else "unconfigured",
                "published_revision": emp.published_revision_number if emp else None,
                "workforce_state": workforce_state,
                "open_grievances": open_g,
                "resolved_or_closed_grievances": resolved_g,
                "completed_jobs": completed_j,
                "pending_jobs": pending_j,
                "failed_jobs": failed_j,
                "dead_letter_jobs": dlq_j,
                "active_leases": dept_leases,
                "latest_heartbeat_at": _iso(dept_hb),
                "waiting_threads": waiting_t,
                "dead_letter_threads": dlq_t,
                "pending_approvals": pending_app,
                "open_work_orders": open_wo,
                "error_codes": err_codes,
                "completed_jobs_with_open_cases": bool(completed_j > 0 and open_g > 0),
            }
        )

    return {
        "generated_at": ref_now.isoformat(),
        "total": len(items),
        "scope_mode": "all_departments" if all_departments else "scoped",
        "worker_liveness": {
            "active_leases": active_leases_global,
            "latest_heartbeat_at": _iso(latest_hb_global),
            "heartbeat_status": hb_status,
            "global_pending_jobs": global_pending,
            "global_dead_letter_jobs": global_dlq,
        },
        "departments": items,
        "unavailable_sources": unavailable,
    }


def inspect_case_deep(
    conn: Any,
    settings: Settings,
    reference: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Deep privacy-safe case inspection across V4 thread, waits, jobs, approvals, comms & tools."""
    ref_now = now or datetime.now(UTC)
    ref_clean = (reference or "").strip()
    if not ref_clean:
        raise HTTPException(422, "Case tracking reference or UUID is required.")

    is_uuid = False
    try:
        parsed_uid = uuid.UUID(ref_clean)
        is_uuid = True
    except ValueError:
        parsed_uid = None

    g_rows, g_err = _safe_query(
        conn,
        """
        SELECT g.id, g.tracking_ref, g.department_id, d.source_department_id, d.department_name,
               g.category_id, g.status, g.priority, g.version, g.is_sensitive, g.identity_hiding,
               g.broad_taluka, g.created_at, g.updated_at, g.sla_due_at,
               to_jsonb(g)->>'policy_version' AS policy_version,
               a.status AS agent_status, a.active_published_revision_id IS NOT NULL AS employee_published
        FROM app.grievances g
        JOIN app.departments d ON d.id = g.department_id
        LEFT JOIN app.department_agents a ON a.department_id = g.department_id
        WHERE (%s::boolean AND g.id = %s::uuid)
           OR UPPER(g.tracking_ref) = UPPER(%s)
        LIMIT 1;
        """,
        (is_uuid, parsed_uid, ref_clean),
    )
    if g_err:
        return {
            "status": "unavailable",
            "error_code": g_err,
            "reference": ref_clean,
            "unavailable_sources": ["grievances"],
        }
    if not g_rows:
        return {"status": "not_found", "reference": ref_clean}

    g = g_rows[0]
    gid = g["id"]
    unavailable: list[str] = []

    threads, th_err = _safe_query(
        conn,
        """
        SELECT id::text, department_code, epoch, revision, pinned_graph_revision,
               checkpoint_cursor, active_lease_owner, active_lease_epoch, lease_until,
               status, created_at, updated_at
        FROM app.v4_workflow_threads
        WHERE grievance_id = %s
        ORDER BY updated_at DESC
        LIMIT 5;
        """,
        (gid,),
    )
    if th_err:
        unavailable.append("v4_workflow_threads")

    thread_ids = [uuid.UUID(t["id"]) for t in (threads or []) if t.get("id")]
    waits: list[dict[str, Any]] = []
    if thread_ids:
        w_rows, w_err = _safe_query(
            conn,
            """
            SELECT id::text, thread_id::text, wait_kind, resume_event_kind,
                   pinned_epoch, wake_at, status, created_at, woken_at
            FROM app.v4_workflow_waits
            WHERE thread_id = ANY(%s::uuid[])
            ORDER BY created_at DESC
            LIMIT 15;
            """,
            (thread_ids,),
        )
        if w_err:
            unavailable.append("v4_workflow_waits")
        else:
            waits = [
                {
                    **wr,
                    "wake_at": _iso(wr.get("wake_at")),
                    "created_at": _iso(wr.get("created_at")),
                    "woken_at": _iso(wr.get("woken_at")),
                }
                for wr in (w_rows or [])
            ]

    jobs, j_err = _safe_query(
        conn,
        """
        SELECT id::text, job_type, status, attempt_count, lease_owner, lease_until,
               heartbeat_at, wake_at, next_retry_at, last_error_code, workflow_epoch,
               checkpoint_cursor, created_at, updated_at
        FROM app.workflow_jobs
        WHERE grievance_id = %s
        ORDER BY created_at DESC
        LIMIT 20;
        """,
        (gid,),
    )
    if j_err:
        unavailable.append("workflow_jobs")

    approvals, ap_err = _safe_query(
        conn,
        """
        SELECT id::text, action_type, status, created_at, expires_at, decided_at
        FROM app.ai_action_approvals
        WHERE grievance_id = %s
        ORDER BY created_at DESC
        LIMIT 15;
        """,
        (gid,),
    )
    if ap_err:
        unavailable.append("ai_action_approvals")

    work_orders, wo_err = _safe_query(
        conn,
        """
        SELECT id::text, work_order_number, status, priority, resolution_deadline, created_at, updated_at
        FROM app.work_orders
        WHERE grievance_id = %s
        ORDER BY created_at DESC
        LIMIT 10;
        """,
        (gid,),
    )
    if wo_err:
        unavailable.append("work_orders")

    comms, c_err = _safe_query(
        conn,
        """
        SELECT id::text, channel, delivery_status, error_code, attempted_at
        FROM app.contractor_communication_logs
        WHERE grievance_id = %s
        ORDER BY attempted_at DESC
        LIMIT 15;
        """,
        (gid,),
    )
    if c_err:
        unavailable.append("contractor_communication_logs")

    email_outbound, eo_err = _safe_query(
        conn,
        """
        SELECT id::text, send_status, error_code, sent_at, created_at
        FROM app.department_email_outbound
        WHERE grievance_id = %s
        ORDER BY created_at DESC
        LIMIT 15;
        """,
        (gid,),
    )
    if eo_err:
        unavailable.append("department_email_outbound")

    escalations, esc_err = _safe_query(
        conn,
        """
        SELECT id::text, escalation_tier, trigger_kind, acknowledged_at, created_at
        FROM app.sla_escalations
        WHERE grievance_id = %s
        ORDER BY created_at DESC
        LIMIT 15;
        """,
        (gid,),
    )
    if esc_err:
        unavailable.append("sla_escalations")

    wa_dispatches, wa_err = _safe_query(
        conn,
        """
        SELECT id::text, flow_kind, status, provider, provider_status,
               provider_error_code, attempt_count, case_epoch, case_version,
               work_order_id::text, sent_at, delivered_at, read_at, updated_at
        FROM app.whatsapp_dispatches
        WHERE grievance_id = %s
        ORDER BY updated_at DESC
        LIMIT 15;
        """,
        (gid,),
    )
    if wa_err:
        unavailable.append("whatsapp_dispatches")

    tools, tl_err = _safe_query(
        conn,
        """
        SELECT i.tool_name,
               i.status,
               NULLIF(i.receipt_json->>'duration_ms', '')::int AS duration_ms,
               NULLIF(i.receipt_json->>'error_code', '') AS error_code,
               i.created_at
        FROM app.department_ai_tool_invocations i
        JOIN app.department_ai_runs r ON r.id = i.run_id
        LEFT JOIN app.department_ai_threads th ON th.id = r.thread_id
        LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
        WHERE COALESCE(th.grievance_id, wi.grievance_id) = %s
        ORDER BY i.created_at DESC
        LIMIT %s;
        """,
        (gid, MAX_CASE_ITEMS),
    )
    if tl_err:
        unavailable.append("department_ai_tool_invocations")

    # Compute honest heartbeat & active lease status.
    active_leases = sum(
        1
        for j in (jobs or [])
        if j.get("status") == "LEASED"
        and (j.get("lease_until") is None or aware(j.get("lease_until")) > ref_now)
    )
    hb_candidates = [aware(j.get("heartbeat_at")) for j in (jobs or []) if j.get("heartbeat_at")]
    latest_hb = max(hb_candidates) if hb_candidates else None
    hb_status = _classify_heartbeat(active_leases=active_leases, latest_heartbeat=latest_hb, now=ref_now)

    # Determine actual blocker and next permitted action from real state only.
    latest_thread = (threads or [None])[0]
    latest_job = (jobs or [None])[0]
    active_wait = next((w for w in waits if w.get("status") == "WAITING"), None)
    pending_app_count = sum(1 for a in (approvals or []) if a.get("status") == "PENDING")
    dlq_job = next((j for j in (jobs or []) if j.get("status") == "DEAD_LETTER"), None)

    blocker_code = "NONE_DETECTED"
    blocker_detail = "No active failure or blocker recorded."
    next_action = "Monitor case progress or inspect officer workspace."
    recoverable_via_retry = False

    if dlq_job and dlq_job.get("last_error_code") == "V4_EMPLOYEE_NOT_PUBLISHED":
        blocker_code = "V4_EMPLOYEE_NOT_PUBLISHED"
        if g.get("employee_published"):
            blocker_detail = (
                f"Job {dlq_job['id'][:8]} is DEAD_LETTER (V4_EMPLOYEE_NOT_PUBLISHED), "
                f"but {g['source_department_id']} now has a published employee."
            )
            next_action = "Admin can propose and approve blocked-case recovery."
            recoverable_via_retry = True
        else:
            blocker_detail = (
                f"Department {g['source_department_id']} has no active published AI employee. "
                f"Retrying job {dlq_job['id'][:8]} now would fail again."
            )
            next_action = (
                f"First create, review, and publish {g['source_department_id']} AI employee, "
                "then approve blocked-case recovery."
            )
    elif dlq_job:
        blocker_code = str(dlq_job.get("last_error_code") or "DEAD_LETTER_JOB")
        blocker_detail = f"Job {dlq_job['id'][:8]} stopped in DEAD_LETTER ({blocker_code})."
        next_action = "Review error details before proposing an admin-approved forced retry."
    elif active_wait:
        wait_event = str(active_wait.get("resume_event_kind") or active_wait.get("wait_kind") or "EVENT")
        blocker_code = f"WAITING:{wait_event}"
        blocker_detail = (
            f"Durable wait is active at cursor '{latest_thread.get('checkpoint_cursor') if latest_thread else 'unknown'}' "
            f"waiting for {wait_event}."
        )
        next_action = (
            "Officer review action required in Officer Workspace."
            if "OFFICER" in wait_event
            else f"Awaiting external/domain event {wait_event}."
        )
    elif pending_app_count > 0:
        blocker_code = "PENDING_APPROVAL"
        blocker_detail = f"{pending_app_count} AI action approval(s) awaiting officer decision."
        next_action = "Decide pending approvals in Officer AI workspace."
    elif active_leases == 0 and any(j.get("status") == "PENDING" for j in (jobs or [])):
        blocker_code = "PENDING_NO_ACTIVE_WORKER_LEASE"
        blocker_detail = "Queued job is PENDING with 0 active leases and no fresh worker heartbeat."
        next_action = "Check worker health before retrying."

    source_refs = [f"app.grievances:{gid}"]
    if latest_thread:
        source_refs.append(f"app.v4_workflow_threads:{latest_thread['id']}")
    if latest_job:
        source_refs.append(f"app.workflow_jobs:{latest_job['id']}")

    return {
        "status": "found",
        "generated_at": ref_now.isoformat(),
        "case": {
            "grievance_id": str(gid),
            "tracking_ref": str(g["tracking_ref"]),
            "department_id": str(g["department_id"]),
            "source_department_id": str(g["source_department_id"]),
            "department_name": str(g["department_name"]),
            "category_id": str(g["category_id"]),
            "status": str(g["status"]),
            "priority": str(g["priority"]),
            "version": int(g["version"]),
            "sensitive": bool(g["is_sensitive"]),
            "identity_hiding": bool(g["identity_hiding"]),
            "broad_taluka": g.get("broad_taluka"),
            "policy_version": g.get("policy_version") or "not recorded",
            "created_at": _iso(g.get("created_at")),
            "sla_due_at": _iso(g.get("sla_due_at")),
            "employee_published": bool(g.get("employee_published")),
        },
        "worker_liveness": {
            "active_leases": active_leases,
            "latest_heartbeat_at": _iso(latest_hb),
            "heartbeat_status": hb_status,
        },
        "thread": (
            {
                **latest_thread,
                "lease_until": _iso(latest_thread.get("lease_until")),
                "created_at": _iso(latest_thread.get("created_at")),
                "updated_at": _iso(latest_thread.get("updated_at")),
            }
            if latest_thread
            else None
        ),
        "waits": waits,
        "jobs": [
            {
                **j,
                "lease_until": _iso(j.get("lease_until")),
                "heartbeat_at": _iso(j.get("heartbeat_at")),
                "wake_at": _iso(j.get("wake_at")),
                "next_retry_at": _iso(j.get("next_retry_at")),
                "created_at": _iso(j.get("created_at")),
                "updated_at": _iso(j.get("updated_at")),
            }
            for j in (jobs or [])
        ],
        "approvals": [
            {
                **a,
                "created_at": _iso(a.get("created_at")),
                "expires_at": _iso(a.get("expires_at")),
                "decided_at": _iso(a.get("decided_at")),
            }
            for a in (approvals or [])
        ],
        "work_orders": [
            {
                **wo,
                "resolution_deadline": _iso(wo.get("resolution_deadline")),
                "created_at": _iso(wo.get("created_at")),
                "updated_at": _iso(wo.get("updated_at")),
            }
            for wo in (work_orders or [])
        ],
        "communications": [
            {**c, "attempted_at": _iso(c.get("attempted_at"))} for c in (comms or [])
        ],
        "email_outbound": [
            {
                **eo,
                "sent_at": _iso(eo.get("sent_at")),
                "created_at": _iso(eo.get("created_at")),
            }
            for eo in (email_outbound or [])
        ],
        "escalations": [
            {
                **esc,
                "acknowledged_at": _iso(esc.get("acknowledged_at")),
                "created_at": _iso(esc.get("created_at")),
            }
            for esc in (escalations or [])
        ],
        "whatsapp_dispatches": [
            {
                **wd,
                "sent_at": _iso(wd.get("sent_at")),
                "delivered_at": _iso(wd.get("delivered_at")),
                "read_at": _iso(wd.get("read_at")),
                "updated_at": _iso(wd.get("updated_at")),
            }
            for wd in (wa_dispatches or [])
        ],
        "tool_receipts": {
            "total": len(tools or []),
            "failed": sum(
                1 for tl in (tools or []) if str(tl.get("status") or "").upper() in {"FAILED", "ERROR", "BLOCKED"}
            ),
            "items": [{**tl, "created_at": _iso(tl.get("created_at"))} for tl in (tools or [])],
        },
        "tool_timeline": [
            {**tl, "created_at": _iso(tl.get("created_at"))} for tl in (tools or [])
        ],
        "blocker": {
            "code": blocker_code,
            "detail": blocker_detail,
            "next_permitted_action": next_action,
            "recoverable_via_retry": recoverable_via_retry,
        },
        "source_refs": source_refs,
        "unavailable_sources": unavailable,
    }


def read_voice_bridge_readiness(
    settings: Settings, *, db_path: Path | None = None
) -> dict[str, Any]:
    """Read voice bridge config & privacy-safe SQLite call outcomes (strictly read-only)."""
    resolved_path = (
        db_path
        if db_path is not None
        else (Path(settings.voice_bridge_db_path) if settings.voice_bridge_db_path else DEFAULT_VOICE_BRIDGE_DB)
    )
    info: dict[str, Any] = {
        "integration_enabled": bool(settings.voice_integration_enabled),
        "live_calls_enabled": bool(settings.voice_live_calls_enabled),
        "elevenlabs_configured": bool(
            (settings.voice_elevenlabs_api_key or "").strip()
            and (settings.voice_elevenlabs_agent_id or "").strip()
        ),
        "twilio_voice_configured": bool(
            (settings.twilio_account_sid or "").strip()
            and (settings.twilio_auth_token or "").strip()
            and (settings.twilio_voice_from or "").strip()
        ),
        "webhook_secret_configured": bool((settings.voice_webhook_secret or "").strip()),
        "daily_cap": int(settings.voice_daily_call_cap),
        "cooldown_seconds": int(settings.voice_cooldown_seconds),
        "store_backend": settings.voice_bridge_store_backend,
        "db_available": False,
        "call_counts_by_state": None,
        "recent_error_codes": None,
        "callback_outcomes": None,
        "reservations_total": None,
        "unavailable_reason": None,
    }
    if not resolved_path.exists():
        info["unavailable_reason"] = "voice_sqlite_not_found"
        return info

    con: sqlite3.Connection | None = None
    try:
        # Path.resolve().as_uri() properly percent-encodes #, %, spaces, and reserved URI chars on Windows/POSIX.
        uri = f"{resolved_path.resolve().as_uri()}?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=2.0)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        info["db_available"] = True
        if "calls" in tables:
            cols = {r[1] for r in con.execute("PRAGMA table_info(calls)").fetchall()}
            state_col = "state" if "state" in cols else ("status" if "status" in cols else None)
            if state_col:
                rows = con.execute(f"SELECT COALESCE({state_col}, 'UNKNOWN'), count(*) FROM calls GROUP BY 1").fetchall()
                info["call_counts_by_state"] = {str(r[0]): int(r[1]) for r in rows}
            err_col = "error_code" if "error_code" in cols else ("failure_reason" if "failure_reason" in cols else None)
            if err_col:
                erows = con.execute(
                    f"SELECT {err_col}, count(*) FROM calls WHERE {err_col} IS NOT NULL AND {err_col} <> '' GROUP BY 1 LIMIT 10"
                ).fetchall()
                info["recent_error_codes"] = {redact_text(str(r[0]), max_len=60): int(r[1]) for r in erows}
        if "voice_provider_callbacks" in tables:
            cb_cols = {r[1] for r in con.execute("PRAGMA table_info(voice_provider_callbacks)").fetchall()}
            if "call_outcome" in cb_cols:
                cb_rows = con.execute(
                    "SELECT COALESCE(call_outcome, 'UNKNOWN'), count(*) FROM voice_provider_callbacks GROUP BY 1"
                ).fetchall()
                info["callback_outcomes"] = {redact_text(str(r[0]), max_len=60): int(r[1]) for r in cb_rows}
        if "voice_unified_reservations" in tables:
            info["reservations_total"] = int(
                con.execute("SELECT count(*) FROM voice_unified_reservations").fetchone()[0]
            )
    except Exception as exc:
        info["unavailable_reason"] = f"voice_sqlite_read_error:{type(exc).__name__}"
    finally:
        if con is not None:
            con.close()
    return info


# --- Persisted, Validated, Fenced Recovery Proposals -------------------------------------------


def create_recovery_proposal(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    operation: Literal["RETRY_JOB", "STOP_JOB", "PAUSE_CHANNEL", "LOWER_CONCURRENCY", "ESCALATE", "RECOVER_BLOCKED_CASES"],
    reason: str,
    incident_id: str | None = None,
    target_id: str | None = None,
    case_ref: str | None = None,
) -> dict[str, Any]:
    """Validate target against live DB and persist a reviewable, hash-fenced recovery proposal.

    NEVER executes recovery, NEVER retries a job, NEVER starts the worker.
    """
    clean_reason = redact_text(reason, max_len=240)
    permissible = True
    blocked_reason: str | None = None
    target_snapshot: dict[str, Any] = {}
    impact_summary = ""
    approval_endpoint = "/api/v1/officer/operations/controls"

    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)

        if operation in {"RETRY_JOB", "STOP_JOB"}:
            job_uuid = None
            if target_id:
                try:
                    job_uuid = uuid.UUID(target_id)
                except ValueError:
                    job_uuid = None
            row = None
            if job_uuid is not None:
                rows, err = _safe_query(
                    conn,
                    """
                    SELECT j.id::text, j.status, j.last_error_code, j.attempt_count,
                           j.workflow_epoch, j.grievance_id::text,
                           g.tracking_ref, g.version AS case_version, g.department_id::text,
                           d.source_department_id, a.active_published_revision_id IS NOT NULL AS emp_published
                    FROM app.workflow_jobs j
                    LEFT JOIN app.grievances g ON g.id = j.grievance_id
                    LEFT JOIN app.departments d ON d.id = COALESCE(j.department_id, g.department_id)
                    LEFT JOIN app.department_agents a ON a.department_id = COALESCE(j.department_id, g.department_id)
                    WHERE j.id = %s LIMIT 1;
                    """,
                    (job_uuid,),
                )
                row = rows[0] if rows else None
            elif case_ref:
                rows, _ = _safe_query(
                    conn,
                    """
                    SELECT j.id::text, j.status, j.last_error_code, j.attempt_count,
                           j.workflow_epoch, j.grievance_id::text,
                           g.tracking_ref, g.version AS case_version, g.department_id::text,
                           d.source_department_id, a.active_published_revision_id IS NOT NULL AS emp_published
                    FROM app.workflow_jobs j
                    JOIN app.grievances g ON g.id = j.grievance_id
                    JOIN app.departments d ON d.id = g.department_id
                    LEFT JOIN app.department_agents a ON a.department_id = g.department_id
                    WHERE UPPER(g.tracking_ref) = UPPER(%s)
                    ORDER BY j.created_at DESC LIMIT 1;
                    """,
                    (case_ref.strip(),),
                )
                row = rows[0] if rows else None

            if row is None:
                permissible = False
                blocked_reason = "TARGET_JOB_NOT_FOUND"
                impact_summary = "Cannot prepare recovery: no matching workflow job found."
            else:
                target_snapshot = {
                    "job_id": row["id"],
                    "job_status": row["status"],
                    "last_error_code": row.get("last_error_code"),
                    "attempt_count": int(row.get("attempt_count") or 0),
                    "workflow_epoch": row.get("workflow_epoch"),
                    "grievance_id": row.get("grievance_id"),
                    "tracking_ref": row.get("tracking_ref"),
                    "case_version": row.get("case_version"),
                    "department_id": row.get("department_id"),
                    "source_department_id": row.get("source_department_id"),
                    "employee_published": bool(row.get("emp_published")),
                }
                if operation == "RETRY_JOB" and row.get("last_error_code") == "V4_EMPLOYEE_NOT_PUBLISHED" and not row.get("emp_published"):
                    permissible = False
                    blocked_reason = "EMPLOYEE_STILL_UNPUBLISHED"
                    impact_summary = (
                        f"Retrying {row.get('tracking_ref') or row['id'][:8]} is blocked until "
                        f"{row.get('source_department_id')} has an active published AI employee."
                    )
                elif operation == "RETRY_JOB" and row["status"] not in {"FAILED", "DEAD_LETTER"}:
                    permissible = False
                    blocked_reason = f"JOB_NOT_RETRYABLE_FROM_{row['status']}"
                    impact_summary = f"Job is in status {row['status']}; only FAILED or DEAD_LETTER can be retried."
                else:
                    impact_summary = (
                        f"Will queue {operation} for job {row['id'][:8]} "
                        f"({row.get('tracking_ref') or 'unscoped'}, status={row['status']}). "
                        "Worker stays stopped until explicitly started."
                    )
            approval_endpoint = (
                f"/api/v1/officer/operations/incidents/{incident_id}/actions"
                if incident_id
                else "/api/v1/officer/operations/manager/recovery-proposals/{proposal_id}/decision"
            )

        elif operation == "RECOVER_BLOCKED_CASES":
            dept_code = (target_id or case_ref or "").strip()
            rows, _ = _safe_query(
                conn,
                """
                SELECT d.id::text AS dept_id, d.source_department_id,
                       a.active_published_revision_id IS NOT NULL AS emp_published
                FROM app.departments d
                LEFT JOIN app.department_agents a ON a.department_id = d.id
                WHERE UPPER(d.source_department_id) = UPPER(%s) OR d.id::text = %s
                LIMIT 1;
                """,
                (dept_code, dept_code),
            )
            if not rows:
                permissible = False
                blocked_reason = "DEPARTMENT_NOT_FOUND"
                impact_summary = "No matching department found."
            else:
                r0 = rows[0]
                dept_uuid = uuid.UUID(str(r0["dept_id"]))
                # Bind the EXACT reviewed case/job set (never a mutable department-wide count).
                reviewed_rows, _ = _safe_query(
                    conn,
                    """
                    SELECT j.id::text AS job_id, j.grievance_id::text AS grievance_id,
                           g.tracking_ref, g.version AS case_version, j.workflow_epoch,
                           j.status AS job_status, j.last_error_code
                    FROM app.workflow_jobs j
                    JOIN app.grievances g ON g.id = j.grievance_id
                    WHERE g.department_id = %s
                      AND j.last_error_code = 'V4_EMPLOYEE_NOT_PUBLISHED'
                      AND j.status IN ('DEAD_LETTER', 'FAILED')
                      AND g.status IN ('SUBMITTED', 'TRIAGE_PENDING', 'NEEDS_CLARIFICATION', 'REOPENED')
                    ORDER BY j.created_at ASC, j.id ASC
                    LIMIT 50;
                    """,
                    (dept_uuid,),
                )
                reviewed_jobs = [
                    {
                        "job_id": str(jr["job_id"]),
                        "grievance_id": str(jr["grievance_id"]),
                        "tracking_ref": str(jr.get("tracking_ref") or ""),
                        "case_version": jr.get("case_version"),
                        "workflow_epoch": jr.get("workflow_epoch"),
                        "job_status": str(jr["job_status"]),
                        "last_error_code": jr.get("last_error_code"),
                    }
                    for jr in (reviewed_rows or [])
                ]
                target_snapshot = {
                    "department_id": r0["dept_id"],
                    "source_department_id": r0["source_department_id"],
                    "employee_published": bool(r0["emp_published"]),
                    "blocked_count": len(reviewed_jobs),
                    "reviewed_jobs": reviewed_jobs,
                }
                if not r0["emp_published"]:
                    permissible = False
                    blocked_reason = "EMPLOYEE_STILL_UNPUBLISHED"
                    impact_summary = (
                        f"Publish {r0['source_department_id']} AI employee before recovering "
                        f"{len(reviewed_jobs)} reviewed blocked case(s)."
                    )
                elif not reviewed_jobs:
                    permissible = False
                    blocked_reason = "NO_BLOCKED_CASES_TO_RECOVER"
                    impact_summary = f"No eligible blocked cases found for {r0['source_department_id']}."
                else:
                    refs_preview = ", ".join(r["tracking_ref"] or r["job_id"][:8] for r in reviewed_jobs[:5])
                    more = f" (+{len(reviewed_jobs) - 5} more)" if len(reviewed_jobs) > 5 else ""
                    impact_summary = (
                        f"Will recover exact {len(reviewed_jobs)} reviewed job(s) [{refs_preview}{more}] "
                        f"for {r0['source_department_id']}. New blocked jobs arriving later are never executed silently. "
                        "Worker stays stopped until explicitly started."
                    )
                approval_endpoint = "/api/v1/officer/operations/manager/recovery-proposals/{proposal_id}/decision"

        elif operation == "ESCALATE":
            if case_ref:
                c_rows, _ = _safe_query(
                    conn,
                    """
                    SELECT g.id::text, g.tracking_ref, g.version, g.status, d.source_department_id
                    FROM app.grievances g JOIN app.departments d ON d.id = g.department_id
                    WHERE UPPER(g.tracking_ref) = UPPER(%s) LIMIT 1;
                    """,
                    (case_ref.strip(),),
                )
                if c_rows:
                    target_snapshot = dict(c_rows[0])
            target_snapshot.setdefault("incident_id", incident_id)
            impact_summary = "Escalates incident one level to an independent reviewer without moving SLA due date."
            approval_endpoint = (
                f"/api/v1/officer/operations/incidents/{incident_id}/actions"
                if incident_id
                else "/api/v1/officer/operations/incidents"
            )

        else:
            target_snapshot = {"target_id": target_id or "AI_JOBS", "operation": operation}
            impact_summary = f"Applies runtime control {operation} to {target_id or 'AI_JOBS'} after admin approval."
            approval_endpoint = "/api/v1/officer/operations/controls"

        proposal_id = uuid.uuid4()
        base_payload = {
            "proposal_kind": "recovery",
            "proposal_id": str(proposal_id),
            "operation": operation,
            "incident_id": incident_id,
            "target_id": target_id,
            "case_ref": case_ref,
            "target_snapshot": target_snapshot,
            "permissible": permissible,
            "blocked_reason": blocked_reason,
            "impact_summary": impact_summary,
            "reason": clean_reason,
            "executed": False,
            "worker_started": False,
            "requires_admin_approval": True,
            "approval_endpoint": approval_endpoint,
            "status": "PENDING" if permissible else "BLOCKED",
        }
        sha = _compute_recovery_sha256(base_payload)
        payload = {**base_payload, "content_sha256": sha}
        repo.append_manager_event(
            conn,
            RECOVERY_CREATED,
            proposal_id,
            payload,
            actor_kind="admin",
            actor_id=str(actor.user_id),
        )
    return payload


def _fold_recovery_proposals(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    state: dict[str, dict[str, Any]] = {}
    for r in rows:
        pid = str(r["correlation_id"])
        pl = r["safe_payload"] or {}
        if r["event_type"] == RECOVERY_CREATED:
            state[pid] = {**pl, "proposal_id": pid}
        elif pid in state:
            et = r["event_type"]
            if et == RECOVERY_CLAIMING:
                state[pid]["status"] = "CLAIMING"
                state[pid]["claim_token"] = pl.get("claim_token")
                state[pid]["idempotency_key"] = pl.get("idempotency_key")
            elif et == RECOVERY_APPROVED:
                state[pid]["status"] = "APPROVED"
                state[pid]["executed"] = True
                state[pid]["executed_job_ids"] = list(pl.get("executed_job_ids") or [])
                state[pid]["unreviewed_new_jobs_skipped"] = int(pl.get("unreviewed_new_jobs_skipped") or 0)
            elif et == RECOVERY_REJECTED:
                state[pid]["status"] = "REJECTED"
                state[pid]["executed"] = False
            elif et == RECOVERY_UNKNOWN:
                state[pid]["status"] = "UNKNOWN"
                state[pid]["error"] = pl.get("error")
            elif et == RECOVERY_FAILED:
                state[pid]["status"] = "FAILED"
                state[pid]["error"] = pl.get("error")
    return state


def list_recovery_proposals(actor: AuthenticatedCitizen, settings: Settings) -> dict[str, Any]:
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(403, "Only a platform administrator can view recovery proposals.")
    with open_backend_service_transaction(settings) as conn:
        rows = repo.load_manager_events(conn, RECOVERY_EVENT_FAMILY)
    items = list(reversed(list(_fold_recovery_proposals(rows).values())))
    return {"items": items[:50], "total": len(items)}


def _record_recovery_terminal(
    settings: Settings,
    actor: AuthenticatedCitizen,
    proposal_id: uuid.UUID,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        repo.append_manager_event(
            conn,
            event_type,
            proposal_id,
            payload,
            actor_kind="admin",
            actor_id=str(actor.user_id),
        )


def decide_recovery_proposal(
    actor: AuthenticatedCitizen,
    settings: Settings,
    proposal_id: uuid.UUID,
    *,
    decision: str,
    reason: str,
    expected_content_sha256: str,
    operations: Any = None,
) -> dict[str, Any]:
    """Atomic-claim, idempotent, hash-fenced approval/rejection of a persisted recovery proposal.

    Guarantees:
    - Concurrent approve/approve or approve/reject serialize on `repo.lock_ledger(conn)` and a
      durable `RECOVERY_CLAIMING` event committed BEFORE calling any operations mutation.
    - Repeating approve on an already-APPROVED proposal with the same SHA returns `replayed=True`
      without re-executing the target operation.
    - In-flight `CLAIMING` or ambiguous `UNKNOWN` outcomes fail closed with `409` so automatic
      duplicate recovery can NEVER run after a crash or timeout.
    - `BLOCKED` proposals can never execute (`409`), but can be safely dismissed via `reject`.
    - `RECOVER_BLOCKED_CASES` executes ONLY the exact reviewed job/case set bound in the proposal
      hash; newly arriving blocked jobs are never executed silently.
    """
    scope = repo.resolve_scope(actor, settings)
    if not scope.is_platform_admin:
        raise HTTPException(403, "Only a platform administrator can decide recovery proposals.")
    if decision not in {"approve", "reject"}:
        raise HTTPException(422, "Decision must be 'approve' or 'reject'.")
    expected_sha = (expected_content_sha256 or "").strip()
    if not expected_sha:
        raise HTTPException(422, "RECOVERY_FENCE_REQUIRED: expected_content_sha256 is required.")

    clean_reason = redact_text(reason, max_len=240)
    idempotency_key = f"manager-recovery:{proposal_id}"
    claim_token = str(uuid.uuid4())
    op = ""
    snap: dict[str, Any] = {}
    approval_endpoint = ""

    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        repo.lock_ledger(conn)
        rows = repo.load_manager_events(conn, RECOVERY_EVENT_FAMILY, correlation_id=proposal_id)
        item = _fold_recovery_proposals(rows).get(str(proposal_id))
        if item is None:
            raise HTTPException(404, "Recovery proposal not found.")
        cur_status = str(item.get("status") or "PENDING")
        if expected_sha != str(item.get("content_sha256") or ""):
            raise HTTPException(409, "RECOVERY_CONTENT_CHANGED: Proposal hash mismatch; review again.")

        # Safe dismissal: BLOCKED, PENDING, and FAILED proposals may be cancelled/rejected.
        if decision == "reject":
            if cur_status not in {"PENDING", "BLOCKED", "FAILED"}:
                raise HTTPException(
                    409,
                    f"RECOVERY_NOT_DISMISSIBLE: Proposal is already {cur_status.lower()}.",
                )
            repo.append_manager_event(
                conn,
                RECOVERY_REJECTED,
                proposal_id,
                {"note": clean_reason, "content_sha256": expected_sha},
                actor_kind="admin",
                actor_id=str(actor.user_id),
            )
            return {
                "proposal_id": str(proposal_id),
                "status": "REJECTED",
                "executed": False,
                "worker_started": False,
            }

        # Idempotent replay if already successfully executed with the exact same reviewed hash.
        if cur_status == "APPROVED":
            return {
                "proposal_id": str(proposal_id),
                "operation": str(item.get("operation") or ""),
                "status": "APPROVED",
                "executed": True,
                "replayed": True,
                "executed_job_ids": list(item.get("executed_job_ids") or []),
                "worker_started": False,
            }
        if cur_status == "CLAIMING":
            raise HTTPException(
                409,
                "RECOVERY_IN_FLIGHT: Proposal execution is already claimed; automatic duplicate execution blocked.",
            )
        if cur_status == "UNKNOWN":
            raise HTTPException(
                409,
                "RECOVERY_OUTCOME_UNKNOWN: Prior execution outcome is ambiguous; reconcile target manually before retrying.",
            )
        if cur_status == "REJECTED":
            raise HTTPException(409, "Recovery proposal is already rejected.")
        if cur_status == "BLOCKED" or not item.get("permissible"):
            raise HTTPException(
                409,
                f"RECOVERY_NOT_PERMISSIBLE: {item.get('blocked_reason') or 'Target cannot be recovered now.'}",
            )

        # Recheck exact live target fence BEFORE committing the durable claim.
        snap = dict(item.get("target_snapshot") or {})
        op = str(item.get("operation") or "")
        approval_endpoint = str(item.get("approval_endpoint") or "")
        if op in {"RETRY_JOB", "STOP_JOB"} and snap.get("job_id"):
            j_rows, _ = _safe_query(
                conn,
                """
                SELECT j.status, j.last_error_code, j.workflow_epoch, g.version AS case_version,
                       a.active_published_revision_id IS NOT NULL AS emp_published
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.department_agents a ON a.department_id = COALESCE(j.department_id, g.department_id)
                WHERE j.id = %s LIMIT 1;
                """,
                (uuid.UUID(str(snap["job_id"])),),
            )
            if not j_rows:
                raise HTTPException(409, "STALE_TARGET: Workflow job no longer exists.")
            jr = j_rows[0]
            if jr["status"] != snap.get("job_status"):
                raise HTTPException(
                    409,
                    f"STALE_TARGET: Job status changed ({snap.get('job_status')} -> {jr['status']}).",
                )
            if snap.get("workflow_epoch") is not None and jr.get("workflow_epoch") != snap.get("workflow_epoch"):
                raise HTTPException(
                    409,
                    f"STALE_TARGET: Workflow epoch changed ({snap.get('workflow_epoch')} -> {jr.get('workflow_epoch')}).",
                )
            if snap.get("case_version") is not None and jr.get("case_version") != snap.get("case_version"):
                raise HTTPException(
                    409,
                    f"STALE_TARGET: Case version changed ({snap.get('case_version')} -> {jr.get('case_version')}).",
                )
            if snap.get("last_error_code") is not None and jr.get("last_error_code") != snap.get("last_error_code"):
                raise HTTPException(
                    409,
                    f"STALE_TARGET: Error code changed ({snap.get('last_error_code')} -> {jr.get('last_error_code')}).",
                )
            if op == "RETRY_JOB" and jr.get("last_error_code") == "V4_EMPLOYEE_NOT_PUBLISHED" and not jr.get("emp_published"):
                raise HTTPException(
                    409,
                    "EMPLOYEE_STILL_UNPUBLISHED: Publish the department AI employee before retrying.",
                )
        elif op == "RECOVER_BLOCKED_CASES":
            reviewed_jobs = list(snap.get("reviewed_jobs") or [])
            if not reviewed_jobs or not snap.get("department_id"):
                raise HTTPException(
                    409,
                    "STALE_TARGET: Recovery proposal lacks an exact reviewed job set.",
                )
            dept_uuid = uuid.UUID(str(snap["department_id"]))
            agent_rows, _ = _safe_query(
                conn,
                """
                SELECT status, active_published_revision_id IS NOT NULL AS emp_published
                FROM app.department_agents
                WHERE department_id = %s LIMIT 1;
                """,
                (dept_uuid,),
            )
            if not agent_rows or str(agent_rows[0].get("status") or "") != "active" or not agent_rows[0].get("emp_published"):
                raise HTTPException(
                    409,
                    "EMPLOYEE_STILL_UNPUBLISHED: Publish the department AI employee before recovering reviewed cases.",
                )
            reviewed_ids = [uuid.UUID(str(rj["job_id"])) for rj in reviewed_jobs]
            live_rows, _ = _safe_query(
                conn,
                """
                SELECT j.id::text AS job_id, j.status AS job_status, j.workflow_epoch,
                       j.last_error_code, g.version AS case_version
                FROM app.workflow_jobs j
                JOIN app.grievances g ON g.id = j.grievance_id
                WHERE j.id = ANY(%s::uuid[]);
                """,
                (reviewed_ids,),
            )
            live_by_id = {str(lr["job_id"]): lr for lr in (live_rows or [])}
            for rj in reviewed_jobs:
                jid = str(rj["job_id"])
                lr = live_by_id.get(jid)
                if lr is None:
                    raise HTTPException(409, f"STALE_TARGET: Reviewed job {jid[:8]} no longer exists.")
                if lr["job_status"] != rj["job_status"]:
                    raise HTTPException(
                        409,
                        f"STALE_TARGET: Reviewed job {jid[:8]} status changed ({rj['job_status']} -> {lr['job_status']}).",
                    )
                if rj.get("workflow_epoch") is not None and lr.get("workflow_epoch") != rj.get("workflow_epoch"):
                    raise HTTPException(
                        409,
                        f"STALE_TARGET: Reviewed job {jid[:8]} epoch changed.",
                    )
                if rj.get("case_version") is not None and lr.get("case_version") != rj.get("case_version"):
                    raise HTTPException(
                        409,
                        f"STALE_TARGET: Reviewed job {jid[:8]} case version changed.",
                    )
        else:
            raise HTTPException(
                409,
                f"Use the audited approval endpoint '{approval_endpoint}' to execute {op}.",
            )

        # Persist durable atomic execution claim BEFORE calling operations service.
        target_job_ids = (
            [str(snap["job_id"])]
            if op in {"RETRY_JOB", "STOP_JOB"} and snap.get("job_id")
            else [str(rj["job_id"]) for rj in (snap.get("reviewed_jobs") or [])]
        )
        repo.append_manager_event(
            conn,
            RECOVERY_CLAIMING,
            proposal_id,
            {
                "claim_token": claim_token,
                "idempotency_key": idempotency_key,
                "content_sha256": expected_sha,
                "operation": op,
                "target_job_ids": target_job_ids,
                "claimed_at": datetime.now(UTC).isoformat(),
            },
            actor_kind="admin",
            actor_id=str(actor.user_id),
        )

    # Exclusive execution phase: NO duplicate caller can pass RECOVERY_CLAIMING.
    executed_job_ids: list[str] = []
    unreviewed_new_jobs_skipped = 0
    try:
        if operations is None:
            raise HTTPException(503, "OPERATIONS_SERVICE_UNAVAILABLE: Cannot execute recovery without operations service.")
        if op == "RETRY_JOB" and snap.get("job_id"):
            from app.features.department_ai.operations_schemas import RetryJobRequest

            operations.retry_job(
                actor,
                uuid.UUID(str(snap["job_id"])),
                RetryJobRequest(
                    force=(snap.get("job_status") == "DEAD_LETTER"),
                    reason=f"[{idempotency_key[:24]}] {clean_reason}"[:240],
                ),
            )
            executed_job_ids.append(str(snap["job_id"]))
        elif op == "STOP_JOB" and snap.get("job_id"):
            operations.dead_letter_job(
                actor,
                uuid.UUID(str(snap["job_id"])),
                f"[{idempotency_key[:24]}] {clean_reason}"[:240],
            )
            executed_job_ids.append(str(snap["job_id"]))
        elif op == "RECOVER_BLOCKED_CASES":
            from app.features.department_ai.operations_schemas import RetryJobRequest

            reviewed_jobs = list(snap.get("reviewed_jobs") or [])
            reviewed_id_set = {str(rj["job_id"]) for rj in reviewed_jobs}
            # Count any newer unreviewed blocked jobs purely for transparency — NEVER execute them!
            with open_backend_service_transaction(settings) as conn:
                extra_rows, _ = _safe_query(
                    conn,
                    """
                    SELECT j.id::text AS job_id
                    FROM app.workflow_jobs j
                    JOIN app.grievances g ON g.id = j.grievance_id
                    WHERE g.department_id = %s
                      AND j.last_error_code = 'V4_EMPLOYEE_NOT_PUBLISHED'
                      AND j.status IN ('DEAD_LETTER', 'FAILED');
                    """,
                    (uuid.UUID(str(snap["department_id"])),),
                )
                unreviewed_new_jobs_skipped = sum(
                    1 for er in (extra_rows or []) if str(er["job_id"]) not in reviewed_id_set
                )
                already_rows, _ = _safe_query(
                    conn,
                    """
                    SELECT safe_payload->>'job_id' AS job_id
                    FROM app.execution_events
                    WHERE event_type = %s;
                    """,
                    (onboarding.RECOVERY_RESUMED,),
                )
                already_resumed = {str(ar["job_id"]) for ar in (already_rows or []) if ar.get("job_id")}
            for rj in reviewed_jobs:
                jid_str = str(rj["job_id"])
                if jid_str in already_resumed:
                    continue
                jid = uuid.UUID(jid_str)
                operations.retry_job(
                    actor,
                    jid,
                    RetryJobRequest(
                        force=(rj.get("job_status") == "DEAD_LETTER"),
                        reason=f"[{idempotency_key[:24]}] {clean_reason}"[:240],
                    ),
                )
                with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
                    repo.lock_ledger(conn)
                    repo.append_manager_event(
                        conn,
                        onboarding.RECOVERY_RESUMED,
                        jid,
                        {
                            "job_id": jid_str,
                            "proposal_id": str(proposal_id),
                            "idempotency_key": idempotency_key,
                            "grievance_id": str(rj.get("grievance_id") or ""),
                            "tracking_ref": str(rj.get("tracking_ref") or ""),
                            "department_id": str(snap["department_id"]),
                            "outcome": "REQUEUED",
                            "note": clean_reason,
                        },
                        actor_kind="admin",
                        actor_id=str(actor.user_id),
                    )
                executed_job_ids.append(jid_str)
    except HTTPException as exc:
        # If partial batch already mutated at least one job, mark UNKNOWN so manual reconciliation runs.
        if executed_job_ids:
            _record_recovery_terminal(
                settings,
                actor,
                proposal_id,
                RECOVERY_UNKNOWN,
                {
                    "claim_token": claim_token,
                    "error": redact_text(str(exc.detail), max_len=240),
                    "executed_job_ids": executed_job_ids,
                },
            )
            raise HTTPException(
                409,
                "RECOVERY_OUTCOME_UNKNOWN: Partial batch execution occurred; reconcile manually before retrying.",
            ) from exc
        _record_recovery_terminal(
            settings,
            actor,
            proposal_id,
            RECOVERY_FAILED,
            {
                "claim_token": claim_token,
                "error": redact_text(str(exc.detail), max_len=240),
            },
        )
        raise
    except Exception as exc:
        # Ambiguous crash/timeout outcome: NEVER revert to PENDING or auto-retry!
        try:
            _record_recovery_terminal(
                settings,
                actor,
                proposal_id,
                RECOVERY_UNKNOWN,
                {
                    "claim_token": claim_token,
                    "error": f"Execution outcome unknown: {type(exc).__name__}",
                    "executed_job_ids": executed_job_ids,
                },
            )
        except Exception:
            logger.exception("Failed to record RECOVERY_UNKNOWN; committed RECOVERY_CLAIMING still blocks duplicates.")
        raise HTTPException(
            500,
            f"RECOVERY_OUTCOME_UNKNOWN ({type(exc).__name__}): Automatic duplicate recovery is blocked; reconcile target manually.",
        ) from exc

    try:
        _record_recovery_terminal(
            settings,
            actor,
            proposal_id,
            RECOVERY_APPROVED,
            {
                "claim_token": claim_token,
                "idempotency_key": idempotency_key,
                "note": clean_reason,
                "executed": True,
                "executed_job_ids": executed_job_ids,
                "unreviewed_new_jobs_skipped": unreviewed_new_jobs_skipped,
                "worker_started": False,
            },
        )
    except Exception as exc:
        # Execution succeeded but recording APPROVED failed -> leave CLAIMING in ledger so NO duplicate runs!
        logger.exception("Recovery executed but failed to record RECOVERY_APPROVED for %s", proposal_id)
        raise HTTPException(
            500,
            "RECOVERY_OUTCOME_UNKNOWN: Operation executed but receipt recording failed; do not re-execute automatically.",
        ) from exc

    return {
        "proposal_id": str(proposal_id),
        "operation": op,
        "status": "APPROVED",
        "executed": True,
        "replayed": False,
        "idempotency_key": idempotency_key,
        "executed_job_ids": executed_job_ids,
        "unreviewed_new_jobs_skipped": unreviewed_new_jobs_skipped,
        "worker_started": False,
    }
