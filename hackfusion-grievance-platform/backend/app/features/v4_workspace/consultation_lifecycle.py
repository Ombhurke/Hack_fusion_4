"""Atomic, idempotent B05 citizen verification wait, reply reconciliation & timeout escalation.

Invariants:
- Opening verification is atomic & idempotent: an existing ACTIVE cycle is recovered (never
  replaced, and its `citizen_due_at` deadline is never extended/reset).
- Every ACTIVE cycle owns a durable `app.v4_workflow_waits` row (`EVENT_OR_TIMER`,
  `CITIZEN_CONSULTATION_RESPONSE`, `wake_at=citizen_due_at`,
  `pinned_graph_revision='v4-b05-consultation-wait-v1'`).
- On citizen reply (`confirm | partial | unresolved | unsure`): reconciles against exact case,
  epoch, cycle & evidence version, wakes the durable wait once, preserves history, never
  auto-resolves, and routes disputes/uncertainty/late replies to officer/admin review.
- On timeout (`citizen_due_at <= now()`): reconciles already-received replies first; if none,
  marks cycle `EXPIRED`, escalates to `app.v4_independent_review_entries` (idempotent), and
  NEVER auto-resolves.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction

logger = logging.getLogger("loksuno.v4.consultation_lifecycle")

CONSULTATION_WAIT_REVISION = "v4-b05-consultation-wait-v1"
CONSULTATION_EVENT_KIND = "CITIZEN_CONSULTATION_RESPONSE"


def ensure_active_consultation_wait_in_tx(
    conn: Any,
    *,
    thread_id: str,
    case_id: str,
    incident_id: str | None,
    cycle_id: str,
    epoch: int,
    citizen_due_at: datetime,
) -> tuple[str, bool]:
    """Ensure exactly one active durable wait exists for `(thread_id, cycle_id)`.

    Returns `(wait_id, created)`. Never modifies an existing wait's `wake_at`.
    """
    existing = conn.execute(
        """
        SELECT id::text
        FROM app.v4_workflow_waits
        WHERE thread_id = %s::uuid
          AND wait_kind = 'EVENT_OR_TIMER'
          AND COALESCE(cycle_id, '') = %s
          AND status = 'WAITING'
        LIMIT 1
        """,
        (thread_id, cycle_id),
    ).fetchone()
    if existing is not None:
        return str(existing[0]), False

    ins = conn.execute(
        """
        INSERT INTO app.v4_workflow_waits (
            thread_id, case_id, incident_id, cycle_id,
            wait_kind, resume_event_kind, pinned_epoch,
            pinned_graph_revision, wake_at, status
        ) VALUES (
            %s::uuid, %s, %s, %s,
            'EVENT_OR_TIMER', %s, %s,
            %s, %s, 'WAITING'
        )
        RETURNING id::text
        """,
        (
            thread_id,
            case_id,
            incident_id,
            cycle_id,
            CONSULTATION_EVENT_KIND,
            epoch,
            CONSULTATION_WAIT_REVISION,
            citizen_due_at,
        ),
    ).fetchone()
    return str(ins[0]), True


def recover_missing_consultation_waits(settings: Settings | None = None) -> int:
    """Idempotently attach missing durable waits to any ACTIVE consultation cycle.

    Never replaces an active cycle and never extends or resets its deadline.
    """
    cfg = settings or get_settings()
    recovered = 0
    with open_backend_service_transaction(cfg) as conn:
        rows = conn.execute(
            """
            SELECT c.cycle_id, c.grievance_id::text, c.epoch, c.citizen_due_at,
                   t.id::text, t.status, t.checkpoint_cursor
            FROM app.v4_consultation_cycles c
            JOIN app.grievances g ON g.id = c.grievance_id
            JOIN app.v4_workflow_threads t
              ON (t.grievance_id = c.grievance_id OR t.case_id = c.grievance_id::text)
            WHERE c.status = 'ACTIVE'
              AND g.status NOT IN ('RESOLVED', 'CLOSED')
              AND NOT EXISTS (
                  SELECT 1 FROM app.v4_workflow_waits w
                  WHERE w.thread_id = t.id
                    AND w.cycle_id = c.cycle_id
                    AND w.status IN ('WAITING', 'WOKEN_BY_EVENT', 'WOKEN_BY_TIMER')
              )
              AND NOT EXISTS (
                  SELECT 1 FROM app.v4_consultation_replies r
                  WHERE r.cycle_id = c.cycle_id
                    AND r.is_effective = true
                    AND r.is_late = false
              )
            LIMIT 25
            """
        ).fetchall()
        for cycle_id, gid, epoch, due_at, tid, _t_status, _cursor in rows:
            _wid, created = ensure_active_consultation_wait_in_tx(
                conn,
                thread_id=str(tid),
                case_id=str(gid),
                incident_id=None,
                cycle_id=str(cycle_id),
                epoch=int(epoch),
                citizen_due_at=due_at,
            )
            if created:
                recovered += 1
                logger.info(
                    "Recovered missing durable consultation wait for cycle=%s case=%s due=%s",
                    cycle_id,
                    gid,
                    due_at.isoformat(),
                )
    return recovered


def _next_cursor_for_citizen_outcome(outcome: str, *, is_late: bool) -> tuple[str, str]:
    if is_late:
        return (
            "b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW",
            "LATE_CITIZEN_REPLY_REVIEW_REQUIRED",
        )
    if outcome == "confirm":
        return (
            "b05:CITIZEN_CONFIRMED_READY_FOR_OFFICER_FINAL",
            "OFFICER_FINAL_RESOLUTION_REVIEW",
        )
    if outcome in {"partial", "unresolved"}:
        return (
            "b05:CITIZEN_DISPUTED_ACTION_REQUIRED",
            "REWORK_OR_ESCALATE_REQUIRED",
        )
    return (
        "b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW",
        "OFFICER_FOLLOWUP_REVIEW_REQUIRED",
    )


def reconcile_citizen_reply_effect(
    *,
    cycle_id: str,
    case_id: str,
    reply_id: str,
    epoch: int,
    outcome: str,
    is_late: bool,
    note: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Wake durable consultation wait once and advance thread cursor after citizen reply."""
    cfg = settings or get_settings()
    cursor, next_action = _next_cursor_for_citizen_outcome(outcome, is_late=is_late)
    ev_id = f"citizen_reply:{reply_id}"

    with open_backend_service_transaction(cfg) as conn:
        g_row = conn.execute(
            """
            SELECT g.status, COALESCE(d.source_department_id, '')
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            WHERE g.id = %s::uuid
            """,
            (case_id,),
        ).fetchone()
        if g_row is None or str(g_row[0]) in {"RESOLVED", "CLOSED"}:
            return {"woken": False, "cursor": None, "skipped": "terminal_or_missing"}
        dept_code = str(g_row[1]).upper() or "D002"

        t_row = conn.execute(
            """
            SELECT id::text, epoch, checkpoint_cursor, checkpoint_payload
            FROM app.v4_workflow_threads
            WHERE grievance_id = %s::uuid OR case_id = %s
            FOR UPDATE
            """,
            (case_id, case_id),
        ).fetchone()
        if t_row is None:
            return {"woken": False, "cursor": None, "skipped": "no_thread"}
        tid, cur_epoch, cur_cursor, raw_cp = (
            str(t_row[0]),
            int(t_row[1]),
            str(t_row[2] or ""),
            t_row[3],
        )
        if cur_epoch != epoch:
            return {"woken": False, "cursor": cur_cursor, "skipped": "stale_epoch"}

        conn.execute(
            """
            INSERT INTO app.v4_event_inbox (
                event_id, idempotency_key, kind, case_id, epoch, revision,
                cycle_id, correlation_id, policy_version, department_code,
                payload, occurred_at, processing_status
            ) VALUES (
                %s, %s, %s, %s, %s, 1,
                %s, %s, %s, %s,
                %s::jsonb, now(), 'CONSUMED'
            )
            ON CONFLICT (idempotency_key) DO NOTHING
            """,
            (
                ev_id,
                ev_id,
                CONSULTATION_EVENT_KIND,
                case_id,
                epoch,
                cycle_id,
                f"corr-{ev_id}",
                CONSULTATION_WAIT_REVISION,
                dept_code,
                json.dumps(
                    {
                        "reply_id": reply_id,
                        "cycle_id": cycle_id,
                        "outcome": outcome,
                        "is_late": is_late,
                        "note": (note or "")[:300],
                    }
                ),
            ),
        )
        w_upd = conn.execute(
            """
            UPDATE app.v4_workflow_waits
            SET status = 'WOKEN_BY_EVENT',
                woke_by_event_id = %s,
                woken_at = now()
            WHERE thread_id = %s::uuid
              AND cycle_id = %s
              AND status = 'WAITING'
            RETURNING id::text
            """,
            (ev_id, tid, cycle_id),
        ).fetchall()

        cp = json.loads(raw_cp) if isinstance(raw_cp, str) else (dict(raw_cp) if raw_cp else {})
        cp.update(
            {
                "last_citizen_cycle_id": cycle_id,
                "last_citizen_reply_id": reply_id,
                "last_citizen_outcome": outcome,
                "last_citizen_is_late": is_late,
                "last_citizen_received_at": datetime.now(UTC).isoformat(),
                "next_permitted_action": next_action,
            }
        )
        conn.execute(
            """
            UPDATE app.v4_workflow_threads
            SET status = 'WAITING',
                checkpoint_cursor = %s,
                checkpoint_payload = %s::jsonb,
                revision = revision + 1,
                active_lease_owner = NULL,
                lease_until = NULL,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (cursor, json.dumps(cp), tid),
        )

        if (
            cp.get("autonomous_policy_version") and cp.get("cycle_id") == cycle_id
            and not is_late and outcome in {"partial", "unresolved"}
        ):
            conn.execute(
                """
                WITH reopened AS (
                    UPDATE app.grievances g SET status = 'IN_PROGRESS',
                        version = version + 1, updated_at = now()
                    WHERE g.id = %s::uuid AND g.status = 'RESOLUTION_PENDING_REVIEW'
                      AND EXISTS (
                        SELECT 1 FROM app.v4_consultation_replies r
                        WHERE r.grievance_id = g.id AND r.cycle_id = %s AND r.reply_id = %s
                          AND r.epoch = %s AND r.is_effective AND NOT r.is_late
                          AND r.outcome IN ('partial', 'unresolved')
                      )
                    RETURNING g.id
                )
                INSERT INTO app.grievance_status_history
                    (grievance_id, from_status, to_status, actor_kind, reason_code, safe_note)
                SELECT id, 'RESOLUTION_PENDING_REVIEW', 'IN_PROGRESS', 'system',
                    'CITIZEN_REWORK_REQUIRED', 'Citizen feedback indicates further work is required.'
                FROM reopened
                """, (case_id, cycle_id, reply_id, epoch),
            )
        # Record audit event on latest work order
        wo_row = conn.execute(
            """
            SELECT id::text FROM app.v4_work_order_tasks
            WHERE case_id = %s ORDER BY updated_at DESC LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        if wo_row is not None:
            conn.execute(
                """
                INSERT INTO app.v4_work_order_events (
                    work_order_task_pk, event_kind, actor_id, note, event_payload
                ) VALUES (%s::uuid, 'citizen_verification.reply', 'citizen_owner', %s, %s::jsonb)
                """,
                (
                    str(wo_row[0]),
                    f"Citizen verification reply: {outcome}{' (late)' if is_late else ''}.",
                    json.dumps(
                        {
                            "cycle_id": cycle_id,
                            "reply_id": reply_id,
                            "outcome": outcome,
                            "is_late": is_late,
                        }
                    ),
                ),
            )
    return {"woken": bool(w_upd), "cursor": cursor, "next_action": next_action}


def handle_consultation_timeout_wake(
    *,
    thread_id: str,
    case_id: str,
    cycle_id: str,
    epoch: int,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Reconcile expired consultation cycle: never auto-resolve on silence!"""
    cfg = settings or get_settings()
    with open_backend_service_transaction(cfg) as conn:
        c_row = conn.execute(
            """
            SELECT cycle_id, status, citizen_due_at
            FROM app.v4_consultation_cycles
            WHERE cycle_id = %s
            FOR UPDATE
            """,
            (cycle_id,),
        ).fetchone()
        if c_row is None:
            return {"outcome": "missing_cycle"}
        c_status, due_at = str(c_row[1]), c_row[2]
        if c_status == "REPLACED":
            return {"outcome": "replaced_noop"}

        # Check already-received timely reply BEFORE declaring timeout!
        eff_reply = conn.execute(
            """
            SELECT reply_id, outcome, is_late
            FROM app.v4_consultation_replies
            WHERE cycle_id = %s AND is_effective = true AND is_late = false
            ORDER BY server_received_at DESC
            LIMIT 1
            """,
            (cycle_id,),
        ).fetchone()
        if eff_reply is not None:
            r_id, r_out, r_late = str(eff_reply[0]), str(eff_reply[1]), bool(eff_reply[2])
            conn.execute(
                "UPDATE app.v4_consultation_cycles SET status = 'CLOSED' WHERE cycle_id = %s",
                (cycle_id,),
            )
            cursor, next_action = _next_cursor_for_citizen_outcome(r_out, is_late=r_late)
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET status = 'WAITING',
                    checkpoint_cursor = %s,
                    checkpoint_payload = checkpoint_payload || %s::jsonb,
                    revision = revision + 1,
                    active_lease_owner = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (
                    cursor,
                    json.dumps(
                        {
                            "last_citizen_reply_id": r_id,
                            "last_citizen_outcome": r_out,
                            "next_permitted_action": next_action,
                        }
                    ),
                    thread_id,
                ),
            )
            return {"outcome": "reconciled_existing_reply", "reply_id": r_id, "cursor": cursor}

        if due_at > datetime.now(UTC):
            return {"outcome": "not_yet_due"}

        # Expired with NO citizen reply -> escalate for review, NEVER auto-resolve!
        conn.execute(
            "UPDATE app.v4_consultation_cycles SET status = 'EXPIRED' WHERE cycle_id = %s",
            (cycle_id,),
        )
        review_packet_id = f"rev-timeout-{cycle_id}"
        digest = hashlib.sha256(f"{case_id}|{cycle_id}|timeout".encode()).hexdigest()
        conn.execute(
            """
            INSERT INTO app.v4_independent_review_entries (
                packet_id, packet_version, grievance_id, epoch,
                packet_digest, packet_payload, status,
                due_supervisor_action, formal_adjudication_required
            ) VALUES (
                %s, 1, %s::uuid, %s,
                %s, %s::jsonb, 'PENDING',
                true, false
            )
            ON CONFLICT (packet_id) DO NOTHING
            """,
            (
                review_packet_id,
                case_id,
                epoch,
                digest,
                json.dumps(
                    {
                        "case_id": case_id,
                        "cycle_id": cycle_id,
                        "reason": "citizen_verification_timed_out_no_silence_closure",
                        "citizen_due_at": due_at.isoformat(),
                    }
                ),
            ),
        )
        conn.execute(
            """
            UPDATE app.v4_workflow_threads
            SET status = 'WAITING',
                checkpoint_cursor = 'b05:CITIZEN_TIMEOUT_ESCALATED_REVIEW',
                checkpoint_payload = checkpoint_payload || %s::jsonb,
                revision = revision + 1,
                active_lease_owner = NULL,
                lease_until = NULL,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (
                json.dumps(
                    {
                        "last_citizen_cycle_id": cycle_id,
                        "last_citizen_outcome": "timed_out",
                        "timeout_review_packet_id": review_packet_id,
                        "next_permitted_action": "TIMEOUT_REVIEW_REQUIRED",
                    }
                ),
                thread_id,
            ),
        )
        return {"outcome": "escalated_timeout", "review_packet_id": review_packet_id}
