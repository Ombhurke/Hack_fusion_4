"""Employee lifecycle, run cancellation, job recovery & dashboard queries mixin."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from app.core.config import Settings
from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.admin_confidence import audit_confidence, classification_confidence
from app.features.department_ai.operations_schemas import (
    ActiveRunOperationsView,
    ConnectorHealthSummary,
    EmployeeOperationsItem,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    ProviderHealthView,
    QueueHealthSummary,
    RecentAuditItem,
    WorkflowJobView,
)
from app.features.department_ai.schemas import (
    DepartmentAgentRecord,
)


def _compute_provider_health(settings: Settings) -> list[ProviderHealthView]:
    from app.features.department_ai.embedding_client import HttpxEmbeddingTransport
    from app.features.department_ai.model_client import (
        _resolve_provider_api_key,
        resolve_runtime_provider_and_model,
    )

    providers: list[ProviderHealthView] = []
    resolved_provider, resolved_model = resolve_runtime_provider_and_model(settings)

    gemini_key = bool(_resolve_provider_api_key(settings, "google_gemini"))
    providers.append(
        ProviderHealthView(
            provider_id="google_gemini",
            configured=gemini_key,
            model_name=resolved_model if resolved_provider == "google_gemini" else None,
            status="configured" if gemini_key else "unconfigured",
            detail=(
                "Gemini API credentials present."
                if gemini_key
                else "Gemini API credentials not configured."
            ),
        )
    )

    openai_key = bool(_resolve_provider_api_key(settings, "openai_compatible"))
    providers.append(
        ProviderHealthView(
            provider_id="openai_compatible",
            configured=openai_key,
            model_name=(
                resolved_model
                if resolved_provider == "openai_compatible"
                else (settings.llm_model if openai_key else None)
            ),
            status="configured" if openai_key else "unconfigured",
            detail=(
                "OpenAI-compatible credentials configured."
                if openai_key
                else "No OpenAI-compatible API key configured."
            ),
        )
    )

    anthropic_key = bool(_resolve_provider_api_key(settings, "anthropic"))
    providers.append(
        ProviderHealthView(
            provider_id="anthropic",
            configured=anthropic_key,
            model_name=resolved_model if resolved_provider == "anthropic" else None,
            status="configured" if anthropic_key else "unconfigured",
            detail=(
                "Anthropic API credentials present."
                if anthropic_key
                else "No ANTHROPIC_API_KEY configured."
            ),
        )
    )

    vllm_base = bool((settings.local_vllm_base_url or "").strip())
    vllm_configured = resolved_provider == "local_vllm" and vllm_base
    providers.append(
        ProviderHealthView(
            provider_id="local_vllm",
            configured=vllm_configured,
            model_name=resolved_model if vllm_configured else None,
            status="configured" if vllm_configured else "unconfigured",
            detail=(
                "Local vLLM endpoint configured."
                if vllm_configured
                else "Local vLLM endpoint not configured."
            ),
        )
    )

    emb_transport = HttpxEmbeddingTransport(settings)
    emb_configured = emb_transport.is_configured()
    providers.append(
        ProviderHealthView(
            provider_id="embedding_provider",
            configured=emb_configured,
            model_name=emb_transport.model_name or None,
            status="configured" if emb_configured else "unconfigured",
            detail=(
                f"Embedding provider {emb_transport.provider_name} "
                f"({emb_transport.model_name}) configured."
                if emb_configured
                else (
                    f"No live embedding API key configured for {emb_transport.provider_name} "
                    f"({emb_transport.model_name}); RAG ingestion stays unindexed."
                )
            ),
        )
    )
    return providers


class _OperationsLifecycleMixin:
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
              AND (expires_at IS NULL OR expires_at > now())
              AND role IN ('officer', 'admin')
              AND department_id IS NOT NULL
            """,
            (str(actor_user_id),),
        ).fetchall()
        assigned = [r[0] for r in rows]
        if not assigned:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active unexpired department staff assignment required.",
            )
        if requested_dept_id is not None:
            if requested_dept_id not in assigned:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Unauthorized department operations scope.",
                )
            return False, [requested_dept_id]
        return False, assigned

    def _resolve_privileged_staff_scope(
        self, conn: Any, actor_user_id: UUID
    ) -> tuple[bool, list[tuple[UUID, UUID | None]]]:
        """Require platform admin or active unexpired department admin scope."""
        row = conn.execute("SELECT app.is_platform_admin(%s)", (str(actor_user_id),)).fetchone()
        if row and bool(row[0]):
            return True, []
        rows = conn.execute(
            """
            SELECT department_id, jurisdiction_id
            FROM app.staff_assignments
            WHERE user_id = %s AND is_active = true
              AND (expires_at IS NULL OR expires_at > now())
              AND role = 'admin'
              AND department_id IS NOT NULL
            """,
            (str(actor_user_id),),
        ).fetchall()
        scopes = [(r[0], r[1] if len(r) > 1 else None) for r in rows]
        if not scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active unexpired administrator authority required.",
            )
        return False, scopes

    @staticmethod
    def _scope_matches_job(
        scopes: list[tuple[UUID, UUID | None]],
        job_dept_id: UUID | None,
        job_jur_id: UUID | None,
    ) -> bool:
        if job_dept_id is None:
            return False
        for sa_dept, sa_jur in scopes:
            if sa_dept != job_dept_id:
                continue
            if sa_jur is None or sa_jur == job_jur_id:
                return True
        return False

    def set_employee_status(
        self,
        actor_user_id: UUID,
        department_id: UUID,
        *,
        target_status: str,
        reason: str,
        expected_draft_version: int | None,
    ) -> DepartmentAgentRecord:
        with self._open_rls(actor_user_id, self._settings) as conn:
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
                    detail=(
                        "Employee configuration changed concurrently (expected v"
                        f"{expected_draft_version}, found v{row[1]})."
                    ),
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
                    NULL::uuid, 'system', %s, 'app.department_agents',
                    %s, 'department-ai-ops-v1', 'SUCCEEDED', %s::jsonb
                )
                """,
                (
                    f"department_ai.employee_{target_status}",
                    str(row[0]),
                    json.dumps(
                        {"department_id": str(department_id), "reason": redact_secrets(reason)}
                    ),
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
        with self._open_rls(actor_user_id, self._settings) as conn:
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
                    detail=(
                        f"Draft changed concurrently (expected v{expected_draft_version}, found v"
                        f"{ag_row[1]})."
                    ),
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
                    status_code=404,
                    detail="Target immutable revision not found for this department.",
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
                    NULL::uuid, 'system', 'department_ai.revision_rolled_back',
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
        with self._open_rls(actor_user_id, self._settings) as conn:
            is_admin, scoped_depts = self._resolve_staff_scope(conn, actor_user_id, None)
            run_row = conn.execute(
                """
                SELECT r.id, r.run_kind, r.department_id, d.department_name,
                       COALESCE(wi.grievance_id, th.grievance_id) AS grievance_id,
                       g.tracking_ref, r.status, r.published_revision_id,
                       r.published_revision_number,
                       r.steps_used, r.tool_calls_used, r.workflow_run_id, r.work_item_id,
                       r.started_at, r.created_at
                FROM app.department_ai_runs r
                JOIN app.departments d ON d.id = r.department_id
                LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
                LEFT JOIN app.department_ai_threads th ON th.id = r.thread_id
                LEFT JOIN app.grievances g ON g.id = COALESCE(wi.grievance_id, th.grievance_id)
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

        with self._open_svc(self._settings, actor_user_id=actor_user_id) as conn:
            upd_run = conn.execute(
                """
                UPDATE app.department_ai_runs
                SET status = 'cancelled',
                    error_code = 'CANCELLED_BY_OPERATOR',
                    error_detail = %s,
                    completed_at = now()
                WHERE id = %s
                  AND status NOT IN ('completed', 'failed', 'cancelled')
                RETURNING id
                """,
                (redact_secrets(reason)[:400], str(run_id)),
            ).fetchone()
            if upd_run is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Run transitioned to terminal state concurrently and cannot be cancelled."
                    ),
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
                    %s::uuid, 'system', 'department_ai.run_cancelled',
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
        with self._open_rls(actor_user_id, self._settings) as conn:
            is_admin, scoped_pairs = self._resolve_privileged_staff_scope(conn, actor_user_id)

        allowed_retry_statuses = (
            ("PENDING", "FAILED", "LEASED", "CANCELLED", "DEAD_LETTER")
            if force
            else ("PENDING", "FAILED", "LEASED", "CANCELLED")
        )
        with self._open_svc(self._settings, actor_user_id=actor_user_id) as conn:
            j_row = conn.execute(
                """
                SELECT j.id, j.job_type, j.grievance_id, g.tracking_ref, g.department_id,
                       d.department_name, j.status, j.attempt_count, j.last_error_code,
                       j.lease_until, j.updated_at, g.jurisdiction_id, g.status
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE j.id = %s
                """,
                (str(job_id),),
            ).fetchone()
            if not j_row:
                raise HTTPException(status_code=404, detail="Workflow job not found.")
            job_jur_id = j_row[11] if len(j_row) > 11 else None
            g_status = str(j_row[12] or "") if len(j_row) > 12 else ""
            if not is_admin and not self._scope_matches_job(scoped_pairs, j_row[4], job_jur_id):
                raise HTTPException(
                    status_code=403,
                    detail="Unauthorized workflow job department or jurisdiction scope.",
                )
            if j_row[6] == "COMPLETED":
                raise HTTPException(
                    status_code=409, detail="Completed workflow job cannot be retried."
                )
            if g_status in ("CLOSED", "REJECTED"):
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot retry job on terminal grievance ({g_status}).",
                )
            if str(j_row[1]) == "department_ai_turn":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Inline conversation turn 'department_ai_turn' cannot be retried "
                        "by the background worker; start a new officer message instead."
                    ),
                )
            if j_row[6] == "DEAD_LETTER" and not force:
                raise HTTPException(
                    status_code=409,
                    detail="Dead-letter job requires explicit force=true retry override.",
                )
            lease_until = j_row[9]
            if (
                j_row[6] == "LEASED"
                and isinstance(lease_until, datetime)
                and (
                    (lease_until if lease_until.tzinfo else lease_until.replace(tzinfo=UTC))
                    > datetime.now(UTC)
                )
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Workflow job currently holds an active lease; wait for lease expiry "
                        "or cancel instead of forcing retry."
                    ),
                )

            reset_attempts = j_row[6] == "DEAD_LETTER" and force
            upd = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET status = 'PENDING',
                    attempt_count = CASE WHEN %s THEN 0 ELSE attempt_count END,
                    lease_owner = NULL,
                    lease_until = NULL,
                    next_retry_at = now(),
                    last_error_code = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND status = ANY(%s)
                  AND (status <> 'LEASED' OR lease_until IS NULL OR lease_until <= now())
                RETURNING updated_at
                """,
                (reset_attempts, str(job_id), list(allowed_retry_statuses)),
            ).fetchone()
            if upd is None:
                raise HTTPException(
                    status_code=409,
                    detail="Workflow job state changed concurrently and cannot be retried.",
                )
            conn.execute(
                """
                SELECT app.append_audit_event(
                    %s::uuid, 'system', 'workflow_job.retried',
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
                attempt_count=0 if reset_attempts else int(j_row[7]),
                last_error_code=None,
                lease_until=None,
                is_stale_lease=False,
                updated_at=upd[0] if upd else j_row[10],
            )

    def move_job_to_dead_letter(
        self, actor_user_id: UUID, job_id: UUID, *, reason: str
    ) -> WorkflowJobView:
        with self._open_rls(actor_user_id, self._settings) as conn:
            is_admin, scoped_pairs = self._resolve_privileged_staff_scope(conn, actor_user_id)

        with self._open_svc(self._settings, actor_user_id=actor_user_id) as conn:
            j_row = conn.execute(
                """
                SELECT j.id, j.job_type, j.grievance_id, g.tracking_ref, g.department_id,
                       d.department_name, j.status, j.attempt_count, j.updated_at,
                       j.lease_until, g.jurisdiction_id
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE j.id = %s
                """,
                (str(job_id),),
            ).fetchone()
            if not j_row:
                raise HTTPException(status_code=404, detail="Workflow job not found.")
            job_lease_until = j_row[9] if len(j_row) > 9 else None
            job_jur_id = j_row[10] if len(j_row) > 10 else None
            if not is_admin and not self._scope_matches_job(scoped_pairs, j_row[4], job_jur_id):
                raise HTTPException(
                    status_code=403,
                    detail="Unauthorized workflow job department or jurisdiction scope.",
                )
            if j_row[6] in ("COMPLETED", "DEAD_LETTER"):
                raise HTTPException(
                    status_code=409,
                    detail="Workflow job is already completed or dead-lettered.",
                )
            if (
                j_row[6] == "LEASED"
                and isinstance(job_lease_until, datetime)
                and (
                    (
                        job_lease_until
                        if job_lease_until.tzinfo
                        else job_lease_until.replace(tzinfo=UTC)
                    )
                    > datetime.now(UTC)
                )
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Workflow job currently holds an active lease; wait for lease expiry "
                        "before moving to dead-letter."
                    ),
                )

            upd = conn.execute(
                """
                UPDATE app.workflow_jobs
                SET status = 'DEAD_LETTER',
                    lease_owner = NULL,
                    lease_until = NULL,
                    last_error_code = %s,
                    updated_at = now()
                WHERE id = %s
                  AND status IN ('PENDING', 'FAILED', 'LEASED', 'CANCELLED')
                  AND (status <> 'LEASED' OR lease_until IS NULL OR lease_until <= now())
                RETURNING updated_at
                """,
                (redact_secrets(reason)[:80], str(job_id)),
            ).fetchone()
            if upd is None:
                raise HTTPException(
                    status_code=409,
                    detail=("Workflow job state changed concurrently or holds an active lease."),
                )
            safe_reason = redact_secrets(reason)[:80]
            conn.execute(
                """
                UPDATE app.department_ai_runs
                SET status = 'failed',
                    error_code = COALESCE(error_code, %s),
                    error_detail = COALESCE(error_detail, 'Job moved to DEAD_LETTER by operator.'),
                    completed_at = COALESCE(completed_at, now())
                WHERE status IN ('queued', 'running')
                  AND workflow_job_id = %s
                """,
                (safe_reason, str(job_id)),
            )
            conn.execute(
                """
                UPDATE app.workflow_runs wr
                SET status = 'FAILED',
                    completed_at = COALESCE(wr.completed_at, now()),
                    updated_at = now()
                FROM app.workflow_jobs j
                WHERE j.id = %s
                  AND wr.id = j.workflow_run_id
                  AND wr.status IN ('QUEUED', 'RUNNING')
                """,
                (str(job_id),),
            )
            conn.execute(
                """
                UPDATE app.department_ai_work_items
                SET status = 'FAILED',
                    error_code = COALESCE(error_code, %s),
                    updated_at = now()
                WHERE workflow_job_id = %s
                  AND status IN ('QUEUED_FOR_EMPLOYEE', 'RUNNING')
                """,
                (safe_reason, str(job_id)),
            )
            conn.execute(
                """
                SELECT app.append_audit_event(
                    %s::uuid, 'system', 'workflow_job.dead_lettered',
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
        with self._open_rls(actor_user_id, self._settings) as conn:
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

            # app.department_agents RLS is admin-only, so officers/supervisors previously saw
            # NULL -> 'unconfigured' for published employees. Read non-secret published status
            # strictly for the already-authorized scoped_depts via backend service context.
            if not is_admin and scoped_depts:
                from app.core.database import open_backend_service_transaction

                with open_backend_service_transaction(self._settings) as svc_conn:
                    emp_rows = svc_conn.execute(
                        """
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
                        LEFT JOIN app.department_agent_revisions r
                          ON r.id = da.active_published_revision_id
                        WHERE d.id = ANY(%s::uuid[])
                        ORDER BY d.source_department_id ASC
                        """,
                        ([str(d) for d in scoped_depts],),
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

            run_where = (
                "" if (is_admin and not scoped_depts) else "AND r.department_id = ANY(%s::uuid[])"
            )
            # Separate actionable unresolved runs from historical failed attempts that were
            # already superseded by a completed work item or newer completed run.
            active_run_rows = conn.execute(
                f"""
                SELECT r.id, r.run_kind, r.department_id, d.department_name,
                       COALESCE(wi.grievance_id, th.grievance_id) AS grievance_id,
                       g.tracking_ref, r.status, r.published_revision_id,
                       r.published_revision_number,
                       r.steps_used, r.tool_calls_used, r.error_code, r.error_detail,
                       r.started_at, r.created_at, g.status AS g_status,
                       COALESCE(g.status, '') AS g_status_rls
                FROM app.department_ai_runs r
                JOIN app.departments d ON d.id = r.department_id
                LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
                LEFT JOIN app.department_ai_threads th ON th.id = r.thread_id
                LEFT JOIN app.grievances g ON g.id = COALESCE(wi.grievance_id, th.grievance_id)
                WHERE (
                    r.status IN ('queued', 'running', 'waiting_for_input', 'interrupted')
                    OR (
                        r.status = 'failed'
                        AND COALESCE(wi.status, '') NOT IN ('COMPLETED', 'HANDLED')
                        AND NOT EXISTS (
                            SELECT 1 FROM app.department_ai_runs r2
                            WHERE r2.id <> r.id
                              AND r2.status = 'completed'
                              AND (
                                  (r.work_item_id IS NOT NULL AND r2.work_item_id = r.work_item_id)
                                  OR (
                                      r.work_item_id IS NULL
                                      AND r.workflow_run_id IS NOT NULL
                                      AND r2.workflow_run_id = r.workflow_run_id
                                  )
                              )
                              AND r2.created_at >= r.created_at
                        )
                        AND NOT EXISTS (
                            SELECT 1 FROM app.department_ai_runs r3
                            WHERE r3.id <> r.id
                              AND r3.status = 'failed'
                              AND r.work_item_id IS NOT NULL
                              AND r3.work_item_id = r.work_item_id
                              AND r3.created_at > r.created_at
                        )
                    )
                )
                  AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                  {run_where}
                ORDER BY r.created_at DESC
                LIMIT 50
                """,
                dept_param,
            ).fetchall()
            rec_cnt_row = conn.execute(
                f"""
                SELECT COUNT(*)::int
                FROM app.department_ai_runs r
                LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
                WHERE r.status = 'failed'
                  AND (
                      wi.status IN ('COMPLETED', 'HANDLED')
                      OR EXISTS (
                          SELECT 1 FROM app.department_ai_runs r2
                          WHERE r2.id <> r.id
                            AND r2.status = 'completed'
                            AND (
                                (r.work_item_id IS NOT NULL AND r2.work_item_id = r.work_item_id)
                                OR (
                                    r.work_item_id IS NULL
                                    AND r.workflow_run_id IS NOT NULL
                                    AND r2.workflow_run_id = r.workflow_run_id
                                )
                            )
                            AND r2.created_at >= r.created_at
                      )
                  )
                  {run_where}
                """,
                dept_param,
            ).fetchone()
            recovered_failed_runs_count = int(rec_cnt_row[0] or 0) if rec_cnt_row else 0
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

            k_where = (
                "" if (is_admin and not scoped_depts) else "AND department_id = ANY(%s::uuid[])"
            )
            k_row = conn.execute(
                f"""
                SELECT
                    count(*) FILTER (WHERE deleted_at IS NULL),
                    count(*) FILTER (WHERE deleted_at IS NULL AND ingestion_status = 'indexed'),
                    count(*) FILTER (WHERE deleted_at IS NULL AND ingestion_status = 'stale'),
                    count(*) FILTER (
                        WHERE deleted_at IS NULL AND ingestion_status = 'failed_provider'
                    ),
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
                status="empty"
                if k_total == 0
                else ("degraded" if (k_stale > 0 or k_fail > 0) else "healthy"),
            )

            c_where = (
                "" if (is_admin and not scoped_depts) else "AND da.department_id = ANY(%s::uuid[])"
            )
            c_row = conn.execute(
                f"""
                SELECT count(*),
                       count(*) FILTER (WHERE cb.verification_status = 'verified'),
                       count(*) FILTER (WHERE cb.verification_status IN ('failed', 'unavailable')),
                       count(*) FILTER (WHERE cb.verification_status = 'unverified'),
                       count(*) FILTER (
                           WHERE cb.is_enabled = true
                             AND cb.connector_type IN ('mcp', 'webhook', 'database')
                       )
                FROM app.agent_connector_bindings cb
                JOIN app.department_agents da ON da.id = cb.department_agent_id
                WHERE TRUE {c_where}
                """,
                dept_param,
            ).fetchone()
            mb_where = (
                "" if (is_admin and not scoped_depts) else "AND department_id = ANY(%s::uuid[])"
            )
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
                non_operational_connectors=int(c_row[4] or 0) if c_row else 0,
                mailboxes_connected=int(mb_row[0] or 0) if mb_row else 0,
                mailboxes_error=int(mb_row[1] or 0) if mb_row else 0,
            )

            ap_where = (
                "" if (is_admin and not scoped_depts) else "AND department_id = ANY(%s::uuid[])"
            )
            ap_cnt = conn.execute(
                f"SELECT count(*) FROM app.ai_action_approvals WHERE status = 'PENDING' {ap_where}",
                dept_param,
            ).fetchone()

        job_where = (
            "" if (is_admin and not scoped_depts) else "AND g.department_id = ANY(%s::uuid[])"
        )
        with self._open_svc(self._settings, actor_user_id=actor_user_id) as svc_conn:
            q_row = svc_conn.execute(
                f"""
                SELECT
                    count(*) FILTER (
                        WHERE j.status = 'PENDING'
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'LEASED'
                          AND j.lease_until > now()
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'LEASED'
                          AND j.lease_until <= now()
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'FAILED'
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'DEAD_LETTER'
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    count(*) FILTER (WHERE j.status = 'COMPLETED'),
                    count(*) FILTER (
                        WHERE j.status = 'CANCELLED'
                           OR (
                               j.status IN ('PENDING', 'FAILED', 'DEAD_LETTER')
                               AND g.status IN ('CLOSED', 'REJECTED')
                           )
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'COMPLETED'
                          AND j.updated_at >= now() - interval '10 minutes'
                    )
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                WHERE TRUE {job_where}
                """,
                dept_param,
            ).fetchone()
            assert q_row is not None
            active_leased, stale_leased, failed_j, dlq_j = (
                int(q_row[1]),
                int(q_row[2]),
                int(q_row[3]),
                int(q_row[4]),
            )
            obsolete_cnt = int(q_row[6])
            recent_completed = int(q_row[7])
            worker_status = (
                "active"
                if active_leased > 0
                else ("idle" if recent_completed > 0 else "unavailable")
            )
            perf_row = svc_conn.execute(
                f"""
                SELECT
                    MAX(EXTRACT(EPOCH FROM (now() - j.created_at))) FILTER (
                        WHERE j.status IN ('PENDING', 'FAILED')
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    percentile_cont(0.95) WITHIN GROUP (
                        ORDER BY EXTRACT(EPOCH FROM (now() - j.created_at))
                    ) FILTER (
                        WHERE j.status IN ('PENDING', 'FAILED')
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    percentile_cont(0.50) WITHIN GROUP (
                        ORDER BY EXTRACT(EPOCH FROM (j.updated_at - j.created_at)) * 1000.0
                    ) FILTER (
                        WHERE j.status = 'COMPLETED'
                          AND j.updated_at >= now() - interval '24 hours'
                    ),
                    percentile_cont(0.95) WITHIN GROUP (
                        ORDER BY EXTRACT(EPOCH FROM (j.updated_at - j.created_at)) * 1000.0
                    ) FILTER (
                        WHERE j.status = 'COMPLETED'
                          AND j.updated_at >= now() - interval '24 hours'
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'COMPLETED'
                          AND j.updated_at >= now() - interval '15 minutes'
                    ),
                    COALESCE(SUM(GREATEST(0, j.attempt_count - 1)), 0)
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                WHERE TRUE {job_where}
                """,
                dept_param,
            ).fetchone()
            pending_age_max = (
                round(float(perf_row[0]), 2) if perf_row and perf_row[0] is not None else None
            )
            pending_age_p95 = (
                round(float(perf_row[1]), 2) if perf_row and perf_row[1] is not None else None
            )
            lat_p50 = round(float(perf_row[2]), 1) if perf_row and perf_row[2] is not None else None
            lat_p95 = round(float(perf_row[3]), 1) if perf_row and perf_row[3] is not None else None
            throughput_15m = round(float(perf_row[4] or 0) / 15.0, 2) if perf_row else 0.0
            retries_total = int(perf_row[5] or 0) if perf_row else 0

            queue_health = QueueHealthSummary(
                pending_jobs=int(q_row[0]),
                leased_jobs=active_leased,
                stale_leased_jobs=stale_leased,
                failed_jobs=failed_j,
                dead_letter_jobs=dlq_j,
                completed_jobs=int(q_row[5]),
                pending_age_max_seconds=pending_age_max,
                pending_age_p95_seconds=pending_age_p95,
                completed_latency_p50_ms=lat_p50,
                completed_latency_p95_ms=lat_p95,
                throughput_per_minute=throughput_15m,
                retry_count_total=retries_total,
                status="degraded" if (dlq_j > 0 or failed_j > 0 or stale_leased > 0) else "healthy",
            )

            bad_jobs_rows = svc_conn.execute(
                f"""
                SELECT j.id, j.job_type, j.grievance_id, g.tracking_ref, g.department_id,
                       d.department_name, j.status, j.attempt_count, j.last_error_code,
                       j.lease_until, (j.status = 'LEASED' AND j.lease_until <= now()) AS is_stale,
                       j.updated_at, j.created_at, g.status AS grievance_status
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE (
                    j.status IN ('FAILED', 'DEAD_LETTER')
                    OR (j.status = 'LEASED' AND j.lease_until <= now())
                )
                  {job_where}
                ORDER BY
                    CASE WHEN COALESCE(g.status, '') IN ('CLOSED', 'REJECTED') THEN 1 ELSE 0 END,
                    j.updated_at DESC
                LIMIT 25
                """,
                dept_param,
            ).fetchall()
            bad_jobs: list[WorkflowJobView] = []
            for r in bad_jobs_rows:
                j_type = str(r[1])
                j_status = str(r[6])
                err_c = str(r[8] or "")
                g_st = str(r[13]) if r[13] else None
                is_obs = bool(g_st in {"CLOSED", "REJECTED"})
                if is_obs:
                    cause = f"Grievance is already {g_st}; job is obsolete."
                    conseq = "No citizen impact; kept for historical audit only."
                    rec_act = "Do not retry closed cases; inspect in Execution Explorer if needed."
                elif j_type == "department_ai_turn":
                    cause = (
                        "Inline officer chat turn ended unexpectedly or lease expired "
                        f"({err_c or j_status})."
                    )
                    conseq = "That chat reply did not complete; case data was not modified."
                    rec_act = (
                        "Ask a follow-up message in the officer AI thread instead of retrying."
                    )
                elif err_c in {"CLASSIFICATION_RUN_FAILED", "CLASSIFICATION_RATE_LIMITED"}:
                    cause = (
                        "Automated classifier exhausted retries due to provider failure or "
                        "rate limiting (HTTP 429)."
                    )
                    conseq = "Grievance remains in TRIAGE_PENDING awaiting routing."
                    rec_act = (
                        "Review & route manually in Triage, or force-retry after rate limit clears."
                    )
                elif bool(r[10]):
                    cause = "Worker lease expired before completion."
                    conseq = "Job may be stalled; check whether worker process is running."
                    rec_act = (
                        "Verify worker status; expired jobs are reclaimed or dead-lettered safely."
                    )
                else:
                    cause = err_c or "Workflow job failed during processing."
                    conseq = "Linked workflow step has not completed."
                    rec_act = "Inspect execution trace before deciding to retry or dead-letter."
                bad_jobs.append(
                    WorkflowJobView(
                        id=r[0],
                        job_type=j_type,
                        grievance_id=r[2],
                        tracking_ref=r[3],
                        department_id=r[4],
                        department_name=r[5],
                        status=j_status,
                        attempt_count=int(r[7]),
                        last_error_code=r[8],
                        lease_until=r[9],
                        is_stale_lease=bool(r[10]),
                        updated_at=r[11],
                        created_at=r[12],
                        grievance_status=g_st,
                        is_obsolete=is_obs,
                        plain_cause=cause,
                        consequence=conseq,
                        recommended_action=rec_act,
                    )
                )

            # Scope and limit first. An audit target is a particular triage attempt, so a
            # retry for the same grievance must never replace the earlier event's score.
            audit_scope = ""
            audit_params: tuple[Any, ...] = ()
            if not is_admin or scoped_depts:
                audit_scope = """
                    LEFT JOIN app.grievances g ON g.id = ae.grievance_id
                    WHERE (g.department_id = ANY(%s::uuid[]) OR ae.actor_user_id = %s::uuid)
                """
                audit_params = ([str(d) for d in scoped_depts], str(actor_user_id))
            audit_rows = svc_conn.execute(
                f"""
                WITH recent AS (
                    SELECT ae.id, ae.actor_kind, ae.action, ae.target_table, ae.target_id,
                           ae.outcome, ae.safe_metadata, ae.occurred_at, ae.grievance_id
                    FROM app.audit_events ae
                    {audit_scope}
                    ORDER BY ae.occurred_at DESC, ae.id DESC
                    LIMIT 20
                )
                SELECT a.id, a.actor_kind, a.action, a.target_table, a.target_id,
                       a.outcome, a.safe_metadata, a.occurred_at,
                       tr.provider_name, tr.model_name, tr.classification_status, tr.confidence
                FROM recent a
                LEFT JOIN app.grievance_triage_runs tr
                  ON %s AND a.actor_kind = 'agent'
                 AND a.action = 'grievance.classified_and_evaluated'
                 AND a.target_table = 'app.grievance_triage_runs'
                 AND tr.grievance_id = a.grievance_id AND tr.id::text = a.target_id
                ORDER BY a.occurred_at DESC, a.id DESC
                """,
                (*audit_params, is_admin),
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
                    model_confidence=(
                        classification_confidence(a[8], a[9], a[10], a[11])
                        if a[2] == "grievance.classified_and_evaluated"
                        else audit_confidence(
                            a[1], a[6] or {}, configured_model=self._settings.llm_model
                        )
                    )
                    if is_admin
                    else None,
                    created_at=a[7],
                )
                for a in audit_rows
            ]

            # Platform admins lack per-department staff_assignments under RLS, so resolve
            # grievance tracking_ref/status authoritatively via workflow_jobs/grievances here
            # and exclude CLOSED/REJECTED cases from actionable active/blocked runs
            # (preserving all historical records in Execution Explorer).
            run_ids = [str(ar.run_id) for ar in active_runs]
            if run_ids:
                g_meta_rows = svc_conn.execute(
                    """
                    SELECT r.id, g.id, g.tracking_ref, g.status
                    FROM app.department_ai_runs r
                    LEFT JOIN app.workflow_jobs j ON j.workflow_run_id = r.workflow_run_id
                    LEFT JOIN app.department_ai_threads th ON th.id = r.thread_id
                    LEFT JOIN app.department_ai_work_items wi ON wi.id = r.work_item_id
                    LEFT JOIN app.grievances g
                      ON g.id = COALESCE(wi.grievance_id, th.grievance_id, j.grievance_id)
                    WHERE r.id = ANY(%s::uuid[])
                    """,
                    (list(set(run_ids)),),
                ).fetchall()
                r_meta = {
                    str(gr[0]): (
                        gr[1],
                        str(gr[2]) if gr[2] else None,
                        str(gr[3]) if gr[3] else None,
                    )
                    for gr in g_meta_rows
                }
                filtered_runs: list[ActiveRunOperationsView] = []
                for ar in active_runs:
                    meta = r_meta.get(str(ar.run_id))
                    if meta is not None:
                        g_uuid, t_ref, g_st = meta
                        if g_st in {"CLOSED", "REJECTED"}:
                            continue
                        updates: dict[str, Any] = {}
                        if ar.grievance_id is None and g_uuid is not None:
                            updates["grievance_id"] = g_uuid
                        if not ar.tracking_ref and t_ref:
                            updates["tracking_ref"] = t_ref
                        if updates:
                            ar = ar.model_copy(update=updates)
                    filtered_runs.append(ar)
                active_runs = filtered_runs[:25]
            else:
                active_runs = active_runs[:25]

        provider_usage_out = []
        try:
            from app.features.department_ai.operations_schemas import ProviderUsageOperationsView
            from app.jobs.provider_budget import PostgresProviderBudgetManager

            provider_usage_out = [
                ProviderUsageOperationsView(**row)
                for row in PostgresProviderBudgetManager(self._settings).get_usage_snapshot()
            ]
        except Exception:
            provider_usage_out = []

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
            recovered_failed_runs_count=recovered_failed_runs_count,
            cancelled_or_obsolete_jobs_count=obsolete_cnt,
            worker_status=worker_status,
            worker_limits={
                "max_concurrency": int(self._settings.workflow_worker_max_concurrency),
                "per_department_concurrency": int(
                    self._settings.workflow_worker_per_department_concurrency
                ),
                "per_provider_concurrency": int(
                    self._settings.workflow_worker_per_provider_concurrency
                ),
            },
            provider_usage=provider_usage_out,
            recent_audit_events=audits,
        )
