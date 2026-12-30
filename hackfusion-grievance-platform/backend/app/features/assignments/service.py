"""Service logic for O2 Single Grievance Assignment, Field Delegation & Safe Queue Fallback."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.assignments.schemas import (
    AssignGrievanceRequest,
    AssignGrievanceResponse,
    DepartmentStaffCandidate,
    DepartmentStaffDirectoryResponse,
    FieldDelegationRequest,
    FieldDelegationResponse,
    GrievanceAssignmentHistoryItem,
    GrievanceAssignmentHistoryResponse,
    SafeQueueFallbackRequest,
    SafeQueueFallbackResponse,
)
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import (
    AuditPersistenceError,
    record_audit_event,
    staff_actor_kind,
)
from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx
from app.features.notifications.service import emit_operational_notification_in_tx

_ROLE_PRIORITY: dict[str, int] = {"admin": 2, "officer": 1}


@dataclass(frozen=True)
class TargetOfficerEligibility:
    """Validation result for a target assignee or field delegatee."""

    eligible: bool
    reason_code: str
    reason: str
    role: str | None = None
    availability_status: str = "AVAILABLE"


def _is_strict_db(conn: Any) -> bool:
    return isinstance(conn, Connection) or bool(getattr(conn, "_d3_ops_strict", False))


def _is_expired(expires_at: datetime | None, reference_now: datetime) -> bool:
    if expires_at is None:
        return False
    ref = reference_now if reference_now.tzinfo else reference_now.replace(tzinfo=UTC)
    exp = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
    return exp <= ref


def _assert_receipt_matches_ref(prior: dict[str, Any], ref_or_id: str) -> None:
    cleaned = ref_or_id.strip()
    prior_gid = str(prior.get("grievance_id") or "")
    prior_ref = str(prior.get("tracking_ref") or "")
    if cleaned and cleaned.lower() not in {prior_gid.lower(), prior_ref.lower()}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key already recorded for a different grievance.",
        )


def _resolve_staff_role(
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
                cur.execute("SAVEPOINT o2_role_exp")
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
                cur.execute("RELEASE SAVEPOINT o2_role_exp")
        except errors.UndefinedColumn:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o2_role_exp")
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
                SELECT role, department_id, jurisdiction_id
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
        dept = row[1] if len(row) > 1 and isinstance(row[1], uuid.UUID) else None
        jur = row[2] if len(row) > 2 and isinstance(row[2], uuid.UUID) else None
        exp = row[3] if len(row) > 3 and isinstance(row[3], datetime) else None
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

    if any(r[0] == "admin" and r[1] is None for r in valid):
        return "admin"

    return max((r[0] for r in valid), key=lambda role: _ROLE_PRIORITY.get(role, 0))


def validate_target_officer_in_tx(
    conn: Connection[Any],
    *,
    target_user_id: uuid.UUID,
    department_id: uuid.UUID | None,
    jurisdiction_id: uuid.UUID | None,
    reference_now: datetime | None = None,
) -> TargetOfficerEligibility:
    """Validate that a target officer is active, unexpired, scoped, and available."""
    now = reference_now or datetime.now(UTC)
    has_extended_cols = True
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_target_off_ext")
            cur.execute(
                """
                SELECT
                    role, department_id, jurisdiction_id, is_active,
                    expires_at, availability_status
                FROM app.staff_assignments
                WHERE user_id = %s
                """,
                (target_user_id,),
            )
            rows = cur.fetchall()
            cur.execute("RELEASE SAVEPOINT d3_target_off_ext")
    except errors.UndefinedColumn, errors.UndefinedTable:
        has_extended_cols = False
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_target_off_ext")
            cur.execute(
                """
                SELECT role, department_id, jurisdiction_id, is_active
                FROM app.staff_assignments
                WHERE user_id = %s
                """,
                (target_user_id,),
            )
            rows = cur.fetchall()
    except errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_target_off_ext")
        return TargetOfficerEligibility(
            eligible=False,
            reason_code="OFFICER_DIRECTORY_UNAVAILABLE",
            reason="Cannot verify target officer authority due to missing directory permissions.",
        )

    if not rows:
        return TargetOfficerEligibility(
            eligible=False,
            reason_code="TARGET_NOT_STAFF",
            reason="Target user has no active staff assignment.",
        )

    active_rows = [r for r in rows if bool(r[3])] if all(len(r) > 3 for r in rows) else rows
    if not active_rows:
        return TargetOfficerEligibility(
            eligible=False,
            reason_code="TARGET_INACTIVE",
            reason="Target officer role is inactive or revoked.",
        )

    unexpired_rows: list[tuple[Any, ...]] = []
    for r in active_rows:
        exp = r[4] if (has_extended_cols and len(r) > 4 and isinstance(r[4], datetime)) else None
        if not _is_expired(exp, now):
            unexpired_rows.append(r)

    if not unexpired_rows:
        return TargetOfficerEligibility(
            eligible=False,
            reason_code="TARGET_ROLE_EXPIRED",
            reason="Target officer's staff assignment has expired.",
        )

    dept_scoped = [
        r
        for r in unexpired_rows
        if str(r[0]) == "admin"
        or department_id is None
        or (len(r) > 1 and (r[1] is None or r[1] == department_id))
    ]
    if not dept_scoped:
        return TargetOfficerEligibility(
            eligible=False,
            reason_code="TARGET_WRONG_DEPARTMENT",
            reason="Target officer does not belong to the grievance's department.",
        )

    jur_scoped = [
        r
        for r in dept_scoped
        if str(r[0]) == "admin"
        or jurisdiction_id is None
        or (len(r) > 2 and (r[2] is None or r[2] == jurisdiction_id))
    ]
    if not jur_scoped:
        return TargetOfficerEligibility(
            eligible=False,
            reason_code="TARGET_WRONG_JURISDICTION",
            reason="Target officer does not cover the grievance's jurisdiction.",
        )

    available_rows: list[tuple[Any, ...]] = []
    last_status = "UNAVAILABLE"
    for r in jur_scoped:
        avail = (
            str(r[5] or "AVAILABLE").upper() if (has_extended_cols and len(r) > 5) else "AVAILABLE"
        )
        last_status = avail
        if avail == "AVAILABLE":
            available_rows.append(r)

    if not available_rows:
        return TargetOfficerEligibility(
            eligible=False,
            reason_code="TARGET_OFFICER_UNAVAILABLE",
            reason=f"Target officer is currently unavailable ({last_status}).",
            availability_status=last_status,
        )

    chosen_role = max(
        (str(r[0]) for r in available_rows),
        key=lambda role: _ROLE_PRIORITY.get(role, 0),
    )
    return TargetOfficerEligibility(
        eligible=True,
        reason_code="ELIGIBLE",
        reason="Target officer is active, unexpired, scoped, and available.",
        role=chosen_role,
        availability_status="AVAILABLE",
    )


def _lookup_where(ref_or_id: str) -> tuple[str, Any]:
    cleaned = ref_or_id.strip()
    try:
        return "g.id = %s", uuid.UUID(cleaned)
    except ValueError:
        return "UPPER(g.tracking_ref) = UPPER(%s)", cleaned


def _lookup_receipt(conn: Connection[Any], operation_id: str) -> dict[str, Any] | None:
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_assign_receipt_get")
            cur.execute(
                """
                SELECT response_payload
                FROM app.operational_action_receipts
                WHERE operation_id = %s
                LIMIT 1
                """,
                (operation_id,),
            )
            row = cur.fetchone()
            cur.execute("RELEASE SAVEPOINT d3_assign_receipt_get")
        return row[0] if (row and isinstance(row[0], dict)) else None
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_assign_receipt_get")
        return None


def _store_receipt(
    conn: Connection[Any],
    *,
    operation_id: str,
    action_type: str,
    grievance_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    expected_version: int | None,
    payload: dict[str, Any],
) -> None:
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_assign_receipt_put")
            cur.execute(
                """
                INSERT INTO app.operational_action_receipts (
                    operation_id, action_type, grievance_id, actor_user_id,
                    expected_version, outcome, response_payload
                )
                VALUES (%s, %s, %s, %s, %s, 'ELIGIBLE', %s::jsonb)
                ON CONFLICT (operation_id) DO NOTHING
                """,
                (
                    operation_id,
                    action_type,
                    grievance_id,
                    actor_user_id,
                    expected_version,
                    json.dumps(payload, default=str),
                ),
            )
            cur.execute("RELEASE SAVEPOINT d3_assign_receipt_put")
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_assign_receipt_put")


def list_department_staff(
    actor: AuthenticatedCitizen,
    department_id: uuid.UUID,
    jurisdiction_id: uuid.UUID | None,
    settings: Settings,
) -> DepartmentStaffDirectoryResponse:
    """List active staff candidates in the requested department."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _resolve_staff_role(conn, actor.user_id)
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT o2_staff_dir")
                cur.execute(
                    """
                    SELECT
                        user_id,
                        display_name,
                        role,
                        department_id,
                        jurisdiction_id,
                        jurisdiction_name
                    FROM app.list_department_staff(%s, %s)
                    """,
                    (department_id, jurisdiction_id),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT o2_staff_dir")
            candidates = [
                DepartmentStaffCandidate(
                    user_id=row[0],
                    display_name=row[1],
                    role=row[2],
                    department_id=row[3],
                    jurisdiction_id=row[4],
                    jurisdiction_name=row[5],
                )
                for row in rows
            ]
            return DepartmentStaffDirectoryResponse(
                department_id=department_id,
                directory_mode="department_directory",
                staff=candidates,
            )
        except errors.UndefinedFunction, errors.InsufficientPrivilege:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o2_staff_dir")
                cur.execute(
                    """
                    SELECT
                        sa.user_id,
                        COALESCE(NULLIF(btrim(up.display_name), ''), NULLIF(btrim(%s), ''), sa.user_id::text),
                        sa.role,
                        sa.department_id,
                        sa.jurisdiction_id,
                        j.name
                    FROM app.staff_assignments sa
                    LEFT JOIN app.user_profiles up ON up.id = sa.user_id
                    LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
                    WHERE sa.user_id = %s
                      AND sa.is_active = true
                      AND sa.department_id = %s
                    """,
                    (actor.email, actor.user_id, department_id),
                )
                fallback_rows = cur.fetchall()
            candidates = [
                DepartmentStaffCandidate(
                    user_id=row[0],
                    display_name=row[1],
                    role=row[2],
                    department_id=row[3],
                    jurisdiction_id=row[4],
                    jurisdiction_name=row[5],
                )
                for row in fallback_rows
            ]
            return DepartmentStaffDirectoryResponse(
                department_id=department_id,
                directory_mode="self_only_migration_pending",
                staff=candidates,
            )


def assign_grievance(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: AssignGrievanceRequest,
    settings: Settings,
) -> AssignGrievanceResponse:
    """Assign an open grievance to an eligible officer within an RLS transaction.

    Preserves single accountable ownership (`effective_to` closed atomically on prior row),
    enforces optimistic `expected_version` and `idempotency_key` when supplied, and NEVER
    resets `sla_due_at` or `critical_ack_due_at`.
    """
    where_sql, lookup_val = _lookup_where(ref_or_id)
    now = datetime.now(UTC)
    reason = (payload.assignment_reason or "").strip() or "Single officer assignment"

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        strict_db = _is_strict_db(conn)
        actor_role = _resolve_staff_role(conn, actor.user_id)
        if payload.idempotency_key:
            prior = _lookup_receipt(conn, payload.idempotency_key)
            if prior is not None:
                _assert_receipt_matches_ref(prior, ref_or_id)
                prior["replayed"] = True
                return AssignGrievanceResponse.model_validate(prior)
        actor_kind = "admin" if actor_role == "admin" else "officer"

        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT g.id, g.tracking_ref, g.department_id, g.jurisdiction_id, g.status, g.version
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
        current_status = str(row[4])
        current_version = int(row[5]) if len(row) > 5 and row[5] is not None else None
        if strict_db:
            actor_role = _resolve_staff_role(
                conn,
                actor.user_id,
                department_id=department_id,
                jurisdiction_id=jurisdiction_id,
            )
            actor_kind = "admin" if actor_role == "admin" else "officer"

        if (
            payload.expected_version is not None
            and current_version is not None
            and payload.expected_version != current_version
        ):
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
                detail="Closed grievances cannot be assigned without reopening.",
            )

        if strict_db:
            eligibility = validate_target_officer_in_tx(
                conn,
                target_user_id=payload.assigned_officer_id,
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

        try:
            if strict_db and next_status != current_status:
                # Explicitly preserve sla_due_at / critical_ack_due_at; transition status via O3.
                # Capture the locked post-update version so the trigger's bump doesn't cause a
                # false 409 inside apply_status_transition_in_tx (client lock already passed above).
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE app.grievances
                        SET assigned_officer_id = %s,
                            updated_at = %s
                        WHERE id = %s
                        RETURNING version
                        """,
                        (payload.assigned_officer_id, now, grievance_id),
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
                            payload.assigned_officer_id,
                            actor.user_id,
                            reason,
                            now,
                        ),
                    )
                    assign_row = cur.fetchone()
                    assignment_id = assign_row[0] if assign_row else uuid.uuid4()

                from app.features.status_transitions.schemas import TransitionRequest
                from app.features.status_transitions.service import apply_status_transition_in_tx

                apply_status_transition_in_tx(
                    conn,
                    grievance_lookup_sql="g.id = %s",
                    grievance_lookup_val=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_role=actor_role,
                    actor_kind=actor_kind,
                    payload=TransitionRequest(
                        to_status=next_status,  # type: ignore[arg-type]
                        reason_code="OFFICER_ASSIGNED",
                        safe_note=reason,
                        expected_version=post_update_version,
                    ),
                    settings=settings,
                )
            else:
                with conn.cursor() as cur:
                    # Explicitly preserve sla_due_at and critical_ack_due_at on every assignment.
                    cur.execute(
                        """
                        UPDATE app.grievances
                        SET assigned_officer_id = %s,
                            status = %s,
                            updated_at = %s
                        WHERE id = %s
                        """,
                        (payload.assigned_officer_id, next_status, now, grievance_id),
                    )

                    if strict_db:
                        # Strict single-owner close: fail closed vs dual active rows.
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
                        cur.execute("SAVEPOINT o2_close_prior_assign")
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
                            cur.execute("RELEASE SAVEPOINT o2_close_prior_assign")
                        except errors.InsufficientPrivilege:
                            cur.execute("ROLLBACK TO SAVEPOINT o2_close_prior_assign")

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
                            payload.assigned_officer_id,
                            actor.user_id,
                            reason,
                            now,
                        ),
                    )
                    assign_row = cur.fetchone()
                    assignment_id = assign_row[0] if assign_row else uuid.uuid4()

                    if next_status != current_status:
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
                            """,
                            (
                                grievance_id,
                                current_status,
                                next_status,
                                actor.user_id,
                                actor_kind,
                                "OFFICER_ASSIGNED",
                                reason,
                            ),
                        )

            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="grievance.assigned",
                    target_table="app.grievances",
                    target_id=str(grievance_id),
                    safe_metadata={
                        "assigned_officer_id": str(payload.assigned_officer_id),
                        "assignment_reason": reason,
                        "sla_due_at_preserved": True,
                    },
                ),
                allow_unprovisioned_fallback=False,
            )

            if strict_db:
                notif_key = (
                    payload.idempotency_key
                    or f"assign:{grievance_id}:{payload.assigned_officer_id}:{assignment_id}"
                )
                emit_operational_notification_in_tx(
                    conn,
                    recipient_user_id=payload.assigned_officer_id,
                    grievance_id=grievance_id,
                    notification_type="ASSIGNMENT_CREATED",
                    template_key="ops.assignment.created",
                    safe_message=f"Case {tracking_ref} assigned to your queue.",
                    idempotency_key=notif_key,
                )
                try_emit_domain_event_in_tx(
                    conn,
                    aggregate_type="grievance",
                    aggregate_id=grievance_id,
                    event_type="grievance.assigned",
                    correlation_id=uuid.uuid5(
                        uuid.NAMESPACE_URL, f"loksuno-assign:{assignment_id}"
                    ),
                    actor_kind=staff_actor_kind(actor_role),
                    actor_id=str(actor.user_id),
                    idempotency_key=f"grievance.assigned:{grievance_id}:{assignment_id}",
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
                detail=(
                    "Database migration O2_staff_directory_and_assign.sql / "
                    "Database migration required for this assignment role."
                ),
            ) from exc

        response = AssignGrievanceResponse(
            assignment_id=assignment_id,
            grievance_id=grievance_id,
            tracking_ref=tracking_ref,
            department_id=department_id,
            jurisdiction_id=jurisdiction_id,
            assigned_officer_id=payload.assigned_officer_id,
            canonical_status=next_status,
            assignment_reason=reason,
            effective_from=now,
            sla_due_at_preserved=True,
            replayed=False,
        )
        if payload.idempotency_key:
            _store_receipt(
                conn,
                operation_id=payload.idempotency_key,
                action_type="ASSIGN",
                grievance_id=grievance_id,
                actor_user_id=actor.user_id,
                expected_version=payload.expected_version,
                payload=response.model_dump(mode="json"),
            )

    from app.features.communications.live_local_dispatch import (
        schedule_citizen_lifecycle_notification,
        schedule_department_worker_dispatch,
    )

    schedule_citizen_lifecycle_notification(
        settings,
        grievance_id=grievance_id,
        status_label=str(next_status),
        event_type="grievance.assigned",
        note=f"Assigned for processing ({reason}).",
        dedupe_key=f"cit:assign:{grievance_id}:{assignment_id}",
    )
    schedule_department_worker_dispatch(
        settings,
        grievance_id=grievance_id,
        officer_user_id=payload.assigned_officer_id,
        note=reason,
        dedupe_key=f"wrk:assign:{grievance_id}:{assignment_id}",
    )
    return response


def assign_to_safe_queue(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: SafeQueueFallbackRequest,
    settings: Settings,
) -> SafeQueueFallbackResponse:
    """Keep a grievance in a visible accountable queue without dropping it or resetting SLA."""
    where_sql, lookup_val = _lookup_where(ref_or_id)
    now = datetime.now(UTC)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        strict_db = _is_strict_db(conn)
        actor_role = _resolve_staff_role(conn, actor.user_id)
        if payload.idempotency_key:
            prior = _lookup_receipt(conn, payload.idempotency_key)
            if prior is not None:
                _assert_receipt_matches_ref(prior, ref_or_id)
                prior["replayed"] = True
                return SafeQueueFallbackResponse.model_validate(prior)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT g.id, g.tracking_ref, g.department_id, g.jurisdiction_id, g.status, g.version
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
        jurisdiction_id = row[3]
        current_status = str(row[4])
        current_version = int(row[5]) if len(row) > 5 and row[5] is not None else None
        if strict_db:
            actor_role = _resolve_staff_role(
                conn,
                actor.user_id,
                department_id=department_id,
                jurisdiction_id=jurisdiction_id,
            )

        if (
            payload.expected_version is not None
            and current_version is not None
            and payload.expected_version != current_version
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Version conflict: expected {payload.expected_version}, "
                    f"current is {current_version}."
                ),
            )

        queue_reason = f"SAFE_QUEUE[{payload.queue_name}]: {payload.reason}"[:240]
        assignment_id: uuid.UUID | None = None
        try:
            with conn.cursor() as cur:
                # Preserve original sla_due_at and critical_ack_due_at; clear ambiguous owner.
                cur.execute(
                    """
                    UPDATE app.grievances
                    SET assigned_officer_id = NULL,
                        updated_at = %s
                    WHERE id = %s
                    """,
                    (now, grievance_id),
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
                    VALUES (%s, %s, %s, NULL, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        grievance_id,
                        department_id,
                        jurisdiction_id,
                        actor.user_id,
                        queue_reason,
                        now,
                    ),
                )
                a_row = cur.fetchone()
                assignment_id = a_row[0] if a_row else None

            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="grievance.safe_queue_fallback",
                    target_table="app.grievances",
                    target_id=str(grievance_id),
                    safe_metadata={
                        "queue_name": payload.queue_name,
                        "reason": payload.reason[:200],
                        "sla_due_at_preserved": True,
                    },
                ),
                allow_unprovisioned_fallback=False,
            )
            notif_key = payload.idempotency_key or f"safeq:{grievance_id}:{payload.queue_name}"
            emit_operational_notification_in_tx(
                conn,
                recipient_user_id=actor.user_id,
                grievance_id=grievance_id,
                notification_type="SAFE_QUEUE_FALLBACK",
                template_key="ops.safe_queue.fallback",
                safe_message=f"Case {tracking_ref} placed in {payload.queue_name}.",
                idempotency_key=notif_key,
            )
        except (errors.InsufficientPrivilege, AuditPersistenceError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database permissions required for safe queue fallback.",
            ) from exc

        response = SafeQueueFallbackResponse(
            assignment_id=assignment_id,
            grievance_id=grievance_id,
            tracking_ref=tracking_ref,
            queue_name=payload.queue_name,
            canonical_status=current_status,
            reason=payload.reason,
            sla_due_at_preserved=True,
            effective_from=now,
            replayed=False,
        )
        if payload.idempotency_key:
            _store_receipt(
                conn,
                operation_id=payload.idempotency_key,
                action_type="SAFE_QUEUE_FALLBACK",
                grievance_id=grievance_id,
                actor_user_id=actor.user_id,
                expected_version=payload.expected_version,
                payload=response.model_dump(mode="json"),
            )
        return response


def delegate_field_task(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: FieldDelegationRequest,
    settings: Settings,
) -> FieldDelegationResponse:
    """Delegate a bounded field task to an eligible officer or fall back safely to queue."""
    where_sql, lookup_val = _lookup_where(ref_or_id)
    now = datetime.now(UTC)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        pre_role = _resolve_staff_role(conn, actor.user_id)
        if pre_role not in {"officer", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active officer or admin authority is required for field delegation.",
            )
        if payload.idempotency_key:
            prior = _lookup_receipt(conn, payload.idempotency_key)
            if prior is not None:
                _assert_receipt_matches_ref(prior, ref_or_id)
                prior["replayed"] = True
                return FieldDelegationResponse.model_validate(prior)

        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.department_id,
                    g.jurisdiction_id,
                    g.status,
                    g.version,
                    g.sla_due_at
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
        jurisdiction_id = row[3]
        current_status = str(row[4])
        current_version = int(row[5])
        sla_due_at = row[6] if len(row) > 6 else None

        # Active unexpired officer/admin within case scope may delegate.
        actor_role = _resolve_staff_role(
            conn,
            actor.user_id,
            department_id=department_id,
            jurisdiction_id=jurisdiction_id,
        )
        if actor_role not in {"officer", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active officer or admin authority is required for field delegation.",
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
                detail="Closed grievances cannot have field tasks delegated.",
            )

        target_elig = validate_target_officer_in_tx(
            conn,
            target_user_id=payload.target_officer_id,
            department_id=department_id,
            jurisdiction_id=jurisdiction_id,
            reference_now=now,
        )

        delegation_id = uuid.uuid4()
        if not target_elig.eligible:
            if not payload.fallback_to_safe_queue:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"{target_elig.reason_code}: {target_elig.reason}",
                )
            # Safe queue fallback: preserve SLA deadline and record why delegation fell back.
            fallback_reason = (
                f"FIELD_DELEGATION_FALLBACK[{target_elig.reason_code}]: {target_elig.reason}"
            )[:240]
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE app.grievances
                    SET assigned_officer_id = NULL,
                        updated_at = %s
                    WHERE id = %s
                    """,
                    (now, grievance_id),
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
                        grievance_id, department_id, jurisdiction_id,
                        assigned_officer_id, assigned_by_user_id,
                        assignment_reason, effective_from
                    )
                    VALUES (%s, %s, %s, NULL, %s, %s, %s)
                    """,
                    (
                        grievance_id,
                        department_id,
                        jurisdiction_id,
                        actor.user_id,
                        fallback_reason,
                        now,
                    ),
                )
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT d3_field_del_fb")
                    cur.execute(
                        """
                        INSERT INTO app.field_delegations (
                            id, grievance_id, delegated_by_user_id, target_officer_id,
                            delegation_scope, status, fallback_queue, reason, sla_due_at_snapshot
                        )
                        VALUES (
                            %s, %s, %s, %s, %s,
                            'SAFE_QUEUE_FALLBACK', 'UNASSIGNED_SAFE_QUEUE', %s, %s
                        )
                        """,
                        (
                            delegation_id,
                            grievance_id,
                            actor.user_id,
                            payload.target_officer_id,
                            payload.delegation_scope,
                            fallback_reason,
                            sla_due_at,
                        ),
                    )
                    cur.execute("RELEASE SAVEPOINT d3_field_del_fb")
            except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT d3_field_del_fb")

            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="field_delegation.safe_queue_fallback",
                    target_table="app.grievances",
                    target_id=str(grievance_id),
                    safe_metadata={
                        "reason_code": target_elig.reason_code,
                        "queue_name": "UNASSIGNED_SAFE_QUEUE",
                        "sla_due_at_preserved": True,
                    },
                ),
                allow_unprovisioned_fallback=True,
            )
            emit_operational_notification_in_tx(
                conn,
                recipient_user_id=actor.user_id,
                grievance_id=grievance_id,
                notification_type="SAFE_QUEUE_FALLBACK",
                template_key="ops.field_delegation.fallback",
                safe_message=(
                    f"Field delegation for {tracking_ref} fell back to UNASSIGNED_SAFE_QUEUE "
                    f"({target_elig.reason_code})."
                ),
                idempotency_key=(
                    payload.idempotency_key or f"del-fb:{grievance_id}:{delegation_id}"
                ),
            )
            fb_res = FieldDelegationResponse(
                delegation_id=delegation_id,
                grievance_id=grievance_id,
                tracking_ref=tracking_ref,
                outcome="SAFE_QUEUE_FALLBACK",
                target_officer_id=None,
                delegation_scope=payload.delegation_scope,
                queue_name="UNASSIGNED_SAFE_QUEUE",
                reason=target_elig.reason,
                sla_due_at_snapshot=sla_due_at,
                sla_due_at_preserved=True,
                replayed=False,
            )
            if payload.idempotency_key:
                _store_receipt(
                    conn,
                    operation_id=payload.idempotency_key,
                    action_type="FIELD_DELEGATION",
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    expected_version=payload.expected_version,
                    payload=fb_res.model_dump(mode="json"),
                )
            return fb_res

        # Eligible target officer: assign cleanly preserving SLA deadline.
        del_reason = f"FIELD_DELEGATION[{payload.delegation_scope}]: {payload.rationale}"[:240]
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.grievances
                SET assigned_officer_id = %s,
                    updated_at = %s
                WHERE id = %s
                """,
                (payload.target_officer_id, now, grievance_id),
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
                    grievance_id, department_id, jurisdiction_id,
                    assigned_officer_id, assigned_by_user_id,
                    assignment_reason, effective_from
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    grievance_id,
                    department_id,
                    jurisdiction_id,
                    payload.target_officer_id,
                    actor.user_id,
                    del_reason,
                    now,
                ),
            )
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT d3_field_del_ok")
                cur.execute(
                    """
                    INSERT INTO app.field_delegations (
                        id, grievance_id, delegated_by_user_id, target_officer_id,
                        delegation_scope, status, fallback_queue, reason, sla_due_at_snapshot
                    )
                    VALUES (%s, %s, %s, %s, %s, 'DELEGATED', NULL, %s, %s)
                    """,
                    (
                        delegation_id,
                        grievance_id,
                        actor.user_id,
                        payload.target_officer_id,
                        payload.delegation_scope,
                        payload.rationale,
                        sla_due_at,
                    ),
                )
                cur.execute("RELEASE SAVEPOINT d3_field_del_ok")
        except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT d3_field_del_ok")

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=grievance_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="field_delegation.created",
                target_table="app.grievances",
                target_id=str(grievance_id),
                safe_metadata={
                    "target_officer_id": str(payload.target_officer_id),
                    "delegation_scope": payload.delegation_scope,
                    "sla_due_at_preserved": True,
                },
            ),
            allow_unprovisioned_fallback=True,
        )
        emit_operational_notification_in_tx(
            conn,
            recipient_user_id=payload.target_officer_id,
            grievance_id=grievance_id,
            notification_type="FIELD_TASK_DELEGATED",
            template_key="ops.field_delegation.created",
            safe_message=(
                f"Field task ({payload.delegation_scope}) delegated for case {tracking_ref}."
            ),
            idempotency_key=(
                payload.idempotency_key
                or f"del:{grievance_id}:{payload.target_officer_id}:{delegation_id}"
            ),
        )
        try_emit_domain_event_in_tx(
            conn,
            aggregate_type="field_delegation",
            aggregate_id=delegation_id,
            event_type="field.delegation_created",
            correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-del:{delegation_id}"),
            actor_kind=staff_actor_kind(actor_role),
            actor_id=str(actor.user_id),
            idempotency_key=f"field.delegation_created:{delegation_id}",
            safe_payload={
                "grievance_id": str(grievance_id),
                "delegation_id": str(delegation_id),
                "tracking_ref": tracking_ref,
                "delegation_scope": str(payload.delegation_scope),
                "audience": "field_delegate",
            },
        )
        ok_res = FieldDelegationResponse(
            delegation_id=delegation_id,
            grievance_id=grievance_id,
            tracking_ref=tracking_ref,
            outcome="DELEGATED",
            target_officer_id=payload.target_officer_id,
            delegation_scope=payload.delegation_scope,
            queue_name=None,
            reason=payload.rationale,
            sla_due_at_snapshot=sla_due_at,
            sla_due_at_preserved=True,
            replayed=False,
        )
        if payload.idempotency_key:
            _store_receipt(
                conn,
                operation_id=payload.idempotency_key,
                action_type="FIELD_DELEGATION",
                grievance_id=grievance_id,
                actor_user_id=actor.user_id,
                expected_version=payload.expected_version,
                payload=ok_res.model_dump(mode="json"),
            )
        return ok_res


def get_assignment_history(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> GrievanceAssignmentHistoryResponse:
    """Return ordered assignment records for a grievance."""
    where_sql, lookup_val = _lookup_where(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _resolve_staff_role(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT g.id, g.tracking_ref FROM app.grievances g WHERE {where_sql}",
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
                    department_id,
                    jurisdiction_id,
                    assigned_officer_id,
                    assigned_by_user_id,
                    assignment_reason,
                    effective_from,
                    effective_to,
                    created_at
                FROM app.grievance_assignments
                WHERE grievance_id = %s
                ORDER BY effective_from DESC, created_at DESC
                """,
                (g_row[0],),
            )
            rows = cur.fetchall()

    items = [
        GrievanceAssignmentHistoryItem(
            assignment_id=row[0],
            department_id=row[1],
            jurisdiction_id=row[2],
            assigned_officer_id=row[3],
            assigned_by_user_id=row[4],
            assignment_reason=row[5],
            effective_from=row[6],
            effective_to=row[7],
            is_current=(idx == 0 and row[7] is None),
            created_at=row[8],
        )
        for idx, row in enumerate(rows)
    ]
    return GrievanceAssignmentHistoryResponse(
        grievance_id=g_row[0],
        tracking_ref=g_row[1],
        items=items,
    )
