"""PostgreSQL implementation of Phase 4 repository (work items, delegation trees & approvals)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import psycopg
from fastapi import HTTPException, status

from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.action_policy_and_execution import (
    ClaimedWorkItemExecution,
    compute_action_digest,
    sanitize_action_payload,
)
from app.features.department_ai.classification_schemas import (
    DepartmentWorkItemRecord,
    TriageExecutionEventSummary,
)
from app.features.department_ai.conversation_repository import PostgresCheckpointStore
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    AiTaskAssignmentRecord,
    ApprovalActionType,
    ApprovalDecisionRequest,
    DepartmentWorkExecutionRecord,
    StaffSupervisorOverviewResponse,
)
from app.features.department_ai.tools import PinnedToolExecutionContext


class PostgresPhase4Repository:
    """Authoritative PostgreSQL repository enforcing RLS, row locks, & transactional idempotency."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @staticmethod
    def _map_pg_error(exc: Exception) -> HTTPException:
        if isinstance(exc, psycopg.errors.InsufficientPrivilege):
            msg = getattr(getattr(exc, "diag", None), "message_primary", None)
            return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=msg or "Forbidden.")
        if isinstance(exc, psycopg.errors.NoDataFound):
            msg = getattr(getattr(exc, "diag", None), "message_primary", None)
            return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg or "Not found.")
        if isinstance(exc, psycopg.errors.SerializationFailure):
            msg = getattr(getattr(exc, "diag", None), "message_primary", None)
            return HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=msg or "Conflict / stale version."
            )
        if isinstance(exc, psycopg.errors.InvalidParameterValue):
            msg = getattr(getattr(exc, "diag", None), "message_primary", None)
            return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg or str(exc))
        return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))

    @staticmethod
    def _require_staff(conn: Any, actor_user_id: UUID) -> str:
        if conn.execute("SELECT app.is_platform_admin(%s)", (str(actor_user_id),)).fetchone()[0]:
            return "admin"
        row = conn.execute(
            """
            SELECT role
            FROM app.staff_assignments
            WHERE user_id = %s AND is_active = true AND role IN ('officer', 'supervisor', 'admin')
            ORDER BY CASE role WHEN 'admin' THEN 3 WHEN 'supervisor' THEN 2 ELSE 1 END DESC
            LIMIT 1
            """,
            (str(actor_user_id),),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active officer, supervisor, or admin assignment required.",
            )
        return str(row[0])

    @staticmethod
    def _row_to_work_execution(row: tuple[Any, ...]) -> DepartmentWorkExecutionRecord:
        wi = DepartmentWorkItemRecord(
            id=row[0],
            grievance_id=row[1],
            triage_run_id=row[2],
            department_id=row[3],
            department_agent_id=row[4],
            pinned_revision_id=row[5],
            workflow_run_id=row[6],
            workflow_job_id=row[7],
            jurisdiction_id=row[8],
            priority=row[9],
            status=row[10],
            blocked_reason=row[11],
            safe_summary=str(row[12] or ""),
            created_at=row[13],
            updated_at=row[14],
        )
        return DepartmentWorkExecutionRecord(
            work_item=wi,
            tracking_ref=row[15],
            grievance_title=row[16],
            grievance_status=row[17],
            department_code=row[18],
            department_name=row[19],
            employee_name=row[20],
            pinned_revision_number=row[21],
            employee_run_id=row[22],
            attempt_count=int(row[23] or 0),
            result_summary=row[24],
            error_code=row[25],
            error_detail=row[26],
            started_at=row[27],
            completed_at=row[28],
            tool_receipts=list(row[29] or []),
        )

    @staticmethod
    def _row_to_assignment(row: tuple[Any, ...]) -> AiTaskAssignmentRecord:
        return AiTaskAssignmentRecord(
            id=row[0],
            root_id=row[1],
            parent_id=row[2],
            depth=int(row[3]),
            assignment_kind=row[4],
            grievance_id=row[5],
            tracking_ref=row[6],
            work_item_id=row[7],
            requester_user_id=row[8],
            requester_role=str(row[9]),
            requester_department_id=row[10],
            target_department_id=row[11],
            target_department_code=row[12],
            target_department_name=row[13],
            target_jurisdiction_id=row[14],
            target_department_agent_id=row[15],
            pinned_revision_id=row[16],
            pinned_revision_number=row[17],
            workflow_run_id=row[18],
            workflow_job_id=row[19],
            employee_run_id=row[20],
            correlation_id=row[21],
            idempotency_key=str(row[22]),
            brief=str(row[23]),
            allowed_scope=dict(row[24] or {}),
            status=row[25],
            outcome=row[26],
            outcome_detail=row[27],
            result_summary=row[28],
            executions=int(row[29] or 0),
            restarts=int(row[30] or 0),
            max_depth=int(row[31] or 2),
            max_children=int(row[32] or 5),
            max_steps=int(row[33] or 8),
            max_tool_calls=int(row[34] or 12),
            timeout_seconds=int(row[35] or 45),
            children_spawned=int(row[36] or 0),
            started_at=row[37],
            last_activity_at=row[38],
            finished_at=row[39],
            created_at=row[40],
            updated_at=row[41],
        )

    @staticmethod
    def _row_to_approval(row: tuple[Any, ...]) -> AiActionApprovalRecord:
        return AiActionApprovalRecord(
            id=row[0],
            assignment_id=row[1],
            work_item_id=row[2],
            run_id=row[3],
            grievance_id=row[4],
            tracking_ref=row[5],
            department_id=row[6],
            department_name=row[7],
            jurisdiction_id=row[8],
            requesting_agent_id=row[9],
            requesting_employee_name=row[10],
            requesting_revision_id=row[11],
            requested_by_user_id=row[12],
            tool_name=str(row[13]),
            action_type=row[14],
            target_table=str(row[15]),
            target_id=str(row[16]),
            action_payload=dict(row[17] or {}),
            action_digest=str(row[18]),
            expected_case_version=int(row[19]),
            scope_snapshot=dict(row[20] or {}),
            rationale=str(row[21] or ""),
            status=row[22],
            expires_at=row[23],
            decided_by_user_id=row[24],
            decided_at=row[25],
            decision_note=row[26],
            executed_at=row[27],
            execution_idempotency_key=str(row[28]),
            execution_result=row[29],
            created_at=row[30],
            updated_at=row[31],
        )

    _WORK_ITEM_SELECT_SQL = """
        SELECT
            wi.id, wi.grievance_id, wi.triage_run_id, wi.department_id,
            wi.department_agent_id, wi.pinned_revision_id, wi.workflow_run_id,
            wi.workflow_job_id, wi.jurisdiction_id, wi.priority, wi.status,
            wi.blocked_reason, wi.safe_summary, wi.created_at, wi.updated_at,
            g.tracking_ref, g.title, g.status,
            d.source_department_id, d.department_name,
            da.employee_name, rev.revision_number,
            wi.employee_run_id, wi.attempt_count, wi.result_summary,
            wi.error_code, wi.error_detail, wi.started_at, wi.completed_at,
            COALESCE(r.tool_summary, '[]'::jsonb)
        FROM app.department_ai_work_items wi
        JOIN app.grievances g ON g.id = wi.grievance_id
        JOIN app.departments d ON d.id = wi.department_id
        LEFT JOIN app.department_agents da ON da.id = wi.department_agent_id
        LEFT JOIN app.department_agent_revisions rev ON rev.id = wi.pinned_revision_id
        LEFT JOIN app.department_ai_runs r ON r.id = wi.employee_run_id
    """

    _ASSIGNMENT_SELECT_SQL = """
        SELECT
            a.id, a.root_id, a.parent_id, a.depth, a.assignment_kind,
            a.grievance_id, g.tracking_ref, a.work_item_id, a.requester_user_id,
            a.requester_role, a.requester_department_id, a.target_department_id,
            td.source_department_id, td.department_name, a.target_jurisdiction_id,
            a.target_department_agent_id, a.pinned_revision_id, a.pinned_revision_number,
            a.workflow_run_id, a.workflow_job_id, a.employee_run_id, a.correlation_id,
            a.idempotency_key, a.brief, a.allowed_scope, a.status, a.outcome,
            a.outcome_detail, a.result_summary, a.executions, a.restarts,
            a.max_depth, a.max_children, a.max_steps, a.max_tool_calls,
            a.timeout_seconds, a.children_spawned, a.started_at, a.last_activity_at,
            a.finished_at, a.created_at, a.updated_at
        FROM app.ai_task_assignments a
        JOIN app.departments td ON td.id = a.target_department_id
        LEFT JOIN app.grievances g ON g.id = a.grievance_id
    """

    _APPROVAL_SELECT_SQL = """
        SELECT
            ap.id, ap.assignment_id, ap.work_item_id, ap.run_id, ap.grievance_id,
            g.tracking_ref, ap.department_id, d.department_name, ap.jurisdiction_id,
            ap.requesting_agent_id, da.employee_name, ap.requesting_revision_id,
            ap.requested_by_user_id, ap.tool_name, ap.action_type, ap.target_table,
            ap.target_id, ap.action_payload, ap.action_digest, ap.expected_case_version,
            ap.scope_snapshot, ap.rationale, ap.status, ap.expires_at,
            ap.decided_by_user_id, ap.decided_at, ap.decision_note, ap.executed_at,
            ap.execution_idempotency_key, ap.execution_result, ap.created_at, ap.updated_at
        FROM app.ai_action_approvals ap
        JOIN app.grievances g ON g.id = ap.grievance_id
        JOIN app.departments d ON d.id = ap.department_id
        LEFT JOIN app.department_agents da ON da.id = ap.requesting_agent_id
    """

    def list_work_items(
        self, actor_user_id: UUID, *, department_id: UUID | None = None
    ) -> list[DepartmentWorkExecutionRecord]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            where_sql = "WHERE wi.department_id = %s" if department_id else ""
            params = (str(department_id),) if department_id else ()
            rows = conn.execute(
                self._WORK_ITEM_SELECT_SQL + f" {where_sql} ORDER BY wi.updated_at DESC LIMIT 60",
                params,
            ).fetchall()
            return [self._row_to_work_execution(r) for r in rows]

    def get_work_item_detail(
        self, actor_user_id: UUID, work_item_id: UUID
    ) -> DepartmentWorkExecutionRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            row = conn.execute(
                self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                (str(work_item_id),),
            ).fetchone()
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Work item not found or outside authorized staff scope.",
                )
            return self._row_to_work_execution(row)

    def claim_work_item_execution(
        self,
        actor_user_id: UUID,
        work_item_id: UUID,
        *,
        idempotency_key: str,
        force_retry: bool = False,
    ) -> ClaimedWorkItemExecution:
        try:
            with open_rls_transaction(actor_user_id, self._settings) as conn:
                row = conn.execute(
                    """
                    SELECT claimed, block_reason, work_item_id, grievance_id, department_id,
                           employee_run_id, department_agent_id, published_revision_id,
                           published_revision_number, workflow_run_id, workflow_job_id,
                           correlation_id, config_snapshot
                    FROM app.claim_department_work_item_run(%s, %s)
                    """,
                    (str(work_item_id), idempotency_key),
                ).fetchone()
                assert row is not None
                wi_row = conn.execute(
                    self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                    (str(work_item_id),),
                ).fetchone()
                assert wi_row is not None
                g_row = conn.execute(
                    """
                    SELECT g.version, g.status, g.is_sensitive, g.identity_hiding,
                           g.auto_resolution_allowed, d.source_department_id
                    FROM app.grievances g
                    JOIN app.departments d ON d.id = g.department_id
                    WHERE g.id = %s
                    """,
                    (str(row[3]),),
                ).fetchone()
                assert g_row is not None
                cfg = dict(row[12] or {})
                grants = {
                    str(tg["tool_name"]): str(tg["permission_mode"])
                    for tg in (cfg.get("tool_grants") or [])
                }
                patterns = {
                    str(tg["tool_name"]): list(tg.get("scope_patterns") or [])
                    for tg in (cfg.get("tool_grants") or [])
                }
                tool_ctx = PinnedToolExecutionContext(
                    actor_user_id=actor_user_id,
                    department_id=row[4],
                    source_department_id=str(g_row[5]),
                    scope_mode=str(cfg.get("scope_mode", "department_all")),
                    allowed_jurisdiction_ids=tuple(
                        UUID(j) for j in (cfg.get("jurisdiction_ids") or [])
                    ),
                    employee_status=str(cfg.get("status", "active")),
                    granted_tools=grants,
                    tool_scope_patterns=patterns,
                )
                return ClaimedWorkItemExecution(
                    claimed=bool(row[0]),
                    block_reason=row[1],
                    work_item=self._row_to_work_execution(wi_row),
                    grievance_id=row[3],
                    grievance_version=int(g_row[0]),
                    grievance_status=str(g_row[1]),
                    is_sensitive=bool(g_row[2]),
                    identity_hiding=bool(g_row[3]),
                    auto_resolution_allowed=bool(g_row[4]),
                    department_id=row[4],
                    source_department_id=str(g_row[5]),
                    employee_run_id=row[5],
                    department_agent_id=row[6],
                    published_revision_id=row[7],
                    published_revision_number=row[8],
                    workflow_run_id=row[9],
                    workflow_job_id=row[10],
                    correlation_id=row[11],
                    config_snapshot=cfg,
                    tool_context=tool_ctx if row[0] else None,
                    checkpoint_store=PostgresCheckpointStore(actor_user_id, self._settings),
                )
        except (
            psycopg.errors.InsufficientPrivilege,
            psycopg.errors.NoDataFound,
            psycopg.errors.SerializationFailure,
        ) as exc:
            raise self._map_pg_error(exc) from exc

    def finish_work_item_execution(
        self,
        actor_user_id: UUID,
        *,
        work_item_id: UUID,
        run_id: UUID,
        status: Literal["completed", "waiting_for_approval", "failed"],
        result_summary: str | None,
        error_code: str | None,
        error_detail: str | None,
        steps_used: int,
        tool_calls_used: int,
        elapsed_active_ms: int,
        duration_ms: int,
        tool_receipts: list[dict[str, Any]],
        checkpoint_state: dict[str, Any],
    ) -> DepartmentWorkExecutionRecord:
        wi_status = {
            "completed": "COMPLETED",
            "waiting_for_approval": "WAITING_FOR_REVIEW",
            "failed": "FAILED",
        }[status]
        run_status = {
            "completed": "completed",
            "waiting_for_approval": "waiting_for_input",
            "failed": "failed",
        }[status]
        wf_status = {
            "completed": "SUCCEEDED",
            "waiting_for_approval": "WAITING_HUMAN",
            "failed": "FAILED",
        }[status]

        with open_rls_transaction(actor_user_id, self._settings) as conn:
            row = conn.execute(
                """
                UPDATE app.department_ai_work_items
                SET status = %s,
                    result_summary = %s,
                    error_code = %s,
                    error_detail = %s,
                    completed_at = CASE WHEN %s IN ('COMPLETED', 'FAILED') THEN now() ELSE NULL END
                WHERE id = %s
                RETURNING workflow_run_id, workflow_job_id, grievance_id, correlation_id
                """,
                (
                    wi_status,
                    redact_secrets(result_summary or "")[:1000] if result_summary else None,
                    error_code,
                    redact_secrets(error_detail or "")[:600] if error_detail else None,
                    wi_status,
                    str(work_item_id),
                ),
            ).fetchone()
            assert row is not None
            wf_run_id, wf_job_id, grievance_id, _ = row

            conn.execute(
                """
                SELECT app.finish_department_ai_run(
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, NULL
                )
                """,
                (
                    str(run_id),
                    run_status,
                    steps_used,
                    tool_calls_used,
                    duration_ms,
                    elapsed_active_ms,
                    status == "waiting_for_approval",
                    error_code,
                    error_detail,
                    redact_secrets(result_summary or "")[:1000] if result_summary else None,
                    json.dumps(tool_receipts, default=str),
                    json.dumps(checkpoint_state, default=str),
                ),
            )
            conn.execute(
                "UPDATE app.workflow_runs SET status = %s, updated_at = now() WHERE id = %s",
                (wf_status, str(wf_run_id)),
            )
            if wf_job_id is not None:
                job_st = (
                    "COMPLETED" if status in ("completed", "waiting_for_approval") else "FAILED"
                )
                conn.execute(
                    "UPDATE app.workflow_jobs SET status = %s, lease_until = NULL, "
                    "updated_at = now() WHERE id = %s",
                    (job_st, str(wf_job_id)),
                )
            conn.execute(
                """
                SELECT app.append_audit_event(
                    %s::uuid, 'agent', %s, 'app.department_ai_work_items',
                    %s, 'department-ai-v4', %s, %s::jsonb
                )
                """,
                (
                    str(grievance_id),
                    f"department_employee.work_{status}",
                    str(work_item_id),
                    "SUCCEEDED" if status != "failed" else "FAILED",
                    json.dumps(
                        {"run_id": str(run_id), "status": wi_status, "error_code": error_code}
                    ),
                ),
            )
            out_row = conn.execute(
                self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                (str(work_item_id),),
            ).fetchone()
            assert out_row is not None
            return self._row_to_work_execution(out_row)

    def request_action_approval(
        self,
        actor_user_id: UUID,
        *,
        assignment_id: UUID | None,
        work_item_id: UUID | None,
        run_id: UUID | None,
        grievance_id: UUID,
        department_id: UUID,
        jurisdiction_id: UUID | None,
        requesting_agent_id: UUID | None,
        requesting_revision_id: UUID | None,
        tool_name: str,
        action_type: ApprovalActionType,
        target_id: str,
        action_payload: dict[str, Any],
        expected_case_version: int,
        scope_snapshot: dict[str, Any],
        rationale: str,
        execution_idempotency_key: str,
        ttl_minutes: int = 120,
    ) -> AiActionApprovalRecord:
        sanitized = sanitize_action_payload(action_payload)
        digest = compute_action_digest(
            action_type=action_type,
            target_id=target_id,
            action_payload=sanitized,
            department_id=department_id,
        )
        expires_at = datetime.now(UTC) + timedelta(minutes=max(5, ttl_minutes))
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            existing = conn.execute(
                self._APPROVAL_SELECT_SQL + " WHERE ap.execution_idempotency_key = %s LIMIT 1",
                (execution_idempotency_key,),
            ).fetchone()
            if existing is not None:
                return self._row_to_approval(existing)

            inserted = conn.execute(
                """
                INSERT INTO app.ai_action_approvals (
                    assignment_id, work_item_id, run_id, grievance_id,
                    department_id, jurisdiction_id, requesting_agent_id,
                    requesting_revision_id, requested_by_user_id, tool_name,
                    action_type, target_table, target_id, action_payload,
                    action_digest, expected_case_version, scope_snapshot,
                    rationale, status, expires_at, execution_idempotency_key
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, 'app.grievances', %s, %s::jsonb, %s, %s, %s::jsonb,
                    %s, 'PENDING', %s, %s
                )
                RETURNING id
                """,
                (
                    str(assignment_id) if assignment_id else None,
                    str(work_item_id) if work_item_id else None,
                    str(run_id) if run_id else None,
                    str(grievance_id),
                    str(department_id),
                    str(jurisdiction_id) if jurisdiction_id else None,
                    str(requesting_agent_id) if requesting_agent_id else None,
                    str(requesting_revision_id) if requesting_revision_id else None,
                    str(actor_user_id),
                    tool_name,
                    action_type,
                    target_id,
                    json.dumps(sanitized, default=str),
                    digest,
                    expected_case_version,
                    json.dumps(scope_snapshot, default=str),
                    redact_secrets(rationale)[:1000],
                    expires_at,
                    execution_idempotency_key,
                ),
            ).fetchone()
            assert inserted is not None
            row = conn.execute(
                self._APPROVAL_SELECT_SQL + " WHERE ap.id = %s LIMIT 1",
                (str(inserted[0]),),
            ).fetchone()
            assert row is not None
            return self._row_to_approval(row)

    def list_approvals(
        self,
        actor_user_id: UUID,
        *,
        status_filter: str = "all",
        grievance_ref_or_id: str | None = None,
    ) -> list[AiActionApprovalRecord]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            clauses: list[str] = []
            params: list[Any] = []
            if status_filter != "all":
                clauses.append("ap.status = %s")
                params.append(status_filter.upper())
            if grievance_ref_or_id:
                cleaned = grievance_ref_or_id.strip()
                try:
                    clauses.append("ap.grievance_id = %s")
                    params.append(str(UUID(cleaned)))
                except ValueError:
                    clauses.append("UPPER(g.tracking_ref) = UPPER(%s)")
                    params.append(cleaned)
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                self._APPROVAL_SELECT_SQL + f" {where_sql} ORDER BY ap.created_at DESC LIMIT 60",
                tuple(params),
            ).fetchall()
            return [self._row_to_approval(r) for r in rows]

    def get_approval(self, actor_user_id: UUID, approval_id: UUID) -> AiActionApprovalRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            row = conn.execute(
                self._APPROVAL_SELECT_SQL + " WHERE ap.id = %s LIMIT 1",
                (str(approval_id),),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Approval request not found.")
            return self._row_to_approval(row)

    def decide_and_execute_approval(
        self,
        actor_user_id: UUID,
        approval_id: UUID,
        payload: ApprovalDecisionRequest,
    ) -> tuple[AiActionApprovalRecord, bool, DepartmentWorkExecutionRecord | None]:
        try:
            with open_rls_transaction(actor_user_id, self._settings) as conn:
                row = conn.execute(
                    """
                    SELECT approval_id, status, grievance_id, department_id, action_type,
                           tool_name, expected_case_version, current_case_version,
                           action_digest, action_payload, assignment_id, work_item_id, run_id
                    FROM app.decide_ai_action_approval(%s, %s, %s, %s)
                    """,
                    (
                        str(approval_id),
                        payload.decision,
                        payload.decision_note,
                        payload.expected_case_version,
                    ),
                ).fetchone()
                assert row is not None
                grievance_id = row[2]
                action_type = str(row[4])
                action_payload = dict(row[9] or {})
                expected_digest = compute_action_digest(
                    action_type=action_type,  # type: ignore[arg-type]
                    target_id=str(grievance_id),
                    action_payload=sanitize_action_payload(action_payload),
                    department_id=row[3],
                )
                if expected_digest != str(row[8]):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Approval action digest mismatch; execution aborted.",
                    )

                executed = False
                if payload.decision == "approve":
                    exec_res: dict[str, Any] = {"action_type": action_type, "applied": True}
                    if action_type == "PROPOSE_STATUS_TRANSITION":
                        to_status = str(action_payload["to_status"])
                        conn.execute(
                            """
                            UPDATE app.grievances
                            SET status = %s, version = version + 1, updated_at = now()
                            WHERE id = %s AND version = %s
                            """,
                            (to_status, str(grievance_id), int(row[7])),
                        )
                        conn.execute(
                            """
                            INSERT INTO app.grievance_status_history (
                                grievance_id, from_status, to_status, changed_by_user_id,
                                actor_kind, reason_code, safe_note
                            )
                            SELECT id, status, %s, %s, 'supervisor', 'AI_APPROVAL_EXECUTED', %s
                            FROM app.grievances WHERE id = %s
                            """,
                            (
                                to_status,
                                str(actor_user_id),
                                payload.decision_note,
                                str(grievance_id),
                            ),
                        )
                        exec_res["to_status"] = to_status
                    elif action_type == "DRAFT_CITIZEN_REPLY":
                        conn.execute(
                            """
                            INSERT INTO app.grievance_messages (
                                grievance_id, sender_user_id, sender_role, body_text, visibility
                            )
                            VALUES (%s, %s, 'supervisor', %s, 'CITIZEN_VISIBLE')
                            """,
                            (
                                str(grievance_id),
                                str(actor_user_id),
                                redact_secrets(str(action_payload.get("message_text", "")))[:2000],
                            ),
                        )
                    elif action_type == "SEND_DEPARTMENT_EMAIL":
                        conn.execute(
                            """
                            UPDATE app.department_email_outbound
                            SET send_status = 'APPROVED', updated_at = now()
                            WHERE approval_id = %s AND send_status = 'PENDING_APPROVAL'
                            """,
                            (str(approval_id),),
                        )
                    if action_type == "SEND_DEPARTMENT_EMAIL":
                        # Actual Gmail HTTP delivery executes cleanly outside the Postgres lock.
                        executed = False
                    else:
                        conn.execute(
                            """
                            UPDATE app.ai_action_approvals
                            SET status = 'EXECUTED', executed_at = now(), execution_result = %s::jsonb
                            WHERE id = %s
                            """,
                            (json.dumps(exec_res), str(approval_id)),
                        )
                        executed = True
                    if row[11] is not None:
                        conn.execute(
                            """
                            UPDATE app.department_ai_work_items
                            SET status = 'COMPLETED',
                                result_summary = %s,
                                completed_at = now()
                            WHERE id = %s
                            """,
                            (f"Approved & executed: {action_type}", str(row[11])),
                        )
                    if row[10] is not None:
                        conn.execute(
                            """
                            UPDATE app.ai_task_assignments
                            SET status = 'completed',
                                outcome = 'done',
                                result_summary = %s,
                                finished_at = now()
                            WHERE id = %s
                            """,
                            (f"Approved & executed: {action_type}", str(row[10])),
                        )
                else:
                    if action_type == "SEND_DEPARTMENT_EMAIL":
                        conn.execute(
                            """
                            UPDATE app.department_email_outbound
                            SET send_status = 'REJECTED', updated_at = now()
                            WHERE approval_id = %s
                            """,
                            (str(approval_id),),
                        )
                    if row[11] is not None:
                        conn.execute(
                            """
                            UPDATE app.department_ai_work_items
                            SET status = 'HANDLED',
                                result_summary = %s,
                                completed_at = now()
                            WHERE id = %s
                            """,
                            (
                                f"Supervisor rejected AI proposal: {payload.decision_note}",
                                str(row[11]),
                            ),
                        )
                    if row[10] is not None:
                        conn.execute(
                            """
                            UPDATE app.ai_task_assignments
                            SET status = 'cancelled',
                                outcome = 'cancelled',
                                outcome_detail = %s,
                                finished_at = now()
                            WHERE id = %s
                            """,
                            (payload.decision_note, str(row[10])),
                        )

                conn.execute(
                    """
                    SELECT app.append_audit_event(
                        %s::uuid, 'supervisor', %s, 'app.ai_action_approvals',
                        %s, 'CATEGORY_MASTER_V1', 'SUCCEEDED', %s::jsonb
                    )
                    """,
                    (
                        str(grievance_id),
                        f"ai_approval.{payload.decision}d",
                        str(approval_id),
                        json.dumps({"action_type": action_type, "executed": executed}),
                    ),
                )
                app_row = conn.execute(
                    self._APPROVAL_SELECT_SQL + " WHERE ap.id = %s LIMIT 1",
                    (str(approval_id),),
                ).fetchone()
                assert app_row is not None
                wi_obj: DepartmentWorkExecutionRecord | None = None
                if row[11] is not None:
                    wi_row = conn.execute(
                        self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                        (str(row[11]),),
                    ).fetchone()
                    if wi_row is not None:
                        wi_obj = self._row_to_work_execution(wi_row)
                return self._row_to_approval(app_row), executed, wi_obj
        except (
            psycopg.errors.InsufficientPrivilege,
            psycopg.errors.NoDataFound,
            psycopg.errors.SerializationFailure,
            psycopg.errors.InvalidParameterValue,
        ) as exc:
            raise self._map_pg_error(exc) from exc

    def create_supervisor_root_assignment(
        self,
        actor_user_id: UUID,
        *,
        grievance_ref_or_id: str,
        brief: str,
        idempotency_key: str,
        max_depth: int,
        max_children: int,
        timeout_seconds: int,
    ) -> AiTaskAssignmentRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            role = self._require_staff(conn, actor_user_id)
            if role not in {"supervisor", "admin"}:
                raise HTTPException(
                    status_code=403,
                    detail="Supervisor or admin authority required for supervisor coordination.",
                )
            cleaned = grievance_ref_or_id.strip()
            try:
                g_row = conn.execute(
                    "SELECT id, department_id, jurisdiction_id, is_sensitive, "
                    "assigned_officer_id FROM app.grievances WHERE id = %s",
                    (str(UUID(cleaned)),),
                ).fetchone()
            except ValueError:
                g_row = conn.execute(
                    "SELECT id, department_id, jurisdiction_id, is_sensitive, "
                    "assigned_officer_id FROM app.grievances "
                    "WHERE UPPER(tracking_ref) = UPPER(%s)",
                    (cleaned,),
                ).fetchone()
            if g_row is None:
                raise HTTPException(
                    status_code=404,
                    detail="Grievance not found or outside authorized supervisor scope.",
                )
            gid, dept_id, jur_id, is_sens, assigned_officer = g_row
            if is_sens and role != "admin" and assigned_officer != actor_user_id:
                raise HTTPException(
                    status_code=403,
                    detail="Supervisor does not have clearance for unassigned sensitive grievance.",
                )

            existing = conn.execute(
                self._ASSIGNMENT_SELECT_SQL + " WHERE a.idempotency_key = %s LIMIT 1",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return self._row_to_assignment(existing)

            corr_id = uuid.uuid4()
            wf_row = conn.execute(
                """
                INSERT INTO app.workflow_runs (
                    grievance_id, workflow_name, status, correlation_id, started_at
                )
                VALUES (%s, 'supervisor_coordination', 'RUNNING', %s, now())
                RETURNING id
                """,
                (str(gid), str(corr_id)),
            ).fetchone()
            assert wf_row is not None
            root_id = uuid.uuid4()
            conn.execute(
                """
                INSERT INTO app.ai_task_assignments (
                    id, root_id, parent_id, depth, assignment_kind, grievance_id,
                    requester_user_id, requester_role, requester_department_id,
                    target_department_id, target_jurisdiction_id, workflow_run_id,
                    correlation_id, idempotency_key, brief, allowed_scope, status,
                    max_depth, max_children, timeout_seconds, started_at
                )
                VALUES (
                    %s, %s, NULL, 0, 'supervisor_root', %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s::jsonb, 'running', %s, %s, %s, now()
                )
                """,
                (
                    str(root_id),
                    str(root_id),
                    str(gid),
                    str(actor_user_id),
                    role,
                    str(dept_id),
                    str(dept_id),
                    str(jur_id) if jur_id else None,
                    str(wf_row[0]),
                    str(corr_id),
                    idempotency_key,
                    redact_secrets(brief)[:4000],
                    json.dumps({"role": role, "department_id": str(dept_id)}),
                    max_depth,
                    max_children,
                    timeout_seconds,
                ),
            )
            out = conn.execute(
                self._ASSIGNMENT_SELECT_SQL + " WHERE a.id = %s LIMIT 1", (str(root_id),)
            ).fetchone()
            assert out is not None
            return self._row_to_assignment(out)

    def delegate_child_assignment(
        self,
        actor_user_id: UUID,
        *,
        parent_assignment_id: UUID,
        grievance_id: UUID,
        target_department_code: str,
        brief: str,
        mode: Literal["work", "consult"],
        idempotency_key: str,
    ) -> AiTaskAssignmentRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            role = self._require_staff(conn, actor_user_id)
            p_row = conn.execute(
                """
                SELECT root_id, depth, max_depth, max_children, children_spawned,
                       requester_department_id, target_department_id,
                       workflow_run_id, correlation_id
                FROM app.ai_task_assignments WHERE id = %s FOR UPDATE
                """,
                (str(parent_assignment_id),),
            ).fetchone()
            if p_row is None:
                raise HTTPException(status_code=404, detail="Parent assignment not found.")
            (
                root_id,
                depth,
                max_depth,
                max_children,
                spawned,
                req_dept_id,
                p_target_dept_id,
                wf_run_id,
                corr_id,
            ) = p_row
            if depth + 1 > max_depth:
                raise HTTPException(
                    status_code=400, detail=f"Delegation depth limit ({max_depth}) reached."
                )
            if spawned + 1 > max_children:
                raise HTTPException(
                    status_code=400, detail=f"Child delegation budget ({max_children}) exceeded."
                )

            td_row = conn.execute(
                "SELECT id FROM app.departments WHERE source_department_id = %s LIMIT 1",
                (target_department_code.strip(),),
            ).fetchone()
            if td_row is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Target department '{target_department_code}' not found.",
                )
            target_dept_id = td_row[0]

            g_row = conn.execute(
                "SELECT jurisdiction_id, is_sensitive, identity_hiding, department_id, "
                "priority FROM app.grievances WHERE id = %s",
                (str(grievance_id),),
            ).fetchone()
            if g_row is None:
                raise HTTPException(status_code=404, detail="Grievance not found.")
            jur_id, is_sens, id_hiding, g_dept_id, _ = g_row
            if (is_sens or id_hiding) and role != "admin" and target_dept_id != g_dept_id:
                raise HTTPException(
                    status_code=403,
                    detail="Cannot delegate sensitive/identity-hiding grievance across depts.",
                )
            if jur_id is not None:
                has_dj = conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM app.department_jurisdictions "
                    "WHERE department_id = %s)",
                    (str(target_dept_id),),
                ).fetchone()[0]
                if (
                    has_dj
                    and not conn.execute(
                        "SELECT EXISTS (SELECT 1 FROM app.department_jurisdictions "
                        "WHERE department_id = %s AND jurisdiction_id = %s)",
                        (str(target_dept_id), str(jur_id)),
                    ).fetchone()[0]
                ):
                    raise HTTPException(
                        status_code=403,
                        detail=(
                            f"Target department '{target_department_code}' is not authorized "
                            "for this grievance jurisdiction."
                        ),
                    )

            existing = conn.execute(
                self._ASSIGNMENT_SELECT_SQL + " WHERE a.idempotency_key = %s LIMIT 1",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return self._row_to_assignment(existing)

            child_id = uuid.uuid4()
            conn.execute(
                """
                INSERT INTO app.ai_task_assignments (
                    id, root_id, parent_id, depth, assignment_kind, grievance_id,
                    requester_user_id, requester_role, requester_department_id,
                    target_department_id, target_jurisdiction_id, workflow_run_id,
                    correlation_id, idempotency_key, brief, allowed_scope, status,
                    max_depth, max_children
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s::jsonb, 'queued', %s, %s
                )
                """,
                (
                    str(child_id),
                    str(root_id),
                    str(parent_assignment_id),
                    int(depth) + 1,
                    "consult" if mode == "consult" else "department_work",
                    str(grievance_id),
                    str(actor_user_id),
                    role,
                    str(req_dept_id or p_target_dept_id),
                    str(target_dept_id),
                    str(jur_id) if jur_id else None,
                    str(wf_run_id),
                    str(corr_id),
                    idempotency_key,
                    redact_secrets(brief)[:4000],
                    json.dumps({"target_department_code": target_department_code, "mode": mode}),
                    int(max_depth),
                    int(max_children),
                ),
            )
            conn.execute(
                "UPDATE app.ai_task_assignments "
                "SET children_spawned = children_spawned + 1 WHERE id = %s",
                (str(parent_assignment_id),),
            )
            out = conn.execute(
                self._ASSIGNMENT_SELECT_SQL + " WHERE a.id = %s LIMIT 1", (str(child_id),)
            ).fetchone()
            assert out is not None
            return self._row_to_assignment(out)

    def ensure_delegated_work_item(
        self, actor_user_id: UUID, assignment_id: UUID
    ) -> DepartmentWorkExecutionRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            a_row = conn.execute(
                """
                SELECT grievance_id, target_department_id, target_jurisdiction_id,
                       workflow_run_id, brief, work_item_id
                FROM app.ai_task_assignments WHERE id = %s
                """,
                (str(assignment_id),),
            ).fetchone()
            if a_row is None:
                raise HTTPException(status_code=404, detail="Assignment not found.")
            gid, dept_id, jur_id, wf_run_id, brief, existing_wi_id = a_row
            if existing_wi_id is not None:
                row = conn.execute(
                    self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                    (str(existing_wi_id),),
                ).fetchone()
                if row is not None:
                    return self._row_to_work_execution(row)

            pri_row = conn.execute(
                "SELECT priority FROM app.grievances WHERE id = %s", (str(gid),)
            ).fetchone()
            priority = str(pri_row[0]) if pri_row else "MEDIUM"
            idem = f"wi-delegated:{assignment_id}"
            inserted = conn.execute(
                """
                INSERT INTO app.department_ai_work_items (
                    grievance_id, triage_run_id, department_id, workflow_run_id,
                    jurisdiction_id, priority, status, safe_summary, idempotency_key
                )
                VALUES (%s, NULL, %s, %s, %s, %s, 'QUEUED_FOR_EMPLOYEE', %s, %s)
                ON CONFLICT (idempotency_key) DO UPDATE SET updated_at = now()
                RETURNING id
                """,
                (
                    str(gid),
                    str(dept_id),
                    str(wf_run_id),
                    str(jur_id) if jur_id else None,
                    priority,
                    redact_secrets(brief)[:300],
                    idem,
                ),
            ).fetchone()
            assert inserted is not None
            conn.execute(
                "UPDATE app.ai_task_assignments SET work_item_id = %s WHERE id = %s",
                (str(inserted[0]), str(assignment_id)),
            )
            out = conn.execute(
                self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1", (str(inserted[0]),)
            ).fetchone()
            assert out is not None
            return self._row_to_work_execution(out)

    def update_assignment_state(
        self,
        actor_user_id: UUID,
        assignment_id: UUID,
        *,
        status: str,
        outcome: str | None = None,
        outcome_detail: str | None = None,
        result_summary: str | None = None,
        employee_run_id: UUID | None = None,
        work_item_id: UUID | None = None,
    ) -> AiTaskAssignmentRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            conn.execute(
                """
                UPDATE app.ai_task_assignments
                SET status = %s,
                    outcome = COALESCE(%s, outcome),
                    outcome_detail = COALESCE(%s, outcome_detail),
                    result_summary = COALESCE(%s, result_summary),
                    employee_run_id = COALESCE(%s, employee_run_id),
                    work_item_id = COALESCE(%s, work_item_id),
                    last_activity_at = now(),
                    finished_at = CASE
                        WHEN %s IN ('completed', 'failed', 'cancelled', 'blocked') THEN now()
                        ELSE finished_at
                    END
                WHERE id = %s
                """,
                (
                    status,
                    outcome,
                    outcome_detail,
                    redact_secrets(result_summary)[:2000] if result_summary else None,
                    str(employee_run_id) if employee_run_id else None,
                    str(work_item_id) if work_item_id else None,
                    status,
                    str(assignment_id),
                ),
            )
            row = conn.execute(
                self._ASSIGNMENT_SELECT_SQL + " WHERE a.id = %s LIMIT 1", (str(assignment_id),)
            ).fetchone()
            assert row is not None
            return self._row_to_assignment(row)

    def list_assignments_for_actor(
        self,
        actor_user_id: UUID,
        *,
        root_id: UUID | None = None,
        grievance_ref_or_id: str | None = None,
    ) -> list[AiTaskAssignmentRecord]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            clauses: list[str] = []
            params: list[Any] = []
            if root_id:
                clauses.append("a.root_id = %s")
                params.append(str(root_id))
            if grievance_ref_or_id:
                cleaned = grievance_ref_or_id.strip()
                try:
                    clauses.append("a.grievance_id = %s")
                    params.append(str(UUID(cleaned)))
                except ValueError:
                    clauses.append("UPPER(g.tracking_ref) = UPPER(%s)")
                    params.append(cleaned)
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                self._ASSIGNMENT_SELECT_SQL + f" {where_sql} ORDER BY a.created_at DESC LIMIT 60",
                tuple(params),
            ).fetchall()
            return [self._row_to_assignment(r) for r in rows]

    def list_execution_events(
        self,
        actor_user_id: UUID,
        *,
        grievance_id: UUID | None = None,
        limit: int = 40,
    ) -> list[TriageExecutionEventSummary]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            where_sql = "WHERE e.grievance_id = %s" if grievance_id else ""
            params = (str(grievance_id), limit) if grievance_id else (limit,)
            rows = conn.execute(
                f"""
                SELECT e.seq_id, e.event_type, e.actor_kind, e.occurred_at, e.safe_payload
                FROM app.execution_events e
                {where_sql}
                ORDER BY e.seq_id DESC
                LIMIT %s
                """,
                params,
            ).fetchall()
            return [
                TriageExecutionEventSummary(
                    seq_id=int(r[0]),
                    event_type=str(r[1]),
                    actor_kind=str(r[2]),
                    occurred_at=r[3],
                    safe_payload=dict(r[4] or {}),
                )
                for r in reversed(rows)
            ]

    def get_staff_overview(
        self,
        actor_user_id: UUID,
        *,
        grievance_ref_or_id: str | None = None,
    ) -> StaffSupervisorOverviewResponse:
        work_items = self.list_work_items(actor_user_id)
        assignments = self.list_assignments_for_actor(
            actor_user_id, grievance_ref_or_id=grievance_ref_or_id
        )
        approvals = self.list_approvals(actor_user_id, grievance_ref_or_id=grievance_ref_or_id)
        events = self.list_execution_events(actor_user_id)
        return StaffSupervisorOverviewResponse(
            work_items=work_items,
            assignments=assignments,
            approvals=approvals,
            execution_events=events,
        )
