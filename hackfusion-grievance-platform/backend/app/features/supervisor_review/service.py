"""Service layer for O14 Supervisor Review Queue & Decision Controls."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.supervisor_review.schemas import (
    ReviewQueueFilterMode,
    SupervisorDecisionKind,
    SupervisorDecisionRequest,
    SupervisorDecisionResponse,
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

                cur.execute(
                    """
                    INSERT INTO app.audit_events (
                        actor_user_id,
                        actor_role,
                        action,
                        target_table,
                        target_id,
                        metadata
                    )
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        actor.user_id,
                        actor_role,
                        "supervisor.review_decision",
                        "app.grievances",
                        str(grievance_id),
                        json.dumps(
                            {
                                "decision": payload.decision,
                                "from_status": from_status,
                                "to_status": target_status,
                            }
                        ),
                    ),
                )
        except errors.InsufficientPrivilege as exc:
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
