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
    EscalationListResponse,
    EscalationTier,
)

_ROLE_PRIORITY: dict[str, int] = {"admin": 3, "supervisor": 2, "officer": 1}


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
                      AND role IN ('officer', 'supervisor', 'admin')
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
                      AND role IN ('officer', 'supervisor', 'admin')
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
                  AND role IN ('officer', 'supervisor', 'admin')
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
            detail="Active officer or supervisor role required.",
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
                            actor.user_id if actor_role in {"supervisor", "admin"} else None,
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
