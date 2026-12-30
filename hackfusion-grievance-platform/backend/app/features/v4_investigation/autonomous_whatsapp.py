"""Reserve the chosen inspection channel in the same transaction as the task."""

import hashlib
import json
from typing import Any

from app.core.config import Settings
from app.features.whatsapp.templates import WorkOrderMessageContent
from app.features.whatsapp.repository import enqueue_contractor_whatsapp_if_enabled_in_tx

from .autonomous_execution import AutonomousExecutionResult


def queue_inspection(
    conn: Any,
    settings: Settings,
    *,
    gid: str,
    tracking_ref: str,
    dept_uuid: str,
    fc_id: str,
    contact_version: str,
    task_id: str,
    task_pk: str,
    task_revision: int,
    incident_id: str | None,
    field_task_id: str,
    epoch: int,
    version: int,
    content: WorkOrderMessageContent,
    site_coordinates: str | None,
    officer: str,
    assigned_now: bool,
    policy_version: str,
    phone: str,
) -> AutonomousExecutionResult:
    status, wa_id = enqueue_contractor_whatsapp_if_enabled_in_tx(
        conn,
        settings,
        grievance_id=gid,
        tracking_ref=tracking_ref,
        department_id=dept_uuid,
        contact_id=fc_id,
        work_order_task_id=task_id,
        workflow_epoch=epoch,
        case_version=version,
        summary=content.reported_issue,
        proof_required_label=content.evidence_required,
        work_order_content=content,
        site_coordinates=site_coordinates,
    )
    if status != "reserved":
        # Roll back the assignment and task as well. A duplicate reservation can
        # represent an earlier failed or uncertain send, never assume acceptance.
        raise ValueError("WhatsApp reservation unavailable")
    key = f"disp-wa:{gid}:{task_id}:e{epoch}:r{task_revision}"
    digest = hashlib.sha256(f"wa:{gid}:{task_id}:{epoch}:{wa_id}".encode()).hexdigest()
    dispatch_id = conn.execute(
        """
        INSERT INTO app.v4_dispatch_records (
            work_order_id, task_id, case_id, incident_id, department_id,
            dispatch_dedup_key, responsible_party_id, recipient_email,
            contact_version, message_version, message_digest,
            send_mode, send_status, rfc822_message_id,
            pinned_epoch, pinned_task_revision, channel, whatsapp_dispatch_id
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s, 'whatsapp:masked', %s, 'v1', %s,
            'TWILIO_WHATSAPP', 'QUEUED', %s, %s, %s, 'whatsapp', %s::uuid
        ) RETURNING id::text
        """,
        (
            task_pk,
            task_id,
            gid,
            incident_id,
            dept_uuid,
            key,
            fc_id,
            contact_version,
            digest,
            f"<wa-dispatch-{wa_id}@loksuno.local>",
            epoch,
            task_revision,
            wa_id,
        ),
    ).fetchone()[0]
    conn.execute(
        """UPDATE app.whatsapp_dispatches SET field_work_task_id = %s::uuid
           WHERE id = %s::uuid""",
        (field_task_id, wa_id),
    )
    conn.execute(
        """UPDATE app.field_work_tasks SET preferred_channel = 'whatsapp',
           contact_whatsapp_snapshot = %s WHERE id = %s::uuid""",
        (phone, field_task_id),
    )
    conn.execute(
        """UPDATE app.v4_work_order_tasks SET dispatch_dedup_key = %s
           WHERE id = %s::uuid""",
        (key, task_pk),
    )
    conn.execute(
        """SELECT app.append_system_audit_event(
           %s::uuid, 'system', 'AUTONOMOUS_INSPECTION_QUEUED', 'app.v4_dispatch_records',
           %s, %s, 'SUCCEEDED', %s::jsonb)""",
        (
            gid,
            dispatch_id,
            policy_version,
            json.dumps(
                {
                    "idempotency_key": key,
                    "channel": "whatsapp",
                    "send_status": "QUEUED",
                }
            ),
        ),
    )
    return AutonomousExecutionResult(
        executed=True,
        policy_version=policy_version,
        officer_assigned=assigned_now,
        assigned_officer_id=officer,
        selected_contact_id=fc_id,
        contact_version=contact_version,
        authority_kind="INSPECTION_COORDINATION",
        contract_authority_verified=False,
        channel="whatsapp",
        send_status="QUEUED",
        dispatch_id=dispatch_id,
        field_work_task_id=field_task_id,
        work_order_task_id=task_id,
        new_case_version=version,
        thread_cursor="a07:DISPATCH_PENDING_ACCEPTANCE",
        wait_event_kind="contractor.reply_correlated",
    )
