"""Database-backed canonical repository & worker orchestration for LokSuno WhatsApp.

100% reconciled onto the EXISTING hosted canonical schema deployed by teammate migrations
`20261228000100..000300` + additive proposal `20261228001100_meta_cloud_provider_reconciliation.sql`:
- `app.whatsapp_dispatches` (single outbound dispatch & outbox table; Twilio + Meta Cloud)
- `app.whatsapp_dispatch_attempts` (per-attempt audit trail)
- `app.whatsapp_budget_ledger` (atomic reservation, Meta pricing commit & failure release)
- `app.whatsapp_service_windows` (24-hour customer service window & opt-out state)
- `app.twilio_webhook_events` (shared signed inbound + status webhook inbox)
- `app.whatsapp_inbound_attachments` (strict `VALIDATED|REJECTED|FAILED_FETCH|FAILED_UPLOAD`)
- `app.field_contacts` (`whatsapp_phone`, `whatsapp_phone_valid`, `whatsapp_opt_in_status`, `preferred_channel`)
- `app.citizen_notification_preferences` (anti-self-certification guard via trigger)
- `app.workflow_jobs` durable queue (`job_type = 'process_whatsapp_inbound'`)
- `app.v4_workspace.reply_lifecycle.assess_inbound_reply_with_model` &
  `resolve_case_evidence_policy` (NO duplicate simplified classifier)
- `app.v4_workspace.consultation_lifecycle.reconcile_citizen_reply_effect` &
  `app.v4_consultation_replies` (exact-once wake & history preservation; NEVER auto-closes on YES)
- `app.v4_workflow_waits` exact-once conditional wake (`WHERE status = 'WAITING'`) so
  concurrent Gmail and WhatsApp replies never double-resume the same workflow.

ZERO references to unapplied `whatsapp_messages`, `whatsapp_webhook_events`, or
`whatsapp_media_attachments`.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.grievance_messages import grievance_url, map_url, template_detail
from app.features.whatsapp.correlation import (
    TRACKING_REF_RE,
    OpenContractorDispatch,
    PendingVerificationCycle,
    correlate_citizen_verification_reply,
    correlate_contractor_reply,
)
from app.features.whatsapp.meta_webhook import ParsedMetaWebhookEnvelope
from app.features.whatsapp.phone_verification import (
    challenge_table_exists,
    consume_phone_verification_challenge_in_tx,
    extract_verification_code,
    redact_verification_codes,
)
from app.features.whatsapp.schemas import (
    MilestoneEventKind,
    OutboundWhatsAppRequest,
    SupportedLang,
    WhatsAppFlowKind,
    WhatsAppInboundAttachmentView,
    WhatsAppMediaRetryResponse,
    normalize_e164,
)
from app.features.whatsapp.service import (
    WhatsAppBudgetState,
    check_budget_and_rate_limits,
    is_recipient_allowlisted,
    map_meta_status,
    map_twilio_status,
    should_advance_delivery_status,
)
from app.features.whatsapp.signature import is_allowed_twilio_media_url
from app.features.whatsapp.templates import (
    WorkOrderMessageContent,
    build_contractor_assignment_message,
    build_milestone_message,
    build_verification_message,
    build_whatsapp_dedup_key,
    render_contractor_whatsapp_message,
)
from app.features.whatsapp.transport import (
    MetaMediaFetchError,
    TwilioWhatsAppTransport,
    active_whatsapp_unit_cost_usd,
    build_whatsapp_transport,
)

logger = logging.getLogger("loksuno.whatsapp.repository")

WHATSAPP_INBOUND_JOB_TYPE = "process_whatsapp_inbound"
MAX_MEDIA_RECOVERY_ATTEMPTS = 5
_MAX_OUTBOX_RETRIES = 4
_OPT_OUT_PHRASES = frozenset({
    "stop",
    "stop all",
    "unsubscribe",
    "cancel",
    "end",
    "quit",
    "थांबवा",
    "बंद",
})
_NON_WAKING_ASSESSMENT_CATEGORIES = frozenset({
    "unrelated",
    "wrong_case",
    "guardrail_blocked_pending_review",
    "auto_reply",
})


def is_exact_opt_out_message(body_text: str) -> bool:
    """Match explicit standalone WhatsApp opt-out keywords (EN/HI/MR) without false positives."""
    cleaned = " ".join((body_text or "").strip().lower().split()).strip(".!।,:;")
    return cleaned in _OPT_OUT_PHRASES


def _parse_iso_dt(value: Any, default: datetime) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            return default
    return default


def _maybe_uuid(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value).strip()))
    except (ValueError, AttributeError):
        return None


def _active_from_address(settings: Settings) -> str:
    if settings.whatsapp_provider == "meta_cloud":
        return (settings.meta_whatsapp_phone_number_id or "").strip() or "meta_unconfigured"
    return (settings.twilio_whatsapp_sender or "").strip() or "twilio_unconfigured"


def _status_callback_url(settings: Settings) -> str | None:
    if settings.whatsapp_provider == "meta_cloud":
        return None  # Meta delivers status updates to the configured webhook URL automatically.
    base = (settings.twilio_whatsapp_webhook_base_url or "").strip().rstrip("/")
    return f"{base}/api/v1/whatsapp/webhooks/status" if base else None


def _is_within_24h_service_window(
    conn: Any,
    *,
    from_address: str,
    recipient_e164: str,
) -> bool:
    row = conn.execute(
        """
        SELECT expires_at, opt_out_status
        FROM app.whatsapp_service_windows
        WHERE from_address = %s AND recipient_address = %s
        LIMIT 1
        """,
        (from_address, recipient_e164),
    ).fetchone()
    if row is None:
        return False
    expires_at, opt_out = row[0], str(row[1] or "active")
    if opt_out == "opted_out":
        return False
    exp_dt = _parse_iso_dt(expires_at, datetime.min.replace(tzinfo=UTC))
    return exp_dt > datetime.now(UTC)


def read_budget_state_in_tx(
    conn: Any,
    *,
    grievance_id: str | None,
    provider: str | None = None,
) -> WhatsAppBudgetState:
    """Compute live outbound WhatsApp usage inside a locked transaction (provider-scoped spend)."""
    if provider:
        row_all = conn.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE created_at >= date_trunc('day', now())),
                COALESCE(SUM(CASE WHEN status = 'committed' THEN COALESCE(actual_usd, reserved_usd) ELSE reserved_usd END), 0.0),
                COUNT(*)
            FROM app.whatsapp_budget_ledger
            WHERE direction = 'outbound'
              AND provider = %s
              AND status IN ('reserved', 'committed')
            """,
            (provider,),
        ).fetchone()
    else:
        row_all = conn.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE created_at >= date_trunc('day', now())),
                COALESCE(SUM(CASE WHEN status = 'committed' THEN COALESCE(actual_usd, reserved_usd) ELSE reserved_usd END), 0.0),
                COUNT(*)
            FROM app.whatsapp_budget_ledger
            WHERE direction = 'outbound'
              AND status IN ('reserved', 'committed')
            """
        ).fetchone()
    case_cnt = 0
    if grievance_id:
        row_case = conn.execute(
            """
            SELECT COUNT(*)
            FROM app.whatsapp_dispatches
            WHERE grievance_id = %s::uuid
              AND status IN ('QUEUED', 'SENDING', 'SENT', 'DELIVERED', 'READ')
              AND created_at >= date_trunc('day', now())
            """,
            (str(grievance_id),),
        ).fetchone()
        case_cnt = int(row_case[0] or 0) if row_case else 0
    return WhatsAppBudgetState(
        messages_sent_today=int(row_all[0] or 0) if row_all else 0,
        case_messages_sent_today=case_cnt,
        spend_usd_to_date=float(row_all[1] or 0.0) if row_all else 0.0,
        total_messages_sent=int(row_all[2] or 0) if row_all else 0,
    )


def reserve_outbound_whatsapp_in_tx(
    conn: Any,
    settings: Settings,
    *,
    flow_kind: WhatsAppFlowKind,
    idempotency_key: str,
    to_e164: str,
    body_text: str,
    grievance_id: str,
    department_id: str,
    work_order_id: str,
    template_key: str | None = None,
    template_sid: str | None = None,
    template_name: str | None = None,
    template_language: str | None = None,
    template_variables: dict[str, Any] | None = None,
    tracking_ref: str | None = None,
    field_work_task_id: str | None = None,
    consultation_cycle_id: str | None = None,
    workflow_epoch: int = 1,
    case_version: int | None = None,
    recipient_user_id: str | None = None,
    contact_id: str | None = None,
    media_filename: str | None = None,
    media_mime_type: str | None = None,
) -> tuple[str, str]:
    """Atomically reserve an outbound row in `app.whatsapp_dispatches` + `app.whatsapp_budget_ledger`.

    Serializes concurrent reservations with `pg_advisory_xact_lock` so daily, per-case, and
    provider-specific spend caps cannot be bypassed under race conditions.
    """
    normalized = normalize_e164(to_e164)
    if normalized is None:
        return ("invalid_recipient", "INVALID_E164")

    provider = settings.whatsapp_provider
    from_addr = _active_from_address(settings)
    tpl_ref = (
        (template_name or "").strip() or None
        if provider == "meta_cloud"
        else (template_sid or "").strip() or None
    )
    tpl_lang = (template_language or settings.meta_whatsapp_template_language or "en").strip()
    fwt_uuid = _maybe_uuid(field_work_task_id)
    contact_uuid = _maybe_uuid(contact_id)
    rec_uid_uuid = _maybe_uuid(recipient_user_id)

    conn.execute("SELECT pg_advisory_xact_lock(hashtext('loksuno:whatsapp:budget'))")

    dup = conn.execute(
        "SELECT id::text FROM app.whatsapp_dispatches WHERE dispatch_idempotency_key = %s LIMIT 1",
        (idempotency_key,),
    ).fetchone()
    if dup is not None:
        return ("duplicate", str(dup[0]))

    if not is_recipient_allowlisted(settings, normalized):
        err_code = "RECIPIENT_NOT_ALLOWLISTED"
        allowed = False
    else:
        budget = read_budget_state_in_tx(conn, grievance_id=grievance_id, provider=provider)
        allowed, err_code = check_budget_and_rate_limits(settings, budget)
    if not allowed:
        conn.execute(
            """
            INSERT INTO app.whatsapp_dispatches (
                dispatch_idempotency_key, grievance_id, field_work_task_id,
                department_id, contact_id, case_epoch, case_version, work_order_id,
                tracking_ref, provider, flow_kind, consultation_cycle_id,
                recipient_user_id, from_address, recipient_address, body_text,
                template_key, template_content_sid, template_language,
                template_variables_json, media_filename, media_mime_type,
                status, provider_error_code, estimated_cost_usd
            ) VALUES (
                %s, %s::uuid, %s::uuid,
                %s::uuid, %s::uuid, %s, %s, %s,
                %s, %s, %s, %s,
                %s::uuid, %s, %s, %s,
                %s, %s, %s,
                %s::jsonb, %s, %s,
                'BLOCKED', %s, 0.0
            )
            ON CONFLICT (dispatch_idempotency_key) DO NOTHING
            """,
            (
                idempotency_key,
                str(grievance_id),
                fwt_uuid,
                str(department_id),
                contact_uuid,
                max(1, int(workflow_epoch or 1)),
                case_version,
                str(work_order_id)[:120],
                tracking_ref,
                provider,
                flow_kind,
                consultation_cycle_id,
                rec_uid_uuid,
                from_addr,
                normalized,
                redact_secrets(body_text)[:1600],
                template_key or flow_kind,
                tpl_ref,
                tpl_lang,
                json.dumps(template_variables or {}),
                media_filename,
                media_mime_type,
                err_code,
            ),
        )
        return ("budget_blocked", err_code or "BUDGET_EXCEEDED")

    unit_cost = active_whatsapp_unit_cost_usd(settings)
    ins = conn.execute(
        """
        INSERT INTO app.whatsapp_dispatches (
            dispatch_idempotency_key, grievance_id, field_work_task_id,
            department_id, contact_id, case_epoch, case_version, work_order_id,
            tracking_ref, provider, flow_kind, consultation_cycle_id,
            recipient_user_id, from_address, recipient_address, body_text,
            template_key, template_content_sid, template_language,
            template_variables_json, media_filename, media_mime_type,
            status, estimated_cost_usd
        ) VALUES (
            %s, %s::uuid, %s::uuid,
            %s::uuid, %s::uuid, %s, %s, %s,
            %s, %s, %s, %s,
            %s::uuid, %s, %s, %s,
            %s, %s, %s,
            %s::jsonb, %s, %s,
            'QUEUED', %s
        )
        ON CONFLICT (dispatch_idempotency_key) DO NOTHING
        RETURNING id::text
        """,
        (
            idempotency_key,
            str(grievance_id),
            fwt_uuid,
            str(department_id),
            contact_uuid,
            max(1, int(workflow_epoch or 1)),
            case_version,
            str(work_order_id)[:120],
            tracking_ref,
            provider,
            flow_kind,
            consultation_cycle_id,
            rec_uid_uuid,
            from_addr,
            normalized,
            redact_secrets(body_text)[:1600],
            template_key or flow_kind,
            tpl_ref,
            tpl_lang,
            json.dumps(template_variables or {}),
            media_filename,
            media_mime_type,
            unit_cost,
        ),
    ).fetchone()
    if ins is None:
        return ("duplicate", idempotency_key)

    dispatch_id = str(ins[0])
    conn.execute(
        """
        INSERT INTO app.whatsapp_budget_ledger (
            dispatch_id, grievance_id, direction, provider, reserved_usd, status
        ) VALUES (
            %s::uuid, %s::uuid, 'outbound', %s, %s, 'reserved'
        )
        """,
        (dispatch_id, str(grievance_id), provider, unit_cost),
    )
    return ("reserved", dispatch_id)


def enqueue_contractor_whatsapp_if_enabled_in_tx(
    conn: Any,
    settings: Settings,
    *,
    grievance_id: str,
    tracking_ref: str,
    department_id: str,
    contact_id: str | None,
    work_order_task_id: str,
    workflow_epoch: int,
    case_version: int,
    summary: str,
    proof_required_label: str,
    work_order_content: WorkOrderMessageContent | None = None,
    site_coordinates: str | None = None,
    approved_body_override: str | None = None,
    media_filename: str | None = None,
    media_mime_type: str | None = None,
) -> tuple[str, str]:
    """Queue contractor coordination WhatsApp dispatch using real `app.field_contacts` columns."""
    if not contact_id or not settings.whatsapp_enabled:
        return ("skipped", "DISABLED_OR_NO_CONTACT")
    contact_uuid = _maybe_uuid(contact_id)
    if contact_uuid is not None:
        c_row = conn.execute(
            """
            SELECT whatsapp_phone, whatsapp_phone_valid, whatsapp_opt_in_status, preferred_channel
            FROM app.field_contacts
            WHERE id = %s::uuid AND is_active = true
            LIMIT 1
            """,
            (contact_uuid,),
        ).fetchone()
    else:
        c_row = conn.execute(
            """
            SELECT id::text, whatsapp_phone, whatsapp_phone_valid, whatsapp_opt_in_status, preferred_channel
            FROM app.field_contacts
            WHERE department_id = %s::uuid
              AND is_active = true
              AND extra_attributes->>'contact_id' = %s
            LIMIT 1
            """,
            (str(department_id), str(contact_id)),
        ).fetchone()
        if c_row is not None:
            contact_uuid = str(c_row[0])
            c_row = c_row[1:]
    if c_row is None:
        return ("skipped", "CONTACT_NOT_ACTIVE")
    contact_id = contact_uuid
    wa_phone, wa_valid, opt_in_status, pref_ch = (
        c_row[0],
        bool(c_row[1]),
        str(c_row[2] or "unknown"),
        str(c_row[3] or "email"),
    )
    if pref_ch not in {"whatsapp", "both"}:
        return ("skipped", "CONTACT_PREFERS_EMAIL")
    if not wa_phone or not wa_valid or opt_in_status != "opted_in":
        return ("skipped", "CONTACT_WHATSAPP_NOT_VERIFIED_OR_CONSENTED")

    dedup = build_whatsapp_dedup_key(
        event_id=f"{work_order_task_id}:e{workflow_epoch}:dispatch",
        recipient_e164=str(wa_phone),
        template_key="contractor_coordination",
    )
    # Persist EXACTLY what the officer approved & edited when provided; otherwise render
    # from the shared typed case-grounded `WorkOrderMessageContent` model.
    if approved_body_override and approved_body_override.strip():
        body = redact_secrets(approved_body_override.strip())[:1600]
    elif work_order_content is not None:
        body = render_contractor_whatsapp_message(work_order_content)
    else:
        body = build_contractor_assignment_message(
            tracking_ref=tracking_ref,
            work_order_id=work_order_task_id,
            summary=summary,
            proof_required_label=proof_required_label,
        )
    # Keep the approved three-variable template. Meta limits each value to
    # 180 characters in our adapter and strips newlines outside the service window.
    proof_slot = proof_required_label[:80]
    if work_order_content and not (work_order_content.is_sensitive or work_order_content.identity_hiding):
        area = work_order_content.allowed_location.splitlines()[0][:55]
        if site_coordinates:
            lat, lon = site_coordinates.split(",")
            proof_slot = template_detail(
                f"{proof_required_label[:54]} | {site_coordinates} | {area}", map_url(float(lat), float(lon))
            )
        else:
            proof_slot = template_detail(f"{proof_slot} | {area} | Confirm site before travel", None)
    return reserve_outbound_whatsapp_in_tx(
        conn,
        settings,
        flow_kind="contractor_coordination",
        idempotency_key=dedup,
        to_e164=str(wa_phone),
        body_text=body,
        grievance_id=grievance_id,
        department_id=department_id,
        work_order_id=work_order_task_id,
        field_work_task_id=_maybe_uuid(work_order_task_id),
        template_key="contractor_coordination",
        template_sid=settings.twilio_whatsapp_template_contractor_sid,
        template_name=settings.meta_whatsapp_template_contractor_name,
        template_language=settings.meta_whatsapp_template_language,
        template_variables={
            "1": tracking_ref,
            "2": work_order_task_id,
            "3": proof_slot,
        },
        tracking_ref=tracking_ref,
        workflow_epoch=workflow_epoch,
        case_version=case_version,
        contact_id=contact_id,
        media_filename=media_filename,
        media_mime_type=media_mime_type,
    )


def enqueue_citizen_verification_whatsapp_if_enabled_in_tx(
    conn: Any,
    settings: Settings,
    *,
    grievance_id: str,
    tracking_ref: str,
    department_id: str | None,
    citizen_user_id: str,
    cycle_id: str,
    issue_short: str,
    deadline_label: str,
    workflow_epoch: int,
    case_version: int,
) -> tuple[str, str]:
    """Queue citizen YES/NO verification bound to exact `cycle_id` (NEVER closes on YES alone)."""
    if not settings.whatsapp_enabled or not department_id:
        return ("skipped", "WHATSAPP_DISABLED")
    p_row = conn.execute(
        """
        SELECT whatsapp_e164, whatsapp_verified, whatsapp_opt_in,
               preferred_language, verification_requests_enabled
        FROM app.citizen_notification_preferences
        WHERE user_id = %s::uuid
        LIMIT 1
        """,
        (citizen_user_id,),
    ).fetchone()
    if p_row is None:
        return ("skipped", "NO_PREFERENCES")
    wa_e164, wa_ver, wa_opt, lang_raw, ver_enabled = (
        p_row[0],
        bool(p_row[1]),
        bool(p_row[2]),
        str(p_row[3] or "en"),
        bool(p_row[4]),
    )
    if not wa_e164 or not wa_ver or not wa_opt or not ver_enabled:
        return ("skipped", "CITIZEN_NOT_OPTED_IN_OR_UNVERIFIED")

    lang: SupportedLang = lang_raw if lang_raw in {"en", "hi", "mr"} else "en"  # type: ignore[assignment]
    dedup = build_whatsapp_dedup_key(
        event_id=f"{cycle_id}:verify",
        recipient_e164=str(wa_e164),
        template_key="citizen_verification",
    )
    portal_url = grievance_url(settings.public_app_base_url, tracking_ref)
    body = build_verification_message(
        portal_url=portal_url,
        tracking_ref=tracking_ref,
        issue_short=issue_short,
        deadline_label=deadline_label,
        lang=lang,
    )
    return reserve_outbound_whatsapp_in_tx(
        conn,
        settings,
        flow_kind="citizen_verification",
        idempotency_key=dedup,
        to_e164=str(wa_e164),
        body_text=body,
        grievance_id=grievance_id,
        department_id=department_id,
        work_order_id=f"verify:{cycle_id}",
        template_key="citizen_verification",
        template_sid=settings.twilio_whatsapp_template_verification_sid,
        template_name=settings.meta_whatsapp_template_verification_name,
        template_language=lang,
        template_variables={
            "1": tracking_ref,
            "2": template_detail(issue_short[:80], portal_url),
            "3": deadline_label,
            "4": cycle_id,
        },
        tracking_ref=tracking_ref,
        consultation_cycle_id=cycle_id,
        workflow_epoch=workflow_epoch,
        case_version=case_version,
        recipient_user_id=citizen_user_id,
    )


def map_canonical_status_to_milestone(to_status: str) -> MilestoneEventKind | None:
    st = (to_status or "").strip().upper()
    mapping: dict[str, MilestoneEventKind] = {
        "SUBMITTED": "SUBMITTED",
        "ASSIGNED": "DEPARTMENT_ASSIGNED",
        "IN_PROGRESS": "WORK_STARTED",
        "RESOLUTION_PENDING_REVIEW": "VERIFICATION_REQUESTED",
        "ESCALATED": "DELAY_ESCALATION",
        "RESOLVED": "RESOLVED",
        "CLOSED": "RESOLVED",
        "REOPENED": "REOPENED",
        "REJECTED": "REJECTED",
    }
    return mapping.get(st)


def enqueue_milestone_whatsapp_if_enabled_in_tx(
    conn: Any,
    settings: Settings,
    *,
    grievance_id: str,
    tracking_ref: str,
    status_history_id: str,
    to_status: str,
    case_version: int,
    portal_base_url: str | None = None,
) -> tuple[str, str]:
    """Queue one PII-free milestone dispatch per committed canonical status transition."""
    if not settings.whatsapp_enabled:
        return ("skipped", "WHATSAPP_DISABLED")
    milestone = map_canonical_status_to_milestone(to_status)
    if milestone is None:
        return ("skipped", "NON_MILESTONE_STATUS")

    g_row = conn.execute(
        """
        SELECT g.citizen_user_id::text, g.department_id::text,
               p.whatsapp_e164, p.whatsapp_verified, p.whatsapp_opt_in,
               p.preferred_language, p.milestone_events_enabled,
               d.department_name, g.sla_due_at
        FROM app.grievances g
        LEFT JOIN app.departments d ON d.id = g.department_id
        LEFT JOIN app.citizen_notification_preferences p
          ON p.user_id = g.citizen_user_id
        WHERE g.id = %s::uuid
        LIMIT 1
        """,
        (str(grievance_id),),
    ).fetchone()
    if g_row is None:
        return ("skipped", "GRIEVANCE_NOT_FOUND")
    citizen_uid, dept_id, wa_e164, wa_ver, wa_opt, lang_raw, ms_enabled = (
        g_row[0],
        g_row[1],
        g_row[2],
        bool(g_row[3]),
        bool(g_row[4]),
        str(g_row[5] or "en"),
        bool(g_row[6]),
    )
    dept_name = str(g_row[7]) if (len(g_row) > 7 and g_row[7]) else None
    sla_due_at = g_row[8] if len(g_row) > 8 else None
    if not citizen_uid or not dept_id or not wa_e164 or not wa_ver or not wa_opt or not ms_enabled:
        return ("skipped", "CITIZEN_NOT_OPTED_IN_OR_UNVERIFIED")

    lang: SupportedLang = lang_raw if lang_raw in {"en", "hi", "mr"} else "en"  # type: ignore[assignment]
    portal_url = grievance_url(portal_base_url or settings.public_app_base_url, tracking_ref)
    ep_row = conn.execute(
        """
        SELECT COALESCE(epoch, 1)
        FROM app.v4_workflow_threads
        WHERE grievance_id = %s::uuid OR case_id = %s
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (str(grievance_id), str(grievance_id)),
    ).fetchone()
    case_epoch = max(1, int(ep_row[0]) if ep_row else 1)

    dedup = build_whatsapp_dedup_key(
        event_id=f"milestone:{grievance_id}:e{case_epoch}:{milestone}",
        recipient_e164=str(wa_e164),
        template_key=f"milestone:{milestone}",
    )
    body = build_milestone_message(
        tracking_ref=tracking_ref,
        event_kind=milestone,
        lang=lang,
        portal_url=portal_url,
        department_name=dept_name,
        sla_due_at=sla_due_at,
    )
    return reserve_outbound_whatsapp_in_tx(
        conn,
        settings,
        flow_kind="milestone_notification",
        idempotency_key=dedup,
        to_e164=str(wa_e164),
        body_text=body,
        grievance_id=str(grievance_id),
        department_id=str(dept_id),
        work_order_id=f"milestone:{status_history_id}",
        template_key=f"milestone:{milestone}",
        template_sid=settings.twilio_whatsapp_template_status_sid,
        template_name=settings.meta_whatsapp_template_status_name,
        template_language=lang,
        template_variables={"1": tracking_ref, "2": template_detail(milestone, portal_url)},
        tracking_ref=tracking_ref,
        workflow_epoch=case_epoch,
        case_version=case_version,
        recipient_user_id=str(citizen_uid),
    )


def sync_verified_phone_from_otp(
    conn: Any,
    *,
    user_id: str,
    verified_phone_e164: str,
) -> None:
    """Trusted server-only OTP sync setting `whatsapp_verified=true` (never callable by client)."""
    normalized = normalize_e164(verified_phone_e164)
    if normalized is None:
        return
    conn.execute("SELECT set_config('loksuno.trusted_otp_sync', '1', true)")
    conn.execute(
        """
        INSERT INTO app.citizen_notification_preferences (
            user_id, whatsapp_e164, whatsapp_verified, whatsapp_opt_in, updated_at
        ) VALUES (%s::uuid, %s, true, false, now())
        ON CONFLICT (user_id) DO UPDATE SET
            whatsapp_e164 = EXCLUDED.whatsapp_e164,
            whatsapp_verified = true,
            updated_at = now()
        """,
        (str(user_id), normalized),
    )


def persist_inbound_webhook_in_tx(
    conn: Any,
    settings: Settings,
    *,
    message_sid: str,
    form_params: dict[str, str],
) -> dict[str, Any]:
    """Durably persist signed Twilio inbound webhook into canonical `app.twilio_webhook_events`."""
    fp = f"twilio:in:{message_sid}"
    from_e164 = normalize_e164(form_params.get("From"))
    to_e164 = normalize_e164(form_params.get("To"))
    acct_sid = str(form_params.get("AccountSid") or settings.twilio_account_sid or "twilio")
    raw_body_text = redact_secrets(str(form_params.get("Body") or ""))[:1600]
    sanitized_body_text = redact_verification_codes(raw_body_text)
    is_verify_msg = extract_verification_code(raw_body_text) is not None
    button_payload = (form_params.get("ButtonPayload") or form_params.get("ListId") or "").strip() or None
    reply_to_sid = (form_params.get("OriginalRepliedMessageSid") or "").strip() or None
    num_media = max(0, min(int(form_params.get("NumMedia") or 0), 10))

    # Consume signed verification code BEFORE persisting sanitized webhook event.
    # Transient DB errors or missing 001200 table propagate -> HTTP 503 retry (fail closed).
    verify_outcome: dict[str, Any] | None = None
    if is_verify_msg:
        if not from_e164:
            verify_outcome = {"matched": False, "outcome": "verification_challenge_invalid_or_expired"}
        elif not challenge_table_exists(conn):
            raise RuntimeError("WHATSAPP_VERIFICATION_STORAGE_UNAVAILABLE")
        else:
            verify_outcome = consume_phone_verification_challenge_in_tx(
                conn,
                sender_e164=from_e164,
                body_text=raw_body_text,
                message_sid=message_sid,
            )

    media_items: list[dict[str, Any]] = []
    for idx in range(0 if is_verify_msg else num_media):
        m_url = str(form_params.get(f"MediaUrl{idx}") or "").strip()
        m_type = str(form_params.get(f"MediaContentType{idx}") or "application/octet-stream")[:120]
        allowed, reason = is_allowed_twilio_media_url(
            m_url,
            allowed_hosts=settings.whatsapp_media_allowed_hosts,
        )
        media_items.append(
            {
                "media_index": idx,
                "url": m_url if allowed else None,
                "mime_type": m_type,
                "url_allowed": allowed,
                "rejection_reason": None if allowed else reason,
            }
        )

    payload_json: dict[str, Any] = {
        "provider": "twilio",
        "body_text": sanitized_body_text,
        "button_payload": None if is_verify_msg else button_payload,
        "reply_to_message_id": None if is_verify_msg else reply_to_sid,
        "media_items": media_items,
    }
    if is_verify_msg:
        payload_json["flow_kind"] = "phone_verification"
    ev_row = conn.execute(
        """
        INSERT INTO app.twilio_webhook_events (
            event_kind, provider, account_sid, message_sid, event_fingerprint,
            signature_verified, from_address, to_address,
            original_replied_message_sid, num_media, payload_json,
            processing_status, error_code, processed_at
        ) VALUES (
            'inbound_message', 'twilio', %s, %s, %s,
            true, %s, %s,
            %s, %s, %s::jsonb,
            %s, %s, %s
        )
        ON CONFLICT (event_fingerprint) DO NOTHING
        RETURNING id::text
        """,
        (
            acct_sid,
            message_sid,
            fp,
            from_e164,
            to_e164,
            None if is_verify_msg else reply_to_sid,
            0 if is_verify_msg else num_media,
            json.dumps(payload_json),
            (
                ("PROCESSED" if (verify_outcome or {}).get("matched") else "UNMATCHED")
                if is_verify_msg
                else "PENDING"
            ),
            (
                (None if (verify_outcome or {}).get("matched") else (verify_outcome or {}).get("outcome"))
                if is_verify_msg
                else None
            ),
            datetime.now(UTC) if is_verify_msg else None,
        ),
    ).fetchone()
    if ev_row is None:
        return {"accepted": True, "duplicate": True, "message_sid": message_sid}

    ev_id = str(ev_row[0])
    if from_e164 and to_e164:
        now_utc = datetime.now(UTC)
        conn.execute(
            """
            INSERT INTO app.whatsapp_service_windows (
                from_address, recipient_address, last_inbound_at,
                last_inbound_message_sid, expires_at, opt_out_status, updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, 'active', now()
            )
            ON CONFLICT (from_address, recipient_address) DO UPDATE SET
                last_inbound_at = GREATEST(app.whatsapp_service_windows.last_inbound_at, EXCLUDED.last_inbound_at),
                last_inbound_message_sid = EXCLUDED.last_inbound_message_sid,
                expires_at = GREATEST(app.whatsapp_service_windows.expires_at, EXCLUDED.expires_at),
                updated_at = now()
            """,
            (to_e164, from_e164, now_utc, message_sid, now_utc + timedelta(hours=24)),
        )

    if not is_verify_msg:
        conn.execute(
            """
            INSERT INTO app.workflow_jobs (
                job_type, idempotency_key, status, provider_name
            ) VALUES (%s, %s, 'PENDING', 'twilio_whatsapp')
            ON CONFLICT (idempotency_key) DO NOTHING
            """,
            (WHATSAPP_INBOUND_JOB_TYPE, f"wa-in:{message_sid}"),
        )
    return {
        "accepted": True,
        "duplicate": False,
        "message_sid": message_sid,
        "webhook_event_id": ev_id,
        "media_count": 0 if is_verify_msg else num_media,
        **({"outcome": (verify_outcome or {}).get("outcome"), "verified": bool((verify_outcome or {}).get("matched"))} if is_verify_msg else {}),
    }


def persist_status_callback_in_tx(
    conn: Any,
    *,
    message_sid: str,
    message_status: str,
    error_code: str | None = None,
    provider: str = "twilio",
) -> dict[str, Any]:
    """Persist delivery status receipt monotonically into canonical tables."""
    mapped = map_twilio_status(message_status)
    fp = f"{provider}:status:{message_sid}:{mapped}"
    ev_row = conn.execute(
        """
        INSERT INTO app.twilio_webhook_events (
            event_kind, provider, account_sid, message_sid, event_fingerprint,
            signature_verified, message_status, error_code, num_media,
            payload_json, processing_status, processed_at
        ) VALUES (
            'status_callback', %s, %s, %s, %s,
            true, %s, %s, 0,
            '{}'::jsonb, 'PROCESSED', now()
        )
        ON CONFLICT (event_fingerprint) DO NOTHING
        RETURNING id::text
        """,
        (provider, provider, message_sid, fp, mapped, error_code),
    ).fetchone()
    if ev_row is None:
        return {"accepted": True, "duplicate": True, "status": mapped}

    row = conn.execute(
        """
        SELECT id::text, status
        FROM app.whatsapp_dispatches
        WHERE provider_message_sid = %s
        FOR UPDATE
        """,
        (message_sid,),
    ).fetchone()
    if row is None:
        return {"accepted": True, "duplicate": False, "status": mapped, "matched": False}

    disp_id, cur_status = str(row[0]), str(row[1])
    if should_advance_delivery_status(cur_status, mapped):
        now_utc = datetime.now(UTC)
        conn.execute(
            """
            UPDATE app.whatsapp_dispatches
            SET status = %s,
                provider_status = %s,
                provider_error_code = COALESCE(%s, provider_error_code),
                delivered_at = CASE WHEN %s = 'DELIVERED' AND delivered_at IS NULL THEN %s ELSE delivered_at END,
                read_at = CASE WHEN %s = 'READ' AND read_at IS NULL THEN %s ELSE read_at END,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (mapped, message_status, error_code, mapped, now_utc, mapped, now_utc, disp_id),
        )
        if mapped == "FAILED":
            conn.execute(
                """
                UPDATE app.whatsapp_budget_ledger
                SET status = 'released', actual_usd = 0, updated_at = now()
                WHERE provider_message_sid = %s AND status = 'reserved'
                """,
                (message_sid,),
            )
        return {"accepted": True, "duplicate": False, "status": mapped, "advanced": True}
    return {"accepted": True, "duplicate": False, "status": cur_status, "advanced": False}


def fetch_validate_and_store_meta_media(
    *,
    media_id: str,
    filename: str | None,
    declared_mime_type: str,
    department_id: uuid.UUID,
    transport: TwilioWhatsAppTransport,
    storage_gateway: Any | None,
    settings: Settings,
) -> dict[str, Any]:
    """Download Meta media by authenticated ID, run C1 validation/EXIF strip, store privately.

    Never marks proof as officer-verified; strictly returns canonical CHECK statuses
    (`VALIDATED | REJECTED | FAILED_FETCH | FAILED_UPLOAD`).
    """
    from app.features.department_ai.email_attachment_ingest import (
        INBOX_SYSTEM_PLACEHOLDER_GRIEVANCE,
    )
    from app.features.department_ai.gmail_client import safe_attachment_name
    from app.services.evidence_service import SupabaseStorageGateway
    from app.services.evidence_validation import (
        EvidenceValidationError,
        validate_evidence_payload,
    )

    ext_hint = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
        "application/pdf": "pdf",
    }.get((declared_mime_type or "").lower().split(";", 1)[0].strip(), "bin")
    safe_name = safe_attachment_name(filename or f"whatsapp_media.{ext_hint}")

    fetch_fn = getattr(transport, "fetch_media_by_id", None)
    if not callable(fetch_fn):
        return {
            "provider_media_id": media_id,
            "filename": safe_name,
            "declared_mime_type": declared_mime_type,
            "size_bytes": 0,
            "exif_stripped": False,
            "validation_status": "FAILED_FETCH",
            "rejection_reason": "Active transport lacks Meta media_id download support.",
        }

    try:
        raw_bytes, actual_mime = fetch_fn(
            media_id,
            max_bytes=int(settings.whatsapp_media_max_bytes),
        )
    except PermissionError as exc:
        return {
            "provider_media_id": media_id,
            "filename": safe_name,
            "declared_mime_type": declared_mime_type,
            "size_bytes": 0,
            "exif_stripped": False,
            "validation_status": "REJECTED",
            "rejection_reason": str(exc)[:240],
        }
    except MetaMediaFetchError as exc:
        return {
            "provider_media_id": media_id,
            "filename": safe_name,
            "declared_mime_type": declared_mime_type,
            "size_bytes": 0,
            "exif_stripped": False,
            "validation_status": "FAILED_FETCH",
            "rejection_reason": exc.sanitized_reason,
            "http_status": exc.http_status,
            "meta_error_code": exc.meta_error_code,
            "meta_error_subcode": exc.meta_error_subcode,
            "credential_blocked": exc.credential_blocked,
            "retryable": exc.retryable,
            "fetch_stage": exc.stage,
            "proof_verified": False,
            "semantic_relevance": "unassessed",
        }
    except Exception as exc:
        return {
            "provider_media_id": media_id,
            "filename": safe_name,
            "declared_mime_type": declared_mime_type,
            "size_bytes": 0,
            "exif_stripped": False,
            "validation_status": "FAILED_FETCH",
            "rejection_reason": f"Meta media fetch failed: {type(exc).__name__}"[:240],
            "http_status": None,
            "meta_error_code": None,
            "meta_error_subcode": None,
            "credential_blocked": False,
            "retryable": True,
            "fetch_stage": "metadata",
            "proof_verified": False,
            "semantic_relevance": "unassessed",
        }

    try:
        validated = validate_evidence_payload(
            raw_bytes=raw_bytes,
            raw_filename=safe_name,
            declared_mime_type=actual_mime or declared_mime_type,
            user_id=department_id,
            grievance_id=INBOX_SYSTEM_PLACEHOLDER_GRIEVANCE,
            allowed_mime_types=settings.evidence_allowed_mime_types,
            max_file_size_mb=settings.evidence_max_file_size_mb,
        )
    except EvidenceValidationError as exc:
        return {
            "provider_media_id": media_id,
            "filename": safe_name,
            "declared_mime_type": actual_mime or declared_mime_type,
            "size_bytes": len(raw_bytes),
            "exif_stripped": False,
            "validation_status": "REJECTED",
            "rejection_reason": str(exc)[:240],
        }

    storage_key: str | None = f"whatsapp-intake/{department_id}/{validated.storage_object_key}"
    storage_bucket: str | None = settings.evidence_storage_bucket
    status_out = "VALIDATED"
    err_out: str | None = None
    service_token = (settings.supabase_secret_key or "").strip()

    if storage_gateway is not None:
        if isinstance(storage_gateway, SupabaseStorageGateway) and not service_token:
            status_out = "FAILED_UPLOAD"
            storage_key = None
            storage_bucket = None
            err_out = "Evidence storage secret token unavailable for WhatsApp worker upload."
        else:
            try:
                storage_gateway.upload_object(
                    bucket=settings.evidence_storage_bucket,
                    object_key=storage_key,
                    data=validated.sanitized_bytes,
                    content_type=validated.verified_mime_type,
                    citizen_token=service_token or "worker-storage-token",
                )
            except Exception as up_exc:
                status_out = "FAILED_UPLOAD"
                storage_key = None
                storage_bucket = None
                err_out = f"Private storage upload failed: {type(up_exc).__name__}"[:240]

    return {
        "provider_media_id": media_id,
        "filename": validated.original_filename,
        "declared_mime_type": validated.declared_mime_type,
        "verified_mime_type": validated.verified_mime_type,
        "size_bytes": validated.file_size_bytes,
        "sha256": validated.sha256,
        "exif_stripped": validated.exif_stripped,
        "storage_object_key": storage_key,
        "storage_bucket": storage_bucket,
        "validation_status": status_out,
        "rejection_reason": err_out,
        "http_status": 200,
        "meta_error_code": None,
        "meta_error_subcode": None,
        "credential_blocked": False,
        "retryable": status_out == "FAILED_UPLOAD",
        "fetch_stage": "upload" if status_out == "FAILED_UPLOAD" else "validated",
        "proof_verified": False,
        "semantic_relevance": "unassessed",
    }


_PLACEHOLDER_UUIDS = frozenset(
    {
        "00000000-0000-0000-0000-000000000000",
        "00000000-0000-0000-0000-000000000001",
    }
)


def _valid_real_uuid(value: Any) -> uuid.UUID | None:
    """Return a real parsed UUID, rejecting nil/placeholder IDs."""
    parsed = _maybe_uuid(value)
    if parsed is None or parsed in _PLACEHOLDER_UUIDS:
        return None
    return uuid.UUID(parsed)


def _ingest_inbound_media_to_canonical_table(
    conn: Any,
    settings: Settings,
    *,
    webhook_event_id: str,
    grievance_id: str | None,
    department_id: str | None,
    media_items: list[dict[str, Any]],
    transport: TwilioWhatsAppTransport,
    storage_gateway: Any | None,
) -> tuple[int, int]:
    """Download, validate, EXIF-strip, upload privately & record in `app.whatsapp_inbound_attachments`."""
    from app.features.department_ai.gmail_client import safe_attachment_name
    from app.services.evidence_service import SupabaseStorageGateway
    from app.services.evidence_validation import EvidenceValidationError, validate_evidence_payload

    dept_uuid = _valid_real_uuid(department_id)
    grievance_uuid = _valid_real_uuid(grievance_id)
    if dept_uuid is None or grievance_uuid is None:
        rej_reason = (
            "MISSING_OR_INVALID_DEPARTMENT_ID"
            if dept_uuid is None
            else "MISSING_OR_INVALID_GRIEVANCE_ID"
        )
        for idx, item in enumerate(media_items):
            safe_name = safe_attachment_name(item.get("filename") or "whatsapp_media.bin")
            declared_mime = str(item.get("mime_type") or "application/octet-stream")
            meta_media_id = str(item.get("media_id") or "").strip() or None
            conn.execute(
                """
                INSERT INTO app.whatsapp_inbound_attachments (
                    webhook_event_id, grievance_id, media_index,
                    provider_media_id, provider_media_url, filename,
                    declared_mime_type, size_bytes, exif_stripped,
                    validation_status, rejection_reason
                ) VALUES (
                    %s::uuid, %s::uuid, %s,
                    %s, NULL, %s,
                    %s, 0, false,
                    'REJECTED', %s
                )
                ON CONFLICT (webhook_event_id, media_index) DO NOTHING
                """,
                (
                    webhook_event_id,
                    str(grievance_uuid) if grievance_uuid is not None else None,
                    idx,
                    meta_media_id,
                    safe_name,
                    declared_mime,
                    rej_reason,
                ),
            )
        return 0, len(media_items)
    validated_cnt = 0
    failed_cnt = 0

    for idx, item in enumerate(media_items):
        meta_media_id = str(item.get("media_id") or "").strip()
        src_url = str(item.get("url") or "").strip() or None
        declared_mime = str(item.get("mime_type") or "application/octet-stream")
        fname = item.get("filename")

        if meta_media_id:
            rec = fetch_validate_and_store_meta_media(
                media_id=meta_media_id,
                filename=fname,
                declared_mime_type=declared_mime,
                department_id=dept_uuid,
                transport=transport,
                storage_gateway=storage_gateway,
                settings=settings,
            )
            conn.execute(
                """
                INSERT INTO app.whatsapp_inbound_attachments (
                    webhook_event_id, grievance_id, media_index,
                    provider_media_id, provider_media_url, filename,
                    declared_mime_type, verified_mime_type, size_bytes,
                    sha256, exif_stripped, storage_object_key,
                    storage_bucket, validation_status, rejection_reason
                ) VALUES (
                    %s::uuid, %s::uuid, %s,
                    %s, NULL, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s
                )
                ON CONFLICT (webhook_event_id, media_index) DO NOTHING
                """,
                (
                    webhook_event_id,
                    grievance_id,
                    idx,
                    meta_media_id,
                    rec["filename"],
                    rec.get("declared_mime_type"),
                    rec.get("verified_mime_type"),
                    int(rec.get("size_bytes") or 0),
                    rec.get("sha256"),
                    bool(rec.get("exif_stripped", False)),
                    rec.get("storage_object_key"),
                    rec.get("storage_bucket"),
                    rec["validation_status"],
                    rec.get("rejection_reason"),
                ),
            )
            if rec["validation_status"] == "VALIDATED":
                validated_cnt += 1
            else:
                failed_cnt += 1
            continue

        # Twilio URL path
        safe_name = safe_attachment_name(fname or "whatsapp_media.bin")
        if item.get("url_allowed") is False or not src_url:
            conn.execute(
                """
                INSERT INTO app.whatsapp_inbound_attachments (
                    webhook_event_id, grievance_id, media_index,
                    provider_media_url, filename, declared_mime_type,
                    size_bytes, exif_stripped, validation_status, rejection_reason
                ) VALUES (
                    %s::uuid, %s::uuid, %s,
                    %s, %s, %s,
                    0, false, 'REJECTED', %s
                )
                ON CONFLICT (webhook_event_id, media_index) DO NOTHING
                """,
                (
                    webhook_event_id,
                    grievance_id,
                    idx,
                    (urlparse(src_url).hostname if src_url else None),
                    safe_name,
                    declared_mime,
                    str(item.get("rejection_reason") or "disallowed_media_url")[:240],
                ),
            )
            failed_cnt += 1
            continue

        try:
            raw_bytes, actual_mime = transport.fetch_media(
                src_url, max_bytes=int(settings.whatsapp_media_max_bytes)
            )
            val = validate_evidence_payload(
                raw_bytes=raw_bytes,
                raw_filename=safe_name,
                declared_mime_type=actual_mime or declared_mime,
                user_id=dept_uuid,
                grievance_id=grievance_uuid,
                allowed_mime_types=settings.evidence_allowed_mime_types,
                max_file_size_mb=settings.evidence_max_file_size_mb,
            )
            storage_key = f"whatsapp-intake/{dept_uuid}/{val.storage_object_key}"
            bucket = settings.evidence_storage_bucket
            st_out = "VALIDATED"
            rej_out = None
            svc_tok = (settings.supabase_secret_key or "").strip()
            if storage_gateway is not None:
                if isinstance(storage_gateway, SupabaseStorageGateway) and not svc_tok:
                    st_out, storage_key, bucket, rej_out = "FAILED_UPLOAD", None, None, "MISSING_STORAGE_SECRET"
                else:
                    storage_gateway.upload_object(
                        bucket=bucket,
                        object_key=storage_key,
                        data=val.sanitized_bytes,
                        content_type=val.verified_mime_type,
                        citizen_token=svc_tok or "worker-storage-token",
                    )
            conn.execute(
                """
                INSERT INTO app.whatsapp_inbound_attachments (
                    webhook_event_id, grievance_id, media_index,
                    provider_media_url, filename, declared_mime_type,
                    verified_mime_type, size_bytes, sha256, exif_stripped,
                    storage_object_key, storage_bucket, validation_status, rejection_reason
                ) VALUES (
                    %s::uuid, %s::uuid, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s
                )
                ON CONFLICT (webhook_event_id, media_index) DO NOTHING
                """,
                (
                    webhook_event_id, grievance_id, idx,
                    src_url[:240], val.original_filename, val.declared_mime_type,
                    val.verified_mime_type, val.file_size_bytes, val.sha256, val.exif_stripped,
                    storage_key, bucket, st_out, rej_out,
                ),
            )
            if st_out == "VALIDATED":
                validated_cnt += 1
            else:
                failed_cnt += 1
        except EvidenceValidationError as exc:
            conn.execute(
                """
                INSERT INTO app.whatsapp_inbound_attachments (
                    webhook_event_id, grievance_id, media_index,
                    provider_media_url, filename, declared_mime_type,
                    size_bytes, exif_stripped, validation_status, rejection_reason
                ) VALUES (
                    %s::uuid, %s::uuid, %s,
                    %s, %s, %s,
                    0, false, 'REJECTED', %s
                )
                ON CONFLICT (webhook_event_id, media_index) DO NOTHING
                """,
                (webhook_event_id, grievance_id, idx, src_url[:240], safe_name, declared_mime, str(exc)[:240]),
            )
            failed_cnt += 1
        except Exception as exc:
            conn.execute(
                """
                INSERT INTO app.whatsapp_inbound_attachments (
                    webhook_event_id, grievance_id, media_index,
                    provider_media_url, filename, declared_mime_type,
                    size_bytes, exif_stripped, validation_status, rejection_reason
                ) VALUES (
                    %s::uuid, %s::uuid, %s,
                    %s, %s, %s,
                    0, false, 'FAILED_FETCH', %s
                )
                ON CONFLICT (webhook_event_id, media_index) DO NOTHING
                """,
                (webhook_event_id, grievance_id, idx, src_url[:240], safe_name, declared_mime, type(exc).__name__[:80]),
            )
            failed_cnt += 1

    return validated_cnt, failed_cnt


def _load_open_contractor_dispatches(
    conn: Any,
    sender_e164: str,
) -> tuple[list[OpenContractorDispatch], dict[str, int]]:
    rows = conn.execute(
        """
        SELECT wd.grievance_id::text, COALESCE(wd.tracking_ref, g.tracking_ref),
               wd.work_order_id, COALESCE(wd.case_epoch, 1),
               COALESCE(wd.case_version, g.version, 1),
               wd.provider_message_sid, wd.recipient_address,
               COALESCE(t.epoch, 1),
               ca.id::text AS explicit_assignment_id
        FROM app.whatsapp_dispatches wd
        JOIN app.grievances g ON g.id = wd.grievance_id
        LEFT JOIN app.v4_workflow_threads t
          ON t.grievance_id = wd.grievance_id OR t.case_id = wd.grievance_id::text
        LEFT JOIN app.contractor_assignments ca
          ON ca.id::text = wd.work_order_id
         AND ca.grievance_id = wd.grievance_id
         AND ca.id::text <> wd.grievance_id::text
         AND wd.contact_id IS NOT NULL
         AND ca.contractor_contact_id = wd.contact_id
        WHERE wd.flow_kind = 'contractor_coordination'
          AND wd.recipient_address = %s
          AND wd.status IN ('QUEUED', 'SENDING', 'SENT', 'DELIVERED', 'READ')
        ORDER BY wd.created_at DESC
        LIMIT 25
        """,
        (sender_e164,),
    ).fetchall()
    grouped: dict[tuple[str, str, int], tuple[str, int, str, set[str], str | None]] = {}
    epochs: dict[str, int] = {}
    for row in rows:
        gid, ref, wo_id, ep, ver, sid, rec_addr, live_ep = row[:8]
        explicit_ca_id = str(row[8]) if len(row) > 8 and row[8] else None
        key = (str(gid), str(wo_id), int(ep))
        epochs[str(gid)] = int(live_ep)
        entry = grouped.setdefault(
            key,
            (str(ref or ""), int(ver), str(rec_addr), set(), explicit_ca_id),
        )
        if sid:
            entry[3].add(str(sid))
        if explicit_ca_id and not entry[4]:
            grouped[key] = (entry[0], entry[1], entry[2], entry[3], explicit_ca_id)
    dispatches = [
        OpenContractorDispatch(
            case_id=gid,
            tracking_ref=val[0],
            work_order_task_id=wo_id,
            epoch=ep,
            case_version=val[1],
            outbound_message_sids=frozenset(val[3]),
            contact_e164=val[2],
            explicit_assignment_id=val[4],
        )
        for (gid, wo_id, ep), val in grouped.items()
    ]
    return dispatches, epochs


def _load_pending_verification_cycles(
    conn: Any,
    sender_e164: str,
) -> list[PendingVerificationCycle]:
    rows = conn.execute(
        """
        SELECT c.cycle_id, c.grievance_id::text, g.tracking_ref,
               g.citizen_user_id::text, p.whatsapp_e164, c.epoch, c.citizen_due_at,
               wd.provider_message_sid
        FROM app.v4_consultation_cycles c
        JOIN app.grievances g ON g.id = c.grievance_id
        JOIN app.citizen_notification_preferences p
          ON p.user_id = g.citizen_user_id
         AND p.whatsapp_verified = true
         AND p.whatsapp_opt_in = true
        LEFT JOIN app.whatsapp_dispatches wd
          ON wd.consultation_cycle_id = c.cycle_id
         AND wd.flow_kind = 'citizen_verification'
        WHERE c.status = 'ACTIVE'
          AND p.whatsapp_e164 = %s
        ORDER BY c.created_at DESC
        LIMIT 25
        """,
        (sender_e164,),
    ).fetchall()
    grouped: dict[str, tuple[str, str, str, str, int, datetime, set[str]]] = {}
    for cid, gid, ref, uid, e164, ep, due_at, sid in rows:
        entry = grouped.setdefault(
            str(cid),
            (str(gid), str(ref), str(uid), str(e164), int(ep), due_at, set()),
        )
        if sid:
            entry[6].add(str(sid))
    return [
        PendingVerificationCycle(
            cycle_id=cid,
            grievance_id=val[0],
            tracking_ref=val[1],
            citizen_user_id=val[2],
            citizen_e164=val[3],
            epoch=val[4],
            citizen_due_at=val[5],
            outbound_message_sids=frozenset(val[6]),
        )
        for cid, val in grouped.items()
    ]


def _narrow_to_pending_assignment(
    conn: Any,
    dispatches: list[OpenContractorDispatch],
) -> list[OpenContractorDispatch]:
    """For a bare ACCEPT/REJECT, keep the only explicit assignment still awaiting an answer.

    Never infers contractor assignments from UUID-shaped V4 work-order task IDs.
    Returns the input unchanged if any dispatch lacks an explicit assignment ID or is ambiguous.
    """
    explicit_ids = {d.explicit_assignment_id for d in dispatches if d.explicit_assignment_id}
    if len(explicit_ids) != len(dispatches) or len(explicit_ids) < 2:
        return dispatches
    if not all(_valid_real_uuid(i) is not None for i in explicit_ids):
        return dispatches
    rows = conn.execute(
        """
        SELECT id::text, assignment_status
        FROM app.contractor_assignments
        WHERE id = ANY(%s::uuid[])
        """,
        (list(explicit_ids),),
    ).fetchall()
    pending = {r[0] for r in rows if r[1] == "PENDING_CONFIRMATION"}
    if len(rows) != len(explicit_ids) or len(pending) != 1:
        return dispatches
    return [d for d in dispatches if d.explicit_assignment_id in pending]


def process_inbound_whatsapp_job(
    settings: Settings,
    *,
    message_sid: str,
    transport: TwilioWhatsAppTransport | None = None,
    storage_gateway: Any | None = None,
    use_model_assessment: bool = True,
) -> dict[str, Any]:
    """Durable worker processor reading from canonical `app.twilio_webhook_events`.

    Handles both Twilio and Meta Cloud API inbound messages identically:
    - Citizen verification: exact `cycle_id` button payload / reply-to / ref correlation,
      preserves full reply history, separates late replies, NEVER auto-closes on YES alone.
    - Contractor coordination: prompt-injection check, stale-epoch check, authentic media
      validation into private storage (`proof_verified=False`), canonical
      `app.field_work_communications` insert, and exact-once wake on shared
      `app.v4_workflow_waits` (safe against concurrent Gmail/WhatsApp races!).
    """
    from app.features.contractor_automation.service import (
        parse_contractor_decision,
        record_whatsapp_reply_in_tx,
    )
    from app.features.v4_workspace.consultation_lifecycle import reconcile_citizen_reply_effect
    from app.features.v4_workspace.reply_lifecycle import (
        assess_inbound_reply_with_model,
        map_category_to_comm_interpretation,
        resolve_case_evidence_policy,
    )

    wa_transport = transport or build_whatsapp_transport(settings)
    post_commit_consultation_args: dict[str, Any] | None = None
    post_commit_outreach_args: dict[str, Any] | None = None
    result: dict[str, Any] = {"message_sid": message_sid}

    with open_backend_service_transaction(settings) as conn:
        ev_row = conn.execute(
            """
            SELECT id::text, from_address, original_replied_message_sid,
                   num_media, payload_json, received_at, processing_status
            FROM app.twilio_webhook_events
            WHERE event_kind = 'inbound_message' AND message_sid = %s
            ORDER BY received_at ASC
            LIMIT 1
            FOR UPDATE
            """,
            (message_sid,),
        ).fetchone()
        if ev_row is None:
            return {"message_sid": message_sid, "outcome": "missing_message"}

        ev_id, from_e164, reply_to_sid, _num_media, raw_pj, received_raw, proc_status = ev_row
        ev_id = str(ev_id)
        if str(proc_status) == "PROCESSED":
            return {"message_sid": message_sid, "outcome": "already_processed"}

        pj = json.loads(raw_pj) if isinstance(raw_pj, str) else (dict(raw_pj) if raw_pj else {})
        body_text = str(pj.get("body_text") or "")
        button_payload = str(pj.get("button_payload") or "").strip() or None
        media_items = list(pj.get("media_items") or [])
        received_at = _parse_iso_dt(pj.get("provider_timestamp") or received_raw, datetime.now(UTC))

        if not from_e164:
            conn.execute(
                """
                UPDATE app.twilio_webhook_events
                SET processing_status = 'FAILED', error_code = 'INVALID_SENDER_E164', processed_at = now()
                WHERE id = %s::uuid
                """,
                (ev_id,),
            )
            return {"message_sid": message_sid, "outcome": "invalid_sender"}

        # Defense-in-depth: never route verification code messages into grievance workflows.
        if extract_verification_code(body_text) is not None:
            pj["flow_kind"] = "phone_verification"
            pj["body_text"] = redact_verification_codes(body_text)
            conn.execute(
                """
                UPDATE app.twilio_webhook_events
                SET processing_status = 'UNMATCHED',
                    error_code = 'verification_must_run_at_intake',
                    payload_json = %s::jsonb,
                    processed_at = now()
                WHERE id = %s::uuid
                """,
                (json.dumps(pj), ev_id),
            )
            return {
                "message_sid": message_sid,
                "outcome": "verification_challenge_invalid_or_expired",
                "verified": False,
            }

        # Explicit opt-out (EN/HI/MR): revoke across service window, citizen prefs, and contractor contact.
        # Never triggers grievance transitions or wakes.
        if is_exact_opt_out_message(body_text):
            from_addr = _active_from_address(settings)
            conn.execute(
                """
                UPDATE app.whatsapp_service_windows
                SET opt_out_status = 'opted_out', updated_at = now()
                WHERE recipient_address = %s AND (from_address = %s OR %s = '')
                """,
                (str(from_e164), from_addr, from_addr),
            )
            conn.execute(
                """
                UPDATE app.citizen_notification_preferences
                SET whatsapp_opt_in = false,
                    whatsapp_opted_out_at = now(),
                    updated_at = now()
                WHERE whatsapp_e164 = %s
                """,
                (str(from_e164),),
            )
            conn.execute(
                """
                UPDATE app.field_contacts
                SET whatsapp_opt_in_status = 'opted_out'
                WHERE whatsapp_phone = %s
                """,
                (str(from_e164),),
            )
            pj["flow_kind"] = "opt_out"
            conn.execute(
                """
                UPDATE app.twilio_webhook_events
                SET processing_status = 'PROCESSED',
                    payload_json = %s::jsonb,
                    processed_at = now()
                WHERE id = %s::uuid
                """,
                (json.dumps(pj), ev_id),
            )
            return {
                "message_sid": message_sid,
                "outcome": "opted_out",
                "woken_waits": 0,
            }

        # 1. Check active citizen verification cycles for this verified phone first.
        pending_cycles = _load_pending_verification_cycles(conn, str(from_e164))
        open_dispatches, live_epochs = _load_open_contractor_dispatches(conn, str(from_e164))

        is_citizen_route = bool(
            pending_cycles
            and (
                button_payload
                or any(reply_to_sid in c.outbound_message_sids for c in pending_cycles if reply_to_sid)
                or not open_dispatches
            )
        )

        if is_citizen_route:
            parsed = correlate_citizen_verification_reply(
                sender_e164=str(from_e164),
                body_text=body_text,
                button_payload=button_payload,
                original_replied_sid=reply_to_sid,
                received_at=received_at,
                pending_cycles=pending_cycles,
            )
            if parsed.cycle is not None and parsed.canonical_feedback in {"resolved", "not_resolved"}:
                cyc = parsed.cycle
                # Lock cycle row atomically to prevent concurrent feedback races & verify deadline/status.
                cyc_lock = conn.execute(
                    """
                    SELECT status, citizen_due_at
                    FROM app.v4_consultation_cycles
                    WHERE cycle_id = %s
                    FOR UPDATE
                    """,
                    (cyc.cycle_id,),
                ).fetchone()
                if cyc_lock is not None and str(cyc_lock[0] or "").upper() != "ACTIVE":
                    pj["flow_kind"] = "uncorrelated"
                    conn.execute(
                        """
                        UPDATE app.twilio_webhook_events
                        SET processing_status = 'UNMATCHED',
                            grievance_id = %s::uuid,
                            error_code = 'cycle_not_active',
                            payload_json = %s::jsonb,
                            processed_at = now()
                        WHERE id = %s::uuid
                        """,
                        (cyc.grievance_id, json.dumps(pj), ev_id),
                    )
                    result.update({"outcome": "cycle_not_active", "cycle_id": cyc.cycle_id})
                else:
                    effective_due = cyc_lock[1] if (cyc_lock is not None and cyc_lock[1] is not None) else cyc.citizen_due_at
                    is_late = (received_at > effective_due) or (parsed.outcome == "late_response_stored_separately")
                    canonical_outcome = "confirm" if parsed.canonical_feedback == "resolved" else "unresolved"
                    reply_id = f"wa-rep-{uuid.uuid5(uuid.NAMESPACE_URL, message_sid).hex[:16]}"
                    is_superseded_by_newer = False
                    if not is_late:
                        newer_row = conn.execute(
                            """
                            SELECT 1
                            FROM app.v4_consultation_replies
                            WHERE cycle_id = %s
                              AND grievance_id = %s::uuid
                              AND is_late = false
                              AND server_received_at > %s
                            LIMIT 1
                            """,
                            (cyc.cycle_id, cyc.grievance_id, received_at),
                        ).fetchone()
                        if newer_row is not None:
                            # Reordered older delivery: preserve in history as non-effective!
                            is_superseded_by_newer = True
                        else:
                            conn.execute(
                                """
                                UPDATE app.v4_consultation_replies
                                SET is_effective = false
                                WHERE cycle_id = %s AND grievance_id = %s::uuid
                                  AND is_effective = true AND is_late = false
                                """,
                                (cyc.cycle_id, cyc.grievance_id),
                            )
                    ins_effective = (not is_late) and (not is_superseded_by_newer)
                    rep_ins = conn.execute(
                        """
                        INSERT INTO app.v4_consultation_replies (
                            reply_id, cycle_id, grievance_id, owner_user_id, epoch,
                            outcome, server_received_at, is_late, is_effective, note
                        ) VALUES (
                            %s, %s, %s::uuid, %s::uuid, %s,
                            %s, %s, %s, %s, %s
                        )
                        ON CONFLICT (reply_id) DO NOTHING
                        RETURNING reply_id
                        """,
                        (
                            reply_id,
                            cyc.cycle_id,
                            cyc.grievance_id,
                            cyc.citizen_user_id,
                            cyc.epoch,
                            canonical_outcome,
                            received_at,
                            is_late,
                            ins_effective,
                            body_text[:400] or f"WhatsApp button: {button_payload}",
                        ),
                    ).fetchone()
                    pj["flow_kind"] = "citizen_verification"
                    pj["cycle_id"] = cyc.cycle_id
                    if is_superseded_by_newer:
                        pj["reordered_older_reply"] = True
                    conn.execute(
                        """
                        UPDATE app.twilio_webhook_events
                        SET processing_status = 'PROCESSED',
                            grievance_id = %s::uuid,
                            payload_json = %s::jsonb,
                            processed_at = now()
                        WHERE id = %s::uuid
                        """,
                        (cyc.grievance_id, json.dumps(pj), ev_id),
                    )
                    if rep_ins is not None and (ins_effective or is_late):
                        post_commit_consultation_args = {
                            "cycle_id": cyc.cycle_id,
                            "case_id": cyc.grievance_id,
                            "reply_id": reply_id,
                            "epoch": cyc.epoch,
                            "outcome": canonical_outcome,
                            "is_late": is_late,
                            "note": body_text[:300],
                        }
                        # Capture canonical tracking_ref & version for shared WhatsApp+voice outreach store.
                        try:
                            conn.execute("SAVEPOINT wa_outreach_meta_sp;")
                            gr_meta = conn.execute(
                                "SELECT tracking_ref, version FROM app.grievances WHERE id = %s::uuid LIMIT 1",
                                (cyc.grievance_id,),
                            ).fetchone()
                            if gr_meta is not None and gr_meta[0]:
                                post_commit_outreach_args = {
                                    "provider_id": str(message_sid),
                                    "sender_e164": str(from_e164),
                                    "case_ref": str(gr_meta[0]),
                                    "case_version": int(gr_meta[1] or 1),
                                    "cycle_id": str(cyc.cycle_id),
                                    "raw_text": (
                                        "resolved"
                                        if parsed.canonical_feedback == "resolved"
                                        else "not_resolved"
                                    ),
                                    "received_at": received_at,
                                }
                            conn.execute("RELEASE SAVEPOINT wa_outreach_meta_sp;")
                        except Exception:
                            conn.execute("ROLLBACK TO SAVEPOINT wa_outreach_meta_sp;")
                    result.update(
                        {
                            "outcome": (
                                "reordered_older_preserved"
                                if is_superseded_by_newer
                                else ("late_response_stored_separately" if is_late else parsed.outcome)
                            ),
                            "cycle_id": cyc.cycle_id,
                            "reply_id": reply_id,
                            "is_effective": ins_effective,
                        }
                    )
            else:
                proc_st = "FAILED" if parsed.outcome == "prompt_injection_blocked" else "UNMATCHED"
                pj["flow_kind"] = "clarification" if parsed.clarification_prompt else "uncorrelated"
                conn.execute(
                    """
                    UPDATE app.twilio_webhook_events
                    SET processing_status = %s,
                        error_code = %s,
                        payload_json = %s::jsonb,
                        processed_at = now()
                    WHERE id = %s::uuid
                    """,
                    (proc_st, parsed.outcome, json.dumps(pj), ev_id),
                )
                result.update({"outcome": parsed.outcome, "clarification": parsed.clarification_prompt})
        else:
            # 2. Contractor coordination reply correlation & shared semantic evaluation.
            if (
                not reply_to_sid
                and parse_contractor_decision(body_text) in {"ACCEPT", "REJECT"}
                and not TRACKING_REF_RE.search(body_text)
            ):
                open_dispatches = _narrow_to_pending_assignment(conn, open_dispatches)
            corr = correlate_contractor_reply(
                sender_e164=str(from_e164),
                body_text=body_text,
                original_replied_sid=reply_to_sid,
                open_dispatches=open_dispatches,
                expected_epoch_by_case=live_epochs,
            )
            if corr.outcome != "correlated" or corr.matched is None:
                proc_st = "FAILED" if corr.outcome == "prompt_injection_blocked" else "UNMATCHED"
                pj["flow_kind"] = "clarification" if corr.clarification_prompt else "uncorrelated"
                conn.execute(
                    """
                    UPDATE app.twilio_webhook_events
                    SET processing_status = %s,
                        grievance_id = %s::uuid,
                        error_code = %s,
                        payload_json = %s::jsonb,
                        processed_at = now()
                    WHERE id = %s::uuid
                    """,
                    (
                        proc_st,
                        corr.matched.case_id if corr.matched else None,
                        corr.outcome,
                        json.dumps(pj),
                        ev_id,
                    ),
                )
                result.update({"outcome": corr.outcome, "clarification": corr.clarification_prompt})
            else:
                match = corr.matched
                case_uuid = _valid_real_uuid(match.case_id)
                if case_uuid is None:
                    pj["flow_kind"] = "uncorrelated"
                    pj["reason_code"] = "INVALID_GRIEVANCE_ID"
                    conn.execute(
                        """
                        UPDATE app.twilio_webhook_events
                        SET processing_status = 'UNMATCHED',
                            error_code = 'INVALID_GRIEVANCE_ID',
                            payload_json = %s::jsonb,
                            processed_at = now()
                        WHERE id = %s::uuid
                        """,
                        (json.dumps(pj), ev_id),
                    )
                    result.update(
                        {
                            "outcome": "invalid_grievance_id",
                            "error_code": "INVALID_GRIEVANCE_ID",
                        }
                    )
                    return result

                g_row = conn.execute(
                    """
                    SELECT g.department_id::text, d.source_department_id,
                           g.category_id, NULL::text AS subcategory, g.title, g.status
                    FROM app.grievances g
                    JOIN app.departments d ON d.id = g.department_id
                    WHERE g.id = %s::uuid
                    """,
                    (match.case_id,),
                ).fetchone()
                raw_dept_id = str(g_row[0]).strip() if (g_row and g_row[0] is not None) else ""
                dept_uuid = _valid_real_uuid(raw_dept_id)
                dept_code = str(g_row[1]).strip() if (g_row and g_row[1] is not None) else ""
                if g_row is None or dept_uuid is None or not dept_code:
                    pj["flow_kind"] = "uncorrelated"
                    pj["reason_code"] = "MISSING_AUTHORITATIVE_DEPARTMENT"
                    conn.execute(
                        """
                        UPDATE app.twilio_webhook_events
                        SET processing_status = 'UNMATCHED',
                            grievance_id = %s::uuid,
                            error_code = 'MISSING_AUTHORITATIVE_DEPARTMENT',
                            payload_json = %s::jsonb,
                            processed_at = now()
                        WHERE id = %s::uuid
                        """,
                        (match.case_id, json.dumps(pj), ev_id),
                    )
                    result.update(
                        {
                            "outcome": "missing_authoritative_department",
                            "error_code": "MISSING_AUTHORITATIVE_DEPARTMENT",
                        }
                    )
                    return result

                dept_id = str(dept_uuid)
                case_status = str(g_row[5] or "").upper()
                is_closed_case = case_status in {"CLOSED", "RESOLVED", "CANCELLED"}

                # Only route to Group 3 contractor assignment when explicit verified assignment_id
                # is present (NEVER infer from a UUID-shaped V4 work_order_task_id or grievance_id).
                explicit_ca_uuid = _valid_real_uuid(match.explicit_assignment_id)
                if explicit_ca_uuid is not None and explicit_ca_uuid != case_uuid:
                    reply = record_whatsapp_reply_in_tx(
                        conn,
                        settings=settings,
                        assignment_id=explicit_ca_uuid,
                        from_e164=str(from_e164),
                        body_text=body_text,
                        message_sid=message_sid,
                        provider_name=(
                            "meta_whatsapp"
                            if settings.whatsapp_provider == "meta_cloud"
                            else "twilio_whatsapp"
                        ),
                    )
                    result["assignment_decision"] = reply.get("decision")
                elif _maybe_uuid(match.work_order_task_id) is not None and explicit_ca_uuid is None:
                    # Preserve audit reason without mutating any contractor assignment.
                    pj["assignment_link_status"] = "not_inferred_from_task_id"
                    result["assignment_link_status"] = "not_inferred_from_task_id"

                valid_media, failed_media = (0, 0)
                if media_items:
                    valid_media, failed_media = _ingest_inbound_media_to_canonical_table(
                        conn,
                        settings,
                        webhook_event_id=ev_id,
                        grievance_id=match.case_id,
                        department_id=dept_id,
                        media_items=media_items,
                        transport=wa_transport,
                        storage_gateway=storage_gateway,
                    )

                policy = resolve_case_evidence_policy(
                    department_code=dept_code,
                    category_id=g_row[2] if g_row else None,
                    subcategory=g_row[3] if g_row else None,
                    case_title=str(g_row[4]) if g_row else "",
                )
                assessment_category: str = corr.reply_stage
                assessment_obj: Any | None = None
                interp_summary_value: str
                if use_model_assessment:
                    # Load real outbound question, prior replies, and current cursor for context-rich assessment.
                    outbound_ctx: str | None = None
                    prior_ctx: list[str] = []
                    cur_cursor: str | None = None
                    try:
                        ob_row = conn.execute(
                            """
                            SELECT body_text
                            FROM app.whatsapp_dispatches
                            WHERE grievance_id = %s::uuid
                              AND flow_kind = 'contractor_coordination'
                              AND status IN ('SENT', 'DELIVERED', 'READ')
                            ORDER BY created_at DESC
                            LIMIT 1
                            """,
                            (match.case_id,),
                        ).fetchone()
                        if ob_row and ob_row[0]:
                            outbound_ctx = str(ob_row[0])[:1200]
                        pr_rows = conn.execute(
                            """
                            SELECT interpretation, body_text
                            FROM app.field_work_communications
                            WHERE grievance_id = %s::uuid
                              AND direction = 'inbound'
                              AND case_epoch = %s
                              AND idempotency_key <> %s
                            ORDER BY created_at DESC
                            LIMIT 5
                            """,
                            (match.case_id, match.epoch, f"wa-comm:{message_sid}"),
                        ).fetchall()
                        prior_ctx = [
                            f"[{pr[0] or 'update'}] {str(pr[1] or '')[:220]}"
                            for pr in reversed(pr_rows)
                            if pr[1]
                        ]
                        t_cur = conn.execute(
                            """
                            SELECT checkpoint_cursor
                            FROM app.v4_workflow_threads
                            WHERE grievance_id = %s::uuid OR case_id = %s
                            LIMIT 1
                            """,
                            (match.case_id, match.case_id),
                        ).fetchone()
                        if t_cur and t_cur[0]:
                            cur_cursor = str(t_cur[0])
                    except Exception:
                        pass

                    assessment = assess_inbound_reply_with_model(
                        subject=f"WhatsApp reply {match.tracking_ref}",
                        body_text=body_text,
                        case_title=str(g_row[4]) if g_row else "",
                        tracking_ref=match.tracking_ref,
                        department_code=dept_code,
                        valid_attachment_count=valid_media,
                        rejected_attachment_count=failed_media,
                        evidence_policy=policy,
                        outbound_question_context=outbound_ctx,
                        previous_replies_context=prior_ctx or None,
                        current_stage_cursor=cur_cursor,
                        current_epoch=match.epoch,
                        settings=settings,
                    )
                    assessment_obj = assessment
                    assessment_category = str(assessment.category or "").strip().lower()
                    comm_interp = map_category_to_comm_interpretation(assessment.category)
                    summary_text = assessment.summary[:400]
                    interp_summary_value = assessment.to_metadata_json(
                        attachment_details=[],
                        received_at_iso=received_at.isoformat(),
                        intake_item_id=ev_id,
                    )
                else:
                    if corr.reply_stage == "unrelated_or_off_topic":
                        assessment_category = "unrelated"
                        comm_interp = "spoofed_or_ambiguous"
                    else:
                        comm_interp = (
                            corr.reply_stage
                            if corr.reply_stage in {"acknowledgment", "work_in_progress", "claimed_completion"}
                            else "acknowledgment"
                        )
                    summary_text = f"WhatsApp contractor update ({corr.reply_stage}); proof not verified."
                    interp_summary_value = summary_text

                model_uncertain_or_failed = assessment_obj is not None and (
                    assessment_obj.assessment_source == "model_unavailable_pending_review"
                    or assessment_obj.semantic_intent in {"ambiguous_or_vague", "unclassifiable_model_failed"}
                    or assessment_obj.effect_mode == "hold_no_advance"
                )
                should_block_wake = (
                    is_closed_case
                    or assessment_category in _NON_WAKING_ASSESSMENT_CATEGORIES
                    or comm_interp in {"auto_reply_ignored", "spoofed_or_ambiguous"}
                    or model_uncertain_or_failed
                )
                retain_completion_wait = (
                    not should_block_wake
                    and (
                        (
                            assessment_obj is not None
                            and assessment_obj.effect_mode == "acknowledge_and_wait"
                            and not assessment_obj.claims_completion
                        )
                        or (
                            assessment_obj is None
                            and comm_interp in {"acknowledgment", "work_in_progress"}
                        )
                    )
                ) or (
                    model_uncertain_or_failed and not is_closed_case
                )

                # Detect contradictory later evidence across BOTH email and WhatsApp channels
                # on the same (grievance_id, case_epoch, work_order_id). Never overwrite history!
                contradicts_comm_id: str | None = None
                reassessment_required = False
                if not should_block_wake:
                    prior_row = conn.execute(
                        """
                        SELECT id::text, interpretation
                        FROM app.field_work_communications
                        WHERE grievance_id = %s::uuid
                          AND direction = 'inbound'
                          AND case_epoch = %s
                          AND (work_order_id = %s OR work_order_id IS NULL)
                          AND idempotency_key <> %s
                          AND interpretation IN ('claimed_completion', 'unsuccessful_repair', 'missing_evidence')
                        ORDER BY created_at DESC
                        LIMIT 1
                        """,
                        (match.case_id, match.epoch, match.work_order_task_id, f"wa-comm:{message_sid}"),
                    ).fetchone()
                    if prior_row is not None:
                        prior_id, prior_interp = str(prior_row[0]), str(prior_row[1] or "")
                        if (
                            prior_interp == "claimed_completion"
                            and comm_interp in {"unsuccessful_repair", "missing_evidence", "clarification_requested"}
                        ) or (
                            prior_interp == "unsuccessful_repair"
                            and comm_interp == "claimed_completion"
                            and valid_media == 0
                        ):
                            contradicts_comm_id = prior_id
                            reassessment_required = True
                            summary_text = f"[REASSESSMENT REQUIRED] {summary_text}"[:400]

                if assessment_obj is not None:
                    try:
                        meta_obj = json.loads(interp_summary_value)
                    except Exception:
                        meta_obj = {}
                    meta_obj.update(
                        {
                            "summary": summary_text,
                            "channel": "whatsapp",
                            "whatsapp_provider": settings.whatsapp_provider,
                            "match_basis": "provider_message_sid" if reply_to_sid else "tracking_ref_or_sender",
                            "correlation_epoch": match.epoch,
                            "expected_task_id": match.work_order_task_id,
                            "reassessment_required": reassessment_required,
                            "contradiction_detected": reassessment_required,
                            "contradicts_communication_id": contradicts_comm_id,
                            "retained_completion_wait": retain_completion_wait,
                        }
                    )
                    interp_summary_value = json.dumps(meta_obj)
                elif settings.whatsapp_provider == "meta_cloud" and "[meta_cloud]" not in summary_text:
                    summary_text = f"[meta_cloud] {summary_text}"[:400]
                    interp_summary_value = summary_text

                # Honor existing app.field_work_communications CHECK (provider IN ('gmail','twilio','manual')).
                comm_provider = "twilio" if settings.whatsapp_provider == "twilio" else "manual"
                comm_delivery_status = "QUARANTINED" if (assessment_category == "guardrail_blocked_pending_review") else "RECEIVED"
                comm_id: str | None = None
                if dept_id:
                    c_ins = conn.execute(
                        """
                        INSERT INTO app.field_work_communications (
                            grievance_id, department_id, direction, delivery_status,
                            channel, provider, sender_address, recipient_address,
                            reply_to_provider_message_id, case_epoch, work_order_id,
                            sender_email, subject, body_text, provider_message_id,
                            interpretation, interpretation_summary, idempotency_key,
                            received_at
                        ) VALUES (
                            %s::uuid, %s::uuid, 'inbound', %s,
                            'whatsapp', %s, %s, %s,
                            %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s,
                            %s
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING
                        RETURNING id::text
                        """,
                        (
                            match.case_id,
                            dept_id,
                            comm_delivery_status,
                            comm_provider,
                            str(from_e164),
                            _active_from_address(settings),
                            reply_to_sid,
                            match.epoch,
                            match.work_order_task_id,
                            f"whatsapp:{from_e164}",
                            f"WhatsApp reply {match.tracking_ref}",
                            body_text[:1600],
                            message_sid,
                            comm_interp,
                            interp_summary_value,
                            f"wa-comm:{message_sid}",
                            received_at,
                        ),
                    ).fetchone()
                    comm_id = str(c_ins[0]) if c_ins else None
                    if comm_id and media_items:
                        conn.execute(
                            """
                            UPDATE app.whatsapp_inbound_attachments
                            SET communication_id = %s::uuid
                            WHERE webhook_event_id = %s::uuid
                              AND communication_id IS NULL
                            """,
                            (comm_id, ev_id),
                        )

                w_rows: list[Any] = []
                if not should_block_wake:
                    # Exact-once wake on shared contractor.reply_correlated wait (safe vs concurrent Gmail!).
                    ev_inbox_id = f"wa_reply:{message_sid}"
                    inbox_kind = (
                        "contractor.evidence_contradiction"
                        if reassessment_required
                        else "contractor.reply_correlated"
                    )
                    conn.execute(
                        """
                        INSERT INTO app.v4_event_inbox (
                            event_id, idempotency_key, kind, case_id, epoch, revision,
                            task_id, correlation_id, policy_version, department_code,
                            payload, occurred_at, processing_status
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, 'v4-a07-wa-reply-v1', %s,
                            %s::jsonb, now(), 'CONSUMED'
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING
                        """,
                        (
                            ev_inbox_id,
                            ev_inbox_id,
                            inbox_kind,
                            match.case_id,
                            match.epoch,
                            max(0, int(match.case_version)),
                            match.work_order_task_id,
                            f"corr-{ev_inbox_id}",
                            dept_code,
                            json.dumps(
                                {
                                    "channel": "whatsapp",
                                    "provider": settings.whatsapp_provider,
                                    "provider_message_sid": message_sid,
                                    "reply_stage": corr.reply_stage,
                                    "assessment_category": assessment_category,
                                    "interpretation": comm_interp,
                                    "proof_verified": False,
                                    "validated_media": valid_media,
                                    "failed_media": failed_media,
                                    "reassessment_required": reassessment_required,
                                    "contradiction_detected": reassessment_required,
                                    "contradicts_communication_id": contradicts_comm_id,
                                    "retained_completion_wait": retain_completion_wait,
                                    "eta_hint": assessment_obj.eta_hint if assessment_obj is not None else None,
                                    "claims_completion": (
                                        bool(assessment_obj.claims_completion)
                                        if assessment_obj is not None
                                        else comm_interp == "claimed_completion"
                                    ),
                                    "semantic_intent": (
                                        assessment_obj.semantic_intent
                                        if assessment_obj is not None
                                        else None
                                    ),
                                    "effect_mode": (
                                        assessment_obj.effect_mode
                                        if assessment_obj is not None
                                        else None
                                    ),
                                }
                            ),
                        ),
                    )
                    if not reassessment_required and not retain_completion_wait:
                        w_rows = conn.execute(
                            """
                            UPDATE app.v4_workflow_waits
                            SET status = 'WOKEN_BY_EVENT',
                                woke_by_event_id = %s,
                                woken_at = now()
                            WHERE status = 'WAITING'
                              AND resume_event_kind = 'contractor.reply_correlated'
                              AND case_id = %s
                              AND pinned_epoch = %s
                              AND (task_id = %s OR task_id IS NULL)
                            RETURNING id::text
                            """,
                            (ev_inbox_id, match.case_id, match.epoch, match.work_order_task_id),
                        ).fetchall()

                        if (
                            w_rows and comm_interp == "claimed_completion"
                            and not failed_media and not should_block_wake
                            and match.work_order_task_id
                            and assessment_obj is not None and assessment_obj.claims_completion
                            and assessment_obj.effect_mode == "claim_needs_verification"
                        ):
                            from app.features.v4_workspace.automatic_feedback import (
                                request_completion_feedback,
                            )

                            request_completion_feedback(
                                conn, settings, case_id=match.case_id, epoch=match.epoch,
                                task_id=match.work_order_task_id, channel="whatsapp",
                                has_attachment=bool(valid_media),
                            )

                final_proc_status = (
                    "FAILED"
                    if assessment_category == "guardrail_blocked_pending_review"
                    else ("UNMATCHED" if should_block_wake else "PROCESSED")
                )
                final_err_code = (
                    "late_reply_closed_case"
                    if is_closed_case
                    else (
                        assessment_category
                        if should_block_wake
                        else ("reassessment_required" if reassessment_required else None)
                    )
                )
                if result.get("assignment_decision"):
                    final_proc_status, final_err_code = "PROCESSED", None
                pj["flow_kind"] = "contractor_coordination"
                if reassessment_required:
                    pj["reassessment_required"] = True
                conn.execute(
                    """
                    UPDATE app.twilio_webhook_events
                    SET processing_status = %s,
                        grievance_id = %s::uuid,
                        department_id = %s::uuid,
                        communication_id = %s::uuid,
                        error_code = %s,
                        payload_json = %s::jsonb,
                        processed_at = now()
                    WHERE id = %s::uuid
                    """,
                    (final_proc_status, match.case_id, dept_id, comm_id, final_err_code, json.dumps(pj), ev_id),
                )
                result.update(
                    {
                        "outcome": (
                            "late_reply_stale_epoch"
                            if is_closed_case
                            else (
                                assessment_category
                                if should_block_wake
                                else ("reassessment_required" if reassessment_required else "correlated")
                            )
                        ),
                        "case_id": match.case_id,
                        "interpretation": comm_interp,
                        "woken_waits": len(w_rows),
                        "validated_media": valid_media,
                        "failed_media": failed_media,
                        "proof_verified": False,
                        "retained_completion_wait": retain_completion_wait,
                        "eta_hint": assessment_obj.eta_hint if assessment_obj is not None else None,
                        "claims_completion": (
                            bool(assessment_obj.claims_completion)
                            if assessment_obj is not None
                            else comm_interp == "claimed_completion"
                        ),
                        "reassessment_required": reassessment_required,
                        "contradicts_communication_id": contradicts_comm_id,
                    }
                )

    if post_commit_consultation_args is not None:
        wake_res = reconcile_citizen_reply_effect(
            **post_commit_consultation_args,
            settings=settings,
        )
        result["consultation_wake"] = wake_res

    if post_commit_outreach_args is not None:
        try:
            from app.features.voice_bridge.store import DEFAULT_VOICE_BRIDGE_DB
            from app.features.voice_bridge.unified_outreach import (
                notify_unified_outreach_for_inbound,
            )

            outreach_db = settings.voice_bridge_db_path or DEFAULT_VOICE_BRIDGE_DB
            result["unified_outreach_updates"] = notify_unified_outreach_for_inbound(
                db_path=outreach_db,
                channel="whatsapp",
                explicitly_confirmed=True,
                **post_commit_outreach_args,
            )
        except Exception:
            result["unified_outreach_updates"] = []

    return result


_VALID_ATTEMPT_STATUSES = frozenset({
    "RESERVED",
    "SENDING",
    "SENT",
    "DELIVERED",
    "READ",
    "UNDELIVERED",
    "FAILED",
    "UNKNOWN",
})


def _safe_attempt_status(raw: str | None) -> str:
    """Normalize attempt status to strictly satisfy `whatsapp_dispatch_attempts_status_check`."""
    s = (raw or "SENT").strip().upper()
    if s in _VALID_ATTEMPT_STATUSES:
        return s
    if s in {"QUEUED", "ACCEPTED"}:
        return "SENT"
    return "UNKNOWN"


def dispatch_queued_whatsapp_outbox(
    settings: Settings,
    *,
    transport: TwilioWhatsAppTransport | None = None,
    limit: int = 10,
) -> int:
    """Drain QUEUED rows in canonical `app.whatsapp_dispatches` using two-phase claim-before-send.

    CRITICAL safety invariant:
    1. Phase A commits `status='SENDING'` BEFORE calling the external provider HTTP API.
    2. Phase B performs the HTTP send outside any DB transaction.
    3. Phase C records `SENT` (or `BLOCKED`/`FAILED`). Even if Phase C crashes after provider
       acceptance, the row stays `SENDING`/`UNKNOWN` and can NEVER be blindly re-sent in a loop.
    """
    from app.features.operations_intelligence.controls import is_channel_blocked
    from app.features.whatsapp.service import is_whatsapp_allowlisted_override_active
    from app.features.work_orders.policy_incident_adapter import (
        load_active_policy_pointer_safely,
        resolve_server_lab_mock_mode,
    )

    if resolve_server_lab_mock_mode(settings) and not is_whatsapp_allowlisted_override_active(settings):
        return 0
    if not (settings.whatsapp_enabled and settings.whatsapp_send_enabled):
        return 0
    wa_blocked, _wa_reason = is_channel_blocked(settings, "WHATSAPP")
    if wa_blocked:
        return 0
    wa_transport = transport or build_whatsapp_transport(settings)
    cb_url = _status_callback_url(settings)
    sent_count = 0
    claimed: list[dict[str, Any]] = []

    # Phase A: policy checks + atomic claim (status -> 'SENDING') committed BEFORE HTTP call.
    with open_backend_service_transaction(settings) as conn:
        rows = conn.execute(
            """
            SELECT id::text, flow_kind, dispatch_idempotency_key, from_address,
                   recipient_address, body_text, template_content_sid,
                   template_language, template_variables_json, tracking_ref,
                   attempt_count, estimated_cost_usd,
                   recipient_user_id::text, contact_id::text
            FROM app.whatsapp_dispatches
            WHERE status = 'QUEUED'
              AND provider = %s
              AND provider_message_sid IS NULL
              AND (next_retry_at IS NULL OR next_retry_at <= now())
            ORDER BY created_at ASC
            LIMIT %s
            FOR UPDATE SKIP LOCKED
            """,
            (settings.whatsapp_provider, max(1, min(limit, 50))),
        ).fetchall()
        for r in rows:
            (
                disp_id, flow_kind, idem, from_addr, to_e164, body_text,
                tpl_ref, tpl_lang, tpl_vars_raw, tracking_ref, attempts, est_cost,
                rec_user_id, rec_contact_id,
            ) = r
            block_reason: str | None = None
            if not is_recipient_allowlisted(settings, str(to_e164)):
                block_reason = "RECIPIENT_NOT_ALLOWLISTED"
            elif flow_kind in {"citizen_verification", "milestone_notification"} and rec_user_id:
                pr = conn.execute(
                    """
                    SELECT whatsapp_verified, whatsapp_opt_in,
                           verification_requests_enabled, milestone_events_enabled,
                           whatsapp_e164
                    FROM app.citizen_notification_preferences
                    WHERE user_id = %s::uuid
                    LIMIT 1
                    """,
                    (str(rec_user_id),),
                ).fetchone()
                current_cit_phone = normalize_e164(str(pr[4])) if (pr is not None and len(pr) > 4 and pr[4]) else None
                if pr is None or not bool(pr[0]) or not bool(pr[1]):
                    block_reason = "CITIZEN_NOT_OPTED_IN_OR_UNVERIFIED"
                elif current_cit_phone is not None and current_cit_phone != normalize_e164(str(to_e164)):
                    block_reason = "RECIPIENT_PHONE_CHANGED_OR_MISMATCH"
                elif flow_kind == "citizen_verification" and not bool(pr[2]):
                    block_reason = "CITIZEN_VERIFICATION_DISABLED"
                elif flow_kind == "milestone_notification" and not bool(pr[3]):
                    block_reason = "CITIZEN_MILESTONES_DISABLED"
            elif flow_kind == "contractor_coordination" and rec_contact_id:
                cr = conn.execute(
                    """
                    SELECT is_active, whatsapp_phone_valid, whatsapp_opt_in_status,
                           preferred_channel, whatsapp_phone, department_id::text
                    FROM app.field_contacts
                    WHERE id = %s::uuid
                    LIMIT 1
                    """,
                    (str(rec_contact_id),),
                ).fetchone()
                cur_ct_phone = normalize_e164(str(cr[4])) if (cr is not None and len(cr) > 4 and cr[4]) else None
                if (
                    cr is None
                    or not bool(cr[0])
                    or not bool(cr[1])
                    or str(cr[2] or "unknown") != "opted_in"
                    or str(cr[3] or "email") not in {"whatsapp", "both"}
                ):
                    block_reason = "CONTACT_WHATSAPP_NOT_VERIFIED_OR_CONSENTED"
                elif cur_ct_phone is not None and cur_ct_phone != normalize_e164(str(to_e164)):
                    block_reason = "CONTACT_PHONE_CHANGED_OR_MISMATCH"

            if block_reason is None:
                sw_row = conn.execute(
                    """
                    SELECT opt_out_status
                    FROM app.whatsapp_service_windows
                    WHERE from_address = %s AND recipient_address = %s
                    LIMIT 1
                    """,
                    (str(from_addr), str(to_e164)),
                ).fetchone()
                if sw_row is not None and str(sw_row[0] or "active") == "opted_out":
                    block_reason = "RECIPIENT_OPTED_OUT"

            within_24h = False
            if block_reason is None:
                within_24h = _is_within_24h_service_window(
                    conn, from_address=str(from_addr), recipient_e164=str(to_e164)
                )
                # Outside the 24h window Meta delivers approved templates only. They are allowed
                # for contractor messages; everything else stays blocked.
                has_template = flow_kind == "contractor_coordination" and bool(tpl_ref)
                if settings.whatsapp_provider == "meta_cloud" and not within_24h and not has_template:
                    block_reason = "OUTSIDE_24H_WINDOW_NO_TEMPLATES"

            # Recheck live case status, epoch, department scope & active cycle/task immediately before send.
            if block_reason is None and flow_kind in {"contractor_coordination", "citizen_verification"}:
                meta_row = conn.execute(
                    """
                    SELECT wd.grievance_id::text, wd.department_id::text, wd.case_epoch,
                           wd.consultation_cycle_id, wd.work_order_id,
                           g.status, g.department_id::text, t.epoch,
                           c.status, c.citizen_due_at
                    FROM app.whatsapp_dispatches wd
                    JOIN app.grievances g ON g.id = wd.grievance_id
                    LEFT JOIN app.v4_workflow_threads t
                      ON t.grievance_id = wd.grievance_id OR t.case_id = wd.grievance_id::text
                    LEFT JOIN app.v4_consultation_cycles c
                      ON c.cycle_id = wd.consultation_cycle_id
                    WHERE wd.id = %s::uuid
                    LIMIT 1
                    """,
                    (str(disp_id),),
                ).fetchone()
                if meta_row is not None:
                    (
                        _mgid, m_dept, m_epoch, m_cyc_id, _m_wo,
                        g_status, g_dept, live_epoch, cyc_status, cyc_due,
                    ) = meta_row
                    if str(g_status or "").upper() in {"CLOSED", "RESOLVED", "CANCELLED", "REJECTED"}:
                        block_reason = "CASE_TERMINAL"
                    elif m_dept and g_dept and str(m_dept) != str(g_dept):
                        block_reason = "DEPARTMENT_SCOPE_MISMATCH"
                    elif m_epoch is not None and live_epoch is not None and int(m_epoch) != int(live_epoch):
                        block_reason = "STALE_CASE_EPOCH"
                    elif flow_kind == "citizen_verification" and m_cyc_id:
                        if str(cyc_status or "").upper() != "ACTIVE":
                            block_reason = "VERIFICATION_CYCLE_NOT_ACTIVE"
                        elif cyc_due is not None and cyc_due <= datetime.now(UTC):
                            block_reason = "VERIFICATION_CYCLE_EXPIRED"

            # Recheck active DB policy snapshot pointer immediately before outbound HTTP send.
            if block_reason is None:
                _pol_ptr, pol_err = load_active_policy_pointer_safely(conn)
                if pol_err == "ACTIVE_POLICY_SNAPSHOT_MISSING":
                    block_reason = "ACTIVE_POLICY_SNAPSHOT_MISSING"
                elif pol_err == "POLICY_SNAPSHOT_TABLE_UNAVAILABLE" and hasattr(conn, "pgconn"):
                    block_reason = "POLICY_SNAPSHOT_TABLE_UNAVAILABLE"

            if block_reason is not None:
                conn.execute(
                    """
                    UPDATE app.whatsapp_dispatches
                    SET status = 'BLOCKED',
                        provider_error_code = %s,
                        provider_error_message = 'Blocked by send-time policy guard.',
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (block_reason, str(disp_id)),
                )
                conn.execute(
                    """
                    UPDATE app.whatsapp_budget_ledger
                    SET status = 'released', actual_usd = 0, updated_at = now()
                    WHERE dispatch_id = %s::uuid AND status = 'reserved'
                    """,
                    (str(disp_id),),
                )
                conn.execute(
                    """
                    WITH blocked AS (
                        UPDATE app.v4_dispatch_records SET send_status = 'FAILED',
                            error_code = %s, updated_at = now()
                        WHERE whatsapp_dispatch_id = %s::uuid AND NOT is_superseded
                        RETURNING id, pinned_epoch
                    )
                    UPDATE app.v4_workflow_threads t
                    SET checkpoint_cursor = 'a07:DISPATCH_BLOCKED',
                        checkpoint_payload = t.checkpoint_payload || jsonb_build_object(
                            'dispatch_state', 'DISPATCH_BLOCKED', 'blocker_summary', %s::text,
                            'next_permitted_action', 'OFFICER_REVIEW_ACTION'),
                        updated_at = now(), revision = revision + 1
                    FROM blocked b WHERE t.checkpoint_payload->>'dispatch_id' = b.id::text
                      AND t.epoch = b.pinned_epoch
                      AND t.checkpoint_cursor = 'a07:DISPATCH_PENDING_ACCEPTANCE'
                    """, (block_reason, str(disp_id), block_reason),
                )
                continue

            next_attempt = int(attempts or 0) + 1
            conn.execute(
                """
                UPDATE app.whatsapp_dispatches
                SET status = 'SENDING',
                    attempt_count = %s,
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (next_attempt, str(disp_id)),
            )
            claimed.append(
                {
                    "disp_id": str(disp_id),
                    "flow_kind": str(flow_kind),
                    "idem": str(idem),
                    "to_e164": str(to_e164),
                    "body_text": str(body_text or ""),
                    "tpl_ref": tpl_ref,
                    "tpl_lang": str(tpl_lang or settings.meta_whatsapp_template_language),
                    "tpl_vars_raw": tpl_vars_raw,
                    "tracking_ref": tracking_ref,
                    "next_attempt": next_attempt,
                    "est_cost": float(est_cost or 0.0),
                    "within_24h": within_24h,
                }
            )

    # Phase B + C: external HTTP call outside DB lock, then separate persistence tx.
    for item in claimed:
        disp_id = item["disp_id"]
        flow_kind = item["flow_kind"]
        tpl_vars_raw = item["tpl_vars_raw"]
        tpl_vars = (
            json.loads(tpl_vars_raw)
            if isinstance(tpl_vars_raw, str)
            else (dict(tpl_vars_raw) if tpl_vars_raw else {})
        )
        interactive_btns: list[dict[str, str]] = []
        if flow_kind == "citizen_verification" and tpl_vars.get("4"):
            cid = str(tpl_vars["4"])
            interactive_btns = [
                {"id": f"verify:{cid}:YES", "title": "Yes, resolved"},
                {"id": f"verify:{cid}:NO", "title": "No, still open"},
            ]
        tpl_sid = item["tpl_ref"] if settings.whatsapp_provider == "twilio" else None
        tpl_name = item["tpl_ref"] if settings.whatsapp_provider == "meta_cloud" else None
        next_attempt = item["next_attempt"]

        try:
            res = wa_transport.send_message(
                OutboundWhatsAppRequest(
                    to_e164=item["to_e164"],
                    flow_kind=flow_kind,  # type: ignore[arg-type]
                    idempotency_key=item["idem"],
                    body_text=item["body_text"],
                    template_sid=tpl_sid,
                    template_name=tpl_name,
                    template_language=item["tpl_lang"],
                    template_variables=tpl_vars,
                    interactive_buttons=interactive_btns,
                    within_24h_window=item["within_24h"],
                    status_callback_url=cb_url,
                    tracking_ref=item["tracking_ref"],
                )
            )
        except Exception as send_exc:
            # Uncertain provider outcome (timeout/network reset): mark UNKNOWN, NEVER blindly resend!
            err_label = f"TRANSPORT_UNCERTAIN:{type(send_exc).__name__}"[:64]
            with open_backend_service_transaction(settings) as conn:
                conn.execute(
                    """
                    UPDATE app.whatsapp_dispatches
                    SET status = 'UNKNOWN',
                        provider_error_code = %s,
                        provider_error_message = 'Uncertain provider acceptance; manual reconciliation required before resend.',
                        attempt_count = %s,
                        next_retry_at = NULL,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (err_label, next_attempt, disp_id),
                )
                conn.execute(
                    """
                    INSERT INTO app.whatsapp_dispatch_attempts (
                        dispatch_id, attempt_number, status, provider_error_code,
                        provider_error_message, reserved_cost_usd, finished_at
                    ) VALUES (
                        %s::uuid, %s, 'UNKNOWN', %s,
                        'Uncertain provider acceptance after transport exception.', %s, now()
                    )
                    """,
                    (disp_id, next_attempt, err_label, item["est_cost"]),
                )
            continue
        with open_backend_service_transaction(settings) as conn:
            if res.ok and res.provider_message_sid:
                final_status = _safe_attempt_status(res.delivery_status)
                conn.execute(
                    """
                    UPDATE app.whatsapp_dispatches
                    SET provider_message_sid = %s,
                        status = %s,
                        provider_status = %s,
                        attempt_count = %s,
                        estimated_cost_usd = %s,
                        sent_at = COALESCE(sent_at, now()),
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (
                        res.provider_message_sid,
                        final_status,
                        res.raw_status or "accepted",
                        next_attempt,
                        res.estimated_cost_usd,
                        disp_id,
                    ),
                )
                att_row = conn.execute(
                    """
                    INSERT INTO app.whatsapp_dispatch_attempts (
                        dispatch_id, attempt_number, status, provider_message_sid,
                        provider_status, reserved_cost_usd, finished_at
                    ) VALUES (
                        %s::uuid, %s, %s, %s, %s, %s, now()
                    )
                    RETURNING id::text
                    """,
                    (
                        disp_id, next_attempt, final_status,
                        res.provider_message_sid, res.raw_status or "accepted",
                        item["est_cost"],
                    ),
                ).fetchone()
                conn.execute(
                    """
                    UPDATE app.whatsapp_budget_ledger
                    SET provider_message_sid = %s,
                        attempt_id = COALESCE(%s::uuid, attempt_id),
                        updated_at = now()
                    WHERE dispatch_id = %s::uuid AND status = 'reserved'
                    """,
                    (res.provider_message_sid, att_row[0] if att_row else None, disp_id),
                )
                # Advance v4_dispatch_records & thread cursor ONLY after actual provider acceptance!
                d_v4 = conn.execute(
                    """
                    UPDATE app.v4_dispatch_records
                    SET send_status = 'SENT',
                        ack_due_at = COALESCE(ack_due_at, now() + interval '4 hours'),
                        commitment_due_at = COALESCE(commitment_due_at, now() + interval '24 hours'),
                        provider_message_id = COALESCE(%s, provider_message_id),
                        error_code = NULL,
                        error_detail = NULL,
                        updated_at = now()
                    WHERE whatsapp_dispatch_id = %s::uuid AND NOT is_superseded
                    RETURNING case_id, id, dispatch_dedup_key, ack_due_at, pinned_epoch
                    """,
                    (res.provider_message_sid, disp_id),
                ).fetchone()
                if d_v4 and d_v4[0]:
                    if len(d_v4) == 5:
                        conn.execute(
                            """
                            UPDATE app.v4_work_order_tasks
                            SET status = 'DISPATCHED', updated_at = now()
                            WHERE dispatch_dedup_key = %s AND status = 'APPROVED_FOR_DISPATCH'
                            """, (d_v4[2],),
                        )
                        conn.execute(
                            """
                            UPDATE app.field_work_tasks f
                            SET workflow_state = 'WAITING_FIELD_RESPONSE', updated_at = now(),
                                reminder_next_at = COALESCE(f.reminder_next_at, %s)
                            FROM app.whatsapp_dispatches w WHERE w.id = %s::uuid
                              AND f.id = w.field_work_task_id AND f.workflow_state = 'WAITING_HUMAN_ACTION'
                            """, (d_v4[3], disp_id),
                        )
                        conn.execute(
                            """UPDATE app.v4_workflow_waits SET wake_at = COALESCE(wake_at, %s)
                               WHERE dispatch_id = %s AND status = 'WAITING' AND pinned_epoch = %s""",
                            (d_v4[3], d_v4[1], d_v4[4]),
                        )
                    conn.execute(
                        """
                        UPDATE app.v4_workflow_threads
                        SET checkpoint_cursor = 'a07:AWAITING_FIELD_RESPONSE',
                            checkpoint_payload = checkpoint_payload || jsonb_build_object(
                                'dispatch_state', 'AWAITING_FIELD_RESPONSE',
                                'work_order_status', 'DISPATCHED',
                                'next_permitted_action', 'AWAIT_FIELD_REPLY_AND_EVIDENCE'
                            ),
                            revision = revision + 1,
                            updated_at = now()
                        WHERE (case_id = %s OR grievance_id::text = %s)
                          AND EXISTS (
                              SELECT 1 FROM app.v4_dispatch_records d
                              WHERE d.whatsapp_dispatch_id = %s::uuid
                                AND d.pinned_epoch = app.v4_workflow_threads.epoch
                                AND d.id::text = COALESCE(checkpoint_payload->>'dispatch_id', d.id::text)
                          )
                          AND checkpoint_cursor IN ('a07:DISPATCH_PENDING_ACCEPTANCE', 'a07:DISPATCH_BLOCKED', 'a07:DISPATCH_FAILED')
                        """,
                        (str(d_v4[0]), str(d_v4[0]), disp_id),
                    )
                sent_count += 1
            else:
                is_auth_blocked = str(res.error_code or "") in {"190", "HTTP_401"}
                is_terminal = (
                    res.delivery_status == "SUPPRESSED"
                    or is_auth_blocked
                    or next_attempt >= _MAX_OUTBOX_RETRIES
                )
                next_status = (
                    "BLOCKED"
                    if (res.delivery_status == "SUPPRESSED" or is_auth_blocked)
                    else ("FAILED" if is_terminal else "QUEUED")
                )
                delay_secs = min(900, 30 * (2 ** min(next_attempt - 1, 4)))
                conn.execute(
                    """
                    UPDATE app.whatsapp_dispatches
                    SET status = %s,
                        provider_error_code = %s,
                        provider_error_message = %s,
                        attempt_count = %s,
                        next_retry_at = %s,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (
                        next_status,
                        res.error_code,
                        (res.error_detail or "")[:240],
                        next_attempt,
                        None if is_terminal else (datetime.now(UTC) + timedelta(seconds=delay_secs)),
                        disp_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO app.whatsapp_dispatch_attempts (
                        dispatch_id, attempt_number, status, provider_error_code,
                        provider_error_message, reserved_cost_usd, finished_at
                    ) VALUES (
                        %s::uuid, %s, 'FAILED', %s, %s, %s, now()
                    )
                    """,
                    (
                        disp_id, next_attempt, res.error_code,
                        (res.error_detail or "")[:240], item["est_cost"],
                    ),
                )
                if is_terminal:
                    conn.execute(
                        """
                        UPDATE app.whatsapp_budget_ledger
                        SET status = 'released', actual_usd = 0, updated_at = now()
                        WHERE dispatch_id = %s::uuid AND status = 'reserved'
                        """,
                        (disp_id,),
                    )
                    d_v4_fail = conn.execute(
                        """
                        UPDATE app.v4_dispatch_records
                        SET send_status = 'FAILED',
                            error_code = %s,
                            error_detail = %s,
                            updated_at = now()
                        WHERE whatsapp_dispatch_id = %s::uuid
                        RETURNING case_id
                        """,
                        (res.error_code, (res.error_detail or "")[:240], disp_id),
                    ).fetchone()
                    if d_v4_fail and d_v4_fail[0]:
                        next_cursor = "a07:DISPATCH_BLOCKED" if next_status == "BLOCKED" else "a07:DISPATCH_FAILED"
                        conn.execute(
                            """
                            UPDATE app.v4_workflow_threads
                            SET checkpoint_cursor = %s,
                                revision = revision + 1,
                                updated_at = now()
                            WHERE (case_id = %s OR grievance_id::text = %s)
                              AND checkpoint_cursor IN ('a07:DISPATCH_PENDING_ACCEPTANCE', 'a07:AWAITING_FIELD_RESPONSE')
                            """,
                            (next_cursor, str(d_v4_fail[0]), str(d_v4_fail[0])),
                        )
    return sent_count


def persist_meta_webhook_envelope_in_tx(
    conn: Any,
    settings: Settings,
    *,
    envelope: ParsedMetaWebhookEnvelope,
) -> dict[str, Any]:
    """Persist verified Meta Cloud API inbound messages & statuses into canonical hosted tables."""
    inbound_persisted = 0
    duplicates = 0
    statuses_processed = 0
    statuses_advanced = 0
    budget_reconciled = 0

    verifications_processed = 0
    for msg in envelope.inbound_messages:
        fp = f"meta:in:{msg.message_id}"
        is_verify_msg = extract_verification_code(msg.body_text) is not None
        sanitized_body = redact_verification_codes(msg.body_text)

        # Consume signed verification code BEFORE persisting sanitized webhook event!
        # Transient storage errors or missing 001200 propagate -> HTTP 503 retry (fail closed).
        verify_outcome: dict[str, Any] | None = None
        if is_verify_msg:
            if not msg.from_e164:
                verify_outcome = {
                    "matched": False,
                    "outcome": "verification_challenge_invalid_or_expired",
                }
            elif not challenge_table_exists(conn):
                raise RuntimeError("WHATSAPP_VERIFICATION_STORAGE_UNAVAILABLE")
            else:
                verify_outcome = consume_phone_verification_challenge_in_tx(
                    conn,
                    sender_e164=msg.from_e164,
                    body_text=msg.body_text,
                    message_sid=msg.message_id,
                )

        payload_json: dict[str, Any] = {
            "provider": "meta_cloud",
            "phone_number_id": msg.phone_number_id,
            "message_type": msg.message_type,
            "body_text": sanitized_body,
            "button_payload": None if is_verify_msg else msg.button_payload,
            "reply_to_message_id": None if is_verify_msg else msg.reply_to_message_id,
            "provider_timestamp": msg.provider_timestamp.isoformat(),
            "media_items": []
            if is_verify_msg
            else [
                {
                    "media_id": m.media_id,
                    "mime_type": m.mime_type,
                    "filename": m.filename,
                    "sha256": m.sha256,
                }
                for m in msg.media_items
            ],
        }
        if is_verify_msg:
            payload_json["flow_kind"] = "phone_verification"

        ev_row = conn.execute(
            """
            INSERT INTO app.twilio_webhook_events (
                event_kind, provider, account_sid, message_sid, event_fingerprint,
                signature_verified, from_address, to_address,
                original_replied_message_sid, num_media, payload_json,
                processing_status, error_code, processed_at
            ) VALUES (
                'inbound_message', 'meta_cloud', %s, %s, %s,
                true, %s, %s,
                %s, %s, %s::jsonb,
                %s, %s, %s
            )
            ON CONFLICT (event_fingerprint) DO NOTHING
            RETURNING id::text
            """,
            (
                msg.phone_number_id,
                msg.message_id,
                fp,
                msg.from_e164,
                msg.phone_number_id,
                None if is_verify_msg else msg.reply_to_message_id,
                0 if is_verify_msg else len(msg.media_items),
                json.dumps(payload_json),
                (
                    ("PROCESSED" if (verify_outcome or {}).get("matched") else "UNMATCHED")
                    if is_verify_msg
                    else "PENDING"
                ),
                (
                    (None if (verify_outcome or {}).get("matched") else (verify_outcome or {}).get("outcome"))
                    if is_verify_msg
                    else None
                ),
                datetime.now(UTC) if is_verify_msg else None,
            ),
        ).fetchone()
        if ev_row is None:
            duplicates += 1
            continue
        inbound_persisted += 1
        if is_verify_msg:
            verifications_processed += 1

        if msg.from_e164:
            conn.execute(
                """
                INSERT INTO app.whatsapp_service_windows (
                    from_address, recipient_address, last_inbound_at,
                    last_inbound_message_sid, expires_at, opt_out_status, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, 'active', now()
                )
                ON CONFLICT (from_address, recipient_address) DO UPDATE SET
                    last_inbound_at = GREATEST(app.whatsapp_service_windows.last_inbound_at, EXCLUDED.last_inbound_at),
                    last_inbound_message_sid = EXCLUDED.last_inbound_message_sid,
                    expires_at = GREATEST(app.whatsapp_service_windows.expires_at, EXCLUDED.expires_at),
                    updated_at = now()
                """,
                (
                    msg.phone_number_id,
                    msg.from_e164,
                    msg.provider_timestamp,
                    msg.message_id,
                    msg.provider_timestamp + timedelta(hours=24),
                ),
            )

        # Never enqueue grievance/contractor/citizen case routing for verification messages!
        if not is_verify_msg:
            conn.execute(
                """
                INSERT INTO app.workflow_jobs (
                    job_type, idempotency_key, status, provider_name
                ) VALUES (%s, %s, 'PENDING', 'meta_cloud_whatsapp')
                ON CONFLICT (idempotency_key) DO NOTHING
                """,
                (WHATSAPP_INBOUND_JOB_TYPE, f"wa-in:{msg.message_id}"),
            )

    for st in envelope.status_events:
        mapped = map_meta_status(st.raw_status)
        fp = f"meta:status:{st.message_id}:{mapped}"
        payload_json = {
            "provider": "meta_cloud",
            "phone_number_id": st.phone_number_id,
            "raw_status": st.raw_status,
            "pricing_billable": st.pricing_billable,
            "pricing_category": st.pricing_category,
            "pricing_model": st.pricing_model,
            "provider_timestamp": st.provider_timestamp.isoformat(),
        }
        ev_row = conn.execute(
            """
            INSERT INTO app.twilio_webhook_events (
                event_kind, provider, account_sid, message_sid, event_fingerprint,
                signature_verified, to_address, message_status,
                error_code, error_message, num_media, payload_json,
                processing_status, processed_at
            ) VALUES (
                'status_callback', 'meta_cloud', %s, %s, %s,
                true, %s, %s,
                %s, %s, 0, %s::jsonb,
                'PROCESSED', now()
            )
            ON CONFLICT (event_fingerprint) DO NOTHING
            RETURNING id::text
            """,
            (
                st.phone_number_id,
                st.message_id,
                fp,
                st.recipient_e164,
                mapped,
                st.error_code,
                st.error_title,
                json.dumps(payload_json),
            ),
        ).fetchone()
        if ev_row is None:
            duplicates += 1
            continue
        statuses_processed += 1

        disp = conn.execute(
            """
            SELECT id::text, status
            FROM app.whatsapp_dispatches
            WHERE provider_message_sid = %s
            FOR UPDATE
            """,
            (st.message_id,),
        ).fetchone()
        if disp is not None:
            disp_id, cur_status = str(disp[0]), str(disp[1])
            if should_advance_delivery_status(cur_status, mapped):
                conn.execute(
                    """
                    UPDATE app.whatsapp_dispatches
                    SET status = %s,
                        provider_status = %s,
                        provider_error_code = COALESCE(%s, provider_error_code),
                        provider_error_message = COALESCE(%s, provider_error_message),
                        delivered_at = CASE WHEN %s = 'DELIVERED' AND delivered_at IS NULL THEN %s ELSE delivered_at END,
                        read_at = CASE WHEN %s = 'READ' AND read_at IS NULL THEN %s ELSE read_at END,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (
                        mapped,
                        st.raw_status,
                        st.error_code,
                        st.error_title,
                        mapped,
                        st.provider_timestamp,
                        mapped,
                        st.provider_timestamp,
                        disp_id,
                    ),
                )
                statuses_advanced += 1

        if mapped == "FAILED":
            upd_led = conn.execute(
                """
                UPDATE app.whatsapp_budget_ledger
                SET status = 'released', actual_usd = 0, updated_at = now()
                WHERE provider_message_sid = %s AND status = 'reserved'
                RETURNING id::text
                """,
                (st.message_id,),
            ).fetchone()
            if upd_led is not None:
                budget_reconciled += 1
        elif st.pricing_billable is not None:
            actual_cost = (
                float(settings.meta_whatsapp_estimated_unit_cost_usd)
                if st.pricing_billable
                else 0.0
            )
            upd_led = conn.execute(
                """
                UPDATE app.whatsapp_budget_ledger
                SET status = 'committed',
                    actual_usd = %s,
                    pricing_billable = %s,
                    pricing_category = %s,
                    pricing_model = %s,
                    updated_at = now()
                WHERE provider_message_sid = %s AND status = 'reserved'
                RETURNING id::text
                """,
                (
                    actual_cost,
                    st.pricing_billable,
                    st.pricing_category,
                    st.pricing_model,
                    st.message_id,
                ),
            ).fetchone()
            if upd_led is not None:
                budget_reconciled += 1

    return {
        "accepted": True,
        "provider": "meta_cloud",
        "inbound_persisted": inbound_persisted,
        "verifications_processed": verifications_processed,
        "duplicates": duplicates,
        "statuses_processed": statuses_processed,
        "statuses_advanced": statuses_advanced,
        "budget_reconciled": budget_reconciled,
    }


def _is_parent_message_blocked(
    *,
    processing_status: str | None,
    error_code: str | None,
    delivery_status: str | None,
    interpretation: str | None,
) -> bool:
    ps = (processing_status or "").upper()
    ec = (error_code or "").lower()
    ds = (delivery_status or "").upper()
    ip = (interpretation or "").lower()
    return (
        ps in {"UNMATCHED", "FAILED"}
        or ds == "QUARANTINED"
        or ec in _NON_WAKING_ASSESSMENT_CATEGORIES
        or ip == "spoofed_or_ambiguous"
    )


def _extract_error_meta_from_reason(reason: str | None) -> tuple[int | None, str | None, str | None, bool]:
    """Parse sanitized HTTP/Meta code hints from legacy/current rejection_reason text."""
    text = str(reason or "")
    http_st: int | None = None
    m_code: str | None = None
    m_sub: str | None = None
    cred = "credential blocked" in text.lower()
    import re as _re

    m_http = _re.search(r"HTTP\s+(\d{3})", text)
    if m_http:
        http_st = int(m_http.group(1))
    m_meta = _re.search(r"Meta\s+(\d+)(?:/(\d+))?", text)
    if m_meta:
        m_code = m_meta.group(1)
        m_sub = m_meta.group(2)
    if http_st == 401 or m_code == "190":
        cred = True
    return http_st, m_code, m_sub, cred


def build_inbound_attachment_view(
    *,
    att_row: tuple[Any, ...],
    payload_json: dict[str, Any],
    event_processing_status: str | None,
    event_error_code: str | None,
    event_communication_id: str | None,
    comm_delivery_status: str | None = None,
    comm_interpretation: str | None = None,
) -> WhatsAppInboundAttachmentView:
    """Merge immutable original attachment row with append-only recovery ledger."""
    att_id = str(att_row[0])
    wh_id = str(att_row[1])
    comm_id = str(att_row[2]) if att_row[2] else (str(event_communication_id) if event_communication_id else None)
    provider_media_id = str(att_row[3]) if att_row[3] else None
    orig_filename = str(att_row[4] or "whatsapp_media.bin")
    declared_mime = str(att_row[5]) if att_row[5] else None
    orig_verified_mime = str(att_row[6]) if att_row[6] else None
    orig_size = int(att_row[7] or 0)
    orig_sha = str(att_row[8]) if att_row[8] else None
    orig_exif = bool(att_row[9])
    orig_key = str(att_row[10]) if att_row[10] else None
    orig_bucket = str(att_row[11]) if att_row[11] else None
    orig_status = str(att_row[12] or "FAILED_FETCH")
    orig_reason = str(att_row[13]) if att_row[13] else None

    recovered_map = payload_json.get("recovered_media")
    rec_entry = (
        recovered_map.get(provider_media_id)
        if isinstance(recovered_map, dict) and provider_media_id
        else None
    )
    if not isinstance(rec_entry, dict):
        rec_entry = None

    attempts_raw = payload_json.get("media_recovery_attempts")
    attempts = [
        a
        for a in (attempts_raw if isinstance(attempts_raw, list) else [])
        if isinstance(a, dict) and (a.get("attachment_id") == att_id or (provider_media_id and a.get("provider_media_id") == provider_media_id))
    ]
    latest_att = attempts[-1] if attempts else None

    eff_status = orig_status
    filename = orig_filename
    verified_mime = orig_verified_mime
    size_bytes = orig_size
    sha_hex = orig_sha
    exif_stripped = orig_exif
    obj_key = orig_key
    obj_bucket = orig_bucket
    rejection_reason = orig_reason
    http_status: int | None = None
    meta_error_code: str | None = None
    meta_error_subcode: str | None = None
    cred_blocked = False
    fetch_stage: str | None = None
    recovered_at: datetime | None = None

    if rec_entry and str(rec_entry.get("validation_status") or "") == "VALIDATED":
        eff_status = "VALIDATED"
        filename = str(rec_entry.get("filename") or orig_filename)
        verified_mime = str(rec_entry.get("verified_mime_type") or orig_verified_mime or declared_mime or "application/octet-stream")
        size_bytes = int(rec_entry.get("size_bytes") or orig_size)
        sha_hex = str(rec_entry.get("sha256") or "") or orig_sha
        exif_stripped = bool(rec_entry.get("exif_stripped", False))
        obj_key = str(rec_entry.get("storage_object_key") or "") or None
        obj_bucket = str(rec_entry.get("storage_bucket") or "") or None
        rejection_reason = None
        http_status = 200
        fetch_stage = "validated"
        recovered_at = _parse_iso_dt(rec_entry.get("recovered_at"), datetime.now(UTC)) if rec_entry.get("recovered_at") else None
    elif latest_att is not None:
        eff_status = str(latest_att.get("validation_status") or orig_status)
        rejection_reason = str(latest_att.get("rejection_reason") or orig_reason or "") or None
        http_status = int(latest_att["http_status"]) if latest_att.get("http_status") is not None else None
        meta_error_code = str(latest_att["meta_error_code"]) if latest_att.get("meta_error_code") is not None else None
        meta_error_subcode = str(latest_att["meta_error_subcode"]) if latest_att.get("meta_error_subcode") is not None else None
        cred_blocked = bool(latest_att.get("credential_blocked", False))
        fetch_stage = str(latest_att.get("fetch_stage") or "") or None
    else:
        http_status, meta_error_code, meta_error_subcode, cred_blocked = _extract_error_meta_from_reason(orig_reason)

    retry_count = len(attempts)
    msg_blocked = _is_parent_message_blocked(
        processing_status=event_processing_status,
        error_code=event_error_code,
        delivery_status=comm_delivery_status,
        interpretation=comm_interpretation,
    )
    preview_available = eff_status == "VALIDATED" and bool(obj_key and obj_bucket)
    can_retry = (
        bool(provider_media_id)
        and eff_status in {"FAILED_FETCH", "FAILED_UPLOAD"}
        and retry_count < MAX_MEDIA_RECOVERY_ATTEMPTS
    )
    safe_eff = eff_status if eff_status in {"VALIDATED", "REJECTED", "FAILED_FETCH", "FAILED_UPLOAD"} else "FAILED_FETCH"
    safe_orig = orig_status if orig_status in {"VALIDATED", "REJECTED", "FAILED_FETCH", "FAILED_UPLOAD"} else "FAILED_FETCH"

    return WhatsAppInboundAttachmentView(
        attachment_id=att_id,
        webhook_event_id=wh_id,
        communication_id=comm_id,
        provider_media_id=provider_media_id,
        filename=filename,
        declared_mime_type=declared_mime,
        verified_mime_type=verified_mime,
        size_bytes=size_bytes,
        sha256_prefix=sha_hex[:12] if sha_hex else None,
        exif_stripped=exif_stripped,
        original_status=safe_orig,  # type: ignore[arg-type]
        effective_status=safe_eff,  # type: ignore[arg-type]
        rejection_reason=rejection_reason,
        http_status=http_status,
        meta_error_code=meta_error_code,
        meta_error_subcode=meta_error_subcode,
        credential_blocked=cred_blocked,
        fetch_stage=fetch_stage,
        retry_count=retry_count,
        max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
        can_retry=can_retry,
        preview_available=preview_available,
        proof_verified=False,
        semantic_relevance="unassessed",
        message_blocked=msg_blocked,
        recovered_at=recovered_at,
    )


def resolve_inbound_attachment_preview_object(
    conn: Any,
    *,
    grievance_id: str,
    attachment_id: str,
) -> tuple[str, str, str, str] | None:
    """Return (bucket, object_key, filename, mime_type) strictly for a VALIDATED case-scoped attachment."""
    row = conn.execute(
        """
        SELECT a.id::text, a.provider_media_id, a.filename,
               COALESCE(a.verified_mime_type, a.declared_mime_type, 'application/octet-stream'),
               a.validation_status, a.storage_bucket, a.storage_object_key,
               e.payload_json
        FROM app.whatsapp_inbound_attachments a
        JOIN app.twilio_webhook_events e ON e.id = a.webhook_event_id
        WHERE a.id::text = %s
          AND a.grievance_id = %s::uuid
        LIMIT 1
        """,
        (attachment_id, grievance_id),
    ).fetchone()
    if row is None:
        return None
    media_id = str(row[1]) if row[1] else None
    pj = row[7] if isinstance(row[7], dict) else {}
    rec_map = pj.get("recovered_media")
    rec = rec_map.get(media_id) if isinstance(rec_map, dict) and media_id else None
    if isinstance(rec, dict) and str(rec.get("validation_status") or "") == "VALIDATED":
        bkt = str(rec.get("storage_bucket") or "").strip()
        key = str(rec.get("storage_object_key") or "").strip()
        fn = str(rec.get("filename") or row[2] or "attachment")
        mt = str(rec.get("verified_mime_type") or row[3] or "application/octet-stream")
        if bkt and key:
            return (bkt, key, fn, mt)
    if str(row[4] or "") == "VALIDATED":
        bkt = str(row[5] or "").strip()
        key = str(row[6] or "").strip()
        if bkt and key:
            return (bkt, key, str(row[2] or "attachment"), str(row[3] or "application/octet-stream"))
    return None


def _merge_recovered_attachment_into_comm_summary(
    *,
    existing_summary: str | None,
    detail_entry: dict[str, Any],
    message_blocked: bool,
) -> str:
    """Append recovered attachment_details without altering text interpretation or decisions."""
    raw = str(existing_summary or "").strip()
    meta: dict[str, Any]
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            meta = obj if isinstance(obj, dict) else {"summary": raw}
        except Exception:
            meta = {"summary": raw}
    else:
        meta = {"summary": raw or "Inbound WhatsApp message (proof not verified)."}

    details = meta.get("attachment_details")
    if not isinstance(details, list):
        details = []
    media_id = detail_entry.get("provider_media_id")
    sha_prefix = detail_entry.get("sha256_prefix")
    replaced = False
    for i, item in enumerate(details):
        if isinstance(item, dict) and (
            (media_id and item.get("provider_media_id") == media_id)
            or (sha_prefix and item.get("sha256_prefix") == sha_prefix)
        ):
            details[i] = detail_entry
            replaced = True
            break
    if not replaced:
        details.append(detail_entry)
    meta["attachment_details"] = details
    meta["whatsapp_provider"] = meta.get("whatsapp_provider") or "meta_cloud"
    meta["channel"] = "whatsapp"
    if message_blocked:
        meta["message_blocked"] = True
    return json.dumps(meta)


def recover_inbound_whatsapp_media(
    settings: Settings,
    *,
    grievance_id: str,
    attachment_id: str | None = None,
    transport: TwilioWhatsAppTransport | None = None,
    storage_gateway: Any | None = None,
    actor_user_id: str | None = None,
) -> list[WhatsAppMediaRetryResponse]:
    """Bounded, idempotent recovery for persisted failed inbound Meta media attachments.

    Safety invariants:
    - Original `app.whatsapp_inbound_attachments` rows are NEVER modified or deleted.
    - Text decisions, `interpretation`, `delivery_status`, `processing_status`, `error_code`,
      `v4_workflow_waits`, `grievances.status`/`version`/`sla_due_at`, and dispatches are NEVER altered.
    - Validated files are uploaded privately with EXIF stripped and `proof_verified=False` /
      `semantic_relevance="unassessed"`.
    - Malicious/prompt-injection/unrelated messages stay blocked even if the JPEG is valid.
    - Short-circuits immediately when Meta returns HTTP 401 / error 190 (`credential_blocked`).
    """
    from app.services.evidence_service import SupabaseStorageGateway

    wa_transport = transport or build_whatsapp_transport(settings)
    if storage_gateway is None and settings.supabase_url and settings.supabase_secret_key:
        storage_gateway = SupabaseStorageGateway(settings)

    # Phase 1: Snapshot eligible attachment candidates (read-only).
    with open_backend_service_transaction(settings) as conn:
        rows = conn.execute(
            """
            SELECT a.id::text, a.webhook_event_id::text, a.communication_id::text,
                   a.provider_media_id, a.filename, a.declared_mime_type,
                   a.verified_mime_type, a.size_bytes, a.sha256, a.exif_stripped,
                   a.storage_object_key, a.storage_bucket, a.validation_status,
                   a.rejection_reason,
                   e.payload_json, e.processing_status, e.error_code, e.communication_id::text,
                   e.department_id::text, g.department_id::text,
                   c.delivery_status, c.interpretation, c.interpretation_summary,
                   c.attachments_json, c.case_epoch, c.work_order_id
            FROM app.whatsapp_inbound_attachments a
            JOIN app.twilio_webhook_events e ON e.id = a.webhook_event_id
            JOIN app.grievances g ON g.id = a.grievance_id
            LEFT JOIN app.field_work_communications c ON c.id = COALESCE(a.communication_id, e.communication_id)
            WHERE a.grievance_id = %s::uuid
              AND (%s::text IS NULL OR a.id::text = %s)
            ORDER BY a.created_at ASC, a.media_index ASC
            """,
            (grievance_id, attachment_id, attachment_id),
        ).fetchall()

    results: list[WhatsAppMediaRetryResponse] = []
    short_circuit_cred_blocked = False

    for r in rows:
        att_id = str(r[0])
        wh_id = str(r[1])
        ev_comm_id = str(r[17]) if r[17] else (str(r[2]) if r[2] else None)
        media_id = str(r[3] or "").strip() or None
        pj = dict(r[14]) if isinstance(r[14], dict) else {}
        ev_proc = str(r[15]) if r[15] else None
        ev_err = str(r[16]) if r[16] else None
        dept_id_str = str(r[18] or r[19] or "")
        dept_uuid = _valid_real_uuid(dept_id_str)
        comm_deliv = str(r[20]) if r[20] else None
        comm_interp = str(r[21]) if r[21] else None
        case_epoch = int(r[24]) if r[24] is not None else 1
        wo_id = str(r[25]) if r[25] else None
        att_tuple = r[:14]

        pre_view = build_inbound_attachment_view(
            att_row=att_tuple,
            payload_json=pj,
            event_processing_status=ev_proc,
            event_error_code=ev_err,
            event_communication_id=ev_comm_id,
            comm_delivery_status=comm_deliv,
            comm_interpretation=comm_interp,
        )

        if dept_uuid is None:
            results.append(
                WhatsAppMediaRetryResponse(
                    attachment_id=att_id,
                    outcome="rejected",
                    effective_status="FAILED_UPLOAD",
                    retry_count=pre_view.retry_count,
                    max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                    message="Missing or invalid authoritative department_id; refusing placeholder UUID.",
                    attachment=pre_view,
                )
            )
            continue

        # Idempotent short-circuit if already VALIDATED and stored privately.
        if pre_view.effective_status == "VALIDATED" and pre_view.preview_available:
            results.append(
                WhatsAppMediaRetryResponse(
                    attachment_id=att_id,
                    outcome="already_recovered",
                    effective_status="VALIDATED",
                    retry_count=pre_view.retry_count,
                    max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                    message="Attachment already recovered and validated in private storage.",
                    attachment=pre_view,
                )
            )
            continue

        # Bounded retry enforcement.
        if pre_view.retry_count >= MAX_MEDIA_RECOVERY_ATTEMPTS:
            results.append(
                WhatsAppMediaRetryResponse(
                    attachment_id=att_id,
                    outcome="max_attempts_reached",
                    effective_status=pre_view.effective_status,
                    retry_count=pre_view.retry_count,
                    max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                    credential_blocked=pre_view.credential_blocked,
                    http_status=pre_view.http_status,
                    meta_error_code=pre_view.meta_error_code,
                    meta_error_subcode=pre_view.meta_error_subcode,
                    message=f"Bounded retry limit reached ({MAX_MEDIA_RECOVERY_ATTEMPTS} attempts).",
                    attachment=pre_view,
                )
            )
            continue

        if not media_id or pre_view.effective_status == "REJECTED":
            results.append(
                WhatsAppMediaRetryResponse(
                    attachment_id=att_id,
                    outcome="rejected",
                    effective_status=pre_view.effective_status,
                    retry_count=pre_view.retry_count,
                    max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                    message=pre_view.rejection_reason or "Attachment is not eligible for Meta media recovery.",
                    attachment=pre_view,
                )
            )
            continue

        if short_circuit_cred_blocked:
            results.append(
                WhatsAppMediaRetryResponse(
                    attachment_id=att_id,
                    outcome="credential_blocked",
                    effective_status=pre_view.effective_status,
                    retry_count=pre_view.retry_count,
                    max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                    credential_blocked=True,
                    http_status=401,
                    meta_error_code="190",
                    message="Skipped remaining retries because Meta credentials are blocked (HTTP 401/190).",
                    attachment=pre_view,
                )
            )
            continue

        # Phase 1b: Atomic concurrency-safe in-flight claim under FOR UPDATE (prevents duplicate retry races).
        claim_token = uuid.uuid4().hex[:12]
        claim_now = datetime.now(UTC)
        claim_expires = claim_now + timedelta(seconds=90)
        already_busy = False
        already_done_pj: dict[str, Any] | None = None
        with open_backend_service_transaction(settings) as conn:
            lock_row = conn.execute(
                "SELECT payload_json FROM app.twilio_webhook_events WHERE id = %s::uuid FOR UPDATE",
                (wh_id,),
            ).fetchone()
            lock_pj = dict(lock_row[0]) if (lock_row and isinstance(lock_row[0], dict)) else dict(pj)
            rec_map_chk = lock_pj.get("recovered_media")
            if isinstance(rec_map_chk, dict) and isinstance(rec_map_chk.get(media_id), dict) and str(rec_map_chk[media_id].get("validation_status") or "") == "VALIDATED":
                already_done_pj = lock_pj
            else:
                inflight_map = lock_pj.get("media_recovery_inflight")
                if not isinstance(inflight_map, dict):
                    inflight_map = {}
                existing_claim = inflight_map.get(att_id)
                if isinstance(existing_claim, dict) and existing_claim.get("expires_at"):
                    exp_dt = _parse_iso_dt(existing_claim.get("expires_at"), claim_now - timedelta(seconds=1))
                    if exp_dt > claim_now:
                        already_busy = True
                if not already_busy:
                    inflight_map[att_id] = {
                        "token": claim_token,
                        "started_at": claim_now.isoformat(),
                        "expires_at": claim_expires.isoformat(),
                        "actor_user_id": actor_user_id,
                    }
                    lock_pj["media_recovery_inflight"] = inflight_map
                    conn.execute(
                        "UPDATE app.twilio_webhook_events SET payload_json = %s::jsonb WHERE id = %s::uuid",
                        (json.dumps(lock_pj), wh_id),
                    )
                    pj = lock_pj

        if already_done_pj is not None:
            done_view = build_inbound_attachment_view(
                att_row=att_tuple,
                payload_json=already_done_pj,
                event_processing_status=ev_proc,
                event_error_code=ev_err,
                event_communication_id=ev_comm_id,
                comm_delivery_status=comm_deliv,
                comm_interpretation=comm_interp,
            )
            results.append(
                WhatsAppMediaRetryResponse(
                    attachment_id=att_id,
                    outcome="already_recovered",
                    effective_status="VALIDATED",
                    retry_count=done_view.retry_count,
                    max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                    message="Attachment already recovered and validated in private storage.",
                    attachment=done_view,
                )
            )
            continue

        if already_busy:
            results.append(
                WhatsAppMediaRetryResponse(
                    attachment_id=att_id,
                    outcome="already_in_progress",
                    effective_status=pre_view.effective_status,
                    retry_count=pre_view.retry_count,
                    max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                    message="A recovery attempt for this attachment is already in progress.",
                    attachment=pre_view,
                )
            )
            continue

        # Phase 2: External Meta fetch + decode + EXIF strip + private upload (OUTSIDE DB tx!).
        try:
            rec = fetch_validate_and_store_meta_media(
                media_id=media_id,
                filename=pre_view.filename,
                declared_mime_type=pre_view.declared_mime_type or "application/octet-stream",
                department_id=dept_uuid,
                transport=wa_transport,
                storage_gateway=storage_gateway,
                settings=settings,
            )
        except Exception as exc:
            rec = {
                "provider_media_id": media_id,
                "filename": pre_view.filename,
                "declared_mime_type": pre_view.declared_mime_type,
                "size_bytes": 0,
                "exif_stripped": False,
                "validation_status": "FAILED_FETCH",
                "rejection_reason": f"Media recovery error: {type(exc).__name__}"[:240],
                "credential_blocked": False,
                "retryable": True,
                "fetch_stage": "metadata",
                "proof_verified": False,
                "semantic_relevance": "unassessed",
            }
        now_iso = datetime.now(UTC).isoformat()
        rec_status = str(rec["validation_status"])
        cred_blocked = bool(rec.get("credential_blocked", False))
        if cred_blocked:
            short_circuit_cred_blocked = True

        attempt_record = {
            "attempt_number": pre_view.retry_count + 1,
            "attempted_at": now_iso,
            "actor_user_id": actor_user_id,
            "attachment_id": att_id,
            "provider_media_id": media_id,
            "grievance_id": grievance_id,
            "communication_id": ev_comm_id,
            "case_epoch": case_epoch,
            "work_order_id": wo_id,
            "validation_status": rec_status,
            "rejection_reason": rec.get("rejection_reason"),
            "http_status": rec.get("http_status"),
            "meta_error_code": rec.get("meta_error_code"),
            "meta_error_subcode": rec.get("meta_error_subcode"),
            "credential_blocked": cred_blocked,
            "retryable": bool(rec.get("retryable", False)),
            "fetch_stage": rec.get("fetch_stage"),
            "size_bytes": int(rec.get("size_bytes") or 0),
            "sha256_prefix": str(rec["sha256"])[:12] if rec.get("sha256") else None,
            "exif_stripped": bool(rec.get("exif_stripped", False)),
            "proof_verified": False,
            "semantic_relevance": "unassessed",
        }

        # Phase 3: Append-only DB persistence (original `whatsapp_inbound_attachments` row UNTOUCHED!).
        msg_blocked = _is_parent_message_blocked(
            processing_status=ev_proc,
            error_code=ev_err,
            delivery_status=comm_deliv,
            interpretation=comm_interp,
        )
        with open_backend_service_transaction(settings) as conn:
            locked = conn.execute(
                "SELECT payload_json FROM app.twilio_webhook_events WHERE id = %s::uuid FOR UPDATE",
                (wh_id,),
            ).fetchone()
            cur_pj = dict(locked[0]) if (locked and isinstance(locked[0], dict)) else dict(pj)
            cur_attempts = cur_pj.get("media_recovery_attempts")
            if not isinstance(cur_attempts, list):
                cur_attempts = []
            cur_attempts.append(attempt_record)
            cur_pj["media_recovery_attempts"] = cur_attempts
            # Always release our in-flight claim atomically in Phase 3.
            inflight_rel = cur_pj.get("media_recovery_inflight")
            if isinstance(inflight_rel, dict) and inflight_rel.get(att_id, {}).get("token") == claim_token:
                inflight_rel.pop(att_id, None)
                if inflight_rel:
                    cur_pj["media_recovery_inflight"] = inflight_rel
                else:
                    cur_pj.pop("media_recovery_inflight", None)

            if rec_status == "VALIDATED":
                rec_map = cur_pj.get("recovered_media")
                if not isinstance(rec_map, dict):
                    rec_map = {}
                rec_map[media_id] = {
                    "attachment_id": att_id,
                    "provider_media_id": media_id,
                    "communication_id": ev_comm_id,
                    "grievance_id": grievance_id,
                    "case_epoch": case_epoch,
                    "work_order_id": wo_id,
                    "filename": rec["filename"],
                    "declared_mime_type": rec.get("declared_mime_type"),
                    "verified_mime_type": rec.get("verified_mime_type"),
                    "size_bytes": int(rec.get("size_bytes") or 0),
                    "sha256": rec.get("sha256"),
                    "exif_stripped": bool(rec.get("exif_stripped", False)),
                    "storage_object_key": rec.get("storage_object_key"),
                    "storage_bucket": rec.get("storage_bucket"),
                    "validation_status": "VALIDATED",
                    "proof_verified": False,
                    "semantic_relevance": "unassessed",
                    "message_blocked": msg_blocked,
                    "recovered_at": now_iso,
                }
                cur_pj["recovered_media"] = rec_map

            # Update ONLY payload_json (preserve processing_status, error_code, communication_id, received_at!).
            conn.execute(
                """
                UPDATE app.twilio_webhook_events
                SET payload_json = %s::jsonb
                WHERE id = %s::uuid
                """,
                (json.dumps(cur_pj), wh_id),
            )

            # On VALIDATED recovery, link filename + attachment_details onto the EXISTING communication row
            # without changing interpretation, delivery_status, quarantine_reason, or waking any wait!
            if rec_status == "VALIDATED" and ev_comm_id:
                comm_locked = conn.execute(
                    """
                    SELECT attachments_json, interpretation_summary
                    FROM app.field_work_communications
                    WHERE id = %s::uuid
                      AND grievance_id = %s::uuid
                    FOR UPDATE
                    """,
                    (ev_comm_id, grievance_id),
                ).fetchone()
                if comm_locked is not None:
                    raw_atts = comm_locked[0]
                    att_list = list(raw_atts) if isinstance(raw_atts, list) else []
                    fn = str(rec["filename"])
                    if fn not in att_list:
                        att_list.append(fn)
                    mime_v = str(rec.get("verified_mime_type") or rec.get("declared_mime_type") or "")
                    ev_kind = "photo" if mime_v.startswith("image/") else ("document" if mime_v == "application/pdf" else "other")
                    detail_entry = {
                        "attachment_id": att_id,
                        "provider_media_id": media_id,
                        "filename": fn,
                        "mime_type": mime_v,
                        "size_bytes": int(rec.get("size_bytes") or 0),
                        "validation_status": "VALIDATED",
                        "evidence_kind": ev_kind,
                        "sha256_prefix": str(rec["sha256"])[:12] if rec.get("sha256") else None,
                        "exif_stripped": bool(rec.get("exif_stripped", False)),
                        "rejection_reason": None,
                        "proof_verified": False,
                        "semantic_relevance": "unassessed",
                        "message_blocked": msg_blocked,
                        "recovered_from_failed_fetch": True,
                    }
                    new_summary = _merge_recovered_attachment_into_comm_summary(
                        existing_summary=str(comm_locked[1]) if comm_locked[1] else None,
                        detail_entry=detail_entry,
                        message_blocked=msg_blocked,
                    )
                    conn.execute(
                        """
                        UPDATE app.field_work_communications
                        SET attachments_json = %s::jsonb,
                            interpretation_summary = %s,
                            updated_at = now()
                        WHERE id = %s::uuid
                          AND grievance_id = %s::uuid
                        """,
                        (json.dumps(att_list), new_summary, ev_comm_id, grievance_id),
                    )

        post_view = build_inbound_attachment_view(
            att_row=att_tuple,
            payload_json=cur_pj,
            event_processing_status=ev_proc,
            event_error_code=ev_err,
            event_communication_id=ev_comm_id,
            comm_delivery_status=comm_deliv,
            comm_interpretation=comm_interp,
        )
        if rec_status == "VALIDATED":
            outcome = "recovered"
            msg = "Media recovered, validated, EXIF-stripped, and stored privately. Proof remains unverified."
        elif cred_blocked:
            outcome = "credential_blocked"
            msg = str(rec.get("rejection_reason") or "Meta credential blocked (HTTP 401/190).")
        elif rec_status == "FAILED_UPLOAD":
            outcome = "failed_upload"
            msg = str(rec.get("rejection_reason") or "Private storage upload failed.")
        elif rec_status == "REJECTED":
            outcome = "rejected"
            msg = str(rec.get("rejection_reason") or "Media content rejected by validation.")
        else:
            outcome = "failed_fetch"
            msg = str(rec.get("rejection_reason") or "Meta media fetch failed.")

        results.append(
            WhatsAppMediaRetryResponse(
                attachment_id=att_id,
                outcome=outcome,  # type: ignore[arg-type]
                effective_status=post_view.effective_status,
                retry_count=post_view.retry_count,
                max_retries=MAX_MEDIA_RECOVERY_ATTEMPTS,
                credential_blocked=cred_blocked,
                http_status=post_view.http_status,
                meta_error_code=post_view.meta_error_code,
                meta_error_subcode=post_view.meta_error_subcode,
                message=msg[:240],
                attachment=post_view,
            )
        )

    return results
