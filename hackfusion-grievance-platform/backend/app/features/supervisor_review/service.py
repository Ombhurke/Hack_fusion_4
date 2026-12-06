"""Service layer for O14 Supervisor Review Queue & Decision Controls."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import (
    AuditPersistenceError,
    record_audit_event,
    staff_actor_kind,
)
from app.features.supervisor_review.schemas import (
    DisputeQueueFilterMode,
    ReviewQueueFilterMode,
    SupervisorDecisionKind,
    SupervisorDecisionRequest,
    SupervisorDecisionResponse,
    SupervisorDisputeDecisionRequest,
    SupervisorDisputeDecisionResponse,
    SupervisorDisputeQueueItem,
    SupervisorDisputeQueueResponse,
    SupervisorReviewQueueItem,
    SupervisorReviewQueueResponse,
)
from app.schemas.citizen import status_to_label

_DECISION_TARGET_MAP: dict[SupervisorDecisionKind, tuple[str, tuple[str, ...]]] = {
    "APPROVE_RESOLUTION": ("RESOLVED", ("RESOLUTION_PENDING_REVIEW", "IN_PROGRESS", "REOPENED")),
    "RETURN_TO_OFFICER": ("IN_PROGRESS", ("RESOLUTION_PENDING_REVIEW", "RESOLVED")),
    "CLOSE_CASE": ("CLOSED", ("RESOLUTION_PENDING_REVIEW", "RESOLVED")),
}


def _require_supervisor_role(conn: Connection[Any], user_id: uuid.UUID) -> str:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT role
            FROM app.staff_assignments
            WHERE user_id = %s
              AND is_active = true
              AND role IN ('supervisor', 'admin')
            """,
            (user_id,),
        )
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active supervisor or admin assignment required.",
        )
    roles = [str(row[0]) for row in rows]
    return "admin" if "admin" in roles else "supervisor"


def list_supervisor_review_queue(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    filter_mode: ReviewQueueFilterMode = "pending_review",
    limit: int = 25,
    offset: int = 0,
) -> SupervisorReviewQueueResponse:
    """List non-sensitive grievances needing supervisor review."""
    clauses: list[str] = ["g.is_sensitive = false"]
    if filter_mode == "pending_review":
        clauses.append("g.status = 'RESOLUTION_PENDING_REVIEW'")
    elif filter_mode == "reopened":
        clauses.append("g.status = 'REOPENED'")
    elif filter_mode == "escalated":
        clauses.append(
            "g.status NOT IN ('RESOLVED', 'CLOSED') "
            "AND g.sla_due_at IS NOT NULL AND g.sla_due_at < now()"
        )
    else:
        clauses.append(
            "(g.status IN ('RESOLUTION_PENDING_REVIEW', 'REOPENED') "
            "OR (g.status NOT IN ('RESOLVED', 'CLOSED') "
            "AND g.sla_due_at IS NOT NULL AND g.sla_due_at < now()))"
        )

    where_sql = " AND ".join(clauses)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_supervisor_role(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COUNT(*) FROM app.grievances g WHERE {where_sql}",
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
                    g.version,
                    g.department_id,
                    d.department_name,
                    j.name,
                    g.assigned_officer_id,
                    g.sla_due_at,
                    g.updated_at
                FROM app.grievances g
                LEFT JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE {where_sql}
                ORDER BY g.sla_due_at ASC NULLS LAST, g.updated_at DESC
                LIMIT %s OFFSET %s
                """,
                (limit, offset),
            )
            rows = cur.fetchall()

    items = [
        SupervisorReviewQueueItem(
            id=row[0],
            tracking_ref=row[1],
            title=row[2],
            canonical_status=row[3],
            status_label=status_to_label(row[3]),
            priority=row[4],
            version=int(row[5]),
            department_id=row[6],
            department_name=row[7],
            taluka_name=row[8],
            assigned_officer_id=row[9],
            sla_due_at=row[10],
            updated_at=row[11],
        )
        for row in rows
    ]
    return SupervisorReviewQueueResponse(filter_mode=filter_mode, total=total, items=items)


def apply_supervisor_decision(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: SupervisorDecisionRequest,
    settings: Settings,
) -> SupervisorDecisionResponse:
    """Commit a supervisor review decision with status history and audit trail."""
    cleaned = ref_or_id.strip()
    try:
        where_sql, lookup_val = "g.id = %s", uuid.UUID(cleaned)
    except ValueError:
        where_sql, lookup_val = "UPPER(g.tracking_ref) = UPPER(%s)", cleaned

    now = datetime.now(UTC)
    target_status, valid_sources = _DECISION_TARGET_MAP[payload.decision]

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        actor_role = _require_supervisor_role(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT g.id, g.tracking_ref, g.status, g.version, g.resolved_at, g.closed_at
                FROM app.grievances g
                WHERE {where_sql}
                  AND g.is_sensitive = false
                FOR UPDATE
                """,
                (lookup_val,),
            )
            row = cur.fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Reviewable grievance not found or outside supervisor scope.",
            )

        grievance_id = row[0]
        tracking_ref = str(row[1])
        from_status = str(row[2])
        current_version = int(row[3])
        resolved_at = row[4]
        closed_at = row[5]

        if payload.expected_version is not None and payload.expected_version != current_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Version conflict: expected {payload.expected_version}, "
                    f"current is {current_version}."
                ),
            )

        if from_status not in valid_sources:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(f"Decision {payload.decision} cannot be applied to status {from_status}."),
            )

        next_resolved_at = now if target_status == "RESOLVED" else resolved_at
        next_closed_at = now if target_status == "CLOSED" else closed_at

        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE app.grievances
                    SET status = %s,
                        resolved_at = %s,
                        closed_at = %s,
                        updated_at = %s
                    WHERE id = %s
                    RETURNING updated_at
                    """,
                    (target_status, next_resolved_at, next_closed_at, now, grievance_id),
                )
                upd_row = cur.fetchone()
                updated_at = upd_row[0] if upd_row else now

                cur.execute(
                    """
                    INSERT INTO app.grievance_status_history (
                        grievance_id,
                        from_status,
                        to_status,
                        changed_by_user_id,
                        actor_kind,
                        reason_code,
                        safe_note
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        grievance_id,
                        from_status,
                        target_status,
                        actor.user_id,
                        "supervisor",
                        payload.decision,
                        payload.decision_note,
                    ),
                )
                hist_row = cur.fetchone()
                history_id = hist_row[0] if hist_row else uuid.uuid4()

            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="supervisor.review_decision",
                    target_table="app.grievances",
                    target_id=str(grievance_id),
                    safe_metadata={
                        "decision": payload.decision,
                        "from_status": from_status,
                        "to_status": target_status,
                    },
                ),
                allow_unprovisioned_fallback=False,
            )
        except (errors.InsufficientPrivilege, AuditPersistenceError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Database migration O14_supervisor_decisions.sql is required "
                    "for supervisor updates."
                ),
            ) from exc

    return SupervisorDecisionResponse(
        grievance_id=grievance_id,
        tracking_ref=tracking_ref,
        decision=payload.decision,
        from_status=from_status,
        to_status=target_status,
        status_label=status_to_label(target_status),
        status_history_id=history_id,
        resolved_at=next_resolved_at,
        closed_at=next_closed_at,
        updated_at=updated_at,
    )


def _require_supervisor_scope(
    conn: Connection[Any],
    user_id: uuid.UUID,
    *,
    department_id: uuid.UUID | None = None,
) -> str:
    with conn.cursor() as cur:
        if department_id is None:
            return _require_supervisor_role(conn, user_id)
        cur.execute(
            """
            SELECT role
            FROM app.staff_assignments
            WHERE user_id = %s
              AND is_active = true
              AND (department_id = %s OR role = 'admin')
              AND role IN ('supervisor', 'admin')
            """,
            (user_id, department_id),
        )
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active supervisor or admin assignment in this department is required.",
        )
    roles = [str(row[0]) for row in rows]
    return "admin" if "admin" in roles else "supervisor"


def list_supervisor_disputes(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    filter_mode: DisputeQueueFilterMode = "pending",
    limit: int = 25,
    offset: int = 0,
) -> SupervisorDisputeQueueResponse:
    """List citizen disputes within supervisor scope (C9/O14)."""
    clauses: list[str] = ["g.is_sensitive = false"]
    if filter_mode == "pending":
        clauses.append("gd.review_status IN ('PENDING', 'UNDER_REVIEW')")
    elif filter_mode == "reviewed":
        clauses.append("gd.review_status IN ('ACCEPTED_REOPENED', 'REJECTED')")
    where_sql = " AND ".join(clauses)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_supervisor_role(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*)
                FROM app.grievance_disputes gd
                JOIN app.grievances g ON g.id = gd.grievance_id
                WHERE {where_sql}
                  AND EXISTS (
                      SELECT 1
                      FROM app.staff_assignments sa
                      WHERE sa.user_id = %s
                        AND sa.is_active = true
                        AND sa.role IN ('supervisor', 'admin')
                        AND (sa.role = 'admin' OR sa.department_id = g.department_id)
                  )
                """,
                (actor.user_id,),
            )
            total = int((cur.fetchone() or (0,))[0] or 0)

            cur.execute(
                f"""
                SELECT
                    gd.id,
                    gd.grievance_id,
                    g.tracking_ref,
                    g.title,
                    g.status,
                    gd.grievance_status_at_dispute,
                    gd.dispute_reason,
                    gd.supporting_explanation,
                    gd.review_status,
                    g.department_id,
                    d.department_name,
                    j.name,
                    gd.review_decision_note,
                    gd.related_status_history_id,
                    gd.reviewed_at,
                    gd.created_at
                FROM app.grievance_disputes gd
                JOIN app.grievances g ON g.id = gd.grievance_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE {where_sql}
                  AND EXISTS (
                      SELECT 1
                      FROM app.staff_assignments sa
                      WHERE sa.user_id = %s
                        AND sa.is_active = true
                        AND sa.role IN ('supervisor', 'admin')
                        AND (sa.role = 'admin' OR sa.department_id = g.department_id)
                  )
                ORDER BY gd.created_at DESC
                LIMIT %s OFFSET %s
                """,
                (actor.user_id, limit, offset),
            )
            rows = cur.fetchall()

    items = [
        SupervisorDisputeQueueItem(
            dispute_id=row[0],
            grievance_id=row[1],
            tracking_ref=str(row[2]),
            title=str(row[3]),
            grievance_status=str(row[4]),
            grievance_status_at_dispute=str(row[5]),
            dispute_reason=str(row[6]),
            supporting_explanation=row[7],
            review_status=str(row[8]),
            department_id=row[9],
            department_name=row[10],
            taluka_name=row[11],
            review_decision_note=row[12],
            related_status_history_id=row[13],
            reviewed_at=row[14],
            created_at=row[15],
        )
        for row in rows
    ]
    return SupervisorDisputeQueueResponse(filter_mode=filter_mode, total=total, items=items)


def apply_supervisor_dispute_decision(
    actor: AuthenticatedCitizen,
    dispute_id: uuid.UUID,
    payload: SupervisorDisputeDecisionRequest,
    settings: Settings,
) -> SupervisorDisputeDecisionResponse:
    """Atomically accept/reopen or reject a pending citizen resolution dispute."""
    now = datetime.now(UTC)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_supervisor_role(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    gd.id,
                    gd.grievance_id,
                    gd.review_status,
                    gd.dispute_reason,
                    g.tracking_ref,
                    g.status,
                    g.version,
                    g.department_id,
                    g.updated_at
                FROM app.grievance_disputes gd
                JOIN app.grievances g ON g.id = gd.grievance_id
                WHERE gd.id = %s
                  AND g.is_sensitive = false
                FOR UPDATE
                """,
                (dispute_id,),
            )
            row = cur.fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Reviewable dispute not found or outside supervisor scope.",
            )

        grievance_id = row[1]
        current_review_status = str(row[2])
        tracking_ref = str(row[4])
        from_status = str(row[5])
        current_version = int(row[6])
        department_id = row[7]
        current_updated_at = row[8] or now

        actor_role = _require_supervisor_scope(conn, actor.user_id, department_id=department_id)

        if payload.expected_version is not None and payload.expected_version != current_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Version conflict: expected {payload.expected_version}, "
                    f"current is {current_version}."
                ),
            )

        if current_review_status not in {"PENDING", "UNDER_REVIEW"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Dispute already resolved with status {current_review_status}.",
            )

        history_id: uuid.UUID | None = None
        next_status = from_status
        next_review_status = "REJECTED"
        next_updated_at = current_updated_at

        try:
            if payload.decision == "ACCEPT_REOPEN":
                if from_status not in {"RESOLVED", "CLOSED"}:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            f"Only RESOLVED or CLOSED grievances can be reopened from dispute "
                            f"(current: {from_status})."
                        ),
                    )
                next_status = "REOPENED"
                next_review_status = "ACCEPTED_REOPENED"
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE app.grievances
                        SET status = 'REOPENED',
                            closed_at = NULL,
                            updated_at = %s
                        WHERE id = %s
                        RETURNING updated_at
                        """,
                        (now, grievance_id),
                    )
                    upd_row = cur.fetchone()
                    next_updated_at = upd_row[0] if upd_row else now

                    cur.execute(
                        """
                        INSERT INTO app.grievance_status_history (
                            grievance_id,
                            from_status,
                            to_status,
                            changed_by_user_id,
                            actor_kind,
                            reason_code,
                            safe_note
                        )
                        VALUES (%s, %s, 'REOPENED', %s, %s, 'DISPUTE_ACCEPTED', %s)
                        RETURNING id
                        """,
                        (
                            grievance_id,
                            from_status,
                            actor.user_id,
                            staff_actor_kind(actor_role),
                            payload.decision_note,
                        ),
                    )
                    hist_row = cur.fetchone()
                    history_id = hist_row[0] if hist_row else uuid.uuid4()

            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE app.grievance_disputes
                    SET review_status = %s,
                        reviewed_by_user_id = %s,
                        reviewed_at = %s,
                        review_decision_note = %s,
                        related_status_history_id = %s
                    WHERE id = %s
                    """,
                    (
                        next_review_status,
                        actor.user_id,
                        now,
                        payload.decision_note,
                        history_id,
                        dispute_id,
                    ),
                )

            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="supervisor.dispute_decision",
                    target_table="app.grievance_disputes",
                    target_id=str(dispute_id),
                    safe_metadata={
                        "decision": payload.decision,
                        "review_status": next_review_status,
                        "from_status": from_status,
                        "to_status": next_status,
                    },
                ),
                allow_unprovisioned_fallback=False,
            )
        except (errors.InsufficientPrivilege, AuditPersistenceError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=("Database permissions for dispute review decisions are required."),
            ) from exc

    return SupervisorDisputeDecisionResponse(
        dispute_id=dispute_id,
        grievance_id=grievance_id,
        tracking_ref=tracking_ref,
        decision=payload.decision,
        review_status=next_review_status,
        from_status=from_status,
        to_status=next_status,
        status_label=status_to_label(next_status),
        status_history_id=history_id,
        reviewed_at=now,
        updated_at=next_updated_at,
    )
