"""Turn a correlated completion claim into a citizen check, never a resolution."""

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg import Error as DatabaseError

from app.core.config import Settings
from app.features.v4_investigation.autonomous_execution import _policy_requires_review
from app.features.v4_workspace.consultation_lifecycle import ensure_active_consultation_wait_in_tx


def request_completion_feedback(
    conn: Any,
    settings: Settings,
    *,
    case_id: str,
    epoch: int,
    task_id: str,
    channel: str,
    has_attachment: bool,
) -> str | None:
    """Called inside reply ingestion after sender, scope, and contradiction checks."""
    row = conn.execute(
        """
        SELECT t.id::text, g.tracking_ref, g.citizen_user_id::text, g.department_id::text,
               g.version, g.sla_due_at, d.ack_due_at, d.commitment_due_at,
               cm.evidence_mode, cm.policy_version, d.id::text, t.incident_id, g.status
        FROM app.v4_workflow_threads t
        JOIN app.grievances g ON g.id = t.grievance_id
        JOIN app.category_master cm ON cm.category_id = g.category_id
        JOIN app.policy_snapshots ps ON ps.is_active AND ps.version_tag = cm.policy_version
        JOIN app.v4_dispatch_records d ON d.id::text = t.checkpoint_payload->>'dispatch_id'
          AND d.case_id = g.id::text AND d.pinned_epoch = t.epoch
        WHERE g.id = %s::uuid AND t.epoch = %s AND d.task_id = %s AND d.channel = %s
          AND t.checkpoint_payload->>'autonomous_policy_version' = ps.version_tag
          AND t.status = 'WAITING' AND t.checkpoint_cursor LIKE 'a07:%%'
          AND NOT d.is_superseded AND d.send_status IN ('SENT','DELIVERED','READ','RECONCILED_ALREADY_SENT')
          AND g.status IN ('ASSIGNED','IN_PROGRESS') AND g.sla_due_at IS NOT NULL
          AND NOT (g.is_sensitive OR g.identity_hiding OR cm.sensitive OR cm.identity_hiding)
          AND g.priority <> 'CRITICAL' AND cm.default_priority <> 'CRITICAL'
          AND cm.auto_resolution_allowed
        FOR UPDATE OF t, g
        """,
        (case_id, epoch, task_id, channel),
    ).fetchone()
    if not row:
        return None
    (
        tid,
        ref,
        citizen,
        dept,
        version,
        sla,
        ack,
        commitment,
        mode,
        policy,
        dispatch,
        incident,
        status,
    ) = row
    if _policy_requires_review(conn, case_id, policy):
        return None
    if mode != "officer_note" and not has_attachment:
        return None
    cycle = f"cyc-auto-{dispatch}"
    if conn.execute(
        """SELECT 1 FROM app.v4_consultation_cycles
           WHERE grievance_id = %s::uuid AND (status = 'ACTIVE' OR cycle_id = %s)""",
        (case_id, cycle),
    ).fetchone():
        return None
    now = datetime.now(UTC)
    due = now + timedelta(days=7)
    # Follow the normal status graph. A contractor claim only moves this
    # case to review. It is never counted as verified proof or a resolution.
    transitions = []
    if status == "ASSIGNED":
        transitions.append(
            ("IN_PROGRESS", "FIELD_RESPONSE_RECEIVED", "The department received a field report.")
        )
    transitions.append(
        (
            "RESOLUTION_PENDING_REVIEW",
            "CITIZEN_VERIFICATION_STARTED",
            "Work reported complete. Citizen feedback and final checks are pending.",
        )
    )
    for target, reason, note in transitions:
        version = conn.execute(
            """UPDATE app.grievances SET status = %s, version = version + 1, updated_at = now()
               WHERE id = %s::uuid AND status = %s AND version = %s RETURNING version""",
            (target, case_id, status, version),
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO app.grievance_status_history
               (grievance_id, from_status, to_status, actor_kind, reason_code, safe_note)
               VALUES (%s::uuid, %s, %s, 'system', %s, %s)""",
            (case_id, status, target, reason, note),
        )
        status = target
    # Publish only the fact of a completion claim in the citizen's private inbox.
    # The citizen can inspect the reported service. Raw contractor files remain private.
    conn.execute(
        """
        INSERT INTO app.notifications (recipient_user_id, grievance_id, notification_type,
            template_key, safe_message, idempotency_key)
        VALUES (%s::uuid, %s::uuid, 'CITIZEN_VERIFICATION', 'citizen_verification', %s, %s)
        """,
        (
            citizen,
            case_id,
            "The field team reports that work is complete. Check the service and tell us whether "
            "it is fixed, partly fixed, still unresolved, or you are unsure.",
            cycle,
        ),
    )
    conn.execute(
        """
        INSERT INTO app.v4_consultation_cycles (
            cycle_id, grievance_id, attempt_number, epoch, evidence_version,
            eligible_case_ids, calendar_version, notice_verified_at, proof_accessible_at,
            official_sla_due_at, acknowledgement_due_at, committed_completion_at,
            citizen_due_at, status
        )
        SELECT %s, %s::uuid, COALESCE(MAX(attempt_number),0)+1, %s,
            COALESCE((SELECT max(version) FROM app.v4_proof_packages WHERE case_id = %s::uuid),1),
            ARRAY[%s::text], 'v1-standard', %s, %s, %s, %s, %s, %s, 'ACTIVE'
        FROM app.v4_consultation_cycles WHERE grievance_id = %s::uuid
        """,
        (
            cycle,
            case_id,
            epoch,
            case_id,
            case_id,
            now,
            now,
            sla,
            ack or now,
            commitment or sla,
            due,
            case_id,
        ),
    )
    ensure_active_consultation_wait_in_tx(
        conn,
        thread_id=tid,
        case_id=case_id,
        incident_id=incident,
        cycle_id=cycle,
        epoch=epoch,
        citizen_due_at=due,
    )
    conn.execute(
        """
        UPDATE app.v4_workflow_threads SET checkpoint_cursor = 'b05:AWAITING_CITIZEN_VERIFICATION',
            checkpoint_payload = checkpoint_payload || %s::jsonb,
            updated_at = now(), revision = revision + 1
        WHERE id = %s::uuid
        """,
        (
            json.dumps(
                {
                    "next_permitted_action": "AWAIT_CITIZEN_FEEDBACK",
                    "citizen_response_due_at": due.isoformat(),
                    "auto_close_allowed": False,
                    "post_reply_action": "REQUEST_CITIZEN_CONFIRMATION",
                    "cycle_id": cycle,
                }
            ),
            tid,
        ),
    )
    conn.execute(
        """SELECT app.append_system_audit_event(
            %s::uuid, 'system', 'CITIZEN_VERIFICATION_STARTED', 'app.v4_consultation_cycles',
            %s, %s, 'SUCCEEDED', %s::jsonb)""",
        (case_id, cycle, policy, json.dumps({"idempotency_key": cycle, "channel": channel})),
    )
    if settings.whatsapp_enabled:
        from app.features.whatsapp.repository import (
            enqueue_citizen_verification_whatsapp_if_enabled_in_tx,
        )

        # An optional outbox failure must not roll back the inbox and feedback wait.
        try:
            with conn.transaction():
                enqueue_citizen_verification_whatsapp_if_enabled_in_tx(
                    conn,
                    settings,
                    grievance_id=case_id,
                    tracking_ref=ref,
                    department_id=dept,
                    citizen_user_id=citizen,
                    cycle_id=cycle,
                    issue_short="Reported service issue",
                    deadline_label=due.strftime("%d %b %Y"),
                    workflow_epoch=epoch,
                    case_version=version,
                )
        except DatabaseError:
            logging.getLogger(__name__).warning(
                "Could not queue WhatsApp verification for cycle %s. Inbox request retained.", cycle
            )
    return cycle
