"""Work-item claims, execution tracking & supervisor delegation mixin for Phase 4."""

from __future__ import annotations

import json
import uuid
from typing import Any, Literal
from uuid import UUID

import psycopg
from fastapi import HTTPException, status

from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.action_policy_and_execution import (
    ClaimedWorkItemExecution,
)
from app.features.department_ai.ai_status import derive_officer_ai_status
from app.features.department_ai.classification_schemas import (
    DepartmentWorkItemRecord,
    TriageExecutionEventSummary,
)
from app.features.department_ai.conversation_repository import PostgresCheckpointStore, _row_to_run
from app.features.department_ai.phase4_schemas import (
    AiTaskAssignmentRecord,
    DepartmentWorkExecutionRecord,
    PaginatedWorkItemsResponse,
    StaffSupervisorOverviewResponse,
    WorkItemBucketCounts,
)
from app.features.department_ai.tools import PinnedToolExecutionContext


class _Phase4WorkRepoMixin:
    def is_work_execution_active(
        self,
        actor_user_id: UUID,
        *,
        work_item_id: UUID,
        run_id: UUID,
        is_system_worker: bool = False,
    ) -> tuple[bool, str | None]:
        """Verify mid-run that the employee is still active and run/work-item were not cancelled."""
        with self._open_tx(actor_user_id, is_system_worker) as conn:
            row = conn.execute(
                """
                SELECT wi.status, r.status, COALESCE(da.status, 'active')
                FROM app.department_ai_work_items wi
                LEFT JOIN app.department_ai_runs r ON r.id = %s
                LEFT JOIN app.department_agents da ON da.id = wi.department_agent_id
                WHERE wi.id = %s
                LIMIT 1
                """,
                (str(run_id), str(work_item_id)),
            ).fetchone()
            if row is None:
                return False, "Work item not found."
            wi_status, r_status, agent_status = str(row[0]), str(row[1] or ""), str(row[2])
            if agent_status != "active":
                return False, f"Department AI employee is '{agent_status}'."
            if r_status in {"cancelled", "failed", "completed"}:
                return False, f"Run transitioned to '{r_status}' externally."
            if wi_status in {"HANDLED", "COMPLETED", "FAILED", "BLOCKED_EMPLOYEE_UNAVAILABLE"}:
                return False, f"Work item is in state '{wi_status}'."
            return True, None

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
    def _row_to_work_execution(
        row: tuple[Any, ...], *, has_pending_approval: bool = False
    ) -> DepartmentWorkExecutionRecord:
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
        ai_summary = derive_officer_ai_status(
            str(row[10]),
            has_pending_approval=has_pending_approval,
            grievance_status=str(row[17]) if row[17] is not None else None,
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
            officer_ai_status=ai_summary.label,
            human_action_needed=ai_summary.human_action_needed,
            actor_hint=ai_summary.actor_hint,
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

    def list_work_items(
        self, actor_user_id: UUID, *, department_id: UUID | None = None
    ) -> list[DepartmentWorkExecutionRecord]:
        with self._open_rls(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            where_sql = "WHERE wi.department_id = %s" if department_id else ""
            params = (str(department_id),) if department_id else ()
            rows = conn.execute(
                self._WORK_ITEM_SELECT_SQL + f" {where_sql} ORDER BY wi.updated_at DESC LIMIT 60",
                params,
            ).fetchall()
            return [self._row_to_work_execution(r) for r in rows]

    def list_work_items_paged(
        self,
        actor_user_id: UUID,
        *,
        bucket: str = "all",
        department_id: UUID | None = None,
        search: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> PaginatedWorkItemsResponse:
        """Server-filtered, paginated, true-count query replacing the recent-60 cap."""
        clean_limit = max(1, min(100, int(limit)))
        clean_offset = max(0, int(offset))
        clean_bucket = (bucket or "all").strip().lower()
        allowed_buckets = {
            "all",
            "active_ai",
            "needs_my_action",
            "pending_approvals",
            "blocked_or_failed",
            "completed_ai",
        }
        if clean_bucket not in allowed_buckets:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unsupported work-item filter bucket: {clean_bucket}",
            )

        with self._open_rls(actor_user_id, self._settings) as conn:
            role = self._require_staff(conn, actor_user_id)
            is_supervisor_or_admin = role in {"supervisor", "admin"}
            if clean_bucket == "pending_approvals" and not is_supervisor_or_admin:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Pending approvals queue requires supervisor or administrator access.",
                )

            base_clauses: list[str] = []
            base_params: list[Any] = []
            if department_id is not None:
                base_clauses.append("wi.department_id = %s")
                base_params.append(str(department_id))
            if search and search.strip():
                like = f"%{search.strip()}%"
                base_clauses.append(
                    "(g.tracking_ref ILIKE %s OR g.title ILIKE %s "
                    "OR COALESCE(wi.blocked_reason, '') ILIKE %s)"
                )
                base_params.extend([like, like, like])
            base_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""

            pending_exists = (
                "EXISTS ("
                "SELECT 1 FROM app.ai_action_approvals ap "
                "WHERE ap.work_item_id = wi.id AND ap.status = 'PENDING'"
                ")"
            )

            counts_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) FILTER (
                        WHERE wi.status IN ('QUEUED_FOR_EMPLOYEE', 'RUNNING')
                    )::int AS active_ai,
                    COUNT(*) FILTER (
                        WHERE wi.status IN (
                            'WAITING_FOR_REVIEW',
                            'ACKNOWLEDGED_BY_STAFF',
                            'BLOCKED_EMPLOYEE_UNAVAILABLE',
                            'FAILED'
                        )
                    )::int AS needs_my_action,
                    COUNT(*) FILTER (WHERE {pending_exists})::int AS pending_approvals,
                    COUNT(*) FILTER (
                        WHERE wi.status IN ('BLOCKED_EMPLOYEE_UNAVAILABLE', 'FAILED')
                    )::int AS blocked_or_failed,
                    COUNT(*) FILTER (
                        WHERE wi.status IN ('COMPLETED', 'HANDLED')
                    )::int AS completed_ai,
                    COUNT(*)::int AS total
                FROM app.department_ai_work_items wi
                JOIN app.grievances g ON g.id = wi.grievance_id
                {base_where}
                """,
                tuple(base_params),
            ).fetchone()

            counts = WorkItemBucketCounts(
                active_ai=int(counts_row[0] or 0) if counts_row else 0,
                needs_my_action=int(counts_row[1] or 0) if counts_row else 0,
                pending_approvals=(
                    int(counts_row[2] or 0) if (counts_row and is_supervisor_or_admin) else 0
                ),
                blocked_or_failed=int(counts_row[3] or 0) if counts_row else 0,
                completed_ai=int(counts_row[4] or 0) if counts_row else 0,
                total=int(counts_row[5] or 0) if counts_row else 0,
            )

            item_clauses = list(base_clauses)
            item_params = list(base_params)
            if clean_bucket == "active_ai":
                item_clauses.append("wi.status IN ('QUEUED_FOR_EMPLOYEE', 'RUNNING')")
            elif clean_bucket == "needs_my_action":
                item_clauses.append(
                    "wi.status IN ('WAITING_FOR_REVIEW', 'ACKNOWLEDGED_BY_STAFF', "
                    "'BLOCKED_EMPLOYEE_UNAVAILABLE', 'FAILED')"
                )
            elif clean_bucket == "pending_approvals":
                item_clauses.append(pending_exists)
            elif clean_bucket == "blocked_or_failed":
                item_clauses.append("wi.status IN ('BLOCKED_EMPLOYEE_UNAVAILABLE', 'FAILED')")
            elif clean_bucket == "completed_ai":
                item_clauses.append("wi.status IN ('COMPLETED', 'HANDLED')")
            item_where = f"WHERE {' AND '.join(item_clauses)}" if item_clauses else ""

            paged_select_sql = self._WORK_ITEM_SELECT_SQL.replace(
                "COALESCE(r.tool_summary, '[]'::jsonb)",
                f"COALESCE(r.tool_summary, '[]'::jsonb), "
                f"({pending_exists}) AS has_pending_approval, "
                "COUNT(*) OVER() AS total_count",
                1,
            )
            rows = conn.execute(
                f"""
                {paged_select_sql}
                {item_where}
                ORDER BY wi.updated_at DESC
                LIMIT %s OFFSET %s
                """,
                (*item_params, clean_limit, clean_offset),
            ).fetchall()

            # Because _WORK_ITEM_SELECT_SQL ends with aliased tables, map cleanly by position.
            items: list[DepartmentWorkExecutionRecord] = []
            total = 0
            for r in rows:
                has_pend = bool(r[30]) if len(r) > 30 else False
                if len(r) > 31 and r[31] is not None:
                    total = int(r[31])
                items.append(self._row_to_work_execution(r[:30], has_pending_approval=has_pend))
            if not rows and clean_offset == 0:
                total = 0
            elif not rows:
                total = counts.total
            return PaginatedWorkItemsResponse(
                items=items,
                total=total,
                limit=clean_limit,
                offset=clean_offset,
                counts=counts,
            )

    def get_work_item_detail(
        self, actor_user_id: UUID, work_item_id: UUID
    ) -> DepartmentWorkExecutionRecord:
        with self._open_rls(actor_user_id, self._settings) as conn:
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
        is_system_worker: bool = False,
    ) -> ClaimedWorkItemExecution:
        try:
            with self._open_tx(actor_user_id, is_system_worker) as conn:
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
                constraints_map = {
                    str(tg["tool_name"]): dict(tg.get("constraints") or {})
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
                    is_system_worker=is_system_worker,
                    tool_constraints=constraints_map,
                )
                resumed_from_checkpoint = False
                if bool(row[0]) and row[5] is not None:
                    resumed_row = conn.execute(
                        """
                        SELECT COALESCE(
                            (checkpoint_state->>'has_remaining_steps')::boolean,
                            false
                        )
                        FROM app.department_ai_runs
                        WHERE id = %s
                        """,
                        (str(row[5]),),
                    ).fetchone()
                    resumed_from_checkpoint = bool(resumed_row and resumed_row[0])

                limits = dict(cfg.get("operational_limits") or {})
                try:
                    max_daily_runs = int(limits.get("max_daily_runs") or 0)
                except TypeError, ValueError:
                    max_daily_runs = 0
                if (
                    bool(row[0])
                    and not resumed_from_checkpoint
                    and max_daily_runs > 0
                    and row[5] is not None
                    and row[6] is not None
                ):
                    count_row = conn.execute(
                        """
                        SELECT COUNT(*)
                        FROM app.department_ai_runs
                        WHERE department_agent_id = %s
                          AND id <> %s
                          AND created_at >= date_trunc('day', now() AT TIME ZONE 'UTC')
                        """,
                        (str(row[6]), str(row[5])),
                    ).fetchone()
                    prior_today_runs = int(count_row[0] or 0) if count_row else 0
                    if prior_today_runs >= max_daily_runs:
                        budget_msg = (
                            "Daily AI employee run budget exceeded "
                            f"({prior_today_runs}/{max_daily_runs} runs today UTC)."
                        )
                        conn.execute(
                            """
                            UPDATE app.department_ai_work_items
                            SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
                                blocked_reason = %s,
                                error_code = 'DAILY_RUN_BUDGET_EXCEEDED',
                                error_detail = %s
                            WHERE id = %s
                            """,
                            (budget_msg, budget_msg, str(work_item_id)),
                        )
                        conn.execute(
                            """
                            SELECT app.finish_department_ai_run(
                                %s, 'failed', 0, 0, 0,
                                'DAILY_RUN_BUDGET_EXCEEDED', %s, '{}'::jsonb, '[]'::jsonb, 0
                            )
                            """,
                            (str(row[5]), budget_msg),
                        )
                        if row[9] is not None:
                            conn.execute(
                                "UPDATE app.workflow_runs SET status = 'FAILED', "
                                "updated_at = now() WHERE id = %s",
                                (str(row[9]),),
                            )
                        wi_row = conn.execute(
                            self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                            (str(work_item_id),),
                        ).fetchone()
                        assert wi_row is not None
                        return ClaimedWorkItemExecution(
                            claimed=False,
                            block_reason="DAILY_RUN_BUDGET_EXCEEDED",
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
                            tool_context=None,
                            checkpoint_store=PostgresCheckpointStore(
                                actor_user_id,
                                self._settings,
                                is_system_worker=is_system_worker,
                            ),
                            resume_from_checkpoint=False,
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
                    checkpoint_store=PostgresCheckpointStore(
                        actor_user_id,
                        self._settings,
                        is_system_worker=is_system_worker,
                    ),
                    resume_from_checkpoint=resumed_from_checkpoint,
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
        is_system_worker: bool = False,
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

        with self._open_tx(actor_user_id, is_system_worker) as conn:
            run_row = conn.execute(
                "SELECT status FROM app.department_ai_runs WHERE id = %s FOR UPDATE",
                (str(run_id),),
            ).fetchone()
            if run_row is not None and str(run_row[0]) in {"cancelled", "completed", "failed"}:
                cur_row = conn.execute(
                    self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                    (str(work_item_id),),
                ).fetchone()
                if cur_row is not None:
                    return self._row_to_work_execution(cur_row)

            row = conn.execute(
                """
                UPDATE app.department_ai_work_items
                SET status = %s,
                    result_summary = %s,
                    error_code = %s,
                    error_detail = %s,
                    completed_at = CASE WHEN %s IN ('COMPLETED', 'FAILED') THEN now() ELSE NULL END
                WHERE id = %s
                  AND status = 'RUNNING'
                  AND (employee_run_id = %s OR employee_run_id IS NULL)
                RETURNING workflow_run_id, workflow_job_id, grievance_id
                """,
                (
                    wi_status,
                    redact_secrets(result_summary or "")[:1000] if result_summary else None,
                    error_code,
                    redact_secrets(error_detail or "")[:600] if error_detail else None,
                    wi_status,
                    str(work_item_id),
                    str(run_id),
                ),
            ).fetchone()
            if row is None:
                cur_row = conn.execute(
                    self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                    (str(work_item_id),),
                ).fetchone()
                if cur_row is not None:
                    return self._row_to_work_execution(cur_row)
                raise HTTPException(status_code=404, detail="Work item not found.")
            wf_run_id, wf_job_id, grievance_id = row[:3]

            conn.execute(
                """
                SELECT app.finish_department_ai_run(
                    %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s
                )
                """,
                (
                    str(run_id),
                    run_status,
                    steps_used,
                    tool_calls_used,
                    duration_ms,
                    error_code,
                    redact_secrets(error_detail or "")[:600] if error_detail else None,
                    json.dumps(checkpoint_state, default=str),
                    json.dumps(tool_receipts, default=str),
                    elapsed_active_ms,
                ),
            )
            conn.execute(
                "UPDATE app.workflow_runs SET status = %s, updated_at = now() WHERE id = %s",
                (wf_status, str(wf_run_id)),
            )
            if wf_job_id is not None and not is_system_worker:
                # Worker owns fenced lease finalization for is_system_worker=True runs.
                job_st = (
                    "COMPLETED" if status in ("completed", "waiting_for_approval") else "FAILED"
                )
                conn.execute(
                    "UPDATE app.workflow_jobs SET status = %s, lease_owner = NULL, "
                    "lease_until = NULL, updated_at = now() WHERE id = %s "
                    "AND (lease_owner IS NULL OR lease_owner = 'dept-employee-runtime')",
                    (job_st, str(wf_job_id)),
                )
            if not is_system_worker:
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
            else:
                import contextlib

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
                                    {
                                        "run_id": str(run_id),
                                        "status": wi_status,
                                        "error_code": error_code,
                                    }
                                ),
                            ),
                        )
                except psycopg.errors.InsufficientPrivilege:
                    # System worker runs may execute without an authenticated department actor;
                    # the completion telemetry is already persisted in app.execution_events and
                    # app.department_ai_runs.
                    pass
            out_row = conn.execute(
                self._WORK_ITEM_SELECT_SQL + " WHERE wi.id = %s LIMIT 1",
                (str(work_item_id),),
            ).fetchone()
            assert out_row is not None
            return self._row_to_work_execution(out_row)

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
        is_system_orchestrator: bool = False,
    ) -> AiTaskAssignmentRecord:
        with self._open_tx(actor_user_id, is_system_worker=is_system_orchestrator) as conn:
            if is_system_orchestrator:
                role = "system"
                requester_uid: str | None = None
            else:
                role = self._require_staff(conn, actor_user_id)
                if role not in {"supervisor", "admin"}:
                    raise HTTPException(
                        status_code=403,
                        detail=(
                            "Supervisor or admin authority required for supervisor coordination."
                        ),
                    )
                requester_uid = str(actor_user_id)
            cleaned = grievance_ref_or_id.strip()
            try:
                g_row = conn.execute(
                    "SELECT id, department_id, jurisdiction_id, is_sensitive, "
                    "assigned_officer_id, identity_hiding, version FROM app.grievances "
                    "WHERE id = %s",
                    (str(UUID(cleaned)),),
                ).fetchone()
            except ValueError:
                g_row = conn.execute(
                    "SELECT id, department_id, jurisdiction_id, is_sensitive, "
                    "assigned_officer_id, identity_hiding, version FROM app.grievances "
                    "WHERE UPPER(tracking_ref) = UPPER(%s)",
                    (cleaned,),
                ).fetchone()
            if g_row is None:
                raise HTTPException(
                    status_code=404,
                    detail="Grievance not found or outside authorized supervisor scope.",
                )
            gid, dept_id, jur_id, is_sens, assigned_officer = g_row[:5]
            id_hide = bool(g_row[5]) if len(g_row) > 5 and g_row[5] is not None else bool(is_sens)
            case_version = int(g_row[6]) if len(g_row) > 6 and g_row[6] is not None else 1
            if (
                not is_system_orchestrator
                and is_sens
                and role != "admin"
                and assigned_officer != actor_user_id
            ):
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
            scope_payload = {
                "role": role,
                "origin": "system_workflow" if is_system_orchestrator else "manual_staff",
                "department_id": str(dept_id),
                "is_sensitive": bool(is_sens),
                "identity_hiding": id_hide,
                "case_version": case_version,
            }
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
                    requester_uid,
                    role,
                    str(dept_id),
                    str(dept_id),
                    str(jur_id) if jur_id else None,
                    str(wf_row[0]),
                    str(corr_id),
                    idempotency_key,
                    redact_secrets(brief)[:4000],
                    json.dumps(scope_payload),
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
        is_system_orchestrator: bool = False,
    ) -> AiTaskAssignmentRecord:
        with self._open_tx(actor_user_id, is_system_worker=is_system_orchestrator) as conn:
            role = "system" if is_system_orchestrator else self._require_staff(conn, actor_user_id)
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
                    None if is_system_orchestrator else str(actor_user_id),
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
        self,
        actor_user_id: UUID,
        assignment_id: UUID,
        *,
        is_system_orchestrator: bool = False,
    ) -> DepartmentWorkExecutionRecord:
        tx = (
            self._open_tx(actor_user_id, is_system_worker=True)
            if is_system_orchestrator
            else self._open_rls(actor_user_id, self._settings)
        )
        with tx as conn:
            if not is_system_orchestrator:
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
        is_system_orchestrator: bool = False,
    ) -> AiTaskAssignmentRecord:
        with self._open_tx(actor_user_id, is_system_worker=is_system_orchestrator) as conn:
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
        with self._open_rls(actor_user_id, self._settings) as conn:
            self._require_staff(conn, actor_user_id)
            clauses: list[str] = []
            params: list[Any] = []
            if root_id:
                clauses.append("a.root_id = %s")
                params.append(str(root_id))
            if grievance_ref_or_id:
                cleaned = grievance_ref_or_id.strip()
                try:
                    params.append(str(UUID(cleaned)))
                    clauses.append("a.grievance_id = %s")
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
        workflow_run_id: UUID | None = None,
        limit: int = 80,
        is_system_orchestrator: bool = False,
    ) -> list[TriageExecutionEventSummary]:
        tx = (
            self._open_tx(actor_user_id, is_system_worker=True)
            if is_system_orchestrator
            else self._open_rls(actor_user_id, self._settings)
        )
        with tx as conn:
            if not is_system_orchestrator:
                self._require_staff(conn, actor_user_id)
            clauses: list[str] = []
            params: list[Any] = []
            if grievance_id is not None:
                clauses.append("e.grievance_id = %s")
                params.append(str(grievance_id))
            if workflow_run_id is not None:
                clauses.append("e.workflow_run_id = %s")
                params.append(str(workflow_run_id))
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = conn.execute(
                f"""
                SELECT e.seq_id, e.event_type, e.actor_kind, e.occurred_at, e.safe_payload,
                       e.workflow_run_id, e.grievance_id, e.correlation_id
                FROM app.execution_events e
                {where_sql}
                ORDER BY e.seq_id DESC
                LIMIT %s
                """,
                tuple(params),
            ).fetchall()
            return [
                TriageExecutionEventSummary(
                    seq_id=int(r[0]),
                    event_type=str(r[1]),
                    actor_kind=str(r[2]),
                    occurred_at=r[3],
                    safe_payload=dict(r[4] or {}),
                    workflow_run_id=r[5] if len(r) > 5 else None,
                    grievance_id=r[6] if len(r) > 6 else None,
                    correlation_id=r[7] if len(r) > 7 else None,
                )
                for r in reversed(rows)
            ]

    def get_grievance_sensitivity_flags(
        self,
        actor_user_id: UUID,
        grievance_id: UUID,
        *,
        is_system_orchestrator: bool = False,
    ) -> tuple[bool, bool]:
        """Authoritative lookup of (is_sensitive, identity_hiding) flags."""
        tx = (
            self._open_tx(actor_user_id, is_system_worker=True)
            if is_system_orchestrator
            else self._open_rls(actor_user_id, self._settings)
        )
        with tx as conn:
            if not is_system_orchestrator:
                self._require_staff(conn, actor_user_id)
            row = conn.execute(
                """
                SELECT is_sensitive, identity_hiding
                FROM app.grievances
                WHERE id = %s
                """,
                (str(grievance_id),),
            ).fetchone()
            if row is None:
                raise PermissionError(
                    "Grievance sensitivity flags unavailable or outside caller scope."
                )
            if not isinstance(row[0], bool) or not isinstance(row[1], bool):
                raise PermissionError(
                    "Grievance sensitivity flags are missing or malformed; failing closed."
                )
            return row[0], row[1]

    def get_staff_overview(
        self,
        actor_user_id: UUID,
        *,
        grievance_ref_or_id: str | None = None,
    ) -> StaffSupervisorOverviewResponse:
        # Resolve the case before paging. A missing assignment must never
        # turn a case lookup into a department-wide event feed.
        runs = []
        case_version = None
        scoped_grievance_id: UUID | None = None
        if grievance_ref_or_id is None:
            work_items = self.list_work_items(actor_user_id)
        else:
            ref = grievance_ref_or_id.strip()
            with self._open_rls(actor_user_id, self._settings) as conn:
                self._require_staff(conn, actor_user_id)
                try:
                    key = str(UUID(ref))
                    predicate = "id = %s"
                except ValueError:
                    key = ref
                    predicate = "UPPER(tracking_ref) = UPPER(%s)"
                row = conn.execute(
                    "SELECT id, version FROM app.grievances WHERE " + predicate, (key,)
                ).fetchone()
                if row is None:
                    raise HTTPException(status_code=404, detail="Grievance unavailable.")
                scoped_grievance_id = UUID(str(row[0]))
                case_version = row[1]
                grievance_ref_or_id = str(scoped_grievance_id)
                rows = conn.execute(
                    self._WORK_ITEM_SELECT_SQL
                    + " WHERE wi.grievance_id = %s ORDER BY wi.updated_at DESC LIMIT 60",
                    (grievance_ref_or_id,),
                ).fetchall()
                work_items = [self._row_to_work_execution(r) for r in rows]
                run_ids = [str(w.employee_run_id) for w in work_items if w.employee_run_id]
                if run_ids:
                    # Only return employee runs linked to visible work items. Never
                    # return conversation messages or raw provider error details.
                    run_rows = conn.execute(
                        """
                        SELECT id, thread_id, department_id, published_revision_id,
                               published_revision_number, workflow_run_id, correlation_id,
                               status, model_provider, model_name, steps_used, tool_calls_used,
                               elapsed_active_ms, resumable, duration_ms, error_code,
                               NULL AS error_detail, tool_summary, started_at,
                               completed_at, created_at
                        FROM app.department_ai_runs
                        WHERE id = ANY(%s::uuid[])
                        ORDER BY created_at, id
                        """,
                        (run_ids,),
                    ).fetchall()
                    runs = [_row_to_run(r) for r in run_rows]
        assignments = self.list_assignments_for_actor(
            actor_user_id, grievance_ref_or_id=grievance_ref_or_id
        )
        approvals = self.list_approvals(actor_user_id, grievance_ref_or_id=grievance_ref_or_id)
        events = self.list_execution_events(
            actor_user_id,
            grievance_id=scoped_grievance_id,
            limit=200 if scoped_grievance_id else 120,
        )
        return StaffSupervisorOverviewResponse(
            grievance_version=case_version,
            runs=runs,
            work_items=work_items,
            assignments=assignments,
            approvals=approvals,
            execution_events=events,
        )
