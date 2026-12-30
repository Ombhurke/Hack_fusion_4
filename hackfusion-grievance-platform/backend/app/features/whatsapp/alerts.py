"""Fail-closed, allowlisted WhatsApp operational alert & contractor email mirror helpers.

Design invariants:
- Reuses canonical `HttpxMetaCloudWhatsAppTransport`, `is_recipient_allowlisted`,
  `is_whatsapp_allowlisted_override_active`, Operations channel pause controls, and the
  real 24-hour Meta inbound customer-service window (`app.whatsapp_service_windows`).
- Never bypasses `HACKFUSION_STRICT_PROFILE` unless the narrow allowlisted opt-in is active.
- Never leaks precise locations, case bodies, or personal identifiers for sensitive or
  identity-hiding grievances. Always runs `redact_secrets` before sending.
- Best-effort & isolated: failures NEVER roll back grievance submission or an already-SENT
  Gmail contractor dispatch.
- Contractor email mirrors are deduplicated per `outbound_id` across process restarts via
  `app.audit_events` (`action='WHATSAPP_CONTRACTOR_MIRROR_SENT'`).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.operations_intelligence.controls import is_channel_blocked
from app.features.whatsapp.repository import _is_within_24h_service_window
from app.features.whatsapp.schemas import OutboundWhatsAppRequest, normalize_e164
from app.features.whatsapp.service import (
    is_recipient_allowlisted,
    is_whatsapp_allowlisted_override_active,
)
from app.features.whatsapp.templates import format_sla_deadline_ist
from app.features.whatsapp.transport import (
    HttpxMetaCloudWhatsAppTransport,
    get_whatsapp_config_status,
)
from app.features.work_orders.policy_incident_adapter import resolve_server_lab_mock_mode

logger = logging.getLogger("loksuno.whatsapp.alerts")

_MIRROR_AUDIT_ACTION = "WHATSAPP_CONTRACTOR_MIRROR_SENT"
_SUBMIT_ALERT_AUDIT_ACTION = "WHATSAPP_SUBMISSION_ALERT_SENT"


def _meta_window_from_address(settings: Settings) -> str:
    return (
        (getattr(settings, "meta_whatsapp_phone_number_id", "") or "").strip()
        or (getattr(settings, "meta_whatsapp_display_number", "") or "").strip()
    )


def _preflight_alert_recipient(settings: Settings, raw_number: str) -> tuple[str | None, str | None]:
    """Validate flags, strict-profile override, pause controls, allowlist, and E.164 format."""
    if not (raw_number or "").strip():
        return None, "NUMBER_NOT_CONFIGURED"
    e164 = normalize_e164(raw_number)
    if not e164:
        return None, "INVALID_E164"
    if not (settings.whatsapp_enabled and settings.whatsapp_send_enabled):
        return None, "WHATSAPP_SEND_DISABLED"
    if settings.whatsapp_provider != "meta_cloud":
        return None, "UNSUPPORTED_PROVIDER"
    if resolve_server_lab_mock_mode(settings) and not is_whatsapp_allowlisted_override_active(settings):
        return None, "STRICT_PROFILE_BLOCKED"
    if not is_recipient_allowlisted(settings, e164):
        return None, "RECIPIENT_NOT_ALLOWLISTED"
    paused, pcode = is_channel_blocked(settings, "WHATSAPP")
    if paused:
        return None, pcode or "CHANNEL_PAUSED"
    status = get_whatsapp_config_status(settings)
    if not status.live_ready:
        return None, "PROVIDER_NOT_READY"
    return e164, None


def _check_window_and_dedup(
    settings: Settings,
    *,
    recipient_e164: str,
    dedup_action: str,
    entity_id: str,
    grievance_id: str | None = None,
) -> tuple[bool, str | None]:
    """Verify real open 24h Meta window and check if this exact alert was already sent."""
    from_addr = _meta_window_from_address(settings)
    with open_backend_service_transaction(settings) as conn:
        existing = conn.execute(
            """
            SELECT 1
            FROM app.audit_events
            WHERE action = %s
              AND target_id = %s
              AND outcome = 'SUCCEEDED'
            LIMIT 1
            """,
            (dedup_action, entity_id),
        ).fetchone()
        if existing is not None:
            return False, "ALREADY_SENT"

        if not _is_within_24h_service_window(conn, from_address=from_addr, recipient_e164=recipient_e164):
            return False, "OUTSIDE_24H_WINDOW"

        # Double-check category_master protection when grievance_id is provided.
        if grievance_id:
            prot = conn.execute(
                """
                SELECT COALESCE(g.is_sensitive, false), COALESCE(g.identity_hiding, false),
                       COALESCE(c.sensitive, false), COALESCE(c.identity_hiding, false)
                FROM app.grievances g
                LEFT JOIN app.category_master c ON c.category_id = g.category_id
                WHERE g.id::text = %s
                LIMIT 1
                """,
                (str(grievance_id),),
            ).fetchone()
            if prot is not None and any(bool(x) for x in prot):
                return True, "SENSITIVE_PROTECTED"

    return True, None


def _record_alert_audit(
    settings: Settings,
    *,
    grievance_id: str | None,
    action: str,
    entity_table: str,
    entity_id: str,
    metadata: dict[str, Any],
) -> None:
    if not grievance_id:
        return
    try:
        with open_backend_service_transaction(settings) as conn:
            conn.execute(
                """
                SELECT event_id, was_inserted
                FROM app.append_system_audit_event(
                    %s::uuid, 'system'::text, %s::text,
                    %s::text, %s::text, 'whatsapp-alert'::text,
                    'SUCCEEDED'::text, %s::jsonb
                )
                """,
                (
                    str(grievance_id),
                    action,
                    entity_table,
                    str(entity_id),
                    json.dumps(metadata),
                ),
            )
    except Exception as exc:
        logger.warning("Failed to record WhatsApp alert audit event (%s): %s", action, type(exc).__name__)


def send_grievance_submitted_whatsapp_alert(
    settings: Settings,
    *,
    grievance_id: UUID | str,
    tracking_ref: str,
    title: str,
    category_id: str,
    category_name: str,
    department_name: str,
    priority: str,
    taluka_name: str | None,
    locality: str | None,
    sla_due_at: datetime | None,
    created_at: datetime | None,
    is_sensitive: bool = False,
    identity_hiding: bool = False,
    transport: Any | None = None,
) -> dict[str, Any]:
    """Send a grievance-submitted notification to the configured allowlisted alert number."""
    target_raw = getattr(settings, "whatsapp_submission_alert_number", "") or ""
    to_e164, err = _preflight_alert_recipient(settings, target_raw)
    if err or not to_e164:
        return {"sent": False, "reason": err or "SKIPPED"}

    gid_str = str(grievance_id)
    try:
        ok, status_flag = _check_window_and_dedup(
            settings,
            recipient_e164=to_e164,
            dedup_action=_SUBMIT_ALERT_AUDIT_ACTION,
            entity_id=gid_str,
            grievance_id=gid_str,
        )
    except Exception as exc:
        logger.warning("Submission WhatsApp pre-check failed for %s: %s", tracking_ref, type(exc).__name__)
        return {"sent": False, "reason": f"DB_CHECK_FAILED:{type(exc).__name__}"}

    if not ok:
        return {"sent": False, "reason": status_flag or "SKIPPED"}

    protected = bool(is_sensitive or identity_hiding or status_flag == "SENSITIVE_PROTECTED")
    if protected:
        issue_line = "Restricted (sensitive / identity-hiding grievance)"
        loc_line = "Restricted (sensitive case)"
    else:
        issue_line = " ".join((title or "").split())[:140] or "New grievance submitted"
        loc_parts = [p.strip() for p in (locality, taluka_name) if p and p.strip()]
        loc_line = ", ".join(dict.fromkeys(loc_parts)) if loc_parts else "Not specified"

    body = redact_secrets(
        "\n".join(
            [
                "*LokSuno — New Grievance Submitted*",
                "",
                f"*Case Reference:* {tracking_ref}",
                f"*Issue:* {issue_line}",
                f"*Status:* SUBMITTED",
                f"*Priority:* {(priority or 'MEDIUM').upper()}",
                f"*Category:* {category_id} — {category_name}",
                f"*Department:* {department_name}",
                f"*Location:* {loc_line}",
                f"*Submitted At:* {format_sla_deadline_ist(created_at)}",
                f"*SLA Deadline:* {format_sla_deadline_ist(sla_due_at)}",
                "",
                "The grievance has been registered on LokSuno and queued for processing.",
            ]
        )
    )[:1600]

    req = OutboundWhatsAppRequest(
        idempotency_key=f"submission-alert:{gid_str}",
        to_e164=to_e164,
        body_text=body,
        flow_kind="milestone_notification",
        within_24h_window=True,
    )
    try:
        tx = transport or HttpxMetaCloudWhatsAppTransport(settings)
        res = tx.send_message(req)
    except Exception as exc:
        logger.warning("Submission WhatsApp send failed for %s: %s", tracking_ref, type(exc).__name__)
        return {"sent": False, "reason": f"TRANSPORT_ERROR:{type(exc).__name__}"}

    if res.ok:
        _record_alert_audit(
            settings,
            grievance_id=gid_str,
            action=_SUBMIT_ALERT_AUDIT_ACTION,
            entity_table="app.grievances",
            entity_id=gid_str,
            metadata={
                "tracking_ref": tracking_ref,
                "provider": res.provider,
                "provider_message_sid": res.provider_message_sid,
                "sensitive_redacted": protected,
            },
        )
        return {
            "sent": True,
            "provider_message_sid": res.provider_message_sid,
            "delivery_status": res.delivery_status,
        }
    logger.warning(
        "Submission WhatsApp rejected for %s: code=%s", tracking_ref, res.error_code
    )
    return {"sent": False, "reason": res.error_code or "PROVIDER_REJECTED"}


def mirror_contractor_email_to_whatsapp(
    settings: Settings,
    *,
    outbound_id: UUID | str,
    grievance_id: UUID | str | None,
    recipient_email: str,
    subject: str,
    body_text: str,
    provider_message_id: str | None = None,
    transport: Any | None = None,
) -> dict[str, Any]:
    """Mirror a SENT contractor email to the configured allowlisted WhatsApp contractor number."""
    target_raw = getattr(settings, "whatsapp_contractor_email_mirror_number", "") or ""
    to_e164, err = _preflight_alert_recipient(settings, target_raw)
    if err or not to_e164:
        return {"sent": False, "reason": err or "SKIPPED"}

    out_str = str(outbound_id)
    gid_str = str(grievance_id) if grievance_id else None
    try:
        ok, status_flag = _check_window_and_dedup(
            settings,
            recipient_e164=to_e164,
            dedup_action=_MIRROR_AUDIT_ACTION,
            entity_id=out_str,
            grievance_id=gid_str,
        )
    except Exception as exc:
        logger.warning("Contractor mirror pre-check failed for %s: %s", out_str, type(exc).__name__)
        return {"sent": False, "reason": f"DB_CHECK_FAILED:{type(exc).__name__}"}

    if not ok:
        return {"sent": False, "reason": status_flag or "SKIPPED"}

    protected = status_flag == "SENSITIVE_PROTECTED"
    if protected:
        safe_subject = "Sensitive case dispatch (details restricted on WhatsApp)"
        safe_body = "Please open the authorized officer portal / email thread to review this protected case."
    else:
        safe_subject = " ".join((subject or "").split())[:200]
        # Preserve intentional line breaks while bounding total WhatsApp body length.
        lines = [" ".join(ln.split()) for ln in (body_text or "").splitlines()]
        safe_body = "\n".join(ln for ln in lines if ln)[:1100]

    header_lines = [
        "*LokSuno — Contractor Dispatch (Email Copy)*",
        "",
        f"*Original Email To:* {recipient_email}",
        f"*Subject:* {safe_subject}",
    ]
    if provider_message_id:
        header_lines.append(f"*Gmail Ref:* {provider_message_id}")
    header_lines += [
        "",
        "*Message:*",
        safe_body,
        "",
        "Reply to this WhatsApp message keeping the case reference intact to respond as contractor.",
    ]
    body = redact_secrets("\n".join(header_lines))[:1600]

    req = OutboundWhatsAppRequest(
        idempotency_key=f"contractor-email-mirror:{out_str}",
        to_e164=to_e164,
        body_text=body,
        flow_kind="contractor_coordination",
        within_24h_window=True,
    )
    try:
        tx = transport or HttpxMetaCloudWhatsAppTransport(settings)
        res = tx.send_message(req)
    except Exception as exc:
        logger.warning("Contractor mirror WhatsApp send failed for %s: %s", out_str, type(exc).__name__)
        return {"sent": False, "reason": f"TRANSPORT_ERROR:{type(exc).__name__}"}

    if res.ok:
        _record_alert_audit(
            settings,
            grievance_id=gid_str,
            action=_MIRROR_AUDIT_ACTION,
            entity_table="app.department_email_outbound",
            entity_id=out_str,
            metadata={
                "outbound_email_id": out_str,
                "original_recipient_email": recipient_email,
                "gmail_provider_message_id": provider_message_id,
                "provider": res.provider,
                "provider_message_sid": res.provider_message_sid,
                "sensitive_redacted": protected,
            },
        )
        return {
            "sent": True,
            "provider_message_sid": res.provider_message_sid,
            "delivery_status": res.delivery_status,
        }
    logger.warning(
        "Contractor mirror WhatsApp rejected for %s: code=%s", out_str, res.error_code
    )
    return {"sent": False, "reason": res.error_code or "PROVIDER_REJECTED"}
