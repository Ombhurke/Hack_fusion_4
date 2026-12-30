"""Service layer for O9 Bulk Assignment with savepoint isolation."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.assignments.service import (
    _is_expired,
    _is_strict_db,
    validate_target_officer_in_tx,
)
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import (
    AuditPersistenceError,
    record_audit_event,
    staff_actor_kind,
)
from app.features.bulk_assignment.schemas import (
    BulkAssignRequest,
    BulkExecuteItemResult,
    BulkExecuteResponse,
    BulkPreviewItemResult,
    BulkPreviewResponse,
)

_ROLE_PRIORITY: dict[str, int] = {"admin": 2, "officer": 1}


def _compute_preview_hash(
    *,
    assigned_officer_id: uuid.UUID,
    assignment_reason: str,
    items: list[BulkPreviewItemResult],
) -> str:
    canonical = {
        "assigned_officer_id": str(assigned_officer_id),
        "assignment_reason": assignment_reason.strip(),
        "items": [
            {
                "grievance_id": str(i.grievance_id),
                "eligible": i.eligible,
                "reason": i.reason,
            }
            for i in sorted(items, key=lambda x: str(x.grievance_id))
        ],
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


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
                cur.execute("SAVEPOINT o9_role_exp")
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
                cur.execute("RELEASE SAVEPOINT o9_role_exp")
        except errors.UndefinedColumn:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o9_role_exp")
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
            detail="Active officer or administrator role required for bulk assignment.",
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
                else "Active officer or administrator role required for bulk assignment."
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
        best = max((r[0] for r in scoped), key=lambda role: _ROLE_PRIORITY.get(role, 0))
    else:
        best = max((r[0] for r in valid), key=lambda role: _ROLE_PRIORITY.get(role, 0))

    if best not in {"officer", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Officer or administrator authority is required for bulk assignment.",
        )
    return best


def _build_preview_in_tx(
    conn: Connection[Any],
    actor_user_id: uuid.UUID,
    payload: BulkAssignRequest,
    *,
    now: datetime,
    strict_db: bool,
) -> tuple[list[BulkPreviewItemResult], str]:
    results: list[BulkPreviewItemResult] = []
    with conn.cursor() as cur:
        for gid in payload.grievance_ids:
            if strict_db:
                cur.execute(
                    """
                    SELECT tracking_ref, status, assigned_officer_id, department_id, jurisdiction_id
                    FROM app.grievances
                    WHERE id = %s
                    """,
                    (gid,),
                )
            else:
                cur.execute(
                    """
                    SELECT tracking_ref, status, assigned_officer_id
                    FROM app.grievances
                    WHERE id = %s
                    """,
                    (gid,),
                )
            row = cur.fetchone()
            if row is None:
                results.append(
                    BulkPreviewItemResult(
                        grievance_id=gid,
                        tracking_ref=None,
                        eligible=False,
                        reason="Not found or outside operational scope",
                    )
                )
                continue
            dept_id = row[3] if len(row) > 3 else None
            jur_id = row[4] if len(row) > 4 else None
            if strict_db and dept_id is not None:
                try:
                    _resolve_actor_role(
                        conn,
                        actor_user_id,
                        department_id=dept_id,
                        jurisdiction_id=jur_id,
                    )
                except HTTPException as exc:
                    results.append(
                        BulkPreviewItemResult(
                            grievance_id=gid,
                            tracking_ref=row[0],
                            eligible=False,
                            reason=str(exc.detail),
                        )
                    )
                    continue
            if row[1] == "CLOSED":
                results.append(
                    BulkPreviewItemResult(
                        grievance_id=gid,
                        tracking_ref=row[0],
                        eligible=False,
                        reason="Closed grievance cannot be assigned",
                    )
                )
            elif row[2] == payload.assigned_officer_id:
                results.append(
                    BulkPreviewItemResult(
                        grievance_id=gid,
                        tracking_ref=row[0],
                        eligible=False,
                        reason="Already assigned to target officer",
                    )
                )
            elif strict_db:
                elig = validate_target_officer_in_tx(
                    conn,
                    target_user_id=payload.assigned_officer_id,
                    department_id=dept_id,
                    jurisdiction_id=jur_id,
                    reference_now=now,
                )
                if not elig.eligible:
                    results.append(
                        BulkPreviewItemResult(
                            grievance_id=gid,
                            tracking_ref=row[0],
                            eligible=False,
                            reason=f"{elig.reason_code}: {elig.reason}",
                        )
                    )
                else:
                    results.append(
                        BulkPreviewItemResult(
                            grievance_id=gid,
                            tracking_ref=row[0],
                            eligible=True,
                            reason=f"Ready to assign from {row[1]}",
                        )
                    )
            else:
                results.append(
                    BulkPreviewItemResult(
                        grievance_id=gid,
                        tracking_ref=row[0],
                        eligible=True,
                        reason=f"Ready to assign from {row[1]}",
                    )
                )
    preview_hash = _compute_preview_hash(
        assigned_officer_id=payload.assigned_officer_id,
        assignment_reason=payload.assignment_reason,
        items=results,
    )
    return results, preview_hash


def preview_bulk_assignment(
    actor: AuthenticatedCitizen,
    payload: BulkAssignRequest,
    settings: Settings,
) -> BulkPreviewResponse:
    """Dry-run eligibility validation across all requested grievances."""
    now = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        strict_db = _is_strict_db(conn)
        _resolve_actor_role(conn, actor.user_id)
        results, preview_hash = _build_preview_in_tx(
            conn, actor.user_id, payload, now=now, strict_db=strict_db
        )

    eligible_count = sum(1 for item in results if item.eligible)
    return BulkPreviewResponse(
        assigned_officer_id=payload.assigned_officer_id,
        total_requested=len(results),
        eligible_count=eligible_count,
        ineligible_count=len(results) - eligible_count,
        preview_hash=preview_hash,
        items=results,
    )


def execute_bulk_assignment(
    actor: AuthenticatedCitizen,
    payload: BulkAssignRequest,
    settings: Settings,
) -> BulkExecuteResponse:
    """Execute per-item savepoint-isolated bulk assignment."""
    now = datetime.now(UTC)
    items: list[BulkExecuteItemResult] = []
    assigned_ids: list[str] = []

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        strict_db = _is_strict_db(conn)
        actor_role = _resolve_actor_role(conn, actor.user_id)
        actor_kind = "admin" if actor_role == "admin" else "officer"

        if payload.preview_hash:
            _, current_hash = _build_preview_in_tx(
                conn, actor.user_id, payload, now=now, strict_db=strict_db
            )
            if current_hash != payload.preview_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Bulk assignment preview is stale because case status or target officer "
                        "eligibility changed. Please re-run Preview before confirming."
                    ),
                )

        for idx, gid in enumerate(payload.grievance_ids):
            sp_name = f"o9_item_{idx}"
            try:
                with conn.cursor() as cur:
                    cur.execute(f"SAVEPOINT {sp_name}")
                    cur.execute(
                        """
                        SELECT
                            tracking_ref,
                            department_id,
                            jurisdiction_id,
                            status,
                            assigned_officer_id
                        FROM app.grievances
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (gid,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                        items.append(
                            BulkExecuteItemResult(
                                grievance_id=gid,
                                tracking_ref=None,
                                outcome="failed",
                                message="Not found or outside operational scope",
                            )
                        )
                        continue

                    tracking_ref = str(row[0])
                    dept_id = row[1]
                    juris_id = row[2]
                    curr_status = str(row[3])
                    curr_assignee = row[4]

                    if curr_status == "CLOSED":
                        cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                        items.append(
                            BulkExecuteItemResult(
                                grievance_id=gid,
                                tracking_ref=tracking_ref,
                                outcome="skipped",
                                message="Skipped: grievance is closed",
                            )
                        )
                        continue

                    if curr_assignee == payload.assigned_officer_id:
                        cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                        items.append(
                            BulkExecuteItemResult(
                                grievance_id=gid,
                                tracking_ref=tracking_ref,
                                outcome="skipped",
                                message="Skipped: already assigned to target officer",
                            )
                        )
                        continue

                    if strict_db:
                        if dept_id is not None:
                            try:
                                _resolve_actor_role(
                                    conn,
                                    actor.user_id,
                                    department_id=dept_id,
                                    jurisdiction_id=juris_id,
                                )
                            except HTTPException as exc:
                                cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                                items.append(
                                    BulkExecuteItemResult(
                                        grievance_id=gid,
                                        tracking_ref=tracking_ref,
                                        outcome="failed",
                                        message=str(exc.detail),
                                    )
                                )
                                continue
                        elig = validate_target_officer_in_tx(
                            conn,
                            target_user_id=payload.assigned_officer_id,
                            department_id=dept_id,
                            jurisdiction_id=juris_id,
                            reference_now=now,
                        )
                        if not elig.eligible:
                            cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                            items.append(
                                BulkExecuteItemResult(
                                    grievance_id=gid,
                                    tracking_ref=tracking_ref,
                                    outcome="failed",
                                    message=f"{elig.reason_code}: {elig.reason}",
                                )
                            )
                            continue

                    next_status = (
                        "ASSIGNED"
                        if curr_status in {"SUBMITTED", "TRIAGE_PENDING", "NEEDS_CLARIFICATION"}
                        else curr_status
                    )

                    # Preserve original SLA deadlines; close prior active ownership row first.
                    if strict_db and next_status != curr_status:
                        cur.execute(
                            """
                            UPDATE app.grievances
                            SET assigned_officer_id = %s,
                                updated_at = %s
                            WHERE id = %s
                            """,
                            (payload.assigned_officer_id, now, gid),
                        )
                        cur.execute(
                            """
                            UPDATE app.grievance_assignments
                            SET effective_to = %s
                            WHERE grievance_id = %s
                              AND effective_to IS NULL
                            """,
                            (now, gid),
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
                                gid,
                                dept_id,
                                juris_id,
                                payload.assigned_officer_id,
                                actor.user_id,
                                f"BULK: {payload.assignment_reason}"[:240],
                                now,
                            ),
                        )
                        inserted = cur.fetchone()
                        assignment_id = inserted[0] if inserted else uuid.uuid4()

                        from app.features.status_transitions.schemas import TransitionRequest
                        from app.features.status_transitions.service import (
                            apply_status_transition_in_tx,
                        )

                        apply_status_transition_in_tx(
                            conn,
                            grievance_lookup_sql="g.id = %s",
                            grievance_lookup_val=gid,
                            actor_user_id=actor.user_id,
                            actor_role=actor_role,
                            actor_kind=actor_kind,
                            payload=TransitionRequest(
                                to_status=next_status,  # type: ignore[arg-type]
                                reason_code="BULK_ASSIGNED",
                                safe_note=payload.assignment_reason,
                            ),
                            settings=settings,
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE app.grievances
                            SET assigned_officer_id = %s,
                                status = %s,
                                updated_at = %s
                            WHERE id = %s
                            """,
                            (payload.assigned_officer_id, next_status, now, gid),
                        )
                        if strict_db:
                            cur.execute(
                                """
                                UPDATE app.grievance_assignments
                                SET effective_to = %s
                                WHERE grievance_id = %s
                                  AND effective_to IS NULL
                                """,
                                (now, gid),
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
                                gid,
                                dept_id,
                                juris_id,
                                payload.assigned_officer_id,
                                actor.user_id,
                                f"BULK: {payload.assignment_reason}"[:240],
                                now,
                            ),
                        )
                        inserted = cur.fetchone()
                        assignment_id = inserted[0] if inserted else uuid.uuid4()

                        if next_status != curr_status:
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
                                    gid,
                                    curr_status,
                                    next_status,
                                    actor.user_id,
                                    actor_kind,
                                    "BULK_ASSIGNED",
                                    payload.assignment_reason,
                                ),
                            )

                    record_audit_event(
                        conn,
                        AuditEventInput(
                            grievance_id=gid,
                            actor_user_id=actor.user_id,
                            actor_kind=staff_actor_kind(actor_role),
                            action="grievance.bulk_assigned",
                            target_table="app.grievances",
                            target_id=str(gid),
                            safe_metadata={
                                "assigned_officer_id": str(payload.assigned_officer_id),
                                "assignment_id": str(assignment_id),
                                "reason": payload.assignment_reason,
                            },
                        ),
                        allow_unprovisioned_fallback=False,
                    )
                    cur.execute(f"RELEASE SAVEPOINT {sp_name}")
                    assigned_ids.append(str(gid))
                    items.append(
                        BulkExecuteItemResult(
                            grievance_id=gid,
                            tracking_ref=tracking_ref,
                            outcome="assigned",
                            assignment_id=assignment_id,
                            message=f"Assigned ({next_status})",
                        )
                    )
            except errors.InsufficientPrivilege, AuditPersistenceError:
                with conn.cursor() as cur:
                    cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                items.append(
                    BulkExecuteItemResult(
                        grievance_id=gid,
                        tracking_ref=None,
                        outcome="failed",
                        message="Staff update migration pending",
                    )
                )

    assigned_count = sum(1 for item in items if item.outcome == "assigned")
    skipped_count = sum(1 for item in items if item.outcome == "skipped")
    failed_count = sum(1 for item in items if item.outcome == "failed")
    if assigned_ids:
        from app.features.communications.live_local_dispatch import (
            schedule_citizen_lifecycle_notification,
            schedule_department_worker_dispatch,
        )

        for item in items:
            if item.outcome == "assigned" and item.grievance_id is not None:
                schedule_citizen_lifecycle_notification(
                    settings,
                    grievance_id=item.grievance_id,
                    status_label="ASSIGNED",
                    event_type="grievance.assigned",
                    note=f"Assigned for processing ({payload.assignment_reason}).",
                    dedupe_key=f"cit:bulk_assign:{item.grievance_id}:{item.assignment_id}",
                )
                schedule_department_worker_dispatch(
                    settings,
                    grievance_id=item.grievance_id,
                    officer_user_id=payload.assigned_officer_id,
                    note=payload.assignment_reason,
                    dedupe_key=f"wrk:bulk_assign:{item.grievance_id}:{item.assignment_id}",
                )
    return BulkExecuteResponse(
        assigned_officer_id=payload.assigned_officer_id,
        total_requested=len(items),
        assigned_count=assigned_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        items=items,
    )
