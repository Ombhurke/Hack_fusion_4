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
    OfficerAssignedCasesResponse,
    OfficerCaseSummary,
    OfficerContextResponse,
    OfficerGrievanceDetailResponse,
    OfficerPrivateDetailsProjection,
    StaffRole,
    StaffScopeItem,
)
from app.schemas.citizen import GrievanceAttachmentItem, status_to_label
from app.services.evidence_service import (
    _row_to_attachment_item,
    download_storage_object_server_side,
)

_ROLE_PRIORITY: dict[str, int] = {
    "admin": 3,
    "supervisor": 2,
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
                      AND sa.role IN ('officer', 'supervisor', 'admin')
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
                      AND sa.role IN ('officer', 'supervisor', 'admin')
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
                  AND sa.role IN ('officer', 'supervisor', 'admin')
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
                else "Active officer or supervisor assignment required."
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
                            policy_outcome = "REQUIRES_SUPERVISOR_REVIEW"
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
                policy_outcome = "REQUIRES_SUPERVISOR_REVIEW"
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
    actor_scope = (
        ActorScope.SUPERVISOR if primary_role in {"supervisor", "admin"} else ActorScope.OFFICER
    )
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
