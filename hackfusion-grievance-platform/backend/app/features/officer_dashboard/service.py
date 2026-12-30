"""Service layer for O1 Officer Dashboard Foundation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.ai_case.contracts import EvidenceAnalysisResult
from app.features.ai_case.evidence_service import inspect_stored_grievance_attachment
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    get_case_orchestrator,
)
from app.features.officer_dashboard.schemas import (
    CommandCenterDepartmentWorkloadItem,
    CommandCenterMetrics,
    CommandCenterPendingActionItem,
    CommandCenterPriorityItem,
    CommandCenterRecentActivityItem,
    CommandCenterSlaOverview,
    ForwardDepartmentRequest,
    OfficerAssignedCasesResponse,
    OfficerCaseSummary,
    OfficerCommandCenterResponse,
    OfficerContextResponse,
    OfficerDecisionResult,
    OfficerGrievanceDetailResponse,
    OfficerPrivateDetailsProjection,
    RejectGrievanceRequest,
    RelatedGrievanceLinkItem,
    StaffRole,
    StaffScopeItem,
)
from app.schemas.citizen import GrievanceAttachmentItem, status_to_label
from app.services.evidence_service import (
    _row_to_attachment_item,
    download_storage_object_server_side,
)

_ROLE_PRIORITY: dict[str, int] = {
    "admin": 2,
    "officer": 1,
}


def resolve_staff_scopes(conn: Connection[Any], user_id: uuid.UUID) -> list[StaffScopeItem]:
    """Load active, unexpired staff assignments for the actor or raise 403 if non-staff."""
    now = datetime.now(UTC)
    if isinstance(conn, Connection):
        from psycopg import errors as pg_errors

        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT o1_scopes_exp")
                cur.execute(
                    """
                    SELECT
                        sa.id,
                        sa.role,
                        sa.department_id,
                        d.source_department_id,
                        d.department_name,
                        sa.jurisdiction_id,
                        j.name,
                        sa.is_active,
                        sa.expires_at
                    FROM app.staff_assignments sa
                    LEFT JOIN app.departments d ON d.id = sa.department_id
                    LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
                    WHERE sa.user_id = %s
                      AND sa.is_active = true
                      AND sa.role IN ('officer', 'admin')
                    ORDER BY sa.created_at ASC
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT o1_scopes_exp")
        except pg_errors.UndefinedColumn:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o1_scopes_exp")
                cur.execute(
                    """
                    SELECT
                        sa.id,
                        sa.role,
                        sa.department_id,
                        d.source_department_id,
                        d.department_name,
                        sa.jurisdiction_id,
                        j.name,
                        sa.is_active
                    FROM app.staff_assignments sa
                    LEFT JOIN app.departments d ON d.id = sa.department_id
                    LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
                    WHERE sa.user_id = %s
                      AND sa.is_active = true
                      AND sa.role IN ('officer', 'admin')
                    ORDER BY sa.created_at ASC
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
    else:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    sa.id,
                    sa.role,
                    sa.department_id,
                    d.source_department_id,
                    d.department_name,
                    sa.jurisdiction_id,
                    j.name,
                    sa.is_active
                FROM app.staff_assignments sa
                LEFT JOIN app.departments d ON d.id = sa.department_id
                LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
                WHERE sa.user_id = %s
                  AND sa.is_active = true
                  AND sa.role IN ('officer', 'admin')
                ORDER BY sa.created_at ASC
                """,
                (user_id,),
            )
            rows = cur.fetchall()

    from app.core.config import get_settings
    from app.services.canonical_catalog_service import is_canonical_nanded_taluka

    strict_nanded = bool(get_settings().hackfusion_strict_profile)

    scopes: list[StaffScopeItem] = []
    saw_expired = False
    for row in rows:
        if len(row) > 8 and isinstance(row[8], datetime):
            exp = row[8] if row[8].tzinfo else row[8].replace(tzinfo=UTC)
            if exp <= now:
                saw_expired = True
                continue
        # Prevent stale/cached outside-Nanded officer assignments from retaining access in strict mode.
        if strict_nanded and str(row[1]) == "officer" and row[6] is not None:
            if not is_canonical_nanded_taluka(str(row[6])):
                continue
        scopes.append(
            StaffScopeItem(
                assignment_id=row[0],
                role=row[1],
                department_id=row[2],
                department_code=row[3],
                department_name=row[4],
                jurisdiction_id=row[5],
                jurisdiction_name=row[6],
                is_active=bool(row[7]),
            )
        )
    if not scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Staff role assignment has expired."
                if saw_expired
                else "Active officer or admin assignment required."
            ),
        )
    return scopes


def pick_primary_role(scopes: list[StaffScopeItem]) -> StaffRole:
    """Return the highest-privilege active staff role."""
    best = max(scopes, key=lambda item: _ROLE_PRIORITY.get(item.role, 0))
    return best.role


def get_officer_context(
    actor: AuthenticatedCitizen,
    settings: Settings,
) -> OfficerContextResponse:
    """Return the active staff workspace profile, scopes, and assigned workload counts."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT display_name
                FROM app.user_profiles
                WHERE id = %s
                """,
                (actor.user_id,),
            )
            profile_row = cur.fetchone()
            display_name = profile_row[0] if profile_row else None

            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE status NOT IN ('RESOLVED', 'CLOSED')),
                    COUNT(*) FILTER (
                        WHERE status NOT IN ('RESOLVED', 'CLOSED')
                          AND sla_due_at IS NOT NULL
                          AND sla_due_at < now()
                    )
                FROM app.grievances
                WHERE assigned_officer_id = %s
                """,
                (actor.user_id,),
            )
            counts_row = cur.fetchone() or (0, 0)

    return OfficerContextResponse(
        user_id=actor.user_id,
        display_name=display_name,
        email=actor.email,
        primary_role=pick_primary_role(scopes),
        assignments=scopes,
        assigned_open_count=int(counts_row[0] or 0),
        assigned_overdue_count=int(counts_row[1] or 0),
    )


def list_assigned_cases(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    status_filter: str | None = None,
    priority_filter: str | None = None,
    search_query: str | None = None,
    limit: int = 25,
    offset: int = 0,
) -> OfficerAssignedCasesResponse:
    """Return grievances assigned directly to the current officer."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        resolve_staff_scopes(conn, actor.user_id)

        clauses: list[str] = ["g.assigned_officer_id = %s"]
        params: list[Any] = [actor.user_id]

        if status_filter:
            clauses.append("g.status = %s")
            params.append(status_filter.strip().upper())

        if priority_filter:
            clauses.append("g.priority = %s")
            params.append(priority_filter.strip().upper())

        if search_query and search_query.strip():
            like_value = f"%{search_query.strip()}%"
            clauses.append(
                "(g.tracking_ref ILIKE %s OR g.title ILIKE %s "
                "OR COALESCE(g.broad_locality, '') ILIKE %s)"
            )
            params.extend([like_value, like_value, like_value])

        where_sql = " AND ".join(clauses)

        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COUNT(*) FROM app.grievances g WHERE {where_sql}",
                tuple(params),
            )
            total = int((cur.fetchone() or (0,))[0] or 0)

            cur.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.title,
                    g.status,
                    g.priority,
                    c.category_name,
                    g.department_id,
                    d.department_name,
                    g.jurisdiction_id,
                    COALESCE(j.name, g.broad_taluka),
                    COALESCE(g.broad_locality, ''),
                    g.is_sensitive,
                    g.identity_hiding,
                    g.sla_due_at,
                    g.critical_ack_due_at,
                    g.updated_at
                FROM app.grievances g
                JOIN app.category_master c ON c.category_id = g.category_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE {where_sql}
                ORDER BY g.sla_due_at ASC NULLS LAST, g.updated_at DESC
                LIMIT %s OFFSET %s
                """,
                (*params, limit, offset),
            )
            rows = cur.fetchall()

    items = [
        OfficerCaseSummary(
            id=row[0],
            tracking_ref=row[1],
            title=row[2],
            canonical_status=row[3],
            status_label=status_to_label(row[3]),
            priority=row[4],
            category_name=row[5],
            department_id=row[6],
            department_name=row[7],
            jurisdiction_id=row[8],
            taluka_name=row[9],
            locality=row[10],
            is_sensitive=bool(row[11]),
            identity_hiding=bool(row[12]),
            sla_due_at=row[13],
            critical_ack_due_at=row[14],
            updated_at=row[15],
        )
        for row in rows
    ]
    return OfficerAssignedCasesResponse(items=items, total=total, limit=limit, offset=offset)


def _lookup_grievance_filter(ref_or_id: str) -> tuple[str, Any]:
    cleaned = ref_or_id.strip()
    try:
        return "g.id = %s", uuid.UUID(cleaned)
    except ValueError:
        return "UPPER(g.tracking_ref) = UPPER(%s)", cleaned


def get_officer_grievance_detail(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> OfficerGrievanceDetailResponse:
    """Return grievance detail for staff within RLS scope."""
    where_clause, lookup_val = _lookup_grievance_filter(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        resolve_staff_scopes(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.title,
                    g.public_summary,
                    g.status,
                    g.priority,
                    g.version,
                    g.category_id,
                    c.category_name,
                    c.subcategory,
                    g.department_id,
                    d.department_name,
                    g.jurisdiction_id,
                    COALESCE(j.name, g.broad_taluka),
                    COALESCE(g.broad_locality, ''),
                    g.assigned_officer_id,
                    g.is_sensitive,
                    g.identity_hiding,
                    g.sla_due_at,
                    g.critical_ack_due_at,
                    g.created_at,
                    g.updated_at,
                    g.resolved_at,
                    g.closed_at,
                    g.incident_date,
                    g.incident_duration,
                    g.reference_number,
                    g.desired_outcome
                FROM app.grievances g
                JOIN app.category_master c ON c.category_id = g.category_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE {where_clause}
                """,
                (lookup_val,),
            )
            row = cur.fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your departmental scope.",
            )

        private_details: OfficerPrivateDetailsProjection | None = None
        assigned_officer_id = row[15]
        identity_hiding = bool(row[17])
        if assigned_officer_id == actor.user_id and not identity_hiding:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT raw_complaint_text, reporter_display_name, reporter_contact_hint
                    FROM app.grievance_private_details
                    WHERE grievance_id = %s
                    """,
                    (row[0],),
                )
                priv_row = cur.fetchone()
            if priv_row is not None:
                private_details = OfficerPrivateDetailsProjection(
                    raw_complaint_text=priv_row[0],
                    reporter_display_name=priv_row[1],
                    reporter_contact_hint=priv_row[2],
                )

        # D3 enrichment: authoritative SLA risk, policy decision, triage confidence & dispute flag.
        sla_risk_level: str | None = None
        sla_risk_basis: str | None = None
        sla_risk_explanation: str | None = None
        policy_outcome: str | None = None
        policy_rule_code: str | None = None
        policy_review_reason: str | None = None
        accountable_queue: str | None = (
            "UNASSIGNED_SAFE_QUEUE" if assigned_officer_id is None else "ASSIGNED_OFFICER"
        )
        has_active_dispute: bool | None = None
        ai_summary: str | None = None
        related_grievances: list[RelatedGrievanceLinkItem] = []
        ai_confidence: float | None = None

        if isinstance(conn, Connection) or getattr(conn, "_d3_ops_strict", False):
            from psycopg import errors as pg_errors

            from app.features.sla.risk import (
                load_category_historical_durations,
                predict_sla_deadline_risk,
            )

            hist_stats = load_category_historical_durations(
                conn,
                category_id=str(row[7]),
                department_id=row[10] if isinstance(row[10], uuid.UUID) else None,
                priority=str(row[5]),
            )
            risk_pred = predict_sla_deadline_risk(
                row[20],
                row[18],
                datetime.now(UTC),
                canonical_status=str(row[4]),
                resolved_at=row[22],
                historical_stats=hist_stats,
            )
            sla_risk_level = risk_pred.risk_level
            sla_risk_basis = risk_pred.basis
            sla_risk_explanation = risk_pred.explanation

            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT d3_detail_policy")
                    cur.execute(
                        """
                        SELECT outcome, rule_code, reason, queue_name
                        FROM app.operational_policy_decisions
                        WHERE grievance_id = %s
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        (row[0],),
                    )
                    pol_row = cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT d3_detail_policy")
                if pol_row is not None:
                    policy_outcome = str(pol_row[0])
                    policy_rule_code = str(pol_row[1])
                    policy_review_reason = str(pol_row[2])
                    accountable_queue = str(pol_row[3])
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT d3_detail_policy")

            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT d3_detail_disp")
                    cur.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM app.grievance_disputes
                            WHERE grievance_id = %s
                              AND review_status IN ('PENDING', 'UNDER_REVIEW')
                        )
                        """,
                        (row[0],),
                    )
                    d_row = cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT d3_detail_disp")
                has_active_dispute = bool(d_row[0]) if d_row else False
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT d3_detail_disp")

            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT g2_detail_ai_summary")
                    cur.execute(
                        """
                        SELECT safe_summary, urgency_rationale
                        FROM app.grievance_triage_runs
                        WHERE grievance_id = %s
                          AND classification_status = 'COMPLETED'
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        (row[0],),
                    )
                    tr_row = cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT g2_detail_ai_summary")
                if tr_row:
                    ai_summary = tr_row[0] or tr_row[1]
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT g2_detail_ai_summary")

            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT g2_detail_related")
                    cur.execute(
                        """
                        SELECT DISTINCT
                            g2.id,
                            g2.tracking_ref,
                            g2.title,
                            g2.status,
                            g2.priority,
                            COALESCE(i.title, 'Linked incident') AS link_reason,
                            g2.updated_at
                        FROM app.incident_grievance_links l1
                        JOIN app.incident_grievance_links l2 ON l2.incident_id = l1.incident_id
                        JOIN app.incidents i ON i.id = l1.incident_id
                        JOIN app.grievances g2 ON g2.id = l2.grievance_id
                        WHERE l1.grievance_id = %s
                          AND l2.grievance_id <> %s
                        ORDER BY g2.updated_at DESC
                        LIMIT 8
                        """,
                        (row[0], row[0]),
                    )
                    rel_rows = cur.fetchall()
                    cur.execute("RELEASE SAVEPOINT g2_detail_related")
                for rel in rel_rows:
                    related_grievances.append(
                        RelatedGrievanceLinkItem(
                            grievance_id=rel[0],
                            tracking_ref=str(rel[1]),
                            title=str(rel[2]),
                            canonical_status=str(rel[3]),
                            priority=str(rel[4]) if rel[4] else None,
                            link_reason=str(rel[5]),
                            updated_at=rel[6],
                        )
                    )
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT g2_detail_related")

            # Authoritative latest classification / confidence & V4 policy fallback when
            # app.operational_policy_decisions has no explicit D3 row yet.
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT d3_detail_triage")
                    cur.execute(
                        """
                        SELECT classification_status, recommended_category_id,
                               recommended_department_code, recommended_priority,
                               confidence, requires_human_review, review_reasons,
                               dispatch_status
                        FROM app.grievance_triage_runs
                        WHERE grievance_id = %s
                        ORDER BY (classification_status = 'VALIDATED') DESC, created_at DESC
                        LIMIT 1
                        """,
                        (row[0],),
                    )
                    tr_row = cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT d3_detail_triage")
                if tr_row is not None:
                    if tr_row[4] is not None:
                        ai_confidence = float(tr_row[4])
                    tr_status = str(tr_row[0] or "")
                    tr_cat = str(tr_row[1] or row[7] or "")
                    tr_dept = str(tr_row[2] or "")
                    tr_needs_review = bool(tr_row[5])
                    raw_reasons = tr_row[6]
                    reasons_list = raw_reasons if isinstance(raw_reasons, list) else []
                    if not policy_rule_code and tr_status == "VALIDATED":
                        policy_rule_code = f"CAT:{tr_cat}" + (f" ({tr_dept})" if tr_dept else "")
                    if not policy_outcome:
                        if bool(row[16]) or identity_hiding:
                            policy_outcome = "UNCERTAIN_NEEDS_REVIEW"
                        elif tr_status == "VALIDATED" and not tr_needs_review:
                            policy_outcome = "ELIGIBLE"
                        elif tr_status == "VALIDATED":
                            policy_outcome = "UNCERTAIN_NEEDS_REVIEW"
                    if not policy_review_reason:
                        if bool(row[16]) or identity_hiding:
                            policy_review_reason = (
                                "Sensitive or identity-hiding grievance always requires authorized human review regardless of AI confidence."
                            )
                        elif reasons_list:
                            policy_review_reason = "; ".join(str(x) for x in reasons_list[:4])
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT d3_detail_triage")

            # Enforce invariant: sensitive / identity-hiding cases NEVER skip human review.
            if bool(row[16]) or identity_hiding:
                policy_outcome = "UNCERTAIN_NEEDS_REVIEW"
                if not policy_review_reason:
                    policy_review_reason = (
                        "Sensitive or identity-hiding grievance always requires authorized human review regardless of AI confidence."
                    )

            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT d3_detail_v4_thread")
                    cur.execute(
                        """
                        SELECT checkpoint_cursor, checkpoint_payload->>'eligibility_outcome',
                               checkpoint_payload->>'next_permitted_action'
                        FROM app.v4_workflow_threads
                        WHERE grievance_id = %s
                        ORDER BY updated_at DESC
                        LIMIT 1
                        """,
                        (row[0],),
                    )
                    v4_row = cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT d3_detail_v4_thread")
                if v4_row is not None and not accountable_queue.startswith("ASSIGNED"):
                    cur_stage = str(v4_row[0] or "")
                    if cur_stage:
                        accountable_queue = cur_stage
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT d3_detail_v4_thread")

    return OfficerGrievanceDetailResponse(
        id=row[0],
        tracking_ref=row[1],
        title=row[2],
        description=row[3],
        canonical_status=row[4],
        status_label=status_to_label(row[4]),
        priority=row[5],
        version=int(row[6]),
        category_id=row[7],
        category_name=row[8],
        subcategory=row[9],
        department_id=row[10],
        department_name=row[11],
        jurisdiction_id=row[12],
        taluka_name=row[13],
        locality=row[14],
        assigned_officer_id=assigned_officer_id,
        is_sensitive=bool(row[16]),
        identity_hiding=identity_hiding,
        sla_due_at=row[18],
        critical_ack_due_at=row[19],
        created_at=row[20],
        updated_at=row[21],
        resolved_at=row[22],
        closed_at=row[23],
        incident_date=(
            row[24].isoformat()
            if len(row) > 24 and hasattr(row[24], "isoformat")
            else (str(row[24]) if len(row) > 24 and row[24] is not None else None)
        ),
        incident_duration=row[25] if len(row) > 25 else None,
        reference_number=row[26] if len(row) > 26 else None,
        desired_outcome=row[27] if len(row) > 27 else None,
        private_details=private_details,
        sla_risk_level=sla_risk_level,
        sla_risk_basis=sla_risk_basis,
        sla_risk_explanation=sla_risk_explanation,
        policy_outcome=policy_outcome,
        policy_rule_code=policy_rule_code,
        policy_review_reason=policy_review_reason,
        accountable_queue=accountable_queue,
        has_active_dispute=has_active_dispute,
        # Show authoritative upstream triage confidence when supplied; never fabricate sentiment.
        ai_confidence=ai_confidence,
        ai_sentiment=None,
        ai_summary=ai_summary,
        related_grievances=related_grievances,
    )


def get_officer_command_center(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    department_id: uuid.UUID | None = None,
) -> OfficerCommandCenterResponse:
    """Compute scoped Officer Command Center metrics and operational feeds under RLS."""
    from psycopg import errors as pg_errors

    from app.services.officer_queue_service import (
        _build_scope_predicates,
        _load_active_staff_scope,
    )

    now_utc = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        primary_role = pick_primary_role(scopes)
        permitted_depts = _load_active_staff_scope(conn, actor.user_id)

        if department_id is not None:
            allowed_ids = {d.department_id for d in permitted_depts}
            if department_id not in allowed_ids:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cross-department command center access is denied.",
                )

        scope_sql, scope_params = _build_scope_predicates(
            actor.user_id, permitted_depts, department_id
        )

        actor_display_name: str | None = None
        if isinstance(conn, Connection):
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT g2_cc_profile_name")
                    cur.execute(
                        """
                        SELECT display_name
                        FROM app.user_profiles
                        WHERE id = %s
                        """,
                        (actor.user_id,),
                    )
                    profile_row = cur.fetchone()
                    if profile_row and profile_row[0]:
                        actor_display_name = str(profile_row[0]).strip() or None
                    cur.execute("RELEASE SAVEPOINT g2_cc_profile_name")
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT g2_cc_profile_name")

        # Check ready-for-verification fieldwork tasks safely (under SAVEPOINT)
        ready_verif_task_gids: set[uuid.UUID] = set()
        if isinstance(conn, Connection):
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT g2_cc_fw_verif")
                    cur.execute(
                        """
                        SELECT DISTINCT f.grievance_id
                        FROM app.field_work_tasks f
                        JOIN app.grievances g ON g.id = f.grievance_id
                        WHERE f.workflow_state = 'READY_FOR_VERIFICATION'
                          AND g.status NOT IN ('RESOLVED', 'CLOSED')
                        """
                    )
                    ready_verif_task_gids = {r[0] for r in cur.fetchall()}
                    cur.execute("RELEASE SAVEPOINT g2_cc_fw_verif")
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT g2_cc_fw_verif")

        agg_row = conn.execute(
            f"""
            SELECT
                COUNT(*) FILTER (WHERE g.assigned_officer_id = %s)::int AS total_assigned,
                COUNT(*)::int AS total_in_scope,
                COUNT(*) FILTER (
                    WHERE g.status IN ('SUBMITTED', 'TRIAGE_PENDING')
                )::int AS newly_received,
                COUNT(*) FILTER (
                    WHERE g.status IN (
                        'TRIAGE_PENDING',
                        'NEEDS_CLARIFICATION',
                        'RESOLUTION_PENDING_REVIEW'
                    )
                )::int AS pending_review,
                COUNT(*) FILTER (
                    WHERE g.priority = 'HIGH' AND g.status NOT IN ('RESOLVED', 'CLOSED')
                )::int AS high_priority,
                COUNT(*) FILTER (
                    WHERE g.priority = 'CRITICAL' AND g.status NOT IN ('RESOLVED', 'CLOSED')
                )::int AS critical_public_safety,
                COUNT(*) FILTER (WHERE g.status = 'IN_PROGRESS')::int AS in_progress,
                COUNT(*) FILTER (
                    WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                      AND g.sla_due_at IS NOT NULL
                      AND g.sla_due_at < now()
                )::int AS overdue,
                COUNT(*) FILTER (WHERE g.status IN ('RESOLVED', 'CLOSED'))::int AS resolved,
                COUNT(*) FILTER (
                    WHERE g.status = 'RESOLUTION_PENDING_REVIEW'
                )::int AS awaiting_verif,
                COUNT(*) FILTER (
                    WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                      AND g.sla_due_at IS NOT NULL
                      AND g.sla_due_at > now() + interval '24 hours'
                )::int AS sla_on_track,
                COUNT(*) FILTER (
                    WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                      AND g.sla_due_at IS NOT NULL
                      AND g.sla_due_at >= now()
                      AND g.sla_due_at <= now() + interval '24 hours'
                )::int AS sla_due_soon,
                COUNT(*) FILTER (
                    WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                      AND g.priority = 'CRITICAL'
                      AND g.critical_ack_due_at IS NOT NULL
                      AND g.critical_ack_due_at < now()
                      AND g.assigned_officer_id IS NULL
                )::int AS critical_ack_overdue,
                COUNT(*) FILTER (
                    WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                      AND g.sla_due_at IS NULL
                )::int AS no_sla,
                COUNT(*) FILTER (WHERE g.priority = 'CRITICAL')::int AS p_crit_all,
                COUNT(*) FILTER (WHERE g.priority = 'HIGH')::int AS p_high_all,
                COUNT(*) FILTER (WHERE g.priority = 'MEDIUM')::int AS p_med_all,
                COUNT(*) FILTER (
                    WHERE g.priority = 'MEDIUM' AND g.status NOT IN ('RESOLVED', 'CLOSED')
                )::int AS p_med_act,
                COUNT(*) FILTER (WHERE g.priority = 'LOW')::int AS p_low_all,
                COUNT(*) FILTER (
                    WHERE g.priority = 'LOW' AND g.status NOT IN ('RESOLVED', 'CLOSED')
                )::int AS p_low_act,
                COUNT(*) FILTER (
                    WHERE g.priority IS NULL
                       OR g.priority NOT IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')
                )::int AS p_unspec_all,
                COUNT(*) FILTER (
                    WHERE (
                        g.priority IS NULL
                        OR g.priority NOT IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')
                    )
                      AND g.status NOT IN ('RESOLVED', 'CLOSED')
                )::int AS p_unspec_act
            FROM app.grievances g
            WHERE {scope_sql};
            """,
            (actor.user_id, *scope_params),
        ).fetchone()
        assert agg_row is not None

        dept_rows = conn.execute(
            f"""
            SELECT
                g.department_id,
                d.department_name,
                COUNT(*)::int AS total_cnt,
                COUNT(*) FILTER (WHERE g.status NOT IN ('RESOLVED', 'CLOSED'))::int AS active_cnt,
                COUNT(*) FILTER (
                    WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
                      AND g.sla_due_at IS NOT NULL AND g.sla_due_at < now()
                )::int AS overdue_cnt,
                COUNT(*) FILTER (
                    WHERE g.priority IN ('CRITICAL', 'HIGH')
                      AND g.status NOT IN ('RESOLVED', 'CLOSED')
                )::int AS crit_high_cnt,
                COUNT(*) FILTER (
                    WHERE g.assigned_officer_id IS NULL
                      AND g.status NOT IN ('RESOLVED', 'CLOSED')
                )::int AS unassigned_cnt,
                COUNT(*) FILTER (WHERE g.status IN ('RESOLVED', 'CLOSED'))::int AS resolved_cnt
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            WHERE {scope_sql}
            GROUP BY g.department_id, d.department_name
            ORDER BY overdue_cnt DESC, active_cnt DESC, d.department_name ASC;
            """,
            tuple(scope_params),
        ).fetchall()

        # Open escalations count under scope
        escalations_open = 0
        if isinstance(conn, Connection):
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT g2_cc_escs")
                    cur.execute(
                        f"""
                        SELECT COUNT(DISTINCT se.grievance_id)::int
                        FROM app.sla_escalations se
                        JOIN app.grievances g ON g.id = se.grievance_id
                        WHERE {scope_sql}
                          AND se.acknowledged_at IS NULL
                          AND g.status NOT IN ('RESOLVED', 'CLOSED')
                        """,
                        tuple(scope_params),
                    )
                    esc_row = cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT g2_cc_escs")
                escalations_open = int(esc_row[0]) if esc_row else 0
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT g2_cc_escs")

        # Recent activity across scoped grievances (audit + status history)
        act_rows = conn.execute(
            f"""
            SELECT * FROM (
                SELECT
                    h.id AS event_id,
                    g.id AS grievance_id,
                    g.tracking_ref,
                    g.title,
                    'STATUS_CHANGE' AS event_type,
                    h.actor_kind,
                    COALESCE(
                        NULLIF(h.safe_note, ''),
                        h.from_status || ' -> ' || h.to_status
                    ) AS summary,
                    h.created_at AS occurred_at
                FROM app.grievance_status_history h
                JOIN app.grievances g ON g.id = h.grievance_id
                WHERE {scope_sql}
                UNION ALL
                SELECT
                    ae.id AS event_id,
                    g.id AS grievance_id,
                    g.tracking_ref,
                    g.title,
                    ae.action AS event_type,
                    ae.actor_kind,
                    ae.action || ' (' || ae.outcome || ')' AS summary,
                    ae.occurred_at
                FROM app.audit_events ae
                JOIN app.grievances g ON g.id = ae.grievance_id
                WHERE {scope_sql}
                  AND ae.action <> 'grievance.status_transition'
            ) combined
            ORDER BY occurred_at DESC
            LIMIT 12;
            """,
            (*scope_params, *scope_params),
        ).fetchall()

        # Pending actions requiring officer attention
        action_rows = conn.execute(
            f"""
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                d.department_name,
                g.priority,
                g.status,
                g.assigned_officer_id,
                g.sla_due_at
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            WHERE {scope_sql}
              AND g.status NOT IN ('RESOLVED', 'CLOSED')
            ORDER BY
                CASE WHEN g.sla_due_at IS NOT NULL AND g.sla_due_at < now() THEN 0 ELSE 1 END ASC,
                CASE g.priority
                    WHEN 'CRITICAL' THEN 1
                    WHEN 'HIGH' THEN 2
                    WHEN 'MEDIUM' THEN 3
                    ELSE 4
                END ASC,
                g.sla_due_at ASC NULLS LAST,
                g.created_at ASC
            LIMIT 15;
            """,
            tuple(scope_params),
        ).fetchall()

    # Reconcile awaiting verification count including field_work READY_FOR_VERIFICATION
    awaiting_verif_count = max(int(agg_row[9]), len(ready_verif_task_gids))
    sla_tracked = int(agg_row[10]) + int(agg_row[11]) + int(agg_row[7])
    on_track_pct = (
        round((int(agg_row[10]) + int(agg_row[11])) / sla_tracked * 100.0, 1)
        if sla_tracked > 0
        else None
    )

    pending_actions: list[CommandCenterPendingActionItem] = []
    for r in action_rows:
        g_id, ref, title, d_name, prio, st, ass_id, sla_due = r
        aware_due = (
            sla_due
            if (sla_due is None or sla_due.tzinfo is not None)
            else sla_due.replace(tzinfo=UTC)
        )
        hours_delta = (
            round((aware_due - now_utc).total_seconds() / 3600.0, 1) if aware_due else None
        )
        if aware_due is not None and aware_due < now_utc:
            kind, lbl = "OVERDUE_SLA", f"Overdue by {abs(hours_delta or 0):.1f}h"
        elif prio == "CRITICAL":
            kind = "CRITICAL_SAFETY"
            lbl = "Critical priority case requires immediate oversight"
        elif st == "RESOLUTION_PENDING_REVIEW" or g_id in ready_verif_task_gids:
            kind = "AWAITING_VERIFICATION"
            lbl = "Resolution evidence awaiting officer verification"
        elif st in ("TRIAGE_PENDING", "NEEDS_CLARIFICATION"):
            kind, lbl = "PENDING_REVIEW", "Pending triage or citizen clarification review"
        elif ass_id is None:
            kind, lbl = "UNASSIGNED", "Unassigned open case in your department scope"
        elif aware_due is not None and (hours_delta or 999) <= 24.0:
            kind, lbl = "SLA_DUE_SOON", f"SLA due in {max(0.0, hours_delta or 0):.1f}h"
        else:
            continue
        pending_actions.append(
            CommandCenterPendingActionItem(
                action_id=f"{g_id}:{kind}",
                grievance_id=g_id,
                tracking_ref=str(ref),
                title=str(title),
                department_name=str(d_name) if d_name else None,
                priority=str(prio) if prio else None,
                canonical_status=str(st),
                action_kind=kind,  # type: ignore[arg-type]
                action_label=lbl,
                due_at=sla_due,
                hours_delta=hours_delta,
            )
        )

    return OfficerCommandCenterResponse(
        actor_user_id=actor.user_id,
        actor_display_name=actor_display_name,
        primary_role=primary_role,
        selected_department_id=department_id,
        permitted_departments=scopes,
        metrics=CommandCenterMetrics(
            total_assigned=int(agg_row[0]),
            total_in_scope=int(agg_row[1]),
            newly_received=int(agg_row[2]),
            pending_review=int(agg_row[3]),
            high_priority=int(agg_row[4]),
            critical_public_safety=int(agg_row[5]),
            in_progress=int(agg_row[6]),
            overdue=int(agg_row[7]),
            resolved=int(agg_row[8]),
            awaiting_verification=awaiting_verif_count,
        ),
        department_workload=[
            CommandCenterDepartmentWorkloadItem(
                department_id=r[0],
                department_name=str(r[1]),
                total_count=int(r[2]),
                active_count=int(r[3]),
                overdue_count=int(r[4]),
                critical_high_count=int(r[5]),
                unassigned_count=int(r[6]),
                resolved_count=int(r[7]),
            )
            for r in dept_rows
        ],
        sla_overview=CommandCenterSlaOverview(
            on_track=int(agg_row[10]),
            due_soon_24h=int(agg_row[11]),
            overdue=int(agg_row[7]),
            critical_ack_overdue=int(agg_row[12]),
            no_sla=int(agg_row[13]),
            escalations_open=escalations_open,
            on_track_pct=on_track_pct,
        ),
        priority_distribution=[
            CommandCenterPriorityItem(
                priority="CRITICAL", total_count=int(agg_row[14]), active_count=int(agg_row[5])
            ),
            CommandCenterPriorityItem(
                priority="HIGH", total_count=int(agg_row[15]), active_count=int(agg_row[4])
            ),
            CommandCenterPriorityItem(
                priority="MEDIUM", total_count=int(agg_row[16]), active_count=int(agg_row[17])
            ),
            CommandCenterPriorityItem(
                priority="LOW", total_count=int(agg_row[18]), active_count=int(agg_row[19])
            ),
            CommandCenterPriorityItem(
                priority="UNSPECIFIED", total_count=int(agg_row[20]), active_count=int(agg_row[21])
            ),
        ],
        recent_activity=[
            CommandCenterRecentActivityItem(
                event_id=r[0],
                grievance_id=r[1],
                tracking_ref=str(r[2]),
                title=str(r[3]),
                event_type=str(r[4]),
                actor_kind=str(r[5]),
                summary=str(r[6]),
                occurred_at=r[7],
            )
            for r in act_rows
        ],
        pending_actions=pending_actions[:10],
        generated_at=now_utc,
    )


def reject_grievance_invalid(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: RejectGrievanceRequest,
    settings: Settings,
) -> OfficerDecisionResult:
    """Reject an invalid grievance with a mandatory reason and append audit history."""
    from app.features.audit.schemas import AuditEventInput
    from app.features.audit.service import (
        AuditPersistenceError,
        record_audit_event,
        staff_actor_kind,
    )

    reason = payload.reason.strip()
    if len(reason) < 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Mandatory rejection reason of at least 10 characters is required.",
        )

    where_clause, lookup_val = _lookup_grievance_filter(ref_or_id)
    now = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        row = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref, g.department_id, d.department_name, g.jurisdiction_id,
                   g.category_id, g.status, g.version
            FROM app.grievances g
            LEFT JOIN app.departments d ON d.id = g.department_id
            WHERE {where_clause}
            FOR UPDATE OF g;
            """,
            (lookup_val,),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )
        g_id, tracking_ref, dept_id, dept_name, jur_id, cat_id, cur_status, cur_ver = row
        matching = [
            s
            for s in scopes
            if s.department_id == dept_id
            and (s.jurisdiction_id is None or s.jurisdiction_id == jur_id or s.role == "admin")
        ]
        if not matching:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to reject grievances outside your jurisdiction.",
            )
        actor_role = pick_primary_role(matching)
        if str(cur_status) in ("RESOLVED", "CLOSED"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot reject grievance in terminal status ({cur_status}).",
            )
        if payload.expected_version is not None and payload.expected_version != int(cur_ver):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Version conflict: expected {payload.expected_version}, found {cur_ver}.",
            )

        upd = conn.execute(
            """
            UPDATE app.grievances
            SET status = 'CLOSED',
                closed_at = now(),
                updated_at = now()
            WHERE id = %s
            RETURNING version, updated_at;
            """,
            (g_id,),
        ).fetchone()
        new_ver = int(upd[0]) if upd else int(cur_ver) + 1
        updated_at = upd[1] if upd else now

        conn.execute(
            """
            INSERT INTO app.grievance_status_history (
                grievance_id, from_status, to_status, changed_by_user_id,
                actor_kind, reason_code, safe_note
            )
            VALUES (%s, %s, 'CLOSED', %s, %s, 'REJECTED_INVALID', %s);
            """,
            (g_id, cur_status, actor.user_id, actor_role, reason),
        )

        try:
            audit_id = record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=g_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="grievance.rejected_invalid",
                    target_table="app.grievances",
                    target_id=str(g_id),
                    safe_metadata={
                        "from_status": str(cur_status),
                        "to_status": "CLOSED",
                        "reason": reason,
                    },
                ),
            )
        except AuditPersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

    from app.features.communications.live_local_dispatch import (
        schedule_citizen_lifecycle_notification,
    )

    schedule_citizen_lifecycle_notification(
        settings,
        grievance_id=g_id,
        status_label="CLOSED",
        event_type="grievance.status_changed",
        note=f"Grievance closed after review: {reason}",
        dedupe_key=f"cit:rejected:{g_id}:v{new_ver}",
    )

    return OfficerDecisionResult(
        grievance_id=g_id,
        tracking_ref=str(tracking_ref),
        action="REJECTED_INVALID",
        canonical_status="CLOSED",
        status_label=status_to_label("CLOSED"),
        department_id=dept_id,
        department_name=str(dept_name) if dept_name else None,
        category_id=str(cat_id),
        version=new_ver,
        audit_event_id=audit_id,
        updated_at=updated_at,
    )


def forward_grievance_department(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: ForwardDepartmentRequest,
    settings: Settings,
) -> OfficerDecisionResult:
    """Forward a grievance to another department cleanly via routing RPC & audit trail."""
    from psycopg import errors as pg_errors

    from app.features.audit.schemas import AuditEventInput
    from app.features.audit.service import (
        AuditPersistenceError,
        record_audit_event,
        staff_actor_kind,
    )

    reason = payload.reason.strip()
    if len(reason) < 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Forwarding reason of at least 5 characters is required.",
        )

    where_clause, lookup_val = _lookup_grievance_filter(ref_or_id)
    now = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        row = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref, g.department_id, g.jurisdiction_id, g.category_id,
                   g.priority, g.status, g.version
            FROM app.grievances g
            WHERE {where_clause};
            """,
            (lookup_val,),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )
        (
            g_id,
            tracking_ref,
            from_dept_id,
            cur_jur_id,
            cur_cat_id,
            cur_prio,
            cur_status,
            cur_ver,
        ) = row
        matching = [
            s
            for s in scopes
            if s.department_id == from_dept_id
            and (s.jurisdiction_id is None or s.jurisdiction_id == cur_jur_id or s.role == "admin")
        ]
        if not matching:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to forward grievances outside your jurisdiction.",
            )
        actor_role = pick_primary_role(matching)
        if str(cur_status) in ("RESOLVED", "CLOSED"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot forward terminal grievance ({cur_status}).",
            )
        if payload.expected_version is not None and payload.expected_version != int(cur_ver):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Version conflict: expected {payload.expected_version}, found {cur_ver}.",
            )

        target_dept = conn.execute(
            """
            SELECT id, department_name, default_intake_category_id, is_active
            FROM app.departments
            WHERE id = %s;
            """,
            (payload.target_department_id,),
        ).fetchone()
        if target_dept is None or not bool(target_dept[3]):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target department not found or inactive.",
            )
        target_dept_id, target_dept_name, default_cat_id, _ = target_dept

        resolved_cat_id = payload.target_category_id or default_cat_id
        if not resolved_cat_id:
            cat_row = conn.execute(
                """
                SELECT category_id
                FROM app.category_master
                WHERE responsible_department_id = %s
                ORDER BY category_id ASC
                LIMIT 1;
                """,
                (target_dept_id,),
            ).fetchone()
            resolved_cat_id = str(cat_row[0]) if cat_row else str(cur_cat_id)

        target_jur = payload.target_jurisdiction_id or cur_jur_id
        try:
            res_row = conn.execute(
                """
                SELECT grievance_id, tracking_ref, category_id, department_id,
                       jurisdiction_id, priority, status, version
                FROM app.apply_grievance_routing_review(
                    %s, 'correct', %s, %s, %s, %s, %s
                );
                """,
                (
                    str(g_id),
                    resolved_cat_id,
                    target_jur,
                    cur_prio,
                    reason,
                    payload.expected_version,
                ),
            ).fetchone()
        except (pg_errors.InsufficientPrivilege, pg_errors.RaiseException) as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        assert res_row is not None
        new_status = str(res_row[6])
        new_ver = int(res_row[7])

        try:
            audit_id = record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=g_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="grievance.forwarded_department",
                    target_table="app.grievances",
                    target_id=str(g_id),
                    safe_metadata={
                        "from_department_id": str(from_dept_id),
                        "to_department_id": str(target_dept_id),
                        "to_department_name": str(target_dept_name),
                        "target_category_id": resolved_cat_id,
                        "reason": reason,
                    },
                ),
            )
        except AuditPersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

    from app.features.communications.live_local_dispatch import (
        schedule_citizen_lifecycle_notification,
    )
    from app.features.contractor_automation.service import (
        notify_citizen_grievance_forwarded_best_effort,
    )

    notify_citizen_grievance_forwarded_best_effort(
        grievance_id=g_id,
        tracking_ref=str(tracking_ref),
        department_name=str(target_dept_name),
        settings=settings,
    )
    schedule_citizen_lifecycle_notification(
        settings,
        grievance_id=g_id,
        status_label=new_status,
        event_type="grievance.status_changed",
        note=f"Transferred to {target_dept_name}.",
        dedupe_key=f"cit:forwarded:{g_id}:v{new_ver}",
    )

    return OfficerDecisionResult(
        grievance_id=g_id,
        tracking_ref=str(tracking_ref),
        action="FORWARDED_DEPARTMENT",
        canonical_status=new_status,
        status_label=status_to_label(new_status),
        department_id=target_dept_id,
        department_name=str(target_dept_name),
        category_id=resolved_cat_id,
        version=new_ver,
        audit_event_id=audit_id,
        updated_at=now,
    )


def _authorize_officer_grievance(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> tuple[uuid.UUID, str, str, StaffRole]:
    """Verify active staff role + grievance visibility under RLS and return safe metadata."""
    where_clause, lookup_val = _lookup_grievance_filter(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        role = pick_primary_role(scopes)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT g.id, g.title, g.public_summary
                FROM app.grievances g
                WHERE {where_clause}
                """,
                (lookup_val,),
            )
            row = cur.fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grievance not found or outside your departmental scope.",
        )
    return row[0], str(row[1] or ""), str(row[2] or ""), role


def list_officer_grievance_attachments(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> list[GrievanceAttachmentItem]:
    """List non-redacted attachments for a grievance accessible to the active staff member."""
    grievance_id, _, _, _ = _authorize_officer_grievance(actor, ref_or_id, settings)
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        rows = conn.execute(
            """
            SELECT
                id,
                grievance_id,
                original_filename,
                verified_mime_type,
                file_size_bytes,
                sha256,
                scan_status,
                visibility,
                declared_mime_type,
                created_at
            FROM app.grievance_attachments
            WHERE grievance_id = %s
              AND deleted_at IS NULL
              AND visibility <> 'PRIVATE_REDACTED'
            ORDER BY created_at ASC;
            """,
            (grievance_id,),
        ).fetchall()
    return [_row_to_attachment_item(r) for r in rows]


def analyse_officer_grievance_attachment(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    attachment_id: uuid.UUID,
    settings: Settings,
) -> EvidenceAnalysisResult:
    """Download stored evidence server-side and run staff-only multimodal vision analysis."""
    grievance_id, title, summary, primary_role = _authorize_officer_grievance(
        actor, ref_or_id, settings
    )
    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        row = conn.execute(
            """
            SELECT
                id,
                original_filename,
                COALESCE(verified_mime_type, declared_mime_type),
                file_size_bytes,
                storage_bucket,
                storage_object_key,
                visibility
            FROM app.grievance_attachments
            WHERE id = %s
              AND grievance_id = %s
              AND deleted_at IS NULL;
            """,
            (attachment_id, grievance_id),
        ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence attachment not found for this grievance.",
        )
    if str(row[6] or "") == "PRIVATE_REDACTED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Redacted evidence cannot be inspected via AI.",
        )

    raw_bytes = download_storage_object_server_side(
        settings=settings,
        bucket=str(row[4]),
        object_key=str(row[5]),
    )
    actor_scope = ActorScope.ADMIN if primary_role == "admin" else ActorScope.OFFICER
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=actor_scope,
    )
    citizen_context = f"{title}\n{summary}".strip()
    return inspect_stored_grievance_attachment(
        orchestrator=orchestrator,
        context=context,
        attachment_id=str(row[0]),
        mime_type=str(row[2] or "application/octet-stream"),
        filename=str(row[1] or "evidence"),
        file_size_bytes=int(row[3]) if row[3] is not None else None,
        citizen_description=citizen_context,
        raw_bytes=raw_bytes,
    )
