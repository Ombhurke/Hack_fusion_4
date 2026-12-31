"""Service layer for O10 Automatic SLA Escalation Rules."""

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
from app.features.audit.service import record_audit_event, staff_actor_kind
from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx
from app.features.sla.risk import (
    SlaRiskPrediction,
    load_category_historical_durations,
    predict_sla_deadline_risk,
)
from app.features.sla_escalation.schemas import (
    EscalationCandidateItem,
    EscalationEvaluateResponse,
    EscalationHistoryItem,
    EscalationListResponse,
    EscalationTier,
    GrievanceEscalationHistoryResponse,
    ManualEscalationRequest,
)

_ROLE_PRIORITY: dict[str, int] = {"admin": 2, "officer": 1}


def _resolve_actor_role(conn: Connection[Any], user_id: uuid.UUID) -> str:
    now = datetime.now(UTC)
    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT o10_role_exp")
                cur.execute(
                    """
                    SELECT role, expires_at
                    FROM app.staff_assignments
                    WHERE user_id = %s
                      AND is_active = true
                      AND role IN ('officer', 'admin')
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT o10_role_exp")
        except errors.UndefinedColumn:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o10_role_exp")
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
    valid_roles: list[str] = []
    for row in rows:
        if not row or not row[0]:
            continue
        if len(row) > 1 and isinstance(row[1], datetime):
            exp = row[1] if row[1].tzinfo else row[1].replace(tzinfo=UTC)
            if exp <= now:
                continue
        valid_roles.append(str(row[0]))
    if not valid_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active officer or admin role required.",
        )
    return max(valid_roles, key=lambda role: _ROLE_PRIORITY.get(role, 0))


def classify_escalation(
    *,
    now: datetime,
    canonical_status: str,
    priority: str,
    sla_due_at: datetime | None,
    critical_ack_due_at: datetime | None,
    risk_prediction: SlaRiskPrediction | None = None,
) -> tuple[EscalationTier, str, float] | None:
    """Return (tier, trigger_kind, hours_remaining) when escalation threshold triggers."""
    if canonical_status in {"RESOLVED", "CLOSED"}:
        return None

    if (
        priority == "CRITICAL"
        and critical_ack_due_at is not None
        and canonical_status in {"SUBMITTED", "TRIAGE_PENDING", "ASSIGNED"}
    ):
        ack_diff_hours = (critical_ack_due_at - now).total_seconds() / 3600.0
        if ack_diff_hours < 0:
            return ("L2_CRITICAL_ACK", "CRITICAL_ACK_BREACH", round(ack_diff_hours, 2))

    if sla_due_at is not None:
        due_diff_hours = (sla_due_at - now).total_seconds() / 3600.0
        if due_diff_hours < 0:
            return ("L2_OVERDUE", "SLA_RESOLUTION_BREACH", round(due_diff_hours, 2))
        if due_diff_hours <= 24.0:
            return ("L1_WARNING", "SLA_APPROACHING_24H", round(due_diff_hours, 2))
        if risk_prediction is not None and risk_prediction.risk_level == "AT_RISK":
            return ("L1_WARNING", "SLA_HISTORICAL_AT_RISK", round(due_diff_hours, 2))

    return None


def _scan_open_candidates(conn: Connection[Any], now: datetime) -> list[EscalationCandidateItem]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.status,
                g.priority,
                g.department_id,
                d.department_name,
                g.assigned_officer_id,
                g.sla_due_at,
                g.critical_ack_due_at,
                g.category_id,
                g.created_at
            FROM app.grievances g
            LEFT JOIN app.departments d ON d.id = g.department_id
            WHERE g.status NOT IN ('RESOLVED', 'CLOSED')
              AND (
                  g.sla_due_at IS NOT NULL
                  OR (
                      g.priority = 'CRITICAL'
                      AND g.critical_ack_due_at IS NOT NULL
                      AND g.critical_ack_due_at < %s
                  )
              )
            ORDER BY g.sla_due_at ASC NULLS LAST
            LIMIT 100
            """,
            (now,),
        )
        rows = cur.fetchall()

    is_real_db = isinstance(conn, Connection)
    hist_cache: dict[tuple[str, uuid.UUID | None, str], Any] = {}
    candidates: list[EscalationCandidateItem] = []
    for row in rows:
        created_at = row[11] if len(row) > 11 and isinstance(row[11], datetime) else None
        category_id = str(row[10]) if len(row) > 10 and row[10] is not None else None
        dept_id = row[5] if isinstance(row[5], uuid.UUID) else None
        priority = str(row[4])
        risk_pred: SlaRiskPrediction | None = None
        if row[8] is not None and created_at is not None:
            hist_stats = None
            if is_real_db and category_id:
                cache_key = (category_id, dept_id, priority.upper())
                if cache_key not in hist_cache:
                    hist_cache[cache_key] = load_category_historical_durations(
                        conn,
                        category_id=category_id,
                        department_id=dept_id,
                        priority=priority,
                    )
                hist_stats = hist_cache[cache_key]
            risk_pred = predict_sla_deadline_risk(
                created_at,
                row[8],
                now,
                canonical_status=str(row[3]),
                historical_stats=hist_stats,
            )

        match = classify_escalation(
            now=now,
            canonical_status=str(row[3]),
            priority=priority,
            sla_due_at=row[8],
            critical_ack_due_at=row[9],
            risk_prediction=risk_pred,
        )
        if match is None:
            continue
        tier, trigger_kind, hours_rem = match
        candidates.append(
            EscalationCandidateItem(
                grievance_id=row[0],
                tracking_ref=row[1],
                title=row[2],
                canonical_status=row[3],
                priority=priority,
                department_id=row[5],
                department_name=row[6],
                assigned_officer_id=row[7],
                sla_due_at=row[8],
                critical_ack_due_at=row[9],
                escalation_tier=tier,
                trigger_kind=trigger_kind,
                hours_remaining=hours_rem,
                risk_level=risk_pred.risk_level if risk_pred else None,
                risk_basis=risk_pred.basis if risk_pred else None,
                risk_explanation=risk_pred.explanation if risk_pred else None,
                historical_sample_size=risk_pred.sample_size if risk_pred else 0,
                median_resolution_hours=(risk_pred.median_resolution_hours if risk_pred else None),
            )
        )
    return candidates


def list_escalations(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    tier_filter: str | None = None,
) -> EscalationListResponse:
    """List current escalation candidates and persistence state."""
    now = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _resolve_actor_role(conn, actor.user_id)
        candidates = _scan_open_candidates(conn, now)
        if tier_filter:
            candidates = [c for c in candidates if c.escalation_tier == tier_filter]

        evaluation_mode: str = "persisted"
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT o10_check_escalations")
                cur.execute(
                    """
                    SELECT idempotency_key
                    FROM app.sla_escalations
                    WHERE created_at >= %s - interval '2 days'
                    """,
                    (now,),
                )
                keys = {str(row[0]) for row in cur.fetchall()}
                cur.execute("RELEASE SAVEPOINT o10_check_escalations")
            date_key = now.date().isoformat()
            for item in candidates:
                expected_key = f"{item.grievance_id}:{item.trigger_kind}:{date_key}"
                item.already_notified = expected_key in keys
        except errors.UndefinedTable, errors.InsufficientPrivilege:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT o10_check_escalations")
            evaluation_mode = "computed_migration_pending"

    return EscalationListResponse(
        evaluation_mode=evaluation_mode,  # type: ignore[arg-type]
        total=len(candidates),
        items=candidates,
    )


def evaluate_and_emit_escalations(
    actor: AuthenticatedCitizen,
    settings: Settings,
) -> EscalationEvaluateResponse:
    """Evaluate active SLA rules and emit idempotent escalation notifications."""
    now = datetime.now(UTC)
    date_key = now.date().isoformat()
    newly_escalated = 0
    duplicate_skipped = 0
    mode: str = "persisted"

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        actor_role = _resolve_actor_role(conn, actor.user_id)
        candidates = _scan_open_candidates(conn, now)

        for item in candidates:
            idem_key = f"{item.grievance_id}:{item.trigger_kind}:{date_key}"
            safe_msg = (
                f"SLA escalation ({item.escalation_tier}) for {item.tracking_ref}: "
                f"{item.trigger_kind}."
            )
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT o10_emit_esc")
                    cur.execute(
                        """
                        SELECT escalation_id, notification_id, already_existed
                        FROM app.emit_sla_escalation(%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            item.grievance_id,
                            item.escalation_tier,
                            item.trigger_kind,
                            actor.user_id if actor_role in {"officer", "admin"} else None,
                            safe_msg,
                            idem_key,
                        ),
                    )
                    res_row = cur.fetchone()
                    cur.execute("RELEASE SAVEPOINT o10_emit_esc")
                existed = bool(res_row[2]) if res_row else False
                if existed:
                    duplicate_skipped += 1
                    item.already_notified = True
                else:
                    newly_escalated += 1
                    item.already_notified = True
                    try_emit_domain_event_in_tx(
                        conn,
                        aggregate_type="grievance",
                        aggregate_id=item.grievance_id,
                        event_type="sla.escalated",
                        correlation_id=uuid.uuid5(
                            uuid.NAMESPACE_URL, f"loksuno-sla:{idem_key}"
                        ),
                        actor_kind=staff_actor_kind(actor_role),
                        actor_id=str(actor.user_id),
                        idempotency_key=f"sla.escalated:{idem_key}",
                        safe_payload={
                            "grievance_id": str(item.grievance_id),
                            "tracking_ref": item.tracking_ref,
                            "escalation_tier": str(item.escalation_tier),
                            "trigger_kind": str(item.trigger_kind),
                            "audience": "officer",
                        },
                    )
            except errors.UndefinedFunction, errors.UndefinedTable, errors.InsufficientPrivilege:
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT o10_emit_esc")
                mode = "dry_run_migration_pending"

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=None,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="sla.escalation_evaluated",
                target_table="app.grievances",
                target_id=date_key,
                safe_metadata={
                    "evaluated_count": len(candidates),
                    "newly_escalated_count": newly_escalated,
                    "duplicate_skipped_count": duplicate_skipped,
                    "mode": mode,
                },
            ),
            allow_unprovisioned_fallback=False,
        )

    return EscalationEvaluateResponse(
        evaluation_mode=mode,  # type: ignore[arg-type]
        evaluated_count=len(candidates),
        newly_escalated_count=newly_escalated,
        duplicate_skipped_count=duplicate_skipped,
        items=candidates,
    )


def manual_escalate_grievance(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: ManualEscalationRequest,
    settings: Settings,
) -> EscalationHistoryItem:
    """Persist an authorized manual SLA escalation with mandatory reason & audit trail."""
    from app.features.officer_dashboard.service import (
        _lookup_grievance_filter,
        pick_primary_role,
        resolve_staff_scopes,
    )

    reason = payload.reason.strip()
    if len(reason) < 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Escalation reason of at least 5 characters is required.",
        )

    now = datetime.now(UTC)
    where_clause, lookup_val = _lookup_grievance_filter(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        row = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref, g.department_id, g.jurisdiction_id, g.status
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
        g_id, tracking_ref, dept_id, jur_id, cur_status = row
        matching = [
            s
            for s in scopes
            if s.department_id == dept_id
            and (s.jurisdiction_id is None or s.jurisdiction_id == jur_id or s.role == "admin")
        ]
        if not matching:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to escalate grievances outside your jurisdiction.",
            )
        actor_role = pick_primary_role(matching)
        if str(cur_status) in ("RESOLVED", "CLOSED"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot escalate terminal grievance ({cur_status}).",
            )

        idem_key = f"manual:{g_id}:{payload.tier}:{now.strftime('%Y%m%d%H%M%S%f')}"
        safe_msg = f"Manual SLA escalation ({payload.tier}) on {tracking_ref}: {reason}"
        esc_id = uuid.uuid4()
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g2_manual_esc")
                cur.execute(
                    """
                    SELECT escalation_id, notification_id, already_existed
                    FROM app.emit_sla_escalation(%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        g_id,
                        payload.tier,
                        "MANUAL_OFFICER_ESCALATION",
                        actor.user_id,
                        safe_msg,
                        idem_key,
                    ),
                )
                er = cur.fetchone()
                if er and er[0]:
                    esc_id = er[0]
                cur.execute("RELEASE SAVEPOINT g2_manual_esc")
        except (errors.UndefinedFunction, errors.UndefinedTable, errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g2_manual_esc")

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="sla.manual_escalation",
                target_table="app.sla_escalations",
                target_id=str(esc_id),
                safe_metadata={
                    "tracking_ref": str(tracking_ref),
                    "escalation_tier": payload.tier,
                    "trigger_kind": "MANUAL_OFFICER_ESCALATION",
                    "reason": reason,
                    "actor_role": actor_role,
                },
            ),
            allow_unprovisioned_fallback=False,
        )

    return EscalationHistoryItem(
        id=esc_id,
        escalation_tier=payload.tier,
        trigger_kind="MANUAL_OFFICER_ESCALATION",
        escalation_reason=reason,
        escalated_by_role=actor_role,
        acknowledged_at=None,
        created_at=now,
    )


def get_grievance_escalation_history(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> GrievanceEscalationHistoryResponse:
    """Return chronological persisted & audit SLA escalation events for a grievance."""
    from app.features.officer_dashboard.service import (
        _lookup_grievance_filter,
        resolve_staff_scopes,
    )

    where_clause, lookup_val = _lookup_grievance_filter(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        resolve_staff_scopes(conn, actor.user_id)
        g_row = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref
            FROM app.grievances g
            WHERE {where_clause};
            """,
            (lookup_val,),
        ).fetchone()
        if g_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )
        g_id, tracking_ref = g_row

        esc_rows: list[tuple[Any, ...]] = []
        if isinstance(conn, Connection):
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT g2_esc_hist_tbl")
                    cur.execute(
                        """
                        SELECT id, escalation_tier, trigger_kind, escalation_reason,
                               acknowledged_at, created_at
                        FROM app.sla_escalations
                        WHERE grievance_id = %s
                        ORDER BY created_at DESC;
                        """,
                        (g_id,),
                    )
                    esc_rows = cur.fetchall()
                    cur.execute("RELEASE SAVEPOINT g2_esc_hist_tbl")
            except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT g2_esc_hist_tbl")

        audit_rows = conn.execute(
            """
            SELECT id, actor_kind, safe_metadata, occurred_at
            FROM app.audit_events
            WHERE grievance_id = %s
              AND action = 'sla.manual_escalation'
            ORDER BY occurred_at DESC;
            """,
            (g_id,),
        ).fetchall()

    manual_reasons_by_target: dict[str, tuple[str | None, str | None]] = {}
    items: list[EscalationHistoryItem] = []
    seen_ids: set[uuid.UUID] = set()

    for _aid, a_kind, meta, _occ in audit_rows:
        m = meta if isinstance(meta, dict) else {}
        reason = str(m.get("reason")) if m.get("reason") else None
        tid_raw = str(m.get("target_id") or "")
        if tid_raw:
            manual_reasons_by_target[tid_raw] = (reason, str(a_kind))

    for r in esc_rows:
        eid = r[0]
        seen_ids.add(eid)
        audit_reason, audit_role = manual_reasons_by_target.get(str(eid), (None, None))
        items.append(
            EscalationHistoryItem(
                id=eid,
                escalation_tier=str(r[1]),
                trigger_kind=str(r[2]),
                escalation_reason=(str(r[3]) if r[3] else audit_reason),
                escalated_by_role=audit_role,
                acknowledged_at=r[4],
                created_at=r[5],
            )
        )

    for aid, a_kind, meta, occ in audit_rows:
        if aid in seen_ids:
            continue
        m = meta if isinstance(meta, dict) else {}
        tid_str = str(m.get("target_id") or "")
        if any(str(i.id) == tid_str for i in items):
            # Enrich existing item if missing reason
            for idx, existing in enumerate(items):
                if str(existing.id) == tid_str and not existing.escalation_reason:
                    items[idx] = existing.model_copy(
                        update={
                            "escalation_reason": m.get("reason"),
                            "escalated_by_role": str(a_kind),
                        }
                    )
            continue
        items.append(
            EscalationHistoryItem(
                id=aid,
                escalation_tier=str(m.get("escalation_tier") or "L2_OVERDUE"),
                trigger_kind=str(m.get("trigger_kind") or "MANUAL_OFFICER_ESCALATION"),
                escalation_reason=str(m.get("reason")) if m.get("reason") else None,
                escalated_by_role=str(a_kind),
                acknowledged_at=None,
                created_at=occ,
            )
        )

    items.sort(key=lambda x: x.created_at, reverse=True)
    current_level = items[0].escalation_tier if items else None
    return GrievanceEscalationHistoryResponse(
        grievance_id=g_id,
        tracking_ref=str(tracking_ref),
        current_escalation_level=current_level,
        items=items,
    )
