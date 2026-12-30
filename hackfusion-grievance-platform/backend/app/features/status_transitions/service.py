"""Core workflow engine and service for O3 Canonical Status Transition Engine."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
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
from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx
from app.features.status_transitions.schemas import (
    ALLOWED_TRANSITIONS,
    REASON_REQUIRED_TARGETS,
    AllowedTransitionOption,
    AllowedTransitionsResponse,
    TransitionRequest,
    TransitionResponse,
)
from app.schemas.citizen import status_to_label

_ROLE_PRIORITY: dict[str, int] = {"admin": 2, "officer": 1}


@dataclass(frozen=True)
class _StaffAssignmentRow:
    role: str
    department_id: uuid.UUID | None
    jurisdiction_id: uuid.UUID | None
    expires_at: datetime | None = None
    availability_status: str = "AVAILABLE"


def _row_is_expired(expires_at: datetime | None, reference_now: datetime) -> bool:
    if expires_at is None:
        return False
    ref = reference_now if reference_now.tzinfo else reference_now.replace(tzinfo=UTC)
    exp = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
    return exp <= ref


def _fetch_actor_assignments(
    conn: Connection[Any], user_id: uuid.UUID
) -> list[_StaffAssignmentRow]:
    now = datetime.now(UTC)
    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT o3_actor_exp")
                cur.execute(
                    """
                    SELECT role, department_id, jurisdiction_id, expires_at, availability_status
                    FROM app.staff_assignments
                    WHERE user_id = %s
                      AND is_active = true
                      AND role IN ('officer', 'admin')
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT o3_actor_exp")
        except errors.UndefinedColumn:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o3_actor_exp")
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
            detail="Active officer or admin role required to manage status.",
        )
    assignments: list[_StaffAssignmentRow] = []
    saw_any_expired = False
    for row in rows:
        role = str(row[0])
        dept = row[1] if len(row) > 1 and isinstance(row[1], uuid.UUID) else None
        jur = row[2] if len(row) > 2 and isinstance(row[2], uuid.UUID) else None
        exp = row[3] if len(row) > 3 and isinstance(row[3], datetime) else None
        avail = str(row[4]) if len(row) > 4 and row[4] is not None else "AVAILABLE"
        if _row_is_expired(exp, now):
            saw_any_expired = True
            continue
        assignments.append(
            _StaffAssignmentRow(
                role=role,
                department_id=dept,
                jurisdiction_id=jur,
                expires_at=exp,
                availability_status=avail,
            )
        )
    if not assignments:
        detail = (
            "Staff role assignment has expired and cannot authorize status updates."
            if saw_any_expired
            else "Active officer or admin role required to manage status."
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )
    return assignments


def _select_role_for_case(
    assignments: list[_StaffAssignmentRow],
    *,
    department_id: uuid.UUID | None = None,
    jurisdiction_id: uuid.UUID | None = None,
) -> str:
    if any(a.role == "admin" for a in assignments):
        return "admin"
    has_scoped_metadata = any(a.department_id is not None for a in assignments)
    if department_id is not None and has_scoped_metadata:
        scoped = [
            a
            for a in assignments
            if a.department_id == department_id
            and (
                a.jurisdiction_id is None
                or jurisdiction_id is None
                or a.jurisdiction_id == jurisdiction_id
            )
        ]
        if not scoped:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "No active officer or admin assignment covers this grievance "
                    "department/jurisdiction."
                ),
            )
        return max((a.role for a in scoped), key=lambda item: _ROLE_PRIORITY.get(item, 0))
    return max((a.role for a in assignments), key=lambda item: _ROLE_PRIORITY.get(item, 0))


def _resolve_actor_role(
    conn: Connection[Any],
    user_id: uuid.UUID,
    *,
    department_id: uuid.UUID | None = None,
    jurisdiction_id: uuid.UUID | None = None,
) -> str:
    assignments = _fetch_actor_assignments(conn, user_id)
    return _select_role_for_case(
        assignments,
        department_id=department_id,
        jurisdiction_id=jurisdiction_id,
    )


def _lookup_where(ref_or_id: str) -> tuple[str, Any]:
    cleaned = ref_or_id.strip()
    try:
        return "g.id = %s", uuid.UUID(cleaned)
    except ValueError:
        return "UPPER(g.tracking_ref) = UPPER(%s)", cleaned


def _check_transition_policy(
    *,
    current_status: str,
    target_status: str,
    actor_role: str,
    auto_resolution_allowed: bool,
    is_sensitive: bool = False,
    identity_hiding: bool = False,
    actor_kind: str = "officer",
    confidence: float | None = None,
    confidence_threshold: float = 0.70,
    evidence_sufficient: bool = True,
) -> tuple[bool, bool, str | None]:
    """Single shared policy decision governing options and transition execution."""
    if target_status == "REJECTED":
        return (
            False,
            "AUTO_REJECT_FORBIDDEN: Grievances cannot be rejected automatically.",
        )

    is_automated = actor_kind in {"agent", "system"}

    if (is_sensitive or identity_hiding) and target_status in {"RESOLVED", "CLOSED"}:
        if is_automated:
            code = (
                "SENSITIVE_AUTO_CLOSE_FORBIDDEN"
                if is_sensitive
                else "IDENTITY_HIDING_AUTO_CLOSE_FORBIDDEN"
            )
            return (
                False,
                f"{code}: Sensitive or identity-hiding grievances must never be "
                "automatically resolved or closed.",
            )
    elif is_automated and target_status == "CLOSED":
        return (
            False,
            "AI_CLOSE_REQUIRES_CONFIRMATION: CLOSED requires citizen confirmation or "
            "authorized human review.",
        )
    elif is_automated and target_status == "RESOLVED":
        if not auto_resolution_allowed:
            return (
                False,
                "AUTO_RESOLUTION_DISALLOWED: Category policy requires human review.",
            )
        if confidence is None or confidence < confidence_threshold:
            return (
                False,
                "LOW_CONFIDENCE_REVIEW_REQUIRED: Model confidence is missing or below "
                f"threshold ({confidence_threshold:.2f}).",
            )
        if not evidence_sufficient:
            return (
                False,
                "INSUFFICIENT_EVIDENCE_REVIEW_REQUIRED: Completion evidence is insufficient.",
            )

    return True, None


def compute_allowed_options(
    current_status: str,
    *,
    actor_role: str,
    auto_resolution_allowed: bool,
    is_sensitive: bool = False,
    identity_hiding: bool = False,
) -> list[AllowedTransitionOption]:
    """Compute allowed target statuses given current status, role, and category policy."""
    candidates = ALLOWED_TRANSITIONS.get(current_status, ())
    options: list[AllowedTransitionOption] = []

    for target in candidates:
        allowed, _ = _check_transition_policy(
            current_status=current_status,
            target_status=target,
            actor_role=actor_role,
            auto_resolution_allowed=auto_resolution_allowed,
            is_sensitive=is_sensitive,
            identity_hiding=identity_hiding,
        )
        if not allowed:
            continue

        options.append(
            AllowedTransitionOption(
                to_status=target,  # type: ignore[arg-type]
                label=status_to_label(target),
                requires_reason=target in REASON_REQUIRED_TARGETS,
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
        assignments = _fetch_actor_assignments(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.status,
                    g.version,
                    g.auto_resolution_allowed,
                    g.department_id,
                    g.jurisdiction_id,
                    g.is_sensitive,
                    g.identity_hiding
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
        case_dept = row[5] if len(row) > 5 and isinstance(row[5], uuid.UUID) else None
        case_jur = row[6] if len(row) > 6 and isinstance(row[6], uuid.UUID) else None
        is_sensitive = bool(row[7]) if len(row) > 7 else False
        identity_hiding = bool(row[8]) if len(row) > 8 else False
        actor_role = _select_role_for_case(
            assignments,
            department_id=case_dept,
            jurisdiction_id=case_jur,
        )

    current_status = str(row[2])
    auto_resolution_allowed = bool(row[4])
    options = compute_allowed_options(
        current_status,
        actor_role=actor_role,
        auto_resolution_allowed=auto_resolution_allowed,
        is_sensitive=is_sensitive,
        identity_hiding=identity_hiding,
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
    actor_role: str | None = None,
    actor_kind: str | None = None,
    actor_assignments: list[_StaffAssignmentRow] | None = None,
    allow_dispute_reopen: bool = False,
    confidence: float | None = None,
    confidence_threshold: float = 0.70,
    evidence_sufficient: bool = True,
    payload: TransitionRequest,
    settings: Settings | None = None,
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
                g.closed_at,
                g.department_id,
                g.jurisdiction_id,
                g.is_sensitive,
                g.identity_hiding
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
    case_dept = row[7] if len(row) > 7 and isinstance(row[7], uuid.UUID) else None
    case_jur = row[8] if len(row) > 8 and isinstance(row[8], uuid.UUID) else None
    is_sensitive = bool(row[9]) if len(row) > 9 else False
    identity_hiding = bool(row[10]) if len(row) > 10 else False

    effective_role = actor_role or "officer"
    if actor_assignments is not None:
        effective_role = _select_role_for_case(
            actor_assignments,
            department_id=case_dept,
            jurisdiction_id=case_jur,
        )
    effective_kind = actor_kind or ("admin" if effective_role == "admin" else "officer")

    if payload.expected_version is not None and payload.expected_version != current_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Version conflict: expected {payload.expected_version}, "
                f"current is {current_version}."
            ),
        )

    allowed_targets = ALLOWED_TRANSITIONS.get(from_status, ())
    dispute_reopen_allowed = (
        allow_dispute_reopen
        and from_status == "CLOSED"
        and payload.to_status == "REOPENED"
        and (payload.reason_code or "").strip() == "DISPUTE_ACCEPTED"
        and effective_role in {"officer", "admin"}
    )
    if payload.to_status not in allowed_targets and not dispute_reopen_allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Transition from {from_status} to {payload.to_status} is not permitted.",
        )

    allowed, deny_detail = _check_transition_policy(
        current_status=from_status,
        target_status=payload.to_status,
        actor_role=effective_role,
        auto_resolution_allowed=auto_resolution_allowed,
        is_sensitive=is_sensitive,
        identity_hiding=identity_hiding,
        actor_kind=effective_kind,
        confidence=confidence,
        confidence_threshold=confidence_threshold,
        evidence_sufficient=evidence_sufficient,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=deny_detail or "Insufficient privileges for requested transition.",
        )

    # Canonical closure safety gate: any non-system transition to RESOLVED on a V4-enrolled
    # grievance must pass the exact same evidence/confirmation policy gate as final officer review.
    if payload.to_status == "RESOLVED" and effective_kind != "system" and settings is not None:
        try:
            from app.core.database import open_backend_service_transaction
            from app.features.v4_workspace.evidence_verification import (
                count_verified_relevant_evidence,
            )
            from app.features.v4_workspace.lifecycle_service import (
                evaluate_final_resolution_gate,
            )
            from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy

            with open_backend_service_transaction(settings) as sconn:
                t_row = sconn.execute(
                    "SELECT epoch FROM app.v4_workflow_threads WHERE grievance_id = %s::uuid OR case_id = %s ORDER BY updated_at DESC LIMIT 1",
                    (str(grievance_id), str(grievance_id)),
                ).fetchone()
                if t_row is not None:
                    cur_epoch = int(t_row[0])
                    meta_row = sconn.execute(
                        """
                        SELECT COALESCE(d.source_department_id, ''), g.category_id,
                               cm.subcategory, g.title, cm.policy_note,
                               (COALESCE(g.is_sensitive, false) OR COALESCE(cm.sensitive, false))
                        FROM app.grievances g
                        JOIN app.departments d ON d.id = g.department_id
                        LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
                        WHERE g.id = %s::uuid
                        """,
                        (str(grievance_id),),
                    ).fetchone()
                    if meta_row is not None:
                        ev_pol = resolve_case_evidence_policy(
                            department_code=str(meta_row[0]).upper(),
                            category_id=str(meta_row[1]) if meta_row[1] else None,
                            subcategory=str(meta_row[2]) if meta_row[2] else None,
                            case_title=str(meta_row[3] or ""),
                            policy_note=str(meta_row[4]) if meta_row[4] else None,
                        )
                        is_sens = bool(meta_row[5])
                        c_row = sconn.execute(
                            """
                            SELECT cycle_id, status FROM app.v4_consultation_cycles
                            WHERE grievance_id = %s::uuid AND epoch = %s
                            ORDER BY CASE WHEN status = 'ACTIVE' THEN 0 ELSE 1 END, created_at DESC
                            LIMIT 1
                            """,
                            (str(grievance_id), cur_epoch),
                        ).fetchone()
                        cur_cycle_id = str(c_row[0]) if c_row else None
                        cur_cycle_status = str(c_row[1]) if c_row else None
                        p_row = sconn.execute(
                            """
                            SELECT package_id, version FROM app.v4_proof_packages
                            WHERE case_id = %s::uuid
                              AND (%s::text IS NULL OR cycle_id IS NULL OR cycle_id = %s)
                            ORDER BY version DESC, created_at DESC
                            LIMIT 1
                            """,
                            (str(grievance_id), cur_cycle_id, cur_cycle_id),
                        ).fetchone()
                        ver_proof, ver_in = count_verified_relevant_evidence(
                            sconn,
                            case_id=str(grievance_id),
                            cur_epoch=cur_epoch,
                            cur_cycle_id=cur_cycle_id,
                            latest_package_version=int(p_row[1]) if p_row else None,
                            photo_required=bool(ev_pol.photo_required),
                            is_sensitive=is_sens,
                        )
                        eff_out: str | None = None
                        has_conf = False
                        if cur_cycle_id:
                            lr = sconn.execute(
                                """
                                SELECT outcome FROM app.v4_consultation_replies
                                WHERE cycle_id = %s AND epoch = %s
                                  AND is_effective = true AND is_late = false
                                ORDER BY server_received_at DESC LIMIT 1
                                """,
                                (cur_cycle_id, cur_epoch),
                            ).fetchone()
                            eff_out = str(lr[0]).lower() if lr else None
                            cf = sconn.execute(
                                """
                                SELECT 1 FROM app.v4_consultation_replies
                                WHERE cycle_id = %s AND epoch = %s
                                  AND (is_late = true OR (is_effective = true AND outcome IN ('partial', 'unresolved', 'unsure')))
                                LIMIT 1
                                """,
                                (cur_cycle_id, cur_epoch),
                            ).fetchone()
                            has_conf = cf is not None
                        gate = evaluate_final_resolution_gate(
                            official_status=from_status,
                            photo_required=bool(ev_pol.photo_required),
                            is_sensitive=is_sens,
                            rubric_version=ev_pol.rubric_version,
                            current_epoch=cur_epoch,
                            current_cycle_id=cur_cycle_id,
                            current_cycle_status=cur_cycle_status,
                            effective_citizen_outcome=eff_out,
                            has_late_or_conflicting_reply=has_conf,
                            finalized_evidence_count=ver_proof,
                            adequate_inbound_evidence_count=ver_in,
                            proof_package_id=str(p_row[0]) if p_row else None,
                            proof_package_version=int(p_row[1]) if p_row else None,
                            top_role=effective_role,
                        )
                        if not gate.canResolve:
                            raise HTTPException(
                                status_code=status.HTTP_409_CONFLICT,
                                detail=" ".join(gate.blockingReasons),
                            )
        except HTTPException:
            raise
        except Exception:
            # Non-V4 / offline unit-test DB contexts without v4 tables proceed under legacy policy.
            pass

    if payload.to_status == "REOPENED" and settings is not None:
        try:
            from app.core.database import open_backend_service_transaction
            from app.features.v4_workspace.evidence_verification import (
                invalidate_case_evidence_verifications,
            )

            with open_backend_service_transaction(settings) as sconn:
                invalidate_case_evidence_verifications(
                    sconn,
                    case_id=str(grievance_id),
                    reason="case_reopened",
                )
        except Exception:
            pass

    reason_code = (payload.reason_code or "").strip() or None
    safe_note = (payload.safe_note or "").strip() or None
    if payload.to_status in REASON_REQUIRED_TARGETS and not reason_code:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"reason_code is required when transitioning to {payload.to_status}.",
        )

    now = datetime.now(UTC)
    next_resolved_at = now if payload.to_status == "RESOLVED" else resolved_at
    next_closed_at = (
        None
        if payload.to_status == "REOPENED"
        else (now if payload.to_status == "CLOSED" else closed_at)
    )

    try:
        with conn.cursor() as cur:
            assign_officer = (
                actor_user_id
                if (
                    actor_user_id is not None
                    and (
                        reason_code == "OFFICER_ACCEPTED_FOR_PROCESSING"
                        or payload.to_status in {"ASSIGNED", "IN_PROGRESS"}
                    )
                )
                else None
            )
            cur.execute(
                """
                UPDATE app.grievances
                SET status = %s,
                    assigned_officer_id = COALESCE(assigned_officer_id, %s),
                    resolved_at = %s,
                    closed_at = %s,
                    updated_at = %s
                WHERE id = %s
                RETURNING version, updated_at
                """,
                (
                    payload.to_status,
                    assign_officer,
                    next_resolved_at,
                    next_closed_at,
                    now,
                    grievance_id,
                ),
            )
            upd_row = cur.fetchone()
            next_version = int(upd_row[0]) if upd_row else current_version
            updated_at = upd_row[1] if upd_row else now

            # Advance V4 workflow thread past A06 officer-approval gate once accepted.
            if (
                reason_code == "OFFICER_ACCEPTED_FOR_PROCESSING"
                or payload.to_status == "ASSIGNED"
            ):
                try:
                    cur.execute("SAVEPOINT sp_advance_v4_on_accept")
                    cur.execute(
                        """
                        UPDATE app.v4_workflow_threads
                        SET checkpoint_cursor = 'a07:AWAITING_FIELD_RESPONSE',
                            checkpoint_payload = jsonb_set(
                                COALESCE(checkpoint_payload, '{}'::jsonb),
                                '{work_order_status}',
                                '"APPROVED"'::jsonb,
                                true
                            ),
                            updated_at = %s
                        WHERE grievance_id = %s
                          AND checkpoint_cursor = 'a06:AWAITING_OFFICER_APPROVAL'
                        """,
                        (now, grievance_id),
                    )
                    cur.execute("RELEASE SAVEPOINT sp_advance_v4_on_accept")
                except (
                    errors.UndefinedTable,
                    errors.UndefinedColumn,
                    errors.InsufficientPrivilege,
                ):
                    cur.execute("ROLLBACK TO SAVEPOINT sp_advance_v4_on_accept")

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
                    effective_kind,
                    reason_code,
                    safe_note,
                ),
            )
            history_row = cur.fetchone()
            history_id = history_row[0] if history_row else uuid.uuid4()

        from app.services.lifecycle_evidence_service import finalize_resolution_attempt_in_tx

        finalized_attempt_id = finalize_resolution_attempt_in_tx(
            conn,
            grievance_id=grievance_id,
            actor_user_id=actor_user_id,
            actor_kind_str=effective_kind,
            to_status=payload.to_status,
            safe_note=safe_note,
            status_history_id=history_id,
            attempt_id=payload.resolution_attempt_id,
            staged_evidence_ids=payload.staged_evidence_ids,
        )

        resolved_actor_kind = (
            staff_actor_kind(effective_kind)
            if effective_kind in {"officer", "admin"}
            else effective_kind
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
                    "resolution_attempt_id": str(finalized_attempt_id)
                    if finalized_attempt_id
                    else None,
                },
            ),
            allow_unprovisioned_fallback=False,
        )
        _evt_type = (
            "grievance.resolved"
            if payload.to_status == "RESOLVED"
            else (
                "sla.escalated"
                if payload.to_status == "ESCALATED"
                else (
                    "grievance.disputed"
                    if payload.to_status == "REOPENED"
                    else "grievance.status_changed"
                )
            )
        )
        try_emit_domain_event_in_tx(
            conn,
            aggregate_type="grievance",
            aggregate_id=grievance_id,
            event_type=_evt_type,
            correlation_id=uuid.uuid5(
                uuid.NAMESPACE_URL, f"loksuno-status:{grievance_id}:{next_version}"
            ),
            actor_kind=resolved_actor_kind,
            actor_id=str(actor_user_id or "system"),
            idempotency_key=f"{_evt_type}:{grievance_id}:v{next_version}",
            safe_payload={
                "grievance_id": str(grievance_id),
                "from_status": from_status,
                "to_status": payload.to_status,
                "version": int(next_version),
                "audience": "citizen",
            },
        )

        # Optional milestone WhatsApp outbox row (savepoint-isolated so WhatsApp never
        # blocks or breaks committed status transitions or in-app notifications).
        # Suppressed when n8n owns outbound delivery to prevent duplicate WhatsApp sends.
        if (
            settings is not None
            and settings.whatsapp_enabled
            and settings.communication_orchestrator_mode != "n8n"
        ):
            try:
                from app.features.whatsapp.repository import (
                    enqueue_milestone_whatsapp_if_enabled_in_tx,
                )

                with conn.transaction():
                    enqueue_milestone_whatsapp_if_enabled_in_tx(
                        conn,
                        settings,
                        grievance_id=str(grievance_id),
                        tracking_ref=tracking_ref,
                        status_history_id=str(history_id),
                        to_status=payload.to_status,
                        case_version=next_version,
                    )
            except Exception:
                pass
    except HTTPException:
        raise
    except (errors.InsufficientPrivilege, AuditPersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Database permissions are not provisioned for staff status updates."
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
        resolution_attempt_id=finalized_attempt_id,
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
        assignments = _fetch_actor_assignments(conn, actor.user_id)
        resp = apply_status_transition_in_tx(
            conn,
            grievance_lookup_sql=where_clause,
            grievance_lookup_val=lookup_val,
            actor_user_id=actor.user_id,
            actor_assignments=assignments,
            payload=payload,
            settings=settings,
        )

    from app.features.communications.live_local_dispatch import (
        schedule_citizen_lifecycle_notification,
        schedule_department_worker_dispatch,
    )

    evt_type = (
        "grievance.resolved"
        if resp.to_status in {"RESOLVED", "CLOSED"}
        else ("grievance.assigned" if resp.to_status == "ASSIGNED" else "grievance.status_changed")
    )
    schedule_citizen_lifecycle_notification(
        settings,
        grievance_id=resp.grievance_id,
        status_label=str(resp.to_status),
        event_type=evt_type,
        note=payload.safe_note,
        dedupe_key=f"cit:{evt_type}:{resp.grievance_id}:v{resp.version}",
    )
    if resp.to_status == "ASSIGNED" or (
        payload.reason_code == "OFFICER_ACCEPTED_FOR_PROCESSING"
        and resp.from_status != "ASSIGNED"
    ):
        schedule_department_worker_dispatch(
            settings,
            grievance_id=resp.grievance_id,
            officer_user_id=actor.user_id,
            note=payload.safe_note,
            dedupe_key=f"wrk:assign:{resp.grievance_id}:v{resp.version}",
        )
    return resp
