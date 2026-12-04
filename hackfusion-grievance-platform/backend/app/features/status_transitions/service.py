"""Core workflow engine and service for O3 Canonical Status Transition Engine."""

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
from app.features.status_transitions.schemas import (
    ALLOWED_TRANSITIONS,
    REASON_REQUIRED_TARGETS,
    AllowedTransitionOption,
    AllowedTransitionsResponse,
    TransitionRequest,
    TransitionResponse,
)
from app.schemas.citizen import status_to_label

_ROLE_PRIORITY: dict[str, int] = {"admin": 3, "supervisor": 2, "officer": 1}


def _resolve_actor_role(conn: Connection[Any], user_id: uuid.UUID) -> str:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT role
            FROM app.staff_assignments
            WHERE user_id = %s
              AND is_active = true
              AND role IN ('officer', 'supervisor', 'admin')
            """,
            (user_id,),
        )
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active officer or supervisor role required to manage status.",
        )
    roles = [str(row[0]) for row in rows]
    return max(roles, key=lambda item: _ROLE_PRIORITY.get(item, 0))


def _lookup_where(ref_or_id: str) -> tuple[str, Any]:
    cleaned = ref_or_id.strip()
    try:
        return "g.id = %s", uuid.UUID(cleaned)
    except ValueError:
        return "UPPER(g.tracking_ref) = UPPER(%s)", cleaned


def compute_allowed_options(
    current_status: str,
    *,
    actor_role: str,
    auto_resolution_allowed: bool,
) -> list[AllowedTransitionOption]:
    """Compute allowed target statuses given current status, role, and category policy."""
    candidates = ALLOWED_TRANSITIONS.get(current_status, ())
    options: list[AllowedTransitionOption] = []
    is_reviewer = actor_role in {"supervisor", "admin"}

    for target in candidates:
        supervisor_only = (
            target == "RESOLVED" and current_status == "IN_PROGRESS" and not auto_resolution_allowed
        )
        if supervisor_only and not is_reviewer:
            continue
        if target in {"RESOLVED", "CLOSED"} and current_status == "RESOLUTION_PENDING_REVIEW":
            if not is_reviewer and not auto_resolution_allowed:
                continue
            supervisor_only = not auto_resolution_allowed

        options.append(
            AllowedTransitionOption(
                to_status=target,  # type: ignore[arg-type]
                label=status_to_label(target),
                requires_reason=target in REASON_REQUIRED_TARGETS,
                supervisor_only=supervisor_only,
            )
        )
    return options


def get_allowed_transitions(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> AllowedTransitionsResponse:
    """Return allowed canonical status transitions for the grievance."""
    where_clause, lookup_val = _lookup_where(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        actor_role = _resolve_actor_role(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT g.id, g.tracking_ref, g.status, g.version, g.auto_resolution_allowed
                FROM app.grievances g
                WHERE {where_clause}
                """,
                (lookup_val,),
            )
            row = cur.fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )

    current_status = str(row[2])
    auto_resolution_allowed = bool(row[4])
    options = compute_allowed_options(
        current_status,
        actor_role=actor_role,
        auto_resolution_allowed=auto_resolution_allowed,
    )
    return AllowedTransitionsResponse(
        grievance_id=row[0],
        tracking_ref=row[1],
        current_status=current_status,  # type: ignore[arg-type]
        current_label=status_to_label(current_status),
        version=int(row[3]),
        auto_resolution_allowed=auto_resolution_allowed,
        allowed_transitions=options,
    )


def apply_status_transition_in_tx(
    conn: Connection[Any],
    *,
    grievance_lookup_sql: str,
    grievance_lookup_val: Any,
    actor_user_id: uuid.UUID,
    actor_role: str,
    actor_kind: str,
    payload: TransitionRequest,
) -> TransitionResponse:
    """Validate and apply a canonical status transition inside an active RLS transaction."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                g.id,
                g.tracking_ref,
                g.status,
                g.version,
                g.auto_resolution_allowed,
                g.resolved_at,
                g.closed_at
            FROM app.grievances g
            WHERE {grievance_lookup_sql}
            FOR UPDATE
            """,
            (grievance_lookup_val,),
        )
        row = cur.fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grievance not found or outside your operational scope.",
        )

    grievance_id = row[0]
    tracking_ref = str(row[1])
    from_status = str(row[2])
    current_version = int(row[3])
    auto_resolution_allowed = bool(row[4])
    resolved_at = row[5]
    closed_at = row[6]

    if payload.expected_version is not None and payload.expected_version != current_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Version conflict: expected {payload.expected_version}, "
                f"current is {current_version}."
            ),
        )

    allowed_targets = ALLOWED_TRANSITIONS.get(from_status, ())
    if payload.to_status not in allowed_targets:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Transition from {from_status} to {payload.to_status} is not permitted.",
        )

    if (
        payload.to_status == "RESOLVED"
        and not auto_resolution_allowed
        and actor_role not in {"supervisor", "admin"}
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Supervisor approval is required before resolving this grievance category.",
        )

    reason_code = (payload.reason_code or "").strip() or None
    safe_note = (payload.safe_note or "").strip() or None
    if payload.to_status in REASON_REQUIRED_TARGETS and not reason_code:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"reason_code is required when transitioning to {payload.to_status}.",
        )

    now = datetime.now(UTC)
    next_resolved_at = now if payload.to_status == "RESOLVED" else resolved_at
    next_closed_at = now if payload.to_status == "CLOSED" else closed_at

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
                RETURNING version, updated_at
                """,
                (
                    payload.to_status,
                    next_resolved_at,
                    next_closed_at,
                    now,
                    grievance_id,
                ),
            )
            upd_row = cur.fetchone()
            next_version = int(upd_row[0]) if upd_row else current_version
            updated_at = upd_row[1] if upd_row else now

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
                    payload.to_status,
                    actor_user_id,
                    actor_kind,
                    reason_code,
                    safe_note,
                ),
            )
            history_row = cur.fetchone()
            history_id = history_row[0] if history_row else uuid.uuid4()

        resolved_actor_kind = (
            staff_actor_kind(actor_kind)
            if actor_kind in {"officer", "supervisor", "admin"}
            else actor_kind
        )
        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=grievance_id,
                actor_user_id=actor_user_id,
                actor_kind=resolved_actor_kind,  # type: ignore[arg-type]
                action="grievance.status_transition",
                target_table="app.grievances",
                target_id=str(grievance_id),
                safe_metadata={
                    "from_status": from_status,
                    "to_status": payload.to_status,
                    "reason_code": reason_code,
                },
            ),
            allow_unprovisioned_fallback=False,
        )
    except (errors.InsufficientPrivilege, AuditPersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Database migration O3_supervisor_transitions.sql is required "
                "for supervisor updates."
            ),
        ) from exc

    return TransitionResponse(
        grievance_id=grievance_id,
        tracking_ref=tracking_ref,
        from_status=from_status,  # type: ignore[arg-type]
        to_status=payload.to_status,
        status_label=status_to_label(payload.to_status),
        version=next_version,
        status_history_id=history_id,
        resolved_at=next_resolved_at,
        closed_at=next_closed_at,
        updated_at=updated_at,
    )


def transition_grievance_status(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: TransitionRequest,
    settings: Settings,
) -> TransitionResponse:
    """Open an RLS transaction and execute a staff-initiated grievance status transition."""
    where_clause, lookup_val = _lookup_where(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        actor_role = _resolve_actor_role(conn, actor.user_id)
        actor_kind = "supervisor" if actor_role in {"supervisor", "admin"} else "officer"
        return apply_status_transition_in_tx(
            conn,
            grievance_lookup_sql=where_clause,
            grievance_lookup_val=lookup_val,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            actor_kind=actor_kind,
            payload=payload,
        )
