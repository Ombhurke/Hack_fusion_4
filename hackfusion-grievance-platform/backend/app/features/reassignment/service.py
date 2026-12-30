"""Service layer for O11 Reassignment History & Reason Capture."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.assignments.service import (
    _assert_receipt_matches_ref,
    _is_expired,
    _is_strict_db,
    _lookup_receipt,
    _store_receipt,
    validate_target_officer_in_tx,
)
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import (
    AuditPersistenceError,
    record_audit_event,
    staff_actor_kind,
)
from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx
from app.features.notifications.service import emit_operational_notification_in_tx
from app.features.reassignment.schemas import (
    ReassignGrievanceRequest,
    ReassignGrievanceResponse,
    ReassignmentHistoryResponse,
    ReassignmentTimelineItem,
)

_ROLE_PRIORITY: dict[str, int] = {"admin": 2, "officer": 1}


def _resolve_actor_role(
    conn: Connection[Any],
    user_id: uuid.UUID,
    *,
    department_id: uuid.UUID | None = None,
    jurisdiction_id: uuid.UUID | None = None,
) -> str:
    now = datetime.now(UTC)
    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT o11_role_exp")
                cur.execute(
                    """
                    SELECT role, department_id, jurisdiction_id, expires_at
                    FROM app.staff_assignments
                    WHERE user_id = %s
                      AND is_active = true
                      AND role IN ('officer', 'admin')
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT o11_role_exp")
        except errors.UndefinedColumn:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o11_role_exp")
                cur.execute(
                    """
                    SELECT role, department_id, jurisdiction_id
                    FROM app.staff_assignments
                    WHERE user_id = %s
                      AND is_active = true
                      AND role IN ('officer', 'admin')
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
    else:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT role
                FROM app.staff_assignments
                WHERE user_id = %s
                  AND is_active = true
                  AND role IN ('officer', 'admin')
                """,
                (user_id,),
            )
            rows = cur.fetchall()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active officer or admin role required.",
        )
    valid: list[tuple[str, uuid.UUID | None, uuid.UUID | None]] = []
    saw_expired = False
    for row in rows:
        role = str(row[0])
        if len(row) >= 4:
            dept = row[1] if isinstance(row[1], uuid.UUID) else None
            jur = row[2] if isinstance(row[2], uuid.UUID) else None
            exp = row[3] if isinstance(row[3], datetime) else None
        elif len(row) == 3:
            dept = row[1] if isinstance(row[1], uuid.UUID) else None
            jur = row[2] if isinstance(row[2], uuid.UUID) else None
            exp = None
        else:
            dept = None
            jur = None
            exp = row[1] if len(row) > 1 and isinstance(row[1], datetime) else None
        if _is_expired(exp, now):
            saw_expired = True
            continue
        valid.append((role, dept, jur))
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Staff role assignment has expired."
                if saw_expired
                else "Active officer or admin role required."
            ),
        )
    if any(r[0] == "admin" for r in valid):
        return "admin"
    has_scope_meta = any(r[1] is not None for r in valid)
    if department_id is not None and has_scope_meta:
        scoped = [
            r
            for r in valid
            if r[1] == department_id
            and (r[2] is None or jurisdiction_id is None or r[2] == jurisdiction_id)
        ]
        if not scoped:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No active staff assignment covers this department/jurisdiction.",
            )
        return max((r[0] for r in scoped), key=lambda role: _ROLE_PRIORITY.get(role, 0))
    return max((r[0] for r in valid), key=lambda role: _ROLE_PRIORITY.get(role, 0))


def _lookup_where(ref_or_id: str) -> tuple[str, Any]:
    cleaned = ref_or_id.strip()
    try:
        return "g.id = %s", uuid.UUID(cleaned)
    except ValueError:
        return "UPPER(g.tracking_ref) = UPPER(%s)", cleaned


def reassign_grievance(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: ReassignGrievanceRequest,
    settings: Settings,
) -> ReassignGrievanceResponse:
    """Transfer grievance ownership to a new officer with mandatory reason logging."""
    where_sql, lookup_val = _lookup_where(ref_or_id)
    now = datetime.now(UTC)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        strict_db = _is_strict_db(conn)
        actor_role = _resolve_actor_role(conn, actor.user_id)
        if payload.idempotency_key:
            prior = _lookup_receipt(conn, payload.idempotency_key)
            if prior is not None:
                _assert_receipt_matches_ref(prior, ref_or_id)
                prior["replayed"] = True
                return ReassignGrievanceResponse.model_validate(prior)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.department_id,
                    g.jurisdiction_id,
                    g.assigned_officer_id,
                    g.status,
                    g.version
                FROM app.grievances g
                WHERE {where_sql}
                FOR UPDATE
                """,
                (lookup_val,),
            )
            row = cur.fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )

        grievance_id = row[0]
        tracking_ref = str(row[1])
        department_id = row[2]
        jurisdiction_id = payload.jurisdiction_id or row[3]
        previous_officer_id = row[4]
        current_status = str(row[5])
        current_version = int(row[6])
        if strict_db:
            actor_role = _resolve_actor_role(
                conn,
                actor.user_id,
                department_id=department_id,
                jurisdiction_id=jurisdiction_id,
            )

        if payload.expected_version is not None and payload.expected_version != current_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Version conflict: expected {payload.expected_version}, "
                    f"current is {current_version}."
                ),
            )

        if current_status == "CLOSED":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Closed grievances cannot be reassigned.",
            )

        if previous_officer_id == payload.new_officer_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Grievance is already assigned to this officer.",
            )

        if strict_db:
            eligibility = validate_target_officer_in_tx(
                conn,
                target_user_id=payload.new_officer_id,
                department_id=department_id,
                jurisdiction_id=jurisdiction_id,
                reference_now=now,
            )
            if not eligibility.eligible:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"{eligibility.reason_code}: {eligibility.reason}",
                )

        next_status = (
            "ASSIGNED"
            if current_status in {"SUBMITTED", "TRIAGE_PENDING", "NEEDS_CLARIFICATION"}
            else current_status
        )
        stored_reason = f"REASSIGNED: {payload.reassignment_reason}"[:240]

        try:
            if strict_db and next_status != current_status:
                with conn.cursor() as cur:
                    # Preserve original sla_due_at and critical_ack_due_at; update status via O3.
                    # Capture locked post-update version after trigger bump (client check passed above).
                    cur.execute(
                        """
                        UPDATE app.grievances
                        SET assigned_officer_id = %s,
                            updated_at = %s
                        WHERE id = %s
                        RETURNING version
                        """,
                        (payload.new_officer_id, now, grievance_id),
                    )
                    post_upd_row = cur.fetchone()
                    post_update_version = (
                        int(post_upd_row[0])
                        if (post_upd_row and post_upd_row[0] is not None)
                        else current_version
                    )
                    cur.execute(
                        """
                        UPDATE app.grievance_assignments
                        SET effective_to = %s
                        WHERE grievance_id = %s
                          AND effective_to IS NULL
                        """,
                        (now, grievance_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO app.grievance_assignments (
                            grievance_id,
                            department_id,
                            jurisdiction_id,
                            assigned_officer_id,
                            assigned_by_user_id,
                            assignment_reason,
                            effective_from
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (
                            grievance_id,
                            department_id,
                            jurisdiction_id,
                            payload.new_officer_id,
                            actor.user_id,
                            stored_reason,
                            now,
                        ),
                    )
                    inserted = cur.fetchone()
                    assignment_id = inserted[0] if inserted else uuid.uuid4()

                from app.features.status_transitions.schemas import TransitionRequest
                from app.features.status_transitions.service import apply_status_transition_in_tx

                apply_status_transition_in_tx(
                    conn,
                    grievance_lookup_sql="g.id = %s",
                    grievance_lookup_val=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_role=actor_role,
                    actor_kind=staff_actor_kind(actor_role),
                    payload=TransitionRequest(
                        to_status=next_status,  # type: ignore[arg-type]
                        reason_code="REASSIGNED",
                        safe_note=payload.reassignment_reason,
                        expected_version=post_update_version,
                    ),
                    settings=settings,
                )
            else:
                with conn.cursor() as cur:
                    # Preserve original sla_due_at and critical_ack_due_at on transfer.
                    cur.execute(
                        """
                        UPDATE app.grievances
                        SET assigned_officer_id = %s,
                            status = %s,
                            updated_at = %s
                        WHERE id = %s
                        """,
                        (payload.new_officer_id, next_status, now, grievance_id),
                    )

                    if strict_db:
                        cur.execute(
                            """
                            UPDATE app.grievance_assignments
                            SET effective_to = %s
                            WHERE grievance_id = %s
                              AND effective_to IS NULL
                            """,
                            (now, grievance_id),
                        )
                    else:
                        cur.execute("SAVEPOINT o11_close_prior_assign")
                        try:
                            cur.execute(
                                """
                                UPDATE app.grievance_assignments
                                SET effective_to = %s
                                WHERE grievance_id = %s
                                  AND effective_to IS NULL
                                """,
                                (now, grievance_id),
                            )
                            cur.execute("RELEASE SAVEPOINT o11_close_prior_assign")
                        except errors.InsufficientPrivilege:
                            cur.execute("ROLLBACK TO SAVEPOINT o11_close_prior_assign")

                    cur.execute(
                        """
                        INSERT INTO app.grievance_assignments (
                            grievance_id,
                            department_id,
                            jurisdiction_id,
                            assigned_officer_id,
                            assigned_by_user_id,
                            assignment_reason,
                            effective_from
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (
                            grievance_id,
                            department_id,
                            jurisdiction_id,
                            payload.new_officer_id,
                            actor.user_id,
                            stored_reason,
                            now,
                        ),
                    )
                    inserted = cur.fetchone()
                    assignment_id = inserted[0] if inserted else uuid.uuid4()

            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="grievance.reassigned",
                    target_table="app.grievance_assignments",
                    target_id=str(assignment_id),
                    safe_metadata={
                        "previous_officer_id": (
                            str(previous_officer_id) if previous_officer_id else None
                        ),
                        "new_officer_id": str(payload.new_officer_id),
                        "reassignment_reason": payload.reassignment_reason,
                        "sla_due_at_preserved": True,
                    },
                ),
                allow_unprovisioned_fallback=False,
            )
            if strict_db:
                notif_key = (
                    payload.idempotency_key
                    or f"reassign:{grievance_id}:{payload.new_officer_id}:{assignment_id}"
                )
                emit_operational_notification_in_tx(
                    conn,
                    recipient_user_id=payload.new_officer_id,
                    grievance_id=grievance_id,
                    notification_type="CASE_REASSIGNED",
                    template_key="ops.case.reassigned",
                    safe_message=f"Case {tracking_ref} reassigned to your queue (SLA preserved).",
                    idempotency_key=notif_key,
                )
                try_emit_domain_event_in_tx(
                    conn,
                    aggregate_type="grievance",
                    aggregate_id=grievance_id,
                    event_type="grievance.reassigned",
                    correlation_id=uuid.uuid5(
                        uuid.NAMESPACE_URL, f"loksuno-reassign:{assignment_id}"
                    ),
                    actor_kind=staff_actor_kind(actor_role),
                    actor_id=str(actor.user_id),
                    idempotency_key=f"grievance.reassigned:{grievance_id}:{assignment_id}",
                    safe_payload={
                        "grievance_id": str(grievance_id),
                        "assignment_id": str(assignment_id),
                        "tracking_ref": tracking_ref,
                        "audience": "officer",
                    },
                )
        except (errors.InsufficientPrivilege, AuditPersistenceError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database migration required for staff reassignment permissions.",
            ) from exc

        response = ReassignGrievanceResponse(
            assignment_id=assignment_id,
            grievance_id=grievance_id,
            tracking_ref=tracking_ref,
            previous_officer_id=previous_officer_id,
            new_officer_id=payload.new_officer_id,
            reassignment_reason=payload.reassignment_reason,
            effective_from=now,
            sla_due_at_preserved=True,
            replayed=False,
        )
        if payload.idempotency_key:
            _store_receipt(
                conn,
                operation_id=payload.idempotency_key,
                action_type="REASSIGN",
                grievance_id=grievance_id,
                actor_user_id=actor.user_id,
                expected_version=payload.expected_version,
                payload=response.model_dump(mode="json"),
            )
        return response


def get_reassignment_history(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> ReassignmentHistoryResponse:
    """Return ordered chronological assignment and reassignment handoff timeline."""
    where_sql, lookup_val = _lookup_where(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _resolve_actor_role(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT g.id, g.tracking_ref, g.assigned_officer_id
                FROM app.grievances g
                WHERE {where_sql}
                """,
                (lookup_val,),
            )
            g_row = cur.fetchone()
            if g_row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Grievance not found or outside your operational scope.",
                )

            cur.execute(
                """
                SELECT
                    id,
                    assigned_officer_id,
                    assigned_by_user_id,
                    assignment_reason,
                    effective_from,
                    effective_to
                FROM app.grievance_assignments
                WHERE grievance_id = %s
                ORDER BY effective_from ASC, created_at ASC
                """,
                (g_row[0],),
            )
            rows = cur.fetchall()

    total_rows = len(rows)
    items: list[ReassignmentTimelineItem] = []
    prev_officer: uuid.UUID | None = None
    for idx, row in enumerate(rows):
        is_latest = idx == total_rows - 1
        effective_to = row[5] if row[5] is not None else (None if is_latest else rows[idx + 1][4])
        items.append(
            ReassignmentTimelineItem(
                assignment_id=row[0],
                previous_officer_id=prev_officer,
                assigned_officer_id=row[1],
                assigned_by_user_id=row[2],
                assignment_reason=row[3],
                effective_from=row[4],
                effective_to=effective_to,
                is_current=is_latest,
            )
        )
        prev_officer = row[1]

    items.reverse()
    return ReassignmentHistoryResponse(
        grievance_id=g_row[0],
        tracking_ref=g_row[1],
        current_assigned_officer_id=g_row[2],
        total_handoffs=max(0, total_rows - 1),
        items=items,
    )
