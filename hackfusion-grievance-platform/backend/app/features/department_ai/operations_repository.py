"""PostgreSQL repository and Protocol for Phase 7 Operational Controls & Department Splits."""

from __future__ import annotations

import json
from typing import Any, Protocol
from uuid import UUID

from fastapi import HTTPException, status

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.operations_schemas import (
    ActiveRunOperationsView,
    ApplyDepartmentSplitRequest,
    ConnectorHealthSummary,
    CreateDepartmentRequest,
    CreateDepartmentResponse,
    DepartmentSplitPlanView,
    EmployeeOperationsItem,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    PreviewDepartmentSplitRequest,
    ProviderHealthView,
    QueueHealthSummary,
    RecentAuditItem,
    SplitCategoryRoutingRule,
    SplitConflictItem,
    SplitSuccessorSpec,
    WorkflowJobView,
    WorkItemMigrationDecision,
)
from app.features.department_ai.repository import PostgresDepartmentAiRepository
from app.features.department_ai.schemas import (
    CategoryPolicySummary,
    DepartmentAgentRecord,
    DepartmentReferenceOption,
    JurisdictionReferenceOption,
)


def _compute_provider_health(settings: Settings) -> list[ProviderHealthView]:
    providers: list[ProviderHealthView] = []
    gemini_key = bool((settings.gemini_api_key or "").strip() or (settings.llm_api_key or "").strip())
    providers.append(
        ProviderHealthView(
            provider_id="google_gemini",
            configured=gemini_key,
            model_name=settings.llm_model or "gemini-2.5-flash",
            status="configured" if gemini_key else "unconfigured",
            detail=(
                "Gemini API credentials present."
                if gemini_key
                else "No GEMINI_API_KEY / LLM_API_KEY configured."
            ),
        )
    )
    openai_key = bool((settings.openai_api_key or "").strip())
    providers.append(
        ProviderHealthView(
            provider_id="openai_compatible",
            configured=openai_key,
            model_name=settings.llm_model if openai_key else None,
            status="configured" if openai_key else "unconfigured",
            detail="OpenAI credentials configured." if openai_key else "No OPENAI_API_KEY configured.",
        )
    )
    emb_key = bool(
        (settings.embedding_api_key or "").strip()
        or (settings.gemini_api_key or "").strip()
        or openai_key
    )
    providers.append(
        ProviderHealthView(
            provider_id="embedding_provider",
            configured=emb_key,
            model_name=settings.embedding_model or "gemini-embedding-001",
            status="configured" if emb_key else "unconfigured",
            detail=(
                f"Embedding model {settings.embedding_model} ({settings.embedding_version})."
                if emb_key
                else "No live embedding API key configured; RAG ingestion stays unindexed."
            ),
        )
    )
    return providers


class OperationsRepository(Protocol):
    """Protocol for Phase 7 operational controls, health aggregation, & department splits."""

    def set_employee_status(
        self,
        actor_user_id: UUID,
        department_id: UUID,
        *,
        target_status: str,
        reason: str,
        expected_draft_version: int | None,
    ) -> DepartmentAgentRecord: ...

    def rollback_employee_revision(
        self,
        actor_user_id: UUID,
        department_id: UUID,
        *,
        target_revision_id: UUID,
        note: str,
        expected_draft_version: int | None,
    ) -> DepartmentAgentRecord: ...

    def cancel_run(
        self, actor_user_id: UUID, run_id: UUID, *, reason: str
    ) -> ActiveRunOperationsView: ...

    def retry_workflow_job(
        self, actor_user_id: UUID, job_id: UUID, *, force: bool, reason: str
    ) -> WorkflowJobView: ...

    def move_job_to_dead_letter(
        self, actor_user_id: UUID, job_id: UUID, *, reason: str
    ) -> WorkflowJobView: ...

    def get_operations_dashboard(
        self, actor_user_id: UUID, *, department_id: UUID | None = None
    ) -> OperationsDashboardResponse: ...

    def create_department_and_provision(
        self, actor_user_id: UUID, actor_email: str | None, payload: CreateDepartmentRequest
    ) -> CreateDepartmentResponse: ...

    def preview_department_split(
        self, actor_user_id: UUID, payload: PreviewDepartmentSplitRequest
    ) -> DepartmentSplitPlanView: ...

    def list_split_plans(
        self, actor_user_id: UUID, *, source_department_id: UUID | None = None
    ) -> list[DepartmentSplitPlanView]: ...

    def apply_department_split(
        self,
        actor_user_id: UUID,
        actor_email: str | None,
        split_plan_id: UUID,
        payload: ApplyDepartmentSplitRequest,
    ) -> DepartmentSplitPlanView: ...


class PostgresOperationsRepository:
    """PostgreSQL implementation reusing existing immutable revision and audit foundations."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._ai_repo = PostgresDepartmentAiRepository(self._settings)

    def _require_admin(self, conn: Any, actor_user_id: UUID) -> None:
        row = conn.execute("SELECT app.is_platform_admin(%s)", (str(actor_user_id),)).fetchone()
        if not row or not bool(row[0]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Platform admin privilege required.",
            )

    def _resolve_staff_scope(
        self, conn: Any, actor_user_id: UUID, requested_dept_id: UUID | None
    ) -> tuple[bool, list[UUID]]:
        row = conn.execute("SELECT app.is_platform_admin(%s)", (str(actor_user_id),)).fetchone()
        if row and bool(row[0]):
            return True, ([requested_dept_id] if requested_dept_id else [])
        rows = conn.execute(
            """
            SELECT department_id
            FROM app.staff_assignments
            WHERE user_id = %s AND is_active = true
              AND role IN ('officer', 'supervisor', 'admin')
              AND department_id IS NOT NULL
            """,
            (str(actor_user_id),),
        ).fetchall()
        assigned = [r[0] for r in rows]
        if not assigned:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active department staff assignment required.",
            )
        if requested_dept_id is not None:
            if requested_dept_id not in assigned:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Unauthorized department operations scope.",
                )
            return False, [requested_dept_id]
        return False, assigned

    def set_employee_status(
        self,
        actor_user_id: UUID,
        department_id: UUID,
        *,
        target_status: str,
        reason: str,
        expected_draft_version: int | None,
    ) -> DepartmentAgentRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_admin(conn, actor_user_id)
            row = conn.execute(
                """
                SELECT id, draft_version, status
                FROM app.department_agents
                WHERE department_id = %s
                FOR UPDATE
                """,
                (str(department_id),),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Department AI employee not found.")
            if expected_draft_version is not None and int(row[1]) != expected_draft_version:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Employee configuration changed concurrently (expected v{expected_draft_version}, found v{row[1]}).",
                )
            conn.execute(
                """
                UPDATE app.department_agents
                SET status = %s,
                    draft_version = draft_version + 1,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (target_status, str(actor_user_id), str(row[0])),
            )
            conn.execute(
                """
                SELECT app.append_audit_event(
                    NULL::uuid, 'admin', %s, 'app.department_agents',
                    %s, 'department-ai-ops-v1', 'SUCCEEDED', %s::jsonb
                )
                """,
                (
                    f"department_ai.employee_{target_status}",
                    str(row[0]),
                    json.dumps({"department_id": str(department_id), "reason": redact_secrets(reason)}),
                ),
            )
        emp = self._ai_repo.get_employee_by_department(actor_user_id, department_id)
        assert emp is not None
        return emp

    def rollback_employee_revision(
        self,
        actor_user_id: UUID,
        department_id: UUID,
        *,
        target_revision_id: UUID,
        note: str,
        expected_draft_version: int | None,
    ) -> DepartmentAgentRecord:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_admin(conn, actor_user_id)
            ag_row = conn.execute(
                """
                SELECT id, draft_version, active_published_revision_id
                FROM app.department_agents
                WHERE department_id = %s
                FOR UPDATE
                """,
                (str(department_id),),
            ).fetchone()
            if not ag_row:
                raise HTTPException(status_code=404, detail="Department AI employee not found.")
            if expected_draft_version is not None and int(ag_row[1]) != expected_draft_version:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Draft changed concurrently (expected v{expected_draft_version}, found v{ag_row[1]}).",
                )
            rev_row = conn.execute(
                """
                SELECT id, revision_number
                FROM app.department_agent_revisions
                WHERE id = %s AND department_id = %s
                """,
                (str(target_revision_id), str(department_id)),
            ).fetchone()
            if not rev_row:
                raise HTTPException(
                    status_code=404, detail="Target immutable revision not found for this department."
                )

            conn.execute(
                """
                UPDATE app.department_agents
                SET active_published_revision_id = %s,
                    draft_version = draft_version + 1,
                    updated_by = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (str(target_revision_id), str(actor_user_id), str(ag_row[0])),
            )
            conn.execute(
                """
                SELECT app.append_audit_event(
                    NULL::uuid, 'admin', 'department_ai.revision_rolled_back',
                    'app.department_agent_revisions', %s, 'department-ai-ops-v1',
                    'SUCCEEDED', %s::jsonb
                )
                """,
                (
                    str(target_revision_id),
                    json.dumps(
                        {
                            "department_id": str(department_id),
                            "previous_revision_id": str(ag_row[2]) if ag_row[2] else None,
                            "target_revision_number": int(rev_row[1]),
                            "note": redact_secrets(note),
                        }
                    ),
                ),
            )
        emp = self._ai_repo.get_employee_by_department(actor_user_id, department_id)
        assert emp is not None
        return emp

    def cancel_run(
        self, actor_user_id: UUID, run_id: UUID, *, reason: str
    ) -> ActiveRunOperationsView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            is_admin, scoped_depts = self._resolve_staff_scope(conn, actor_user_id, None)
            run_row = conn.execute(
                """
                SELECT r.id, r.run_kind, r.department_id, d.department_name, r.grievance_id,
                       g.tracking_ref, r.status, r.published_revision_id, r.published_revision_number,
                       r.steps_used, r.tool_calls_used, r.workflow_run_id, r.work_item_id,
                       r.started_at, r.created_at
                FROM app.department_ai_runs r
                JOIN app.departments d ON d.id = r.department_id
                LEFT JOIN app.grievances g ON g.id = r.grievance_id
                WHERE r.id = %s
                FOR UPDATE OF r
                """,
                (str(run_id),),
            ).fetchone()
            if not run_row:
                raise HTTPException(status_code=404, detail="Department AI run not found.")
            if not is_admin and run_row[2] not in scoped_depts:
                raise HTTPException(status_code=403, detail="Unauthorized department run scope.")
            if run_row[6] in {"completed", "failed", "cancelled"}:
                raise HTTPException(
                    status_code=409,
                    detail=f"Run is already terminal ({run_row[6]}) and cannot be cancelled.",
                )

        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                UPDATE app.department_ai_runs
                SET status = 'cancelled',
                    error_code = 'CANCELLED_BY_OPERATOR',
                    error_detail = %s,
                    completed_at = now()
                WHERE id = %s
                """,
                (redact_secrets(reason)[:400], str(run_id)),
            )
            conn.execute(
                """
                UPDATE app.workflow_runs
                SET status = 'CANCELLED', completed_at = now(), updated_at = now()
                WHERE id = %s
                """,
                (str(run_row[11]),),
            )
            if run_row[12] is not None:
                conn.execute(
                    """
                    UPDATE app.department_ai_work_items
                    SET status = 'HANDLED', result_summary = %s, completed_at = now()
                    WHERE id = %s
                    """,
                    (f"Cancelled: {redact_secrets(reason)[:200]}", str(run_row[12])),
                )
            conn.execute(
                """
                SELECT app.append_audit_event(
                    %s::uuid, 'admin', 'department_ai.run_cancelled',
                    'app.department_ai_runs', %s, 'department-ai-ops-v1', 'SUCCEEDED', %s::jsonb
                )
                """,
                (
                    str(run_row[4]) if run_row[4] else None,
                    str(run_id),
                    json.dumps({"reason": redact_secrets(reason)[:300]}),
                ),
            )
        return ActiveRunOperationsView(
            run_id=run_row[0],
            run_kind=run_row[1],
            department_id=run_row[2],
            department_name=run_row[3],
            grievance_id=run_row[4],
            tracking_ref=run_row[5],
            status="cancelled",
            pinned_revision_id=run_row[7],
            pinned_revision_number=int(run_row[8]),
            steps_used=int(run_row[9]),
            tool_calls_used=int(run_row[10]),
            error_code="CANCELLED_BY_OPERATOR",
            error_detail=redact_secrets(reason)[:400],
            started_at=run_row[13],
            created_at=run_row[14],
        )

    def retry_workflow_job(
        self, actor_user_id: UUID, job_id: UUID, *, force: bool, reason: str
    ) -> WorkflowJobView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            is_admin, scoped_depts = self._resolve_staff_scope(conn, actor_user_id, None)
            j_row = conn.execute(
                """
                SELECT j.id, j.job_type, j.grievance_id, g.tracking_ref, g.department_id,
                       d.department_name, j.status, j.attempt_count, j.last_error_code,
                       j.lease_until, j.updated_at
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE j.id = %s
                """,
                (str(job_id),),
            ).fetchone()
            if not j_row:
                raise HTTPException(status_code=404, detail="Workflow job not found.")
            if not is_admin and j_row[4] not in scoped_depts:
                raise HTTPException(status_code=403, detail="Unauthorized workflow job scope.")
            if j_row[6] == "COMPLETED":
                raise HTTPException(status_code=409, detail="Completed workflow job cannot be retried.")
            if j_row[6] == "DEAD_LETTER" and not force:
                raise HTTPException(
                    status_code=409,
                    detail="Dead-letter job requires explicit force=true retry override.",
                )

        with open_backend_service_transaction(self._settings) as conn:
            upd = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET status = 'PENDING',
                    lease_owner = NULL,
                    lease_until = NULL,
                    next_retry_at = now(),
                    last_error_code = NULL,
                    updated_at = now()
                WHERE id = %s
                RETURNING updated_at
                """,
                (str(job_id),),
            ).fetchone()
            conn.execute(
                """
                SELECT app.append_audit_event(
                    %s::uuid, 'admin', 'workflow_job.retried',
                    'app.workflow_jobs', %s, 'department-ai-ops-v1', 'SUCCEEDED', %s::jsonb
                )
                """,
                (
                    str(j_row[2]) if j_row[2] else None,
                    str(job_id),
                    json.dumps({"force": force, "reason": redact_secrets(reason)[:200]}),
                ),
            )
            return WorkflowJobView(
                id=j_row[0],
                job_type=j_row[1],
                grievance_id=j_row[2],
                tracking_ref=j_row[3],
                department_id=j_row[4],
                department_name=j_row[5],
                status="PENDING",
                attempt_count=int(j_row[7]),
                last_error_code=None,
                lease_until=None,
                is_stale_lease=False,
                updated_at=upd[0] if upd else j_row[10],
            )

    def move_job_to_dead_letter(
        self, actor_user_id: UUID, job_id: UUID, *, reason: str
    ) -> WorkflowJobView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            is_admin, scoped_depts = self._resolve_staff_scope(conn, actor_user_id, None)
            j_row = conn.execute(
                """
                SELECT j.id, j.job_type, j.grievance_id, g.tracking_ref, g.department_id,
                       d.department_name, j.status, j.attempt_count, j.updated_at
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE j.id = %s
                """,
                (str(job_id),),
            ).fetchone()
            if not j_row:
                raise HTTPException(status_code=404, detail="Workflow job not found.")
            if not is_admin and j_row[4] not in scoped_depts:
                raise HTTPException(status_code=403, detail="Unauthorized workflow job scope.")

        with open_backend_service_transaction(self._settings) as conn:
            upd = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET status = 'DEAD_LETTER',
                    lease_owner = NULL,
                    lease_until = NULL,
                    last_error_code = %s,
                    updated_at = now()
                WHERE id = %s
                RETURNING updated_at
                """,
                (redact_secrets(reason)[:80], str(job_id)),
            ).fetchone()
            conn.execute(
                """
                SELECT app.append_audit_event(
                    %s::uuid, 'admin', 'workflow_job.dead_lettered',
                    'app.workflow_jobs', %s, 'department-ai-ops-v1', 'SUCCEEDED', %s::jsonb
                )
                """,
                (
                    str(j_row[2]) if j_row[2] else None,
                    str(job_id),
                    json.dumps({"reason": redact_secrets(reason)[:200]}),
                ),
            )
            return WorkflowJobView(
                id=j_row[0],
                job_type=j_row[1],
                grievance_id=j_row[2],
                tracking_ref=j_row[3],
                department_id=j_row[4],
                department_name=j_row[5],
                status="DEAD_LETTER",
                attempt_count=int(j_row[7]),
                last_error_code=redact_secrets(reason)[:80],
                lease_until=None,
                is_stale_lease=False,
                updated_at=upd[0] if upd else j_row[8],
            )

    def get_operations_dashboard(
        self, actor_user_id: UUID, *, department_id: UUID | None = None
    ) -> OperationsDashboardResponse:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            is_admin, scoped_depts = self._resolve_staff_scope(conn, actor_user_id, department_id)
            dept_filter_sql = "" if is_admin and not scoped_depts else "AND d.id = ANY(%s::uuid[])"
            dept_param: tuple[Any, ...] = (
                () if (is_admin and not scoped_depts) else ([str(d) for d in scoped_depts],)
            )

            emp_rows = conn.execute(
                f"""
                SELECT d.id, d.source_department_id, d.department_name, d.lifecycle_status,
                       da.id, da.employee_name, COALESCE(da.status, 'unconfigured'),
                       da.draft_version, da.active_published_revision_id,
                       r.revision_number, da.operational_limits,
                       (
                           SELECT count(*) FROM app.department_ai_runs dr
                           WHERE dr.department_id = d.id
                             AND dr.created_at >= date_trunc('day', now())
                       ) AS daily_runs_used
                FROM app.departments d
                LEFT JOIN app.department_agents da ON da.department_id = d.id
                LEFT JOIN app.department_agent_revisions r ON r.id = da.active_published_revision_id
                WHERE TRUE {dept_filter_sql}
                ORDER BY d.source_department_id ASC
                """,
                dept_param,
            ).fetchall()

            employees: list[EmployeeOperationsItem] = []
            for r in emp_rows:
                limits = r[10] if isinstance(r[10], dict) else json.loads(r[10] or "{}")
                employees.append(
                    EmployeeOperationsItem(
                        department_id=r[0],
                        source_department_id=r[1],
                        department_name=r[2],
                        lifecycle_status=r[3],
                        employee_id=r[4],
                        employee_name=r[5],
                        status=r[6],
                        draft_version=int(r[7]) if r[7] is not None else None,
                        active_published_revision_id=r[8],
                        active_published_revision_number=int(r[9]) if r[9] is not None else None,
                        daily_runs_used=int(r[11] or 0),
                        max_daily_runs=limits.get("max_daily_runs"),
                        max_steps_per_run=limits.get("max_steps_per_run"),
                        max_tool_calls_per_run=limits.get("max_tool_calls_per_run"),
                        timeout_seconds=limits.get("timeout_seconds"),
                    )
                )

            job_where = "" if (is_admin and not scoped_depts) else "AND g.department_id = ANY(%s::uuid[])"
            q_row = conn.execute(
                f"""
                SELECT
                    count(*) FILTER (WHERE j.status = 'PENDING'),
                    count(*) FILTER (WHERE j.status = 'LEASED'),
                    count(*) FILTER (WHERE j.status = 'LEASED' AND j.lease_until < now()),
                    count(*) FILTER (WHERE j.status = 'FAILED'),
                    count(*) FILTER (WHERE j.status = 'DEAD_LETTER'),
                    count(*) FILTER (WHERE j.status = 'COMPLETED')
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                WHERE TRUE {job_where}
                """,
                dept_param,
            ).fetchone()
            assert q_row is not None
            stale_leased, failed_j, dlq_j = int(q_row[2]), int(q_row[3]), int(q_row[4])
            queue_health = QueueHealthSummary(
                pending_jobs=int(q_row[0]),
                leased_jobs=int(q_row[1]),
                stale_leased_jobs=stale_leased,
                failed_jobs=failed_j,
                dead_letter_jobs=dlq_j,
                completed_jobs=int(q_row[5]),
                status="degraded" if (dlq_j > 0 or failed_j > 0 or stale_leased > 0) else "healthy",
            )

            bad_jobs_rows = conn.execute(
                f"""
                SELECT j.id, j.job_type, j.grievance_id, g.tracking_ref, g.department_id,
                       d.department_name, j.status, j.attempt_count, j.last_error_code,
                       j.lease_until, (j.status = 'LEASED' AND j.lease_until < now()) AS is_stale,
                       j.updated_at
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE j.status IN ('FAILED', 'DEAD_LETTER')
                   OR (j.status = 'LEASED' AND j.lease_until < now())
                  {job_where}
                ORDER BY j.updated_at DESC
                LIMIT 25
                """,
                dept_param,
            ).fetchall()
            bad_jobs = [
                WorkflowJobView(
                    id=r[0],
                    job_type=r[1],
                    grievance_id=r[2],
                    tracking_ref=r[3],
                    department_id=r[4],
                    department_name=r[5],
                    status=r[6],
                    attempt_count=int(r[7]),
                    last_error_code=r[8],
                    lease_until=r[9],
                    is_stale_lease=bool(r[10]),
                    updated_at=r[11],
                )
                for r in bad_jobs_rows
            ]

            run_where = "" if (is_admin and not scoped_depts) else "AND r.department_id = ANY(%s::uuid[])"
            active_run_rows = conn.execute(
                f"""
                SELECT r.id, r.run_kind, r.department_id, d.department_name, r.grievance_id,
                       g.tracking_ref, r.status, r.published_revision_id, r.published_revision_number,
                       r.steps_used, r.tool_calls_used, r.error_code, r.error_detail,
                       r.started_at, r.created_at
                FROM app.department_ai_runs r
                JOIN app.departments d ON d.id = r.department_id
                LEFT JOIN app.grievances g ON g.id = r.grievance_id
                WHERE r.status IN ('queued', 'running', 'waiting_for_input', 'interrupted', 'failed')
                  {run_where}
                ORDER BY r.created_at DESC
                LIMIT 25
                """,
                dept_param,
            ).fetchall()
            active_runs = [
                ActiveRunOperationsView(
                    run_id=r[0],
                    run_kind=r[1],
                    department_id=r[2],
                    department_name=r[3],
                    grievance_id=r[4],
                    tracking_ref=r[5],
                    status=r[6],
                    pinned_revision_id=r[7],
                    pinned_revision_number=int(r[8]),
                    steps_used=int(r[9]),
                    tool_calls_used=int(r[10]),
                    error_code=r[11],
                    error_detail=r[12],
                    started_at=r[13],
                    created_at=r[14],
                )
                for r in active_run_rows
            ]

            k_where = "" if (is_admin and not scoped_depts) else "AND department_id = ANY(%s::uuid[])"
            k_row = conn.execute(
                f"""
                SELECT
                    count(*) FILTER (WHERE deleted_at IS NULL),
                    count(*) FILTER (WHERE deleted_at IS NULL AND ingestion_status = 'indexed'),
                    count(*) FILTER (WHERE deleted_at IS NULL AND ingestion_status = 'stale'),
                    count(*) FILTER (WHERE deleted_at IS NULL AND ingestion_status = 'failed_provider'),
                    count(*) FILTER (WHERE deleted_at IS NULL AND ingestion_status = 'revoked')
                FROM app.department_knowledge_sources
                WHERE TRUE {k_where}
                """,
                dept_param,
            ).fetchone()
            assert k_row is not None
            k_total, k_idx, k_stale, k_fail, k_rev = [int(x or 0) for x in k_row]
            k_health = KnowledgeHealthSummary(
                total_sources=k_total,
                indexed_sources=k_idx,
                stale_sources=k_stale,
                failed_sources=k_fail,
                revoked_sources=k_rev,
                status="empty" if k_total == 0 else ("degraded" if (k_stale > 0 or k_fail > 0) else "healthy"),
            )

            c_where = "" if (is_admin and not scoped_depts) else "AND da.department_id = ANY(%s::uuid[])"
            c_row = conn.execute(
                f"""
                SELECT count(*),
                       count(*) FILTER (WHERE cb.verification_status = 'verified'),
                       count(*) FILTER (WHERE cb.verification_status IN ('failed', 'unavailable')),
                       count(*) FILTER (WHERE cb.verification_status = 'unverified')
                FROM app.agent_connector_bindings cb
                JOIN app.department_agents da ON da.id = cb.department_agent_id
                WHERE TRUE {c_where}
                """,
                dept_param,
            ).fetchone()
            mb_where = "" if (is_admin and not scoped_depts) else "AND department_id = ANY(%s::uuid[])"
            mb_row = conn.execute(
                f"""
                SELECT count(*) FILTER (WHERE status = 'connected'),
                       count(*) FILTER (WHERE status IN ('revoked', 'error'))
                FROM app.department_mailbox_connections
                WHERE TRUE {mb_where}
                """,
                dept_param,
            ).fetchone()
            conn_health = ConnectorHealthSummary(
                total_connectors=int(c_row[0] or 0) if c_row else 0,
                verified_connectors=int(c_row[1] or 0) if c_row else 0,
                failed_connectors=int(c_row[2] or 0) if c_row else 0,
                unverified_connectors=int(c_row[3] or 0) if c_row else 0,
                mailboxes_connected=int(mb_row[0] or 0) if mb_row else 0,
                mailboxes_error=int(mb_row[1] or 0) if mb_row else 0,
            )

            ap_where = "" if (is_admin and not scoped_depts) else "AND department_id = ANY(%s::uuid[])"
            ap_cnt = conn.execute(
                f"SELECT count(*) FROM app.ai_action_approvals WHERE status = 'PENDING' {ap_where}",
                dept_param,
            ).fetchone()

            audit_rows = conn.execute(
                """
                SELECT id, actor_kind, action, target_table, target_id, outcome, metadata, created_at
                FROM app.audit_events
                ORDER BY created_at DESC
                LIMIT 20
                """
            ).fetchall()
            audits = [
                RecentAuditItem(
                    id=a[0],
                    actor_kind=a[1],
                    action=a[2],
                    target_table=a[3],
                    target_id=a[4],
                    outcome=a[5],
                    metadata=dict(a[6] or {}),
                    created_at=a[7],
                )
                for a in audit_rows
            ]

            return OperationsDashboardResponse(
                scope="platform_admin" if is_admin else "department_staff",
                providers=_compute_provider_health(self._settings),
                queue_health=queue_health,
                knowledge_health=k_health,
                connector_health=conn_health,
                employees=employees,
                failed_or_dead_letter_jobs=bad_jobs,
                active_or_blocked_runs=active_runs,
                pending_approvals_count=int(ap_cnt[0] or 0) if ap_cnt else 0,
                recent_audit_events=audits,
            )

    def create_department_and_provision(
        self, actor_user_id: UUID, actor_email: str | None, payload: CreateDepartmentRequest
    ) -> CreateDepartmentResponse:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_admin(conn, actor_user_id)
            dup = conn.execute(
                "SELECT 1 FROM app.departments WHERE UPPER(source_department_id) = UPPER(%s)",
                (payload.source_department_id.strip(),),
            ).fetchone()
            if dup:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Department '{payload.source_department_id}' already exists.",
                )
            for cat in payload.categories:
                if cat.sensitive and cat.auto_resolution_allowed:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"Category '{cat.category_id}' violates sensitive auto-resolution prohibition.",
                    )

        with open_backend_service_transaction(self._settings) as conn:
            d_ins = conn.execute(
                """
                INSERT INTO app.departments (
                    source_department_id, department_name, service_scope,
                    jurisdiction_type, is_exempt_24x7, is_active, lifecycle_status
                )
                VALUES (%s, %s, %s, %s, %s, true, 'active')
                RETURNING id, source_department_id, department_name, service_scope, jurisdiction_type, is_exempt_24x7
                """,
                (
                    payload.source_department_id.strip(),
                    payload.department_name.strip(),
                    payload.service_scope.strip(),
                    payload.jurisdiction_type.strip(),
                    payload.is_exempt_24x7,
                ),
            ).fetchone()
            assert d_ins is not None
            dept_id = d_ins[0]
            dept_opt = DepartmentReferenceOption(
                id=dept_id,
                source_department_id=d_ins[1],
                department_name=d_ins[2],
                service_scope=d_ins[3],
                jurisdiction_type=d_ins[4],
                is_exempt_24x7=bool(d_ins[5]),
            )

            linked_jurs: list[JurisdictionReferenceOption] = []
            for jid in payload.existing_jurisdiction_ids:
                conn.execute(
                    "INSERT INTO app.department_jurisdictions (department_id, jurisdiction_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (str(dept_id), str(jid)),
                )
                jr = conn.execute(
                    "SELECT id, jurisdiction_code, name, jurisdiction_level FROM app.jurisdictions WHERE id = %s",
                    (str(jid),),
                ).fetchone()
                if jr:
                    linked_jurs.append(
                        JurisdictionReferenceOption(
                            id=jr[0],
                            jurisdiction_code=jr[1],
                            name=jr[2],
                            jurisdiction_level=jr[3],
                        )
                    )

            for nj in payload.new_jurisdictions:
                jr = conn.execute(
                    """
                    INSERT INTO app.jurisdictions (jurisdiction_code, name, jurisdiction_level)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (jurisdiction_code) DO UPDATE SET name = EXCLUDED.name
                    RETURNING id, jurisdiction_code, name, jurisdiction_level
                    """,
                    (nj.jurisdiction_code.strip(), nj.name.strip(), nj.jurisdiction_level),
                ).fetchone()
                assert jr is not None
                conn.execute(
                    "INSERT INTO app.department_jurisdictions (department_id, jurisdiction_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (str(dept_id), str(jr[0])),
                )
                linked_jurs.append(
                    JurisdictionReferenceOption(
                        id=jr[0],
                        jurisdiction_code=jr[1],
                        name=jr[2],
                        jurisdiction_level=jr[3],
                    )
                )

            created_cats: list[CategoryPolicySummary] = []
            for cat in payload.categories:
                c_row = conn.execute(
                    """
                    INSERT INTO app.category_master (
                        category_id, category_name, subcategory, responsible_department_id,
                        source_department_id, default_assignee_label, sla_days, sensitive,
                        identity_hiding, default_priority, auto_resolution_allowed, policy_note
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING category_id, category_name, subcategory, sla_days, sensitive,
                              identity_hiding, default_priority, auto_resolution_allowed
                    """,
                    (
                        cat.category_id,
                        cat.category_name,
                        cat.subcategory,
                        str(dept_id),
                        dept_opt.source_department_id,
                        cat.default_assignee_label,
                        cat.sla_days,
                        cat.sensitive,
                        cat.identity_hiding,
                        cat.default_priority,
                        cat.auto_resolution_allowed,
                        cat.policy_note,
                    ),
                ).fetchone()
                assert c_row is not None
                created_cats.append(
                    CategoryPolicySummary(
                        category_id=c_row[0],
                        category_name=c_row[1],
                        responsible_department_id=dept_id,
                        sensitive=bool(c_row[4]),
                        auto_resolution_allowed=bool(c_row[7]),
                    )
                )

            conn.execute(
                """
                SELECT app.append_audit_event(
                    NULL::uuid, 'admin', 'department.provisioned',
                    'app.departments', %s, 'department-ai-ops-v1', 'SUCCEEDED', %s::jsonb
                )
                """,
                (
                    str(dept_id),
                    json.dumps(
                        {
                            "source_department_id": dept_opt.source_department_id,
                            "jurisdictions_count": len(linked_jurs),
                            "categories_count": len(created_cats),
                        }
                    ),
                ),
            )

        provisioned_emp: DepartmentAgentRecord | None = None
        if payload.provision_template_id is not None:
            provisioned_emp = self._provision_employee_from_template(
                actor_user_id=actor_user_id,
                actor_email=actor_email,
                department=dept_opt,
                template_id=payload.provision_template_id,
                employee_name=payload.employee_name,
                publish_immediately=payload.auto_publish_employee,
            )

        return CreateDepartmentResponse(
            department=dept_opt,
            jurisdictions=linked_jurs,
            categories=created_cats,
            provisioned_employee=provisioned_emp,
        )

    def _provision_employee_from_template(
        self,
        *,
        actor_user_id: UUID,
        actor_email: str | None,
        department: DepartmentReferenceOption,
        template_id: UUID,
        employee_name: str | None,
        publish_immediately: bool,
    ) -> DepartmentAgentRecord:
        templates = self._ai_repo.list_templates(actor_user_id)
        tmpl = next((t for t in templates if t.id == template_id), None)
        if not tmpl or tmpl.latest_version is None:
            raise HTTPException(status_code=404, detail="Agent template not found.")
        lv = tmpl.latest_version
        from app.features.department_ai.schemas import (
            DepartmentEmployeeDraftInput,
            ToolGrantInput,
        )

        draft = DepartmentEmployeeDraftInput(
            department_id=department.id,
            template_id=tmpl.id,
            template_version_id=lv.id,
            employee_name=employee_name or f"{department.department_name} AI Specialist",
            purpose=lv.default_purpose,
            instructions=lv.default_instructions,
            model_provider=lv.default_provider,
            model_name=lv.default_model,
            scope_mode="department_all",
            jurisdiction_ids=[],
            enabled_capabilities=list(lv.default_capabilities),
            tool_grants=[
                ToolGrantInput(
                    tool_name=g.tool_name,
                    permission_mode=g.permission_mode,
                    scope_patterns=list(g.scope_patterns),
                    constraints=dict(g.constraints),
                )
                for g in lv.default_tool_grants
            ],
            connector_bindings=[],
            operational_limits=lv.default_operational_limits,
            escalation_policy=lv.default_escalation_policy,
            status="active" if publish_immediately else "draft",
        )
        emp = self._ai_repo.upsert_employee_draft(actor_user_id, draft)
        if publish_immediately:
            emp, _ = self._ai_repo.publish_employee_revision(
                actor_user_id,
                actor_email,
                department.id,
                emp.draft_version,
                "Initial revision provisioned from template.",
            )
        return emp

    def _evaluate_split_conflicts(
        self,
        *,
        conn: Any,
        source_dept_id: UUID,
        successors: list[SplitSuccessorSpec],
        routing_rules: list[SplitCategoryRoutingRule],
        work_decisions: list[WorkItemMigrationDecision],
    ) -> tuple[dict[str, Any], list[SplitConflictItem]]:
        conflicts: list[SplitConflictItem] = []
        succ_codes = [s.source_department_id.strip() for s in successors]
        if len(succ_codes) != len(set(succ_codes)):
            conflicts.append(
                SplitConflictItem(
                    code="DUPLICATE_SUCCESSOR_CODE",
                    severity="error",
                    message="Successor departments must have distinct source_department_id codes.",
                )
            )

        cat_rows = conn.execute(
            "SELECT category_id, category_name FROM app.category_master WHERE responsible_department_id = %s",
            (str(source_dept_id),),
        ).fetchall()
        mapped_cats = {r.category_id for r in routing_rules}
        for cid, cname in cat_rows:
            if cid not in mapped_cats:
                conflicts.append(
                    SplitConflictItem(
                        code="UNMAPPED_CATEGORY",
                        severity="error",
                        entity_id=str(cid),
                        message=f"Category {cid} ({cname}) has no successor routing rule.",
                    )
                )
        for rule in routing_rules:
            if rule.target_source_department_id not in succ_codes:
                conflicts.append(
                    SplitConflictItem(
                        code="UNKNOWN_TARGET_SUCCESSOR",
                        severity="error",
                        entity_id=rule.category_id,
                        message=f"Routing rule for {rule.category_id} points to unknown successor '{rule.target_source_department_id}'.",
                    )
                )

        wi_rows = conn.execute(
            """
            SELECT id, status, pinned_revision_id
            FROM app.department_ai_work_items
            WHERE department_id = %s
              AND status IN ('QUEUED_FOR_EMPLOYEE', 'RUNNING', 'WAITING_FOR_REVIEW', 'BLOCKED_EMPLOYEE_UNAVAILABLE', 'FAILED')
            """,
            (str(source_dept_id),),
        ).fetchall()
        decision_map = {d.work_item_id: d for d in work_decisions}
        queued_cnt = running_cnt = waiting_cnt = blocked_cnt = failed_cnt = 0
        for wid, wst, _ in wi_rows:
            if wst == "QUEUED_FOR_EMPLOYEE":
                queued_cnt += 1
            elif wst == "RUNNING":
                running_cnt += 1
            elif wst == "WAITING_FOR_REVIEW":
                waiting_cnt += 1
            elif wst == "BLOCKED_EMPLOYEE_UNAVAILABLE":
                blocked_cnt += 1
            elif wst == "FAILED":
                failed_cnt += 1

            dec = decision_map.get(wid)
            if wst in {"RUNNING", "WAITING_FOR_REVIEW"} and dec is None:
                conflicts.append(
                    SplitConflictItem(
                        code="ACTIVE_WORK_REQUIRES_DECISION",
                        severity="warning",
                        entity_id=str(wid),
                        message=f"Work item {wid} is '{wst}'; explicit migration/keep-pinned decision recommended (defaults to keep_pinned_on_source).",
                    )
                )
            elif dec and dec.action == "migrate_to_successor" and wst == "RUNNING":
                conflicts.append(
                    SplitConflictItem(
                        code="RUNNING_WORK_CANNOT_MIGRATE_MID_RUN",
                        severity="error",
                        entity_id=str(wid),
                        message=f"Running work item {wid} is pinned to its original revision and cannot migrate mid-flight.",
                    )
                )

        ap_cnt = int(
            conn.execute(
                "SELECT count(*) FROM app.ai_action_approvals WHERE department_id = %s AND status = 'PENDING'",
                (str(source_dept_id),),
            ).fetchone()[0]
            or 0
        )
        if ap_cnt > 0:
            conflicts.append(
                SplitConflictItem(
                    code="PENDING_APPROVALS_PRESENT",
                    severity="warning",
                    message=f"{ap_cnt} pending approval(s) exist on source department; approvals remain scoped to original version until resolved.",
                )
            )
        hist_cnt = int(
            conn.execute(
                "SELECT count(*) FROM app.grievances WHERE department_id = %s",
                (str(source_dept_id),),
            ).fetchone()[0]
            or 0
        )

        inventory = {
            "queued_work_items": queued_cnt,
            "running_work_items": running_cnt,
            "waiting_for_review": waiting_cnt,
            "blocked_work_items": blocked_cnt,
            "failed_work_items": failed_cnt,
            "pending_approvals": ap_cnt,
            "historical_grievances_preserved": hist_cnt,
        }
        return inventory, conflicts

    def preview_department_split(
        self, actor_user_id: UUID, payload: PreviewDepartmentSplitRequest
    ) -> DepartmentSplitPlanView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_admin(conn, actor_user_id)
            src = conn.execute(
                "SELECT id, source_department_id, department_name, lifecycle_status FROM app.departments WHERE id = %s",
                (str(payload.source_department_id),),
            ).fetchone()
            if not src:
                raise HTTPException(status_code=404, detail="Source department not found.")
            if src[3] == "retired":
                raise HTTPException(status_code=409, detail="Retired department cannot be split again.")

            inventory, conflicts = self._evaluate_split_conflicts(
                conn=conn,
                source_dept_id=payload.source_department_id,
                successors=payload.successors,
                routing_rules=payload.routing_rules,
                work_decisions=payload.work_decisions,
            )

        has_errors = any(c.severity == "error" for c in conflicts)
        plan_status = "DRAFT" if has_errors else "VALIDATED"

        with open_backend_service_transaction(self._settings) as conn:
            ins = conn.execute(
                """
                INSERT INTO app.department_split_plans (
                    source_department_id, effective_at, plan_status,
                    successor_specs, category_routing_rules, work_migration_decisions,
                    open_work_inventory, conflicts, created_by_user_id
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s)
                RETURNING id, created_at
                """,
                (
                    str(payload.source_department_id),
                    payload.effective_at,
                    plan_status,
                    json.dumps([s.model_dump(mode="json") for s in payload.successors]),
                    json.dumps([r.model_dump(mode="json") for r in payload.routing_rules]),
                    json.dumps([w.model_dump(mode="json") for w in payload.work_decisions]),
                    json.dumps(inventory),
                    json.dumps([c.model_dump(mode="json") for c in conflicts]),
                    str(actor_user_id),
                ),
            ).fetchone()
            assert ins is not None
            return DepartmentSplitPlanView(
                id=ins[0],
                source_department_id=payload.source_department_id,
                source_department_code=src[1],
                source_department_name=src[2],
                effective_at=payload.effective_at,
                plan_status=plan_status,  # type: ignore[arg-type]
                plan_version=1,
                successors=payload.successors,
                routing_rules=payload.routing_rules,
                work_decisions=payload.work_decisions,
                open_work_inventory=inventory,
                conflicts=conflicts,
                created_at=ins[1],
            )

    def list_split_plans(
        self, actor_user_id: UUID, *, source_department_id: UUID | None = None
    ) -> list[DepartmentSplitPlanView]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_admin(conn, actor_user_id)
            where = "WHERE p.source_department_id = %s" if source_department_id else ""
            params: tuple[Any, ...] = (str(source_department_id),) if source_department_id else ()
            rows = conn.execute(
                f"""
                SELECT p.id, p.source_department_id, d.source_department_id, d.department_name,
                       p.effective_at, p.plan_status, p.plan_version, p.successor_specs,
                       p.category_routing_rules, p.work_migration_decisions, p.open_work_inventory,
                       p.conflicts, p.applied_summary, p.applied_at, p.created_at
                FROM app.department_split_plans p
                JOIN app.departments d ON d.id = p.source_department_id
                {where}
                ORDER BY p.created_at DESC
                LIMIT 25
                """,
                params,
            ).fetchall()
            return [
                DepartmentSplitPlanView(
                    id=r[0],
                    source_department_id=r[1],
                    source_department_code=r[2],
                    source_department_name=r[3],
                    effective_at=r[4],
                    plan_status=r[5],
                    plan_version=int(r[6]),
                    successors=[SplitSuccessorSpec(**s) for s in (r[7] or [])],
                    routing_rules=[SplitCategoryRoutingRule(**rr) for rr in (r[8] or [])],
                    work_decisions=[WorkItemMigrationDecision(**w) for w in (r[9] or [])],
                    open_work_inventory=dict(r[10] or {}),
                    conflicts=[SplitConflictItem(**c) for c in (r[11] or [])],
                    applied_summary=r[12],
                    applied_at=r[13],
                    created_at=r[14],
                )
                for r in rows
            ]

    def apply_department_split(
        self,
        actor_user_id: UUID,
        actor_email: str | None,
        split_plan_id: UUID,
        payload: ApplyDepartmentSplitRequest,
    ) -> DepartmentSplitPlanView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_admin(conn, actor_user_id)
            idem = conn.execute(
                "SELECT id FROM app.department_split_plans WHERE idempotency_key = %s",
                (payload.idempotency_key,),
            ).fetchone()
            if idem:
                plans = self.list_split_plans(actor_user_id)
                found = next((p for p in plans if p.id == idem[0]), None)
                if found:
                    return found

        with open_backend_service_transaction(self._settings) as conn:
            p_row = conn.execute(
                """
                SELECT source_department_id, effective_at, plan_status, plan_version,
                       successor_specs, category_routing_rules
                FROM app.department_split_plans
                WHERE id = %s
                FOR UPDATE
                """,
                (str(split_plan_id),),
            ).fetchone()
            if not p_row:
                raise HTTPException(status_code=404, detail="Split plan not found.")
            if int(p_row[3]) != payload.expected_plan_version:
                raise HTTPException(
                    status_code=409,
                    detail=f"Split plan version conflict: expected {payload.expected_plan_version}, found {p_row[3]}.",
                )
            if p_row[2] == "APPLIED":
                raise HTTPException(status_code=409, detail="Split plan has already been applied.")

            src_dept_id, eff_at = p_row[0], p_row[1]
            # Lock source department row to serialize concurrent splits
            d_lock = conn.execute(
                "SELECT source_department_id, department_name, lifecycle_status FROM app.departments WHERE id = %s FOR UPDATE",
                (str(src_dept_id),),
            ).fetchone()
            if not d_lock or d_lock[2] == "retired":
                raise HTTPException(status_code=409, detail="Source department is already retired.")

            successors = [SplitSuccessorSpec(**s) for s in (p_row[4] or [])]
            rules = [SplitCategoryRoutingRule(**r) for r in (p_row[5] or [])]

            inventory, conflicts = self._evaluate_split_conflicts(
                conn=conn,
                source_dept_id=src_dept_id,
                successors=successors,
                routing_rules=rules,
                work_decisions=payload.work_decisions,
            )
            errors = [c for c in conflicts if c.severity == "error"]
            if errors:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "Split plan has unresolved blocking conflicts.", "conflicts": [e.model_dump(mode="json") for e in errors]},
                )

            succ_id_by_code: dict[str, UUID] = {}
            for s in successors:
                s_row = conn.execute(
                    """
                    INSERT INTO app.departments (
                        source_department_id, department_name, service_scope,
                        jurisdiction_type, is_active, lifecycle_status
                    )
                    VALUES (%s, %s, %s, 'WARD', true, 'active')
                    ON CONFLICT (source_department_id) DO UPDATE
                    SET department_name = EXCLUDED.department_name, is_active = true
                    RETURNING id
                    """,
                    (s.source_department_id, s.department_name, s.service_scope),
                ).fetchone()
                assert s_row is not None
                succ_id_by_code[s.source_department_id] = s_row[0]
                for jid in s.jurisdiction_ids:
                    conn.execute(
                        "INSERT INTO app.department_jurisdictions (department_id, jurisdiction_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (str(s_row[0]), str(jid)),
                    )

            for r in rules:
                target_id = succ_id_by_code[r.target_source_department_id]
                conn.execute(
                    """
                    INSERT INTO app.department_routing_overrides (
                        split_plan_id, source_department_id, category_id, jurisdiction_id,
                        target_department_id, effective_from, is_active
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, true)
                    """,
                    (
                        str(split_plan_id),
                        str(src_dept_id),
                        r.category_id,
                        str(r.jurisdiction_id) if r.jurisdiction_id else None,
                        str(target_id),
                        eff_at,
                    ),
                )

            migrated_cnt = 0
            pinned_kept_cnt = 0
            for dec in payload.work_decisions:
                if dec.action == "migrate_to_successor" and dec.target_source_department_id in succ_id_by_code:
                    target_id = succ_id_by_code[dec.target_source_department_id]
                    res = conn.execute(
                        """
                        UPDATE app.department_ai_work_items
                        SET department_id = %s, updated_at = now()
                        WHERE id = %s AND department_id = %s AND status = 'QUEUED_FOR_EMPLOYEE'
                        """,
                        (str(target_id), str(dec.work_item_id), str(src_dept_id)),
                    )
                    if res.rowcount:
                        migrated_cnt += 1
                elif dec.action == "cancel":
                    conn.execute(
                        """
                        UPDATE app.department_ai_work_items
                        SET status = 'HANDLED', result_summary = 'Cancelled during department split', completed_at = now()
                        WHERE id = %s AND department_id = %s AND status IN ('QUEUED_FOR_EMPLOYEE', 'BLOCKED_EMPLOYEE_UNAVAILABLE')
                        """,
                        (str(dec.work_item_id), str(src_dept_id)),
                    )
                else:
                    pinned_kept_cnt += 1

            conn.execute(
                """
                UPDATE app.departments
                SET lifecycle_status = %s,
                    is_active = %s,
                    retired_at = CASE WHEN %s = 'retired' THEN now() ELSE retired_at END,
                    superseded_by_department_ids = %s::uuid[],
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    "retired" if payload.retire_source_department else "splitting",
                    not payload.retire_source_department,
                    "retired" if payload.retire_source_department else "splitting",
                    [str(x) for x in succ_id_by_code.values()],
                    str(src_dept_id),
                ),
            )
            if payload.retire_source_department:
                conn.execute(
                    "UPDATE app.department_agents SET status = 'paused', updated_at = now() WHERE department_id = %s",
                    (str(src_dept_id),),
                )

            summary = {
                "successor_department_ids": {k: str(v) for k, v in succ_id_by_code.items()},
                "routing_rules_installed": len(rules),
                "migrated_queued_work_items": migrated_cnt,
                "kept_pinned_work_items": pinned_kept_cnt,
                "historical_grievances_preserved": inventory.get("historical_grievances_preserved", 0),
            }
            conn.execute(
                """
                UPDATE app.department_split_plans
                SET plan_status = 'APPLIED',
                    plan_version = plan_version + 1,
                    work_migration_decisions = %s::jsonb,
                    applied_summary = %s::jsonb,
                    idempotency_key = %s,
                    applied_by_user_id = %s,
                    applied_at = now()
                WHERE id = %s
                """,
                (
                    json.dumps([w.model_dump(mode="json") for w in payload.work_decisions]),
                    json.dumps(summary),
                    payload.idempotency_key,
                    str(actor_user_id),
                    str(split_plan_id),
                ),
            )
            conn.execute(
                """
                SELECT app.append_audit_event(
                    NULL::uuid, 'admin', 'department.split_applied',
                    'app.department_split_plans', %s, 'department-ai-ops-v1', 'SUCCEEDED', %s::jsonb
                )
                """,
                (str(split_plan_id), json.dumps(summary)),
            )

        for s in successors:
            if s.template_id is not None:
                sid = succ_id_by_code[s.source_department_id]
                self._provision_employee_from_template(
                    actor_user_id=actor_user_id,
                    actor_email=actor_email,
                    department=DepartmentReferenceOption(
                        id=sid,
                        source_department_id=s.source_department_id,
                        department_name=s.department_name,
                        service_scope=s.service_scope,
                    ),
                    template_id=s.template_id,
                    employee_name=s.employee_name,
                    publish_immediately=True,
                )

        plans = self.list_split_plans(actor_user_id, source_department_id=src_dept_id)
        return next(p for p in plans if p.id == split_plan_id)
