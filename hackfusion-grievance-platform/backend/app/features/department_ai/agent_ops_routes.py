"""D1 Batch A API routes: AI Intervention Inbox, Real Analytics & Sanitized Trace Projection.

All routes require authenticated staff scope via existing RLS-backed services.
No duplicate approval system. No public external endpoint exposure. No fabricated metrics.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.department_ai.approval_service import AiApprovalService
from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.department_ai.dependencies import (
    get_ai_approval_service,
    get_department_operations_service,
    get_supervisor_coordination_service,
)
from app.features.department_ai.execution_explorer import (
    explorer_router,
    fetch_public_trace_share_durable,
    list_trace_shares_durable,
    revoke_trace_share_durable,
    save_trace_share_durable,
)
from app.features.department_ai.operations_service import DepartmentOperationsService
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
)
from app.features.department_ai.work_execution_service import project_public_trace_events

agent_ops_router = APIRouter()
agent_ops_router.include_router(explorer_router)

InterventionKind = Literal[
    "pending_approval",
    "failed_investigation",
    "blocked_investigation",
    "employee_unavailable",
    "responsibility_conflict",
    "review_required",
]


class InterventionInboxItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: str
    kind: InterventionKind
    grievance_ref: str | None = None
    department_code: str | None = None
    department_name: str | None = None
    responsible_agent: str
    reason: str
    required_decision: str
    status: str
    urgency: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = "MEDIUM"
    approval_id: str | None = None
    work_item_id: str | None = None
    created_at: datetime | None = None
    deadline_at: datetime | None = None
    permitted_actions: list[str] = Field(default_factory=list)


class InterventionInboxResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[InterventionInboxItem] = Field(default_factory=list)
    total_count: int = 0
    pending_approvals_count: int = 0
    failed_count: int = 0
    blocked_count: int = 0


class AgentAnalyticsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_available: bool = True
    department_filter: str | None = None
    active_investigations: int = 0
    completed_investigations: int = 0
    failed_investigations: int = 0
    waiting_approval_investigations: int = 0
    pending_approvals: int = 0
    active_assignments: int = 0
    total_tool_calls: int = 0
    failed_tool_calls: int = 0
    tool_failure_rate: float | None = None
    avg_duration_ms: float | None = None
    workflow_jobs_pending: int = 0
    workflow_jobs_failed: int = 0
    workflow_jobs_dead_letter: int = 0
    department_workload: dict[str, int] = Field(default_factory=dict)
    unavailable_metrics: list[str] = Field(default_factory=list)


class SanitizedTraceProjectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visibility: Literal["public_sanitized"] = "public_sanitized"
    external_publication_enabled: Literal[False] = False
    events: list[dict[str, Any]] = Field(default_factory=list)
    omitted_restricted_count: int = 0


@agent_ops_router.get(
    "/officer/ai/interventions",
    response_model=InterventionInboxResponse,
)
def list_ai_interventions(
    department_id: UUID | None = Query(default=None),
    kind: str | None = Query(default=None),
    status_filter: str = Query(default="all"),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
    approval_svc: AiApprovalService = Depends(get_ai_approval_service),
) -> InterventionInboxResponse:
    """Unified staff Intervention Inbox aggregating existing approvals, failures & conflicts."""
    overview = supervisor_svc.get_overview(actor)
    approvals = approval_svc.list_approvals(actor, status_filter=status_filter)

    items: list[InterventionInboxItem] = []
    for a in approvals:
        if department_id is not None and a.department_id != department_id:
            continue
        if a.status != "PENDING" and status_filter == "all":
            continue
        items.append(
            InterventionInboxItem(
                item_id=f"appr:{a.id}",
                kind="pending_approval",
                grievance_ref=a.tracking_ref,
                department_name=a.department_name,
                responsible_agent=a.requesting_employee_name or a.tool_name,
                reason=sanitize_safe_summary(a.rationale or a.action_type, max_len=240),
                required_decision=f"Approve or reject {a.action_type}",
                status=a.status,
                urgency="HIGH",
                approval_id=str(a.id),
                work_item_id=str(a.work_item_id) if a.work_item_id else None,
                created_at=a.created_at,
                deadline_at=a.expires_at,
                permitted_actions=["approve", "reject", "open_case"]
                if a.status == "PENDING"
                else ["open_case"],
            )
        )

    for w in overview.work_items:
        if department_id is not None and w.work_item.department_id != department_id:
            continue
        st = w.work_item.status
        if st == "FAILED":
            i_kind: InterventionKind = "failed_investigation"
            urgency: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = "HIGH"
            req = "Inspect failure and retry if eligible"
            actions = ["retry", "open_case"]
        elif st == "BLOCKED_EMPLOYEE_UNAVAILABLE":
            i_kind = "employee_unavailable"
            urgency = "MEDIUM"
            req = "Configure/publish department AI employee or handle manually"
            actions = ["open_case"]
        elif st == "WAITING_FOR_REVIEW":
            i_kind = "review_required"
            urgency = "HIGH"
            req = "Supervisor review required"
            actions = ["review", "open_case"]
        else:
            continue
        items.append(
            InterventionInboxItem(
                item_id=f"wi:{w.work_item.id}",
                kind=i_kind,
                grievance_ref=w.tracking_ref,
                department_code=w.department_code,
                department_name=w.department_name,
                responsible_agent=w.employee_name or (w.department_code or "department_ai"),
                reason=sanitize_safe_summary(
                    w.error_detail or w.work_item.blocked_reason or w.result_summary or st,
                    max_len=240,
                ),
                required_decision=req,
                status=st,
                urgency=urgency,
                work_item_id=str(w.work_item.id),
                created_at=w.work_item.created_at,
                permitted_actions=actions,
            )
        )

    for asn in overview.assignments:
        if department_id is not None and asn.target_department_id != department_id:
            continue
        if asn.status == "blocked" and "CONFLICT" in (asn.result_summary or "").upper():
            items.append(
                InterventionInboxItem(
                    item_id=f"asn:{asn.id}",
                    kind="responsibility_conflict",
                    grievance_ref=asn.tracking_ref,
                    department_code=asn.target_department_code,
                    department_name=asn.target_department_name,
                    responsible_agent="supervisor_coordinator",
                    reason=sanitize_safe_summary(
                        asn.result_summary or "Responsibility conflict", 240
                    ),
                    required_decision="Resolve department responsibility ownership",
                    status=asn.status,
                    urgency="HIGH",
                    created_at=asn.created_at,
                    permitted_actions=["review", "open_case"],
                )
            )

    if kind and kind != "all":
        items = [it for it in items if it.kind == kind]

    items.sort(key=lambda x: x.created_at or datetime.min, reverse=True)
    return InterventionInboxResponse(
        items=items,
        total_count=len(items),
        pending_approvals_count=sum(1 for it in items if it.kind == "pending_approval"),
        failed_count=sum(1 for it in items if it.kind == "failed_investigation"),
        blocked_count=sum(
            1
            for it in items
            if it.kind
            in {"blocked_investigation", "employee_unavailable", "responsibility_conflict"}
        ),
    )


@agent_ops_router.get(
    "/officer/ai/analytics",
    response_model=AgentAnalyticsResponse,
)
def get_agent_performance_analytics(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> AgentAnalyticsResponse:
    """Compute real AI execution metrics strictly from persisted operational records."""
    overview = supervisor_svc.get_overview(actor)
    dashboard = ops_svc.get_dashboard(actor, department_id=department_id)

    wis = [
        w
        for w in overview.work_items
        if department_id is None or w.work_item.department_id == department_id
    ]
    total_tools = 0
    failed_tools = 0
    workload: dict[str, int] = {}
    for w in wis:
        code = w.department_code or str(w.work_item.department_id)
        workload[code] = workload.get(code, 0) + 1
        for r in w.tool_receipts or ():
            total_tools += 1
            if not r.get("allowed", False) or r.get("policy_outcome") in {"DENIED", "ERROR"}:
                failed_tools += 1

    durations = [
        (w.completed_at - w.started_at).total_seconds() * 1000.0
        for w in wis
        if w.started_at is not None and w.completed_at is not None
    ]
    qh = dashboard.queue_health
    has_jobs = bool(
        qh.pending_jobs
        or qh.leased_jobs
        or qh.failed_jobs
        or qh.dead_letter_jobs
        or qh.completed_jobs
    )
    return AgentAnalyticsResponse(
        data_available=bool(wis or overview.assignments or has_jobs),
        department_filter=str(department_id) if department_id else None,
        active_investigations=sum(
            1 for w in wis if w.work_item.status in {"RUNNING", "QUEUED_FOR_EMPLOYEE"}
        ),
        completed_investigations=sum(
            1 for w in wis if w.work_item.status in {"COMPLETED", "HANDLED"}
        ),
        failed_investigations=sum(1 for w in wis if w.work_item.status == "FAILED"),
        waiting_approval_investigations=sum(
            1 for w in wis if w.work_item.status == "WAITING_FOR_REVIEW"
        ),
        pending_approvals=sum(1 for a in overview.approvals if a.status == "PENDING"),
        active_assignments=sum(
            1 for a in overview.assignments if a.status in {"queued", "running", "waiting_approval"}
        ),
        total_tool_calls=total_tools,
        failed_tool_calls=failed_tools,
        tool_failure_rate=(round(failed_tools / total_tools, 4) if total_tools > 0 else None),
        avg_duration_ms=round(sum(durations) / len(durations), 1) if durations else None,
        workflow_jobs_pending=qh.pending_jobs,
        workflow_jobs_failed=qh.failed_jobs,
        workflow_jobs_dead_letter=qh.dead_letter_jobs,
        department_workload=workload,
        unavailable_metrics=["token_consumption_aggregate", "model_latency_p95"],
    )


@agent_ops_router.get(
    "/officer/ai/traces/sanitized",
    response_model=SanitizedTraceProjectionResponse,
)
def get_sanitized_trace_projection(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> SanitizedTraceProjectionResponse:
    """Return strict allowlist-projected execution trace events (staff-authenticated only)."""
    overview = supervisor_svc.get_overview(actor)
    projected: list[dict[str, Any]] = []
    omitted = 0
    for w in overview.work_items:
        receipts = list(w.tool_receipts or ())
        safe_batch = project_public_trace_events(
            receipts,
            run_id=str(w.employee_run_id or w.work_item.id),
            correlation_id=str(w.work_item.workflow_run_id),
        )
        projected.extend(safe_batch)
        omitted += max(0, len(receipts) - len(safe_batch))
    return SanitizedTraceProjectionResponse(
        events=projected,
        omitted_restricted_count=omitted,
    )


class SubmitFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str = Field(min_length=2, max_length=32)
    recommendation_id: str = Field(min_length=1, max_length=120)
    kind: Literal[
        "helpful",
        "unhelpful",
        "incorrect_classification",
        "incorrect_recommendation",
        "missing_information",
        "unsupported_claim",
        "incorrect_source",
    ]
    comment: str = Field(min_length=1, max_length=1000)
    execution_id: str | None = None
    suggested_correction: str | None = Field(default=None, max_length=1000)
    rejection_reason: str | None = Field(default=None, max_length=500)
    source_refs: list[str] = Field(default_factory=list)


class PromoteFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str = Field(min_length=2, max_length=32)


class PlaygroundPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_code: str = Field(min_length=2, max_length=32)
    employee_name: str = Field(default="Department AI Employee", max_length=120)
    synthetic_complaint: str = Field(min_length=5, max_length=2000)
    language: str = Field(default="en", max_length=12)
    investigation_objective: str = Field(default="", max_length=500)
    instructions: str = Field(default="", max_length=4000)
    permitted_tools: list[str] | None = None
    require_approval_for_writes: bool = True


def _resolve_authoritative_feedback_role(
    actor_user_id: UUID,
    department_code: str,
    *,
    allowed_roles: tuple[str, ...] = ("supervisor", "admin"),
) -> tuple[str, UUID] | None:
    """Resolve `(role, department_uuid)` directly from DB `staff_assignments`.

    Never trusts client-supplied roles or dashboard list visibility.
    """
    from app.core.config import get_settings
    from app.core.database import open_rls_transaction

    dept_norm = department_code.strip().upper()
    with open_rls_transaction(actor_user_id, settings=get_settings()) as conn:
        dept_row = conn.execute(
            """
            SELECT id FROM app.departments WHERE UPPER(source_department_id) = %s LIMIT 1
            """,
            (dept_norm,),
        ).fetchone()
        if dept_row is None:
            return None
        dept_uuid: UUID = dept_row[0]
        admin_row = conn.execute(
            "SELECT app.is_platform_admin(%s::uuid)",
            (str(actor_user_id),),
        ).fetchone()
        if admin_row and bool(admin_row[0]):
            return ("admin", dept_uuid)
        sa = conn.execute(
            """
            SELECT sa.role
            FROM app.staff_assignments sa
            WHERE sa.user_id = %s::uuid
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.department_id = %s::uuid
              AND sa.role = ANY(%s::text[])
            LIMIT 1
            """,
            (str(actor_user_id), str(dept_uuid), list(allowed_roles)),
        ).fetchone()
        if sa and sa[0] in allowed_roles:
            return (str(sa[0]), dept_uuid)
    return None


@agent_ops_router.post("/officer/ai/feedback")
def submit_agent_feedback(
    payload: SubmitFeedbackRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> dict[str, Any]:
    """Record durable staff feedback via PostgresAgentFeedbackRepository (503 if unmigrated)."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.agent_memory_repository import PostgresAgentFeedbackRepository

    supervisor_svc.get_overview(actor)
    auth = _resolve_authoritative_feedback_role(
        actor.user_id,
        payload.department_id,
        allowed_roles=("officer", "supervisor", "admin"),
    )
    if auth is None:
        raise HTTPException(
            status_code=403,
            detail="Active staff membership in the target department is required.",
        )
    _, dept_uuid = auth
    repo = PostgresAgentFeedbackRepository()
    try:
        saved = repo.insert_feedback(
            department_id=dept_uuid,
            source_department_code=payload.department_id,
            recommendation_id=payload.recommendation_id,
            kind=payload.kind,
            comment=payload.comment,
            submitted_by_user_id=actor.user_id,
            execution_id=payload.execution_id,
            suggested_correction=payload.suggested_correction,
            rejection_reason=payload.rejection_reason,
            source_refs=list(payload.source_refs),
        )
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Durable feedback storage is unavailable: migration "
                "20261222000100_d1_agent_memory_and_feedback.sql is not yet applied."
            ),
        ) from exc
    return {
        **saved,
        "auto_applied": False,
        "storage": "postgres",
    }


@agent_ops_router.get("/officer/ai/feedback/analytics")
def get_agent_feedback_analytics(
    department_id: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> dict[str, Any]:
    """Return durable feedback analytics via PostgresAgentFeedbackRepository (503 if unmigrated)."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.agent_memory_repository import PostgresAgentFeedbackRepository

    supervisor_svc.get_overview(actor)
    if department_id is None:
        from app.core.config import get_settings
        from app.core.database import open_rls_transaction

        # Unscoped cross-department analytics are strictly platform-admin only.
        with open_rls_transaction(actor.user_id, settings=get_settings()) as conn:
            row = conn.execute(
                "SELECT app.is_platform_admin(%s::uuid)",
                (str(actor.user_id),),
            ).fetchone()
            if not (row and bool(row[0])):
                raise HTTPException(
                    status_code=403,
                    detail="department_id is required for non-admin feedback analytics.",
                )
    else:
        auth = _resolve_authoritative_feedback_role(
            actor.user_id,
            department_id,
            allowed_roles=("officer", "supervisor", "admin"),
        )
        if auth is None:
            raise HTTPException(
                status_code=403,
                detail="Active staff membership in the requested department is required.",
            )
    try:
        return PostgresAgentFeedbackRepository().analytics(department_code=department_id)
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Durable feedback analytics unavailable: migration "
                "20261222000100_d1_agent_memory_and_feedback.sql is not yet applied."
            ),
        ) from exc


@agent_ops_router.post("/officer/ai/feedback/{feedback_id}/promote")
def promote_agent_feedback(
    feedback_id: str,
    payload: PromoteFeedbackRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> dict[str, Any]:
    """Promote reviewed feedback to durable approved memory (supervisor/admin only)."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.agent_memory_repository import PostgresAgentFeedbackRepository

    auth = _resolve_authoritative_feedback_role(
        actor.user_id,
        payload.department_id,
        allowed_roles=("supervisor", "admin"),
    )
    if auth is None:
        raise HTTPException(
            status_code=403,
            detail="Active supervisor or admin authority for the target department is required.",
        )
    verified_role, _ = auth
    try:
        fb_uuid = UUID(feedback_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid feedback UUID.") from exc
    try:
        updated = PostgresAgentFeedbackRepository().promote_feedback(
            feedback_id=fb_uuid,
            department_code=payload.department_id,
            reviewer_user_id=actor.user_id,
        )
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Durable feedback promotion unavailable: migration "
                "20261222000100_d1_agent_memory_and_feedback.sql is not yet applied."
            ),
        ) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        **updated,
        "verified_role": verified_role,
        "storage": "postgres",
    }


@agent_ops_router.get("/admin/department-ai/readiness")
def get_department_ai_readiness(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> dict[str, Any]:
    """Read-only readiness report comparing official directory vs active/published employees."""
    from fastapi import HTTPException

    from app.core.config import get_settings
    from app.core.database import open_backend_service_transaction
    from app.features.department_ai.official_directory import load_official_department_directory

    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator authority is required to view department AI readiness.",
        )
    directory = load_official_department_directory()
    with open_backend_service_transaction(get_settings()) as conn:
        rows = conn.execute(
            """
            SELECT UPPER(d.source_department_id), da.status,
                   (rev.id IS NOT NULL) AS published, da.scope_mode,
                   CASE WHEN jsonb_typeof(rev.config_snapshot->'tool_grants') = 'array'
                        THEN rev.config_snapshot->'tool_grants' ELSE '[]'::jsonb END,
                   (SELECT count(*) FROM app.department_knowledge_sources s
                    WHERE s.department_id = d.id AND s.is_active AND s.deleted_at IS NULL
                      AND s.revoked_at IS NULL AND s.ingestion_status = 'indexed')
            FROM app.departments d
            LEFT JOIN app.department_agents da ON da.department_id = d.id
            LEFT JOIN app.department_agent_revisions rev ON rev.id = da.active_published_revision_id
            """
        ).fetchall()
    db_map = {str(r[0]): r[1:] for r in rows}
    cfg = get_settings()
    raw_scope = (getattr(cfg, "ai_enabled_department_codes", "") or "").strip()
    configured_scope = {c.strip().upper() for c in raw_scope.split(",") if c.strip()}
    items: list[dict[str, Any]] = []
    for rec in directory:
        code = rec.department_id
        in_db = code in db_map
        emp_status, published, scope, grants, indexed = db_map.get(code, (None, False, None, [], 0))
        permitted = {
            g["tool_name"]
            for g in grants
            if isinstance(g, dict)
            and isinstance(g.get("tool_name"), str)
            and g.get("permission_mode") in {"allow", "require_approval"}
        }
        configured = emp_status is not None
        active = emp_status == "active"
        in_ai_scope = code in configured_scope or configured
        operational = bool(in_db and active and published)
        missing: list[str] = []
        if not in_db:
            missing.append("department_row_missing")
        if in_ai_scope:
            if not configured:
                missing.append("employee_not_configured")
            elif not active:
                missing.append(f"employee_status_{emp_status}")
            if configured and not published:
                missing.append("no_published_revision")
        if operational:
            readiness_state = "ai_operational"
        elif in_ai_scope:
            readiness_state = "ai_incomplete" if configured else "ai_unavailable"
        else:
            readiness_state = "human_operated"
        items.append(
            {
                "department_code": code,
                "department_name": rec.department_name,
                "department_exists": in_db,
                "ai_scope": in_ai_scope,
                "scope_mode": scope,
                "permitted_tool_count": len(permitted),
                "indexed_source_count": indexed,
                "case_lookup_permitted": "case.get" in permitted,
                "knowledge_lookup_permitted": "knowledge.retrieve" in permitted,
                "readiness_state": readiness_state,
                "employee_configured": configured,
                "employee_active": active,
                "published_revision_available": published,
                "operational": operational,
                "missing_requirements": missing,
            }
        )
    return {
        "total_official_departments": len(items),
        "operational_count": sum(1 for i in items if i["operational"]),
        "ai_scope_count": sum(1 for i in items if i["ai_scope"]),
        "human_operated_count": sum(1 for i in items if i["readiness_state"] == "human_operated"),
        "unconfigured_count": sum(
            1 for i in items if i["ai_scope"] and not i["employee_configured"]
        ),
        "departments": items,
    }


# ---------------------------------------------------------------------------
# Public Redacted Execution Trace Viewer (Disabled by Default)
# ---------------------------------------------------------------------------
_PUBLISHED_TRACE_SHARES: dict[str, dict[str, Any]] = {}


class PublishTraceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    title: str = Field(min_length=3, max_length=120)
    expires_in_minutes: int = Field(default=60, ge=5, le=1440)


@agent_ops_router.post("/admin/traces/publish")
def publish_execution_trace(
    payload: PublishTraceRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> dict[str, Any]:
    """Publish a revocable, expiring execution trace retrieved authoritatively from backend state.

    Never trusts client-supplied events, sensitivity, or identity-hiding flags.
    """
    import secrets
    from datetime import UTC, datetime, timedelta

    from fastapi import HTTPException

    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator authority is required to publish an execution trace.",
        )

    overview = supervisor_svc.get_overview(actor)
    target = next(
        (
            w
            for w in overview.work_items
            if w.employee_run_id == payload.run_id or w.work_item.id == payload.run_id
        ),
        None,
    )
    if target is None:
        raise HTTPException(
            status_code=404,
            detail="Source execution run not found in authorized records.",
        )

    # WP1: Fail-closed authoritative sensitivity check — MISSING lookup MUST deny publication.
    flags_fn = getattr(
        getattr(supervisor_svc, "_repo", None), "get_grievance_sensitivity_flags", None
    )
    if not callable(flags_fn):
        raise HTTPException(
            status_code=403,
            detail="Authoritative sensitivity lookup unavailable; refusing publication.",
        )
    try:
        raw_flags = flags_fn(actor.user_id, target.work_item.grievance_id)
    except Exception as exc:
        raise HTTPException(
            status_code=403,
            detail="Authoritative sensitivity check failed; refusing publication.",
        ) from exc
    if (
        not isinstance(raw_flags, tuple)
        or len(raw_flags) != 2
        or not isinstance(raw_flags[0], bool)
        or not isinstance(raw_flags[1], bool)
    ):
        raise HTTPException(
            status_code=403,
            detail="Malformed sensitivity flags; refusing publication.",
        )
    is_sensitive, identity_hiding = raw_flags
    if is_sensitive or identity_hiding:
        raise HTTPException(
            status_code=403,
            detail="Sensitive or identity-hiding runs cannot be published as public traces.",
        )

    raw_receipts = list(target.tool_receipts or ())
    safe_events = project_public_trace_events(
        raw_receipts,
        run_id=str(target.employee_run_id or target.work_item.id),
        correlation_id=str(target.work_item.workflow_run_id),
    )
    if not safe_events:
        raise HTTPException(
            status_code=422,
            detail="No public-safe events available to publish for this execution.",
        )

    token = secrets.token_urlsafe(18)
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=payload.expires_in_minutes)
    safe_title = sanitize_safe_summary(payload.title, max_len=120)
    is_synth = bool(
        target.tracking_ref
        and ("SYNTH" in target.tracking_ref.upper() or "TEST-" in target.tracking_ref.upper())
    )
    persisted = save_trace_share_durable(
        share_token=token,
        run_id=target.employee_run_id or target.work_item.id,
        work_item_id=target.work_item.id,
        grievance_id=target.work_item.grievance_id,
        title=safe_title,
        department_code=target.department_code,
        department_name=target.department_name,
        status=target.work_item.status,
        events=safe_events,
        omitted_restricted_count=max(0, len(raw_receipts) - len(safe_events)),
        is_synthetic=is_synth,
        published_by=actor.user_id,
        expires_at=expires_at,
    )
    if not persisted:
        _PUBLISHED_TRACE_SHARES[token] = {
            "title": safe_title,
            "department_code": target.department_code,
            "department_name": target.department_name,
            "status": target.work_item.status,
            "events": safe_events,
            "omitted_restricted_count": max(0, len(raw_receipts) - len(safe_events)),
            "published_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "expires_ts": expires_at.timestamp(),
            "revoked": False,
        }
    return {
        "share_token": token,
        "public_path": f"/api/v1/public/execution-trace/{token}",
        "viewer_path": f"/trace/{token}",
        "expires_at": expires_at.isoformat(),
        "included_events": len(safe_events),
        "omitted_restricted_count": max(0, len(raw_receipts) - len(safe_events)),
        "storage": "postgres_durable" if persisted else "process_local_fallback",
    }


@agent_ops_router.get("/admin/traces/shares")
def list_published_traces(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> dict[str, Any]:
    """List published trace share metadata (platform admin only; no private payloads)."""
    from datetime import UTC, datetime

    from fastapi import HTTPException

    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(status_code=403, detail="Administrator authority required.")
    durable_shares = list_trace_shares_durable(actor.user_id)
    if durable_shares is not None:
        return {"shares": durable_shares, "storage": "postgres_durable"}
    now_ts = datetime.now(UTC).timestamp()
    shares = []
    for token, entry in _PUBLISHED_TRACE_SHARES.items():
        expired = now_ts >= float(entry.get("expires_ts", 0))
        shares.append(
            {
                "share_token": token,
                "viewer_path": f"/trace/{token}",
                "title": entry["title"],
                "department_name": entry.get("department_name"),
                "published_at": entry["published_at"],
                "expires_at": entry["expires_at"],
                "revoked": bool(entry.get("revoked")),
                "expired": expired,
                "included_events": len(entry.get("events", [])),
                "omitted_restricted_count": entry.get("omitted_restricted_count", 0),
            }
        )
    return {"shares": shares, "storage": "process_local_fallback"}


@agent_ops_router.delete("/admin/traces/{share_token}")
def revoke_published_trace(
    share_token: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> dict[str, Any]:
    """Revoke a previously published execution trace immediately."""
    from fastapi import HTTPException

    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(status_code=403, detail="Administrator authority required.")
    durable_found = revoke_trace_share_durable(actor.user_id, share_token)
    if durable_found is True:
        return {"share_token": share_token, "revoked": True, "storage": "postgres_durable"}
    entry = _PUBLISHED_TRACE_SHARES.get(share_token)
    if entry is None:
        raise HTTPException(status_code=404, detail="Published trace share not found.")
    entry["revoked"] = True
    return {"share_token": share_token, "revoked": True, "storage": "process_local_fallback"}


@agent_ops_router.get("/public/execution-trace/{share_token}")
def get_public_execution_trace(share_token: str) -> Any:
    """Read-only public execution trace returning strictly B6 allowlist-projected data (noindex)."""
    from datetime import UTC, datetime

    from fastapi import HTTPException
    from fastapi.responses import JSONResponse

    durable = fetch_public_trace_share_durable(share_token)
    if durable is not None and not durable.get("_not_found"):
        return JSONResponse(
            content=durable,
            headers={
                "X-Robots-Tag": "noindex, nofollow",
                "Cache-Control": "no-store",
            },
        )
    entry = _PUBLISHED_TRACE_SHARES.get(share_token)
    if entry is None or entry.get("revoked"):
        raise HTTPException(status_code=404, detail="Execution trace not found or revoked.")
    if datetime.now(UTC).timestamp() >= float(entry.get("expires_ts", 0)):
        raise HTTPException(status_code=404, detail="Execution trace has expired.")
    return JSONResponse(
        content={
            "visibility": "public_redacted_trace",
            "title": entry["title"],
            "department_code": entry.get("department_code"),
            "department_name": entry.get("department_name"),
            "status": entry.get("status"),
            "published_at": entry["published_at"],
            "expires_at": entry["expires_at"],
            "events": entry["events"],
            "omitted_restricted_count": entry["omitted_restricted_count"],
        },
        headers={
            "X-Robots-Tag": "noindex, nofollow",
            "Cache-Control": "no-store",
        },
    )


@agent_ops_router.get("/officer/ai/intelligence")
def get_predictive_district_intelligence(
    department_id: str | None = Query(default=None),
    min_cell_threshold: int = Query(default=3, ge=3, le=50),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> dict[str, Any]:
    """Return privacy-safe recurring grievance & trend intelligence (active staff only)."""
    from fastapi import HTTPException

    supervisor_svc.get_overview(actor)
    if department_id is not None:
        auth = _resolve_authoritative_feedback_role(
            actor.user_id,
            department_id,
            allowed_roles=("officer", "supervisor", "admin"),
        )
        if auth is None:
            raise HTTPException(
                status_code=403,
                detail="Active staff membership in the requested department is required.",
            )
    from app.features.department_ai.batch_b_services import (
        compute_predictive_district_intelligence,
    )

    return compute_predictive_district_intelligence(
        department_id=department_id,
        min_cell_threshold=min_cell_threshold,
    )


@agent_ops_router.post("/admin/department-ai/playground")
def preview_agent_playground(
    payload: PlaygroundPreviewRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> dict[str, Any]:
    """Strict sandbox dry-run preview for Department AI Studio (platform admin only)."""
    from fastapi import HTTPException

    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator authority is required to access the AI Studio playground.",
        )
    from app.features.department_ai.batch_b_services import run_safe_playground_preview

    return run_safe_playground_preview(
        department_code=payload.department_code,
        employee_name=payload.employee_name,
        synthetic_complaint=payload.synthetic_complaint,
        language=payload.language,
        investigation_objective=payload.investigation_objective,
        permitted_tools=payload.permitted_tools,
        require_approval_for_writes=payload.require_approval_for_writes,
    )


@agent_ops_router.post("/admin/department-ai/playground/live")
def run_live_isolated_playground(
    payload: PlaygroundPreviewRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> dict[str, Any]:
    """Run one bounded real-model test in strict sandbox mode (zero operational writes)."""
    import time

    from fastapi import HTTPException

    from app.core.config import get_settings
    from app.features.department_ai.batch_b_services import run_safe_playground_preview
    from app.features.department_ai.embedding_client import HttpxEmbeddingTransport
    from app.features.department_ai.historical_case_retrieval import (
        load_historical_embedding_index,
        search_historical_grievances_hybrid,
    )
    from app.features.department_ai.model_client import (
        HttpxDepartmentModelTransport,
        ModelRuntimeError,
        ModelTurnMessage,
        ToolSchemaSpec,
    )

    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator authority is required to run live AI Studio tests.",
        )
    preview = run_safe_playground_preview(
        department_code=payload.department_code,
        employee_name=payload.employee_name,
        synthetic_complaint=payload.synthetic_complaint,
        language=payload.language,
        investigation_objective=payload.investigation_objective,
        permitted_tools=payload.permitted_tools,
        require_approval_for_writes=payload.require_approval_for_writes,
    )
    # Item 8: Explicitly empty permitted_tools=[] MUST mean zero tools (never auto-grant defaults).
    if payload.permitted_tools is None:
        permitted = {"case.get", "knowledge.retrieve", "history.search"}
    else:
        permitted = set(payload.permitted_tools)
    sandbox_tools: list[ToolSchemaSpec] = []
    if "history.search" in permitted:
        sandbox_tools.append(
            ToolSchemaSpec(
                name="history.search",
                description=(
                    "Search resolved non-sensitive historical grievances strictly within "
                    f"{preview['department_code']} (advisory only, never policy)."
                ),
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query text"},
                        "top_k": {"type": "integer", "description": "Max results (1-5)"},
                    },
                    "required": ["query"],
                },
            )
        )

    from app.features.department_ai.model_client import resolve_runtime_provider_and_model

    settings = get_settings()
    transport = HttpxDepartmentModelTransport(settings)
    provider, model_name = resolve_runtime_provider_and_model(settings)
    messages: list[ModelTurnMessage] = [
        ModelTurnMessage(
            role="system",
            content=(
                f"You are {preview['employee_name']} for {preview['department_name']} "
                f"({preview['department_code']}). This is a DRY-RUN SANDBOX TEST. "
                "Use available read-only tools when helpful. Provide a concise assessment, "
                "missing information, and recommended next step. Do NOT claim any operational "
                "action was executed."
                + (
                    f"\n\nEmployee draft instructions (subordinate to safety rules):\n"
                    f"{payload.instructions.strip()[:2000]}"
                    if payload.instructions.strip()
                    else ""
                )
            ),
        ),
        ModelTurnMessage(
            role="user",
            content=(
                f"Language: {payload.language}\n"
                f"Objective: {preview['investigation_objective']}\n"
                f"Synthetic complaint: {payload.synthetic_complaint}"
            ),
        ),
    ]
    tool_calls_log: list[dict[str, Any]] = []
    tool_results_log: list[dict[str, Any]] = []
    simulated_proposals: list[dict[str, Any]] = []
    t0 = time.monotonic()
    try:
        final_text = ""
        for _step in range(2):
            resp = transport.complete_turn(
                provider=provider,
                model=model_name,
                temperature=0.1,
                timeout_seconds=min(float(settings.llm_timeout_seconds), 20.0),
                max_tokens=1024,
                messages=messages,
                tools=sandbox_tools,
            )
            if not resp.tool_calls:
                final_text = (resp.text or "").strip()[:2000]
                break
            messages.append(
                ModelTurnMessage(
                    role="assistant",
                    content=resp.text or "",
                    tool_calls=resp.tool_calls,
                )
            )
            for tc in resp.tool_calls:
                tool_calls_log.append(
                    {"call_id": tc.call_id, "tool_name": tc.tool_name, "arguments": tc.arguments}
                )
                if tc.tool_name == "history.search" and "history.search" in permitted:
                    import json

                    q_text = str(tc.arguments.get("query") or payload.synthetic_complaint)
                    top_k = max(1, min(int(tc.arguments.get("top_k") or 3), 5))
                    idx = load_historical_embedding_index()
                    embedder = HttpxEmbeddingTransport(settings) if idx else None
                    refs, r_mode = search_historical_grievances_hybrid(
                        department_id=preview["department_code"],
                        query=q_text,
                        index_entries=idx or None,
                        transport=embedder,
                        top_k=top_k,
                    )
                    out = {
                        "retrieval_mode": r_mode,
                        "is_authoritative_policy": False,
                        "references": [
                            {
                                "grievance_id": r.grievance_id,
                                "category_id": r.category_id,
                                "score": r.score,
                                "resolution_summary": r.resolution_summary,
                            }
                            for r in refs
                        ],
                    }
                    tool_results_log.append({"call_id": tc.call_id, "result": out})
                    messages.append(
                        ModelTurnMessage(
                            role="tool",
                            tool_call_id=tc.call_id,
                            tool_name=tc.tool_name,
                            content=json.dumps(out),
                        )
                    )
                else:
                    simulated_proposals.append(
                        {
                            "call_id": tc.call_id,
                            "tool_name": tc.tool_name,
                            "executed": False,
                            "reason": "Consequential or non-sandbox tool blocked in test mode.",
                        }
                    )
                    messages.append(
                        ModelTurnMessage(
                            role="tool",
                            tool_call_id=tc.call_id,
                            tool_name=tc.tool_name,
                            content='{"executed": false, "sandbox_blocked": true}',
                        )
                    )
            if not final_text and resp.text:
                final_text = resp.text.strip()[:2000]
        duration_ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {
            **preview,
            "mode": "live_model_sandbox",
            "model_provider": provider,
            "model_name": model_name,
            "model_response": final_text,
            "tool_calls": tool_calls_log,
            "tool_results": tool_results_log,
            "simulated_proposals": simulated_proposals,
            "duration_ms": duration_ms,
            "provider_available": True,
        }
    except ModelRuntimeError as exc:
        duration_ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {
            **preview,
            "mode": "live_model_sandbox",
            "model_provider": provider,
            "model_name": model_name,
            "model_response": None,
            "tool_calls": tool_calls_log,
            "tool_results": tool_results_log,
            "simulated_proposals": simulated_proposals,
            "duration_ms": duration_ms,
            "provider_available": False,
            "error_summary": f"Model provider error ({exc.code}): {str(exc)[:160]}",
        }


# ---------------------------------------------------------------------------
# D1-G: Approved Agent Memory Management (Durable Postgres + 503 Guard)
# ---------------------------------------------------------------------------
class RevokeMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str = Field(..., min_length=2, max_length=32)


@agent_ops_router.get("/officer/ai/memory")
def list_approved_agent_memory(
    department_id: str = Query(..., min_length=2, max_length=32),
    grievance_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> dict[str, Any]:
    """List approved, non-revoked, non-expired departmental memory with provenance."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.agent_memory_repository import PostgresAgentMemoryRepository

    auth = _resolve_authoritative_feedback_role(
        actor.user_id,
        department_id,
        allowed_roles=("officer", "supervisor", "admin"),
    )
    if auth is None:
        raise HTTPException(
            status_code=403,
            detail="Active staff membership in the requested department is required.",
        )
    _, dept_uuid = auth
    try:
        items = PostgresAgentMemoryRepository().list_trusted_memory(
            department_id=dept_uuid,
            grievance_id=grievance_id,
            include_sensitive=False,
            limit=limit,
        )
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Approved agent memory unavailable: migration "
                "20261222000100_d1_agent_memory_and_feedback.sql is not yet applied."
            ),
        ) from exc
    return {
        "department_code": department_id.strip().upper(),
        "items": items,
        "count": len(items),
        "storage": "postgres",
    }


@agent_ops_router.post("/officer/ai/memory/{memory_id}/revoke")
def revoke_approved_agent_memory(
    memory_id: str,
    payload: RevokeMemoryRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> dict[str, Any]:
    """Revoke an approved departmental memory record (supervisor/admin only)."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.agent_memory_repository import PostgresAgentMemoryRepository

    auth = _resolve_authoritative_feedback_role(
        actor.user_id,
        payload.department_id,
        allowed_roles=("supervisor", "admin"),
    )
    if auth is None:
        raise HTTPException(
            status_code=403,
            detail="Active supervisor or admin authority for the target department is required.",
        )
    _, dept_uuid = auth
    try:
        mem_uuid = UUID(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid memory UUID.") from exc
    try:
        revoked = PostgresAgentMemoryRepository().revoke_memory(
            memory_id=mem_uuid,
            department_id=dept_uuid,
        )
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Memory revocation unavailable: migration "
                "20261222000100_d1_agent_memory_and_feedback.sql is not yet applied."
            ),
        ) from exc
    if not revoked:
        raise HTTPException(
            status_code=404, detail="Active approved memory record not found in department."
        )
    return {
        "memory_id": str(mem_uuid),
        "department_code": payload.department_id.strip().upper(),
        "revoked": True,
        "storage": "postgres",
    }


# ---------------------------------------------------------------------------
# D1-G: Investigation Continuation Receiver (Idempotent Event Dispatch)
# ---------------------------------------------------------------------------
from app.features.department_ai.continuation_service import (  # noqa: E402
    ContinuationEvent,
    get_continuation_service,
)

_CONTINUATION_SERVICE = get_continuation_service()


class DispatchContinuationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=3, max_length=120)
    grievance_id: str = Field(..., min_length=1, max_length=120)
    trigger: Literal[
        "citizen_clarification",
        "new_evidence",
        "department_response",
        "approval_accepted",
        "approval_rejected",
        "provider_recovery",
        "prerequisite_completed",
        "grievance_version_change",
    ]
    previous_version: int = Field(..., ge=1)
    current_version: int = Field(..., ge=1)
    previous_revision: int = Field(default=1, ge=1)
    completed_tool_ids: list[str] = Field(default_factory=list)
    consequential_tool_ids: list[str] = Field(default_factory=list)
    provider_available: bool = True
    work_item_id: UUID | None = None
    preview: bool = False


@agent_ops_router.post("/officer/ai/continuations/dispatch")
def dispatch_investigation_continuation(
    payload: DispatchContinuationRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    supervisor_svc: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> dict[str, Any]:
    """Receive an authorized continuation event with retry-safe lifecycle tracking."""
    from fastapi import HTTPException

    from app.features.department_ai.work_execution_service import build_work_execution_service

    overview = supervisor_svc.get_overview(actor, grievance_ref_or_id=payload.grievance_id)
    if not payload.preview:
        if payload.work_item_id is None:
            raise HTTPException(status_code=422, detail="A work item is required for execution.")
        if not any(
            record.work_item.id == payload.work_item_id
            and str(record.work_item.grievance_id) == payload.grievance_id
            for record in overview.work_items
        ):
            raise HTTPException(status_code=404, detail="Work item unavailable for this grievance.")
        if overview.grievance_version != payload.current_version:
            raise HTTPException(status_code=409, detail="Reload the latest grievance version.")
    event = ContinuationEvent(
        event_id=payload.event_id,
        grievance_id=payload.grievance_id,
        trigger=payload.trigger,  # type: ignore[arg-type]
        previous_version=payload.previous_version,
        current_version=payload.current_version,
        previous_revision=payload.previous_revision,
        completed_tool_ids=tuple(payload.completed_tool_ids),
        consequential_tool_ids=tuple(payload.consequential_tool_ids),
        provider_available=payload.provider_available,
    )
    try:
        decision, should_exec, lifecycle_status = _CONTINUATION_SERVICE.begin_event(
            event, preview=payload.preview
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not payload.preview and not should_exec and lifecycle_status == "processing":
        raise HTTPException(
            status_code=409,
            detail=f"Continuation event '{payload.event_id}' is already processing.",
        )

    dispatched_status: str | None = None
    if should_exec and not payload.preview:
        try:
            executor = build_work_execution_service()
            rec = executor.execute_work_item(
                actor,
                payload.work_item_id,
                idempotency_key=f"cont:{payload.event_id}",
                resume_from_checkpoint=True,
            )
            dispatched_status = rec.work_item.status
            if dispatched_status == "FAILED":
                lifecycle_status = _CONTINUATION_SERVICE.mark_failed(
                    payload.event_id,
                    rec.error_detail or "Work item execution failed.",
                    retryable=True,
                )
            elif dispatched_status in {"COMPLETED", "HANDLED"}:
                lifecycle_status = _CONTINUATION_SERVICE.mark_completed(payload.event_id)
            elif dispatched_status in {"WAITING_FOR_REVIEW", "WAITING_FOR_APPROVAL"}:
                lifecycle_status = _CONTINUATION_SERVICE.mark_waiting(
                    payload.event_id, for_info=False
                )
            else:
                lifecycle_status = _CONTINUATION_SERVICE.mark_queued(payload.event_id)
        except Exception as exc:
            lifecycle_status = _CONTINUATION_SERVICE.mark_failed(
                payload.event_id, str(exc), retryable=True
            )
            raise HTTPException(
                status_code=500,
                detail="Continuation execution failed; event marked retryable.",
            ) from exc

    return {
        "event_id": payload.event_id,
        "preview": payload.preview,
        "is_new": should_exec,
        "lifecycle_status": lifecycle_status,
        "should_continue": decision.should_continue,
        "next_revision": decision.next_revision,
        "wait_state": decision.wait_state,
        "reuse_completed_tools": list(decision.reuse_completed_tools),
        "reason": decision.reason,
        "dispatched_work_item_status": dispatched_status,
    }


# ---------------------------------------------------------------------------
# D1-G: Reusable Department Employee Onboarding Templates (Admin-Controlled)
# ---------------------------------------------------------------------------
@agent_ops_router.get("/admin/department-ai/onboarding-templates")
def get_department_onboarding_templates(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ops_svc: DepartmentOperationsService = Depends(get_department_operations_service),
) -> dict[str, Any]:
    """Generate safe draft employee configurations for unconfigured official departments.

    NEVER creates, modifies, or publishes database employees automatically.
    """
    from fastapi import HTTPException

    from app.core.config import get_settings
    from app.core.database import open_backend_service_transaction
    from app.features.department_ai.official_directory import load_official_department_directory

    dashboard = ops_svc.get_dashboard(actor)
    if dashboard.scope != "platform_admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator authority is required to view onboarding templates.",
        )
    directory = load_official_department_directory()
    with open_backend_service_transaction(get_settings()) as conn:
        rows = conn.execute(
            """
            SELECT UPPER(d.source_department_id)
            FROM app.departments d
            JOIN app.department_agents da ON da.department_id = d.id
            """
        ).fetchall()
    existing_codes = {str(r[0]) for r in rows}
    templates: list[dict[str, Any]] = []
    for rec in directory:
        already_configured = rec.department_id in existing_codes
        templates.append(
            {
                "department_code": rec.department_id,
                "department_name": rec.department_name,
                "service_scope": rec.service_scope,
                "already_configured": already_configured,
                "suggested_employee_name": f"{rec.department_name} AI Coordinator",
                "suggested_purpose": (
                    f"Investigate routed grievances within {rec.department_name} scope and "
                    "prepare structured briefings for authorized officers."
                ),
                "suggested_instructions": (
                    f"You assist {rec.department_name} ({rec.department_id}). "
                    f"Scope: {rec.service_scope}. "
                    "Retrieve authorized case facts and official department SOPs before "
                    "recommending next steps. Never invent official policies, deadlines, or "
                    "powers. Route all consequential actions for human approval."
                ),
                "suggested_read_tools": ["case.get", "knowledge.retrieve", "history.search"],
                "suggested_proposal_tools": ["status.propose"],
                "require_human_approval_for_writes": True,
                "privacy_restrictions": [
                    "sensitive_auto_close_blocked",
                    "identity_hiding_enforced",
                ],
                "supported_languages": ["en", "hi", "mr"],
                "auto_created": False,
                "auto_published": False,
            }
        )
    return {
        "total_official_departments": len(templates),
        "already_configured_count": sum(1 for t in templates if t["already_configured"]),
        "missing_count": sum(1 for t in templates if not t["already_configured"]),
        "templates": templates,
    }


# ---------------------------------------------------------------------------
# Phase 2: Admin Memory Explorer API (reuses ScopedDepartmentMemoryService)
# ---------------------------------------------------------------------------


class ReviewMemoryExplorerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: str = Field(..., min_length=2, max_length=64)
    decision: Literal["approve", "reject", "revoke"]
    reason: str = Field(..., min_length=5, max_length=400)
    promote_to_instruction: bool = False


@agent_ops_router.get("/admin/ai/memory")
def list_admin_memory_explorer(
    department_id: str = Query(..., min_length=2, max_length=64),
    review_status: str | None = Query(default=None, max_length=32),
    trust_tier: str | None = Query(default=None, max_length=40),
    memory_type: str | None = Query(default=None, max_length=40),
    grievance_id: UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> dict[str, Any]:
    """Paginated, filtered Memory Explorer view scoped strictly by authoritative authority."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.scoped_memory_service import ScopedDepartmentMemoryService

    auth = _resolve_authoritative_feedback_role(
        actor.user_id,
        department_id,
        allowed_roles=("officer", "supervisor", "admin"),
    )
    if auth is None:
        raise HTTPException(
            status_code=403,
            detail="Authorized department membership or admin authority is required.",
        )
    actor_role, dept_uuid = auth
    try:
        return ScopedDepartmentMemoryService().list_memories_explorer(
            department_id=dept_uuid,
            department_code=department_id.strip().upper(),
            review_status=review_status,
            trust_tier=trust_tier,
            memory_type=memory_type,
            grievance_id=grievance_id,
            search=search,
            include_sensitive=(actor_role in {"supervisor", "admin"}),
            limit=limit,
            offset=offset,
        )
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Memory Explorer unavailable: migration "
                "20261227000500_durable_agent_memory_and_provider_budgets.sql is not yet applied."
            ),
        ) from exc


@agent_ops_router.get("/admin/ai/memory/receipts")
def list_admin_memory_receipts(
    department_id: str = Query(..., min_length=2, max_length=64),
    grievance_id: UUID | None = Query(default=None),
    run_id: UUID | None = Query(default=None),
    memory_id: UUID | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> dict[str, Any]:
    """List safe memory retrieval/write audit receipts for Memory & Execution Explorers."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.scoped_memory_service import ScopedDepartmentMemoryService

    auth = _resolve_authoritative_feedback_role(
        actor.user_id,
        department_id,
        allowed_roles=("officer", "supervisor", "admin"),
    )
    if auth is None:
        raise HTTPException(
            status_code=403,
            detail="Authorized department membership or admin authority is required.",
        )
    _, dept_uuid = auth
    try:
        items = ScopedDepartmentMemoryService().list_receipts(
            department_id=dept_uuid,
            grievance_id=grievance_id,
            run_id=run_id,
            memory_id=memory_id,
            limit=limit,
            offset=offset,
        )
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Memory receipts unavailable: migration "
                "20261227000500_durable_agent_memory_and_provider_budgets.sql is not yet applied."
            ),
        ) from exc
    return {
        "department_code": department_id.strip().upper(),
        "items": items,
        "count": len(items),
        "storage": "postgres",
    }


@agent_ops_router.post("/admin/ai/memory/{memory_id}/review")
def review_admin_memory_record(
    memory_id: str,
    payload: ReviewMemoryExplorerRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> dict[str, Any]:
    """Approve, reject, or revoke a memory record with mandatory reason and audit receipt."""
    import psycopg.errors
    from fastapi import HTTPException

    from app.features.department_ai.scoped_memory_service import ScopedDepartmentMemoryService

    auth = _resolve_authoritative_feedback_role(
        actor.user_id,
        payload.department_id,
        allowed_roles=("supervisor", "admin"),
    )
    if auth is None:
        raise HTTPException(
            status_code=403,
            detail="Active supervisor or admin authority for the target department is required.",
        )
    actor_role, dept_uuid = auth
    try:
        mem_uuid = UUID(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid memory UUID.") from exc
    try:
        return ScopedDepartmentMemoryService().review_memory(
            memory_id=mem_uuid,
            department_id=dept_uuid,
            department_code=payload.department_id.strip().upper(),
            reviewer_user_id=actor.user_id,
            reviewer_role="supervisor" if actor_role == "supervisor" else "admin",
            decision=payload.decision,
            reason=payload.reason,
            promote_to_instruction=payload.promote_to_instruction,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except psycopg.errors.InsufficientPrivilege as exc:
        raise HTTPException(
            status_code=403,
            detail="Database authorization denied reading departmental memory.",
        ) from exc
    except psycopg.errors.UndefinedTable as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Memory review unavailable: migration "
                "20261227000500_durable_agent_memory_and_provider_budgets.sql is not yet applied."
            ),
        ) from exc
