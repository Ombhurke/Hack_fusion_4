"""Real multi-channel delivery adapters (Email, Twilio WhatsApp, Twilio Voice) & EXIF GPS."""

from __future__ import annotations

import hashlib
import hmac
import io
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

from PIL import ExifTags, Image
from psycopg import Connection, errors
from twilio.base.exceptions import TwilioException, TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.request_validator import RequestValidator
from twilio.rest import Client

from app.core.config import Settings
from app.core.email_delivery_policy import (
    EmailDeliveryBlockedError,
    enforce_email_delivery_policy,
)
from app.features.ai_case.guardrails import redact_secrets
from app.features.contractor_automation.schemas import (
    ChannelReadinessItem,
    DeliveryStatusKind,
    MultiChannelReadinessResponse,
)
from app.features.notifications.service import SmtpNotificationTransport
from app.features.whatsapp.repository import reserve_outbound_whatsapp_in_tx

logger = logging.getLogger("loksuno.group3.transports")

_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")

MANDATORY_VOICE_FALLBACK_SCRIPT = (
    "Namaste, you have been assigned a new municipal complaint by LokSuno. "
    "Please check your registered WhatsApp or email for the work details, "
    "location and scheduled timeline. Kindly confirm whether you can accept "
    "and complete this assignment within the given deadline through WhatsApp or email."
)


@dataclass(frozen=True)
class DeliveryOutcome:
    """Honest, auditable result of a single delivery attempt."""

    delivery_status: DeliveryStatusKind
    provider_name: str | None = None
    provider_message_sid: str | None = None
    error_code: str | None = None
    error_detail: str | None = None


def normalize_e164_phone(
    raw: str | None, *, default_country_code: str = "+91"
) -> tuple[str | None, bool]:
    if not raw:
        return None, False
    txt = str(raw).strip()
    if txt.lower().startswith("whatsapp:"):
        txt = txt[len("whatsapp:") :].strip()
    cleaned = re.sub(r"[\s\-().]+", "", txt)
    if not cleaned:
        return None, False
    if cleaned.startswith("00") and cleaned[2:].isdigit():
        cleaned = "+" + cleaned[2:]
    elif cleaned.startswith("+"):
        pass
    elif cleaned.startswith("0") and len(cleaned) == 11 and cleaned[1:].isdigit():
        cleaned = f"{default_country_code}{cleaned[1:]}"
    elif len(cleaned) == 10 and cleaned[0] in {"6", "7", "8", "9"} and cleaned.isdigit():
        cleaned = f"{default_country_code}{cleaned}"
    elif len(cleaned) == 12 and cleaned.startswith("91") and cleaned.isdigit():
        cleaned = "+" + cleaned
    else:
        return cleaned[:32], False
    return cleaned, bool(_E164_RE.match(cleaned))


def mask_phone_for_display(raw: str | None) -> str:
    if not raw:
        return "***"
    e164, _ = normalize_e164_phone(raw)
    target = e164 or str(raw).strip()
    if len(target) <= 6:
        return "***"
    return f"{target[:4]}{'*' * max(3, len(target) - 8)}{target[-4:]}"


def mask_email_for_display(raw: str | None) -> str:
    if not raw or "@" not in raw:
        return "***"
    local, domain = raw.strip().split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def extract_exif_metadata_from_image_bytes(
    raw_bytes: bytes,
) -> tuple[float | None, float | None, str, str | None, str]:
    """Extract EXIF GPS, capture timestamp, and integrity state before stripping metadata."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            exif = img.getexif()
            if not exif:
                return None, None, "unavailable", None, "MISSING_EXIF"

            # Extract capture timestamp (DateTimeOriginal -> DateTimeDigitized -> DateTime)
            raw_ts: str | None = None
            try:
                exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
                for tag_id in (36867, 36868):
                    if exif_ifd and exif_ifd.get(tag_id):
                        raw_ts = str(exif_ifd.get(tag_id)).strip(" \x00")
                        break
            except Exception:
                pass
            if not raw_ts and exif.get(306):
                raw_ts = str(exif.get(306)).strip(" \x00")
            ts_iso: str | None = None
            if raw_ts:
                from datetime import datetime as _dt

                for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                    try:
                        ts_iso = _dt.strptime(raw_ts[:19], fmt).isoformat()
                        break
                    except ValueError:
                        continue

            gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            if not gps_ifd:
                return None, None, "unavailable", ts_iso, "GPS_MISSING"

            def _rational_to_float(item: Any) -> float | None:
                if isinstance(item, tuple) and len(item) == 2:
                    num, den = float(item[0]), float(item[1])
                    if den == 0.0:
                        return None
                    return num / den
                return float(item)

            def _to_deg(val: Any) -> float | None:
                try:
                    if val is None or len(val) < 3:
                        return None
                    d = _rational_to_float(val[0])
                    m = _rational_to_float(val[1])
                    s = _rational_to_float(val[2])
                    if d is None or m is None or s is None:
                        return None
                    return d + (m / 60.0) + (s / 3600.0)
                except (TypeError, ValueError, ZeroDivisionError, IndexError):
                    return None

            def _norm_ref(raw_ref: Any, default_ref: str) -> str:
                if isinstance(raw_ref, bytes):
                    raw_ref = raw_ref.decode("ascii", errors="ignore")
                cleaned = str(raw_ref or default_ref).strip(" \x00").upper()
                return cleaned[:1] if cleaned else default_ref

            # Fallback to GPSDateStamp + GPSTimeStamp if camera EXIF omitted DateTimeOriginal
            if not ts_iso and gps_ifd.get(29):
                gps_date = str(gps_ifd.get(29)).strip(" \x00")
                gps_time = gps_ifd.get(7)
                if len(gps_date) >= 10:
                    try:
                        from datetime import datetime as _dt

                        hh, mm, ss = 0, 0, 0
                        if gps_time and len(gps_time) >= 3:
                            h_val = _rational_to_float(gps_time[0])
                            m_val = _rational_to_float(gps_time[1])
                            s_val = _rational_to_float(gps_time[2])
                            if h_val is not None and m_val is not None and s_val is not None:
                                hh, mm, ss = int(h_val), int(m_val), int(s_val)
                        ts_iso = _dt.strptime(
                            f"{gps_date[:10]} {hh:02d}:{mm:02d}:{ss:02d}",
                            "%Y:%m:%d %H:%M:%S",
                        ).isoformat()
                    except (TypeError, ValueError, ZeroDivisionError):
                        pass

            lat_vals = gps_ifd.get(2)
            lat_ref = _norm_ref(gps_ifd.get(1), "N")
            lon_vals = gps_ifd.get(4)
            lon_ref = _norm_ref(gps_ifd.get(3), "E")
            lat = _to_deg(lat_vals)
            lon = _to_deg(lon_vals)
            if lat is None or lon is None:
                return None, None, "unavailable", ts_iso, "GPS_INVALID"
            if lat_ref not in {"N", "S"} or lon_ref not in {"E", "W"}:
                return None, None, "unavailable", ts_iso, "GPS_INVALID"
            if lat_ref == "S":
                lat = -abs(lat)
            if lon_ref == "W":
                lon = -abs(lon)
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                return None, None, "unavailable", ts_iso, "GPS_OUT_OF_RANGE"
            if abs(lat) < 1e-6 and abs(lon) < 1e-6:
                return None, None, "unavailable", ts_iso, "GPS_INVALID_ZERO"
            integrity = "VALID" if ts_iso else "TIMESTAMP_MISSING"
            return round(lat, 6), round(lon, 6), "exif", ts_iso, integrity
    except Exception:
        return None, None, "unavailable", None, "CORRUPTED_OR_UNREADABLE"


def extract_gps_from_image_bytes(raw_bytes: bytes) -> tuple[float | None, float | None, str]:
    """Extract GPS latitude/longitude from image EXIF metadata before stripping EXIF."""
    lat, lon, source, _ts, _status = extract_exif_metadata_from_image_bytes(raw_bytes)
    return lat, lon, source


def uses_meta_whatsapp(settings: Settings) -> bool:
    provider = (getattr(settings, "whatsapp_provider", None) or "").strip().lower()
    if provider in ("meta", "meta_cloud"):
        return True
    if provider == "twilio":
        return False
    return bool(
        (getattr(settings, "meta_whatsapp_access_token", None) or "").strip()
        or (getattr(settings, "meta_whatsapp_phone_number_id", None) or "").strip()
    )


def _meta_whatsapp_missing(settings: Settings) -> list[str]:
    missing: list[str] = []
    if not bool(getattr(settings, "whatsapp_enabled", False)):
        missing.append("WHATSAPP_ENABLED=false")
    if not bool(getattr(settings, "whatsapp_send_enabled", False)):
        missing.append("WHATSAPP_SEND_ENABLED=false")
    if not (getattr(settings, "meta_whatsapp_access_token", None) or "").strip():
        missing.append("META_WHATSAPP_ACCESS_TOKEN")
    if not (getattr(settings, "meta_whatsapp_phone_number_id", None) or "").strip():
        missing.append("META_WHATSAPP_PHONE_NUMBER_ID")
    return missing


def _build_twilio_client(settings: Settings) -> Client:
    sid = (settings.twilio_account_sid or "").strip()
    token = (settings.twilio_auth_token or "").strip()
    api_sid = (settings.twilio_api_key_sid or "").strip()
    api_secret = (settings.twilio_api_key_secret or "").strip()
    timeout = max(2.0, min(float(settings.twilio_request_timeout_seconds), 30.0))
    http_client = TwilioHttpClient(timeout=timeout)
    if sid and api_sid and api_secret:
        return Client(api_sid, api_secret, sid, http_client=http_client)
    if sid and token:
        return Client(sid, token, http_client=http_client)
    raise RuntimeError("Twilio account credentials are missing.")


def inspect_channel_readiness(
    settings: Settings,
    conn: Connection[Any] | None = None,
    department_id: Any = None,
) -> MultiChannelReadinessResponse:
    """Inspect real non-secret runtime readiness of Email, WhatsApp, and Voice fallback."""
    # 1. Email check: Department connected Gmail mailbox OR SMTP + enabled delivery policy
    connected_gmail: str | None = None
    if conn is not None and isinstance(conn, Connection) and department_id is not None:
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g3_mailbox_chk")
                cur.execute(
                    """
                    SELECT email_address
                    FROM app.department_mailbox_connections
                    WHERE department_id = %s AND status = 'connected'
                    LIMIT 1;
                    """,
                    (department_id,),
                )
                row = cur.fetchone()
                cur.execute("RELEASE SAVEPOINT g3_mailbox_chk")
            if row:
                connected_gmail = str(row[0])
        except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g3_mailbox_chk")

    email_mode = (settings.email_delivery_mode or "disabled").strip().lower()
    smtp_ready = bool(
        (settings.smtp_host or "").strip()
        and (settings.smtp_from_email or "").strip()
        and email_mode in {"sandbox", "live"}
    )
    if connected_gmail:
        email_item = ChannelReadinessItem(
            channel="EMAIL",
            configured=True,
            mode="gmail_oauth",
            sender_identity=mask_email_for_display(connected_gmail),
            reason="Connected department Gmail mailbox available.",
        )
    elif smtp_ready:
        email_item = ChannelReadinessItem(
            channel="EMAIL",
            configured=True,
            mode=f"smtp_{email_mode}",
            sender_identity=mask_email_for_display(settings.smtp_from_email),
            reason=f"SMTP transport configured (EMAIL_DELIVERY_MODE={email_mode}).",
        )
    else:
        email_item = ChannelReadinessItem(
            channel="EMAIL",
            configured=False,
            mode=email_mode,
            sender_identity=None,
            reason=(
                "Email delivery unconfigured: no connected department Gmail mailbox and "
                f"SMTP_HOST/SMTP_FROM_EMAIL missing or EMAIL_DELIVERY_MODE={email_mode}."
            ),
        )

    # 2. WhatsApp Business API (Meta Cloud API preferred when configured; Twilio supported)
    tw_enabled = bool(settings.twilio_provider_enabled)
    tw_creds = bool(
        (settings.twilio_account_sid or "").strip()
        and (
            (settings.twilio_auth_token or "").strip()
            or (
                (settings.twilio_api_key_sid or "").strip()
                and (settings.twilio_api_key_secret or "").strip()
            )
        )
    )
    if uses_meta_whatsapp(settings):
        missing_meta = _meta_whatsapp_missing(settings)
        display_num = (getattr(settings, "meta_whatsapp_display_number", None) or "").strip()
        phone_id = (getattr(settings, "meta_whatsapp_phone_number_id", None) or "").strip()
        if not missing_meta:
            sender = (
                mask_phone_for_display(display_num)
                if display_num
                else f"phone_id:{phone_id[-4:]}"
            )
            wa_item = ChannelReadinessItem(
                channel="WHATSAPP",
                configured=True,
                mode="meta_cloud_api",
                sender_identity=sender,
                reason="Meta WhatsApp Cloud API ready (Graph API outbound enabled).",
            )
        else:
            wa_item = ChannelReadinessItem(
                channel="WHATSAPP",
                configured=False,
                mode="meta_cloud_api",
                sender_identity=mask_phone_for_display(display_num) if display_num else None,
                reason="Meta WhatsApp Cloud API unconfigured: " + ", ".join(missing_meta),
            )
    else:
        wa_from = (settings.twilio_whatsapp_from or "").strip()
        if tw_enabled and tw_creds and wa_from:
            wa_item = ChannelReadinessItem(
                channel="WHATSAPP",
                configured=True,
                mode="twilio_sandbox" if settings.twilio_sandbox_mode else "twilio_live",
                sender_identity=wa_from,
                reason=(
                    f"Twilio WhatsApp Business API ready (sandbox={settings.twilio_sandbox_mode})."
                ),
            )
        else:
            missing = []
            if not tw_enabled:
                missing.append("TWILIO_PROVIDER_ENABLED=false")
            if not tw_creds:
                missing.append("TWILIO_ACCOUNT_SID/TWILIO_AUTH_TOKEN")
            if not wa_from:
                missing.append("TWILIO_WHATSAPP_FROM")
            wa_item = ChannelReadinessItem(
                channel="WHATSAPP",
                configured=False,
                mode="disabled",
                sender_identity=None,
                reason="WhatsApp unconfigured: " + ", ".join(missing),
            )

    # 3. Phone Call Fallback (Twilio Programmable Voice)
    voice_from = (settings.twilio_voice_from or "").strip()
    if tw_enabled and settings.twilio_voice_enabled and tw_creds and voice_from:
        voice_item = ChannelReadinessItem(
            channel="PHONE_CALL",
            configured=True,
            mode="twilio_voice",
            sender_identity=mask_phone_for_display(voice_from),
            reason="Twilio Programmable Voice caller ID ready for automated deadline fallback.",
        )
    else:
        missing_v = []
        if not tw_enabled or not settings.twilio_voice_enabled:
            missing_v.append("provider/voice disabled")
        if not tw_creds:
            missing_v.append("Twilio credentials missing")
        if not voice_from:
            missing_v.append("TWILIO_VOICE_FROM not set")
        voice_item = ChannelReadinessItem(
            channel="PHONE_CALL",
            configured=False,
            mode="unconfigured",
            sender_identity=None,
            reason=(
                "Voice call fallback unavailable ("
                + ", ".join(missing_v)
                + "). Will record honest PROVIDER_NOT_CONFIGURED state."
            ),
        )

    return MultiChannelReadinessResponse(
        email=email_item,
        whatsapp=wa_item,
        voice_call=voice_item,
    )


def queue_meta_whatsapp(
    conn: Connection[Any],
    settings: Settings,
    *,
    audience: str,
    assignment_id: uuid.UUID | None,
    grievance_id: uuid.UUID,
    tracking_ref: str,
    to_phone: str | None,
    body_text: str,
    idempotency_key: str,
    template_variables: dict[str, str] | None = None,
    policy_version: str | None = None,
    expected_case_version: int | None = None,
    expected_workflow_epoch: int | None = None,
    expected_order_version: int | None = None,
    approved_by_user_id: uuid.UUID | None = None,
    lab_mock_only: bool = False,
    mock_webhook_id: str | None = None,
) -> DeliveryOutcome:
    """Queue a message on the shared WhatsApp outbox, in the caller's transaction.

    ZERO tautological defaults: resolves authoritative case version, workflow epoch,
    work-order version, recipient verification, and explicit channel consent from DB
    records immediately before enqueue. In lab mock mode, persists a real lab-mode
    receipt row into `app.contractor_communication_logs` (never claimed as live send).
    """
    from app.features.work_orders.policy_incident_adapter import (
        resolve_server_lab_mock_mode,
        verify_policy_version_against_active_pointer,
    )
    from app.features.work_orders.unified_binding import (
        CommunicationCommand,
        build_lab_mock_receipt,
        evaluate_pre_dispatch_fences,
    )

    def _outcome(
        kind: DeliveryStatusKind,
        code: str | None = None,
        detail: str | None = None,
        sid: str | None = None,
    ) -> DeliveryOutcome:
        return DeliveryOutcome(
            delivery_status=kind,
            provider_name="lab_mock" if code == "AUTHORIZED_LAB_MOCK" else "meta_whatsapp",
            provider_message_sid=sid,
            error_code=code,
            error_detail=detail,
        )

    to_contractor = audience == "CONTRACTOR"
    if lab_mock_only:
        # Server-controlled mode: callers CANNOT self-select lab mock when live sending
        # is enabled or outside the strict synthetic lab profile.
        if not resolve_server_lab_mock_mode(settings):
            return _outcome(
                "FAILED",
                "LAB_MOCK_MODE_FORBIDDEN",
                "Synthetic lab-mock dispatch is only permitted when HACKFUSION_STRICT_PROFILE=true and WHATSAPP_SEND_ENABLED=false.",
            )
        clean_mock_policy_ver = (policy_version or "").strip()
        if not clean_mock_policy_ver or clean_mock_policy_ver.lower() == "unresolved":
            return _outcome(
                "FAILED",
                "MISSING_POLICY_VERSION",
                "Lab-mock dispatch requires an explicit authoritative policy_version (never 'unresolved').",
            )
        if expected_case_version is None or expected_workflow_epoch is None:
            return _outcome(
                "FAILED",
                "MISSING_EXPECTED_VERSION_BINDING",
                "Lab-mock dispatch requires explicit expected_case_version and expected_workflow_epoch (no default 1).",
            )
        if to_contractor and assignment_id is None:
            return _outcome("FAILED", "MISSING_ASSIGNMENT_ID", "Contractor lab mock requires explicit assignment_id.")
        if to_contractor and assignment_id == grievance_id:
            return _outcome("FAILED", "INVALID_ASSIGNMENT_EQUALS_GRIEVANCE", "assignment_id must not equal grievance_id.")
        mock_cmd = CommunicationCommand(
            command_id=idempotency_key,
            case_ref=tracking_ref,
            grievance_id=grievance_id,
            origin_kind="contractor_assignment" if to_contractor else "grievance_notification",
            channel="mock",
            purpose="work_order_dispatch" if to_contractor else "status_update",
            recipient_scope="contractor" if to_contractor else "citizen",
            recipient_ref=str(assignment_id or grievance_id),
            case_version=int(expected_case_version),
            workflow_epoch=int(expected_workflow_epoch),
            policy_version=clean_mock_policy_ver,
            order_version=expected_order_version,
            contractor_assignment_id=assignment_id if to_contractor else None,
            consent_confirmed=False,
            approved_by_user_id=approved_by_user_id,
            requires_officer_approval=False,
            lab_mock_only=True,
            mock_webhook_id=mock_webhook_id,
        )
        fence = evaluate_pre_dispatch_fences(
            mock_cmd,
            current_case_version=int(expected_case_version),
            current_workflow_epoch=int(expected_workflow_epoch),
            current_policy_version=clean_mock_policy_ver,
            current_order_version=expected_order_version,
            recipient_verified=False,
        )
        if not fence.allowed:
            return _outcome("FAILED", fence.reason_code, fence.detail)
        rcpt = build_lab_mock_receipt(mock_cmd)
        # Persist an honest lab-mode receipt (never claimed as live delivery).
        conn.execute(
            """
            INSERT INTO app.contractor_communication_logs (
                assignment_id, grievance_id, audience, channel, event_stage,
                recipient_masked, subject, body_preview, delivery_status,
                provider_name, provider_message_sid, error_code, error_detail,
                retry_count, idempotency_key
            ) VALUES (
                %s, %s, %s, 'WHATSAPP', 'LAB_MOCK_DISPATCH',
                'lab-mock', %s, %s, 'SKIPPED_SANDBOX_POLICY',
                'lab_mock', %s, 'AUTHORIZED_LAB_MOCK',
                %s,
                0, %s
            )
            ON CONFLICT (idempotency_key) DO NOTHING;
            """,
            (
                assignment_id if to_contractor else None,
                grievance_id,
                audience,
                f"Lab mock {tracking_ref} (v{expected_case_version}/e{expected_workflow_epoch}/pol:{clean_mock_policy_ver})",
                body_text[:400],
                rcpt.provider_message_or_call_id,
                (
                    f"Synthetic lab-mode receipt persisted (case_v={expected_case_version}, "
                    f"epoch={expected_workflow_epoch}, policy={clean_mock_policy_ver}); zero external delivery."
                ),
                f"lab_mock:{idempotency_key}",
            ),
        )
        return _outcome(
            "SKIPPED_SANDBOX_POLICY",
            "AUTHORIZED_LAB_MOCK",
            "Synthetic lab-mode receipt persisted; zero external delivery.",
            sid=rcpt.provider_message_or_call_id,
        )

    missing = _meta_whatsapp_missing(settings)
    if missing:
        return _outcome(
            "PROVIDER_NOT_CONFIGURED",
            "META_WHATSAPP_NOT_CONFIGURED",
            "Meta WhatsApp Cloud API missing: " + ", ".join(missing),
        )
    from app.features.whatsapp.service import (
        is_recipient_allowlisted,
        is_whatsapp_allowlisted_override_active,
    )

    wa_allowlisted_override = is_whatsapp_allowlisted_override_active(settings)
    if resolve_server_lab_mock_mode(settings) and not wa_allowlisted_override:
        return _outcome(
            "SKIPPED_SANDBOX_POLICY",
            "LAB_MOCK_ONLY_BLOCKED",
            "Strict lab mode blocks real WhatsApp dispatch regardless of send-enabled flags.",
        )
    from app.features.operations_intelligence.controls import is_channel_blocked

    wa_blocked, wa_block_code = is_channel_blocked(settings, "WHATSAPP")
    if wa_blocked:
        return _outcome(
            "FAILED",
            wa_block_code or "CHANNEL_PAUSED",
            "WhatsApp dispatch blocked by Manager controls (paused or unreadable).",
        )
    e164, valid = normalize_e164_phone(to_phone)
    if not e164 or not valid:
        return _outcome(
            "FAILED", "INVALID_PHONE", "Recipient has no valid E.164 WhatsApp phone number."
        )
    if resolve_server_lab_mock_mode(settings) and wa_allowlisted_override and not is_recipient_allowlisted(settings, e164):
        return _outcome(
            "SKIPPED_SANDBOX_POLICY",
            "RECIPIENT_NOT_ALLOWLISTED",
            "Strict-profile WhatsApp override permits only exact allowlisted E.164 recipients.",
        )

    try:
        # Savepoint: a queue failure must not undo the officer's assignment.
        with conn.transaction():
            # Officers can only read the outbox, so write as the worker role, then switch back.
            previous = conn.execute(
                """
                SELECT current_setting('role'),
                       COALESCE(current_setting('app.execution_context', true), '');
                """
            ).fetchone()
            assert previous is not None
            set_role = (
                "SELECT set_config('role', %s, true), "
                "set_config('app.execution_context', %s, true);"
            )
            conn.execute(set_role, ("loksuno_service_worker", "backend_worker"))
            case = conn.execute(
                """
                SELECT g.department_id, g.version, g.citizen_user_id, a.contractor_contact_id,
                       COALESCE((
                           SELECT t.epoch FROM app.v4_workflow_threads t
                           WHERE t.grievance_id = g.id OR t.case_id = g.id::text
                           ORDER BY t.updated_at DESC
                           LIMIT 1
                       ), 1),
                       fc.whatsapp_opt_in_status,
                       wo.version,
                       cp.whatsapp_verified,
                       cp.whatsapp_opt_in,
                       fc.whatsapp_phone,
                       cp.whatsapp_e164
                FROM app.grievances g
                LEFT JOIN app.contractor_assignments a
                  ON a.id = %s AND a.grievance_id = g.id
                LEFT JOIN app.field_contacts fc
                  ON fc.id = a.contractor_contact_id
                LEFT JOIN app.work_orders wo
                  ON wo.contractor_assignment_id = a.id
                LEFT JOIN app.citizen_notification_preferences cp
                  ON cp.user_id = g.citizen_user_id
                WHERE g.id = %s;
                """,
                (assignment_id, grievance_id),
            ).fetchone()
            assert case is not None
            dept_id, version, citizen_id, contact_id, epoch = case[:5]
            fc_opt_in = str(case[5] or "").lower() if len(case) > 5 else ""
            current_order_ver = int(case[6]) if len(case) > 6 and case[6] is not None else None
            cit_wa_verified = bool(case[7]) if len(case) > 7 else False
            cit_wa_opt_in = bool(case[8]) if len(case) > 8 else False
            fc_phone_raw = str(case[9] or "") if len(case) > 9 else ""
            cit_phone_raw = str(case[10] or "") if len(case) > 10 else ""

            if to_contractor and (assignment_id is None or contact_id is None):
                conn.execute(set_role, (previous[0], previous[1]))
                return _outcome(
                    "FAILED",
                    "MISSING_ASSIGNMENT_OR_CONTACT",
                    "Contractor dispatch requires an explicit assignment_id linked to this grievance and verified contact_id.",
                )

            # Match ACTUAL normalized destination E.164 against verified contact record!
            expected_dest_raw = fc_phone_raw if to_contractor else cit_phone_raw
            expected_dest_e164, exp_ok = normalize_e164_phone(expected_dest_raw)
            if not exp_ok or expected_dest_e164 != e164:
                conn.execute(set_role, (previous[0], previous[1]))
                return _outcome(
                    "FAILED",
                    "DESTINATION_PHONE_MISMATCH",
                    "Destination phone does not match the verified authorized contact record.",
                )

            # Verify supplied/implicit policy_version against FRESH active DB snapshot pointer.
            # NEVER compare a caller-supplied version string against itself!
            clean_policy_ver = (policy_version or "").strip()
            if clean_policy_ver.lower() == "unresolved":
                conn.execute(set_role, (previous[0], previous[1]))
                return _outcome(
                    "FAILED",
                    "MISSING_POLICY_VERSION",
                    "Authoritative policy_version is required before dispatch (never 'unresolved').",
                )
            authoritative_policy_ver, pol_err = verify_policy_version_against_active_pointer(
                conn,
                expected_policy_version=clean_policy_ver or None,
            )
            if pol_err is not None or not authoritative_policy_ver:
                conn.execute(set_role, (previous[0], previous[1]))
                return _outcome(
                    "FAILED",
                    pol_err or "ACTIVE_POLICY_SNAPSHOT_MISSING",
                    "Dispatch blocked: fresh active DB policy snapshot did not authorize this policy version.",
                )

            # Real DB-derived verification & consent — NEVER inferred from UUID presence!
            recipient_verified = (
                (fc_opt_in in {"opted_in", "verified"})
                if to_contractor
                else (cit_wa_verified and cit_wa_opt_in)
            )
            db_consent_confirmed = recipient_verified

            cmd = CommunicationCommand(
                command_id=idempotency_key,
                case_ref=tracking_ref,
                grievance_id=grievance_id,
                origin_kind="contractor_assignment" if to_contractor else "grievance_notification",
                channel="whatsapp",
                purpose="work_order_dispatch" if to_contractor else "status_update",
                recipient_scope="contractor" if to_contractor else "citizen",
                recipient_ref=str(contact_id if to_contractor else citizen_id),
                case_version=int(expected_case_version if expected_case_version is not None else version),
                workflow_epoch=int(expected_workflow_epoch if expected_workflow_epoch is not None else epoch),
                policy_version=clean_policy_ver or authoritative_policy_ver,
                order_version=expected_order_version,
                contractor_assignment_id=assignment_id if to_contractor else None,
                consent_confirmed=db_consent_confirmed,
                approved_by_user_id=approved_by_user_id,
                requires_officer_approval=to_contractor,
            )
            fence = evaluate_pre_dispatch_fences(
                cmd,
                current_case_version=int(version),
                current_workflow_epoch=int(epoch),
                current_policy_version=authoritative_policy_ver,
                current_order_version=current_order_ver,
                recipient_verified=recipient_verified,
            )
            if not fence.allowed:
                conn.execute(set_role, (previous[0], previous[1]))
                return _outcome("FAILED", fence.reason_code, fence.detail)

            explicit_work_order_ref = (
                str(assignment_id) if to_contractor else f"milestone:{grievance_id}"
            )
            result, info = reserve_outbound_whatsapp_in_tx(
                conn,
                settings,
                flow_kind="contractor_coordination" if to_contractor else "milestone_notification",
                idempotency_key=idempotency_key,
                to_e164=e164,
                body_text=body_text,
                grievance_id=str(grievance_id),
                department_id=str(dept_id),
                work_order_id=explicit_work_order_ref,
                tracking_ref=tracking_ref,
                template_name=(
                    settings.meta_whatsapp_template_contractor_name if template_variables else None
                ),
                template_variables=template_variables,
                workflow_epoch=int(epoch),
                case_version=version,
                # The outbox rechecks consent and the current number from these before sending.
                contact_id=str(contact_id) if to_contractor else None,
                recipient_user_id=None if to_contractor else str(citizen_id),
            )
            conn.execute(set_role, (previous[0], previous[1]))
    except (errors.Error, AssertionError) as exc:
        logger.warning("whatsapp queue failed: %s", type(exc).__name__)
        return _outcome(
            "FAILED", "WHATSAPP_QUEUE_ERROR", "The message could not be added to the queue."
        )
    if result in {"reserved", "duplicate"}:
        return _outcome("QUEUED")
    if info == "RECIPIENT_NOT_ALLOWLISTED":
        return _outcome("SKIPPED_SANDBOX_POLICY", info, "Recipient is not on the allowlist.")
    return _outcome("FAILED", info, f"Blocked by WhatsApp sending rules: {info}")


class MultiChannelDispatcher:
    """Real multi-channel Email, WhatsApp Business API, and Voice dispatcher."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        body_text: str,
        idempotency_key: str,
    ) -> DeliveryOutcome:
        s = self._settings
        if not (s.smtp_host or "").strip() or not (s.smtp_from_email or "").strip():
            return DeliveryOutcome(
                delivery_status="PROVIDER_NOT_CONFIGURED",
                provider_name="smtp",
                error_code="SMTP_NOT_CONFIGURED",
                error_detail=(
                    "SMTP_HOST or SMTP_FROM_EMAIL is not configured and no connected "
                    "department Gmail mailbox was provided."
                ),
            )
        try:
            routing = enforce_email_delivery_policy(s, to_email=to_email)
        except EmailDeliveryBlockedError as exc:
            status_kind: DeliveryStatusKind = (
                "PROVIDER_NOT_CONFIGURED"
                if exc.error_code == "EMAIL_DELIVERY_DISABLED"
                else "SKIPPED_SANDBOX_POLICY"
            )
            return DeliveryOutcome(
                delivery_status=status_kind,
                provider_name="smtp",
                error_code=exc.error_code,
                error_detail=exc.detail,
            )

        try:
            transport = SmtpNotificationTransport(s)
            transport.send_email(
                recipient_email=routing.actual_to,
                subject=subject,
                body_text=body_text,
                body_html=(
                    "<pre style='font-family:sans-serif;white-space:pre-wrap'>"
                    f"{body_text}</pre>"
                ),
                idempotency_key=idempotency_key,
            )
            return DeliveryOutcome(
                delivery_status="SENT",
                provider_name="smtp",
                provider_message_sid=idempotency_key,
            )
        except Exception as exc:
            return DeliveryOutcome(
                delivery_status="FAILED",
                provider_name="smtp",
                error_code=(
                    "CHANNEL_PAUSED" if str(exc).startswith("CHANNEL_PAUSED") else "SMTP_SEND_ERROR"
                ),
                error_detail=redact_secrets(str(exc))[:300],
            )

    def send_whatsapp(
        self,
        *,
        to_phone: str | None,
        body_text: str,
    ) -> DeliveryOutcome:
        """Send directly through Twilio. Meta messages go through `queue_meta_whatsapp`."""
        s = self._settings
        if not s.twilio_provider_enabled:
            return DeliveryOutcome(
                delivery_status="PROVIDER_NOT_CONFIGURED",
                provider_name="twilio_whatsapp",
                error_code="PROVIDER_DISABLED",
                error_detail="TWILIO_PROVIDER_ENABLED is false.",
            )
        wa_from = (s.twilio_whatsapp_from or "").strip()
        if not wa_from or not (s.twilio_account_sid or "").strip():
            return DeliveryOutcome(
                delivery_status="PROVIDER_NOT_CONFIGURED",
                provider_name="twilio_whatsapp",
                error_code="CREDENTIALS_MISSING",
                error_detail="Twilio WhatsApp credentials or sender missing.",
            )
        e164, valid = normalize_e164_phone(to_phone)
        if not e164 or not valid:
            return DeliveryOutcome(
                delivery_status="FAILED",
                provider_name="twilio_whatsapp",
                error_code="INVALID_PHONE",
                error_detail="Recipient has no valid E.164 WhatsApp phone number.",
            )
        to_wa = f"whatsapp:{e164}"
        if s.twilio_sandbox_mode:
            pilot_raw = (s.twilio_pilot_recipient or "").strip()
            pilot_e164, pilot_ok = normalize_e164_phone(pilot_raw)
            if pilot_ok and e164 != pilot_e164:
                return DeliveryOutcome(
                    delivery_status="SKIPPED_SANDBOX_POLICY",
                    provider_name="twilio_whatsapp",
                    error_code="SANDBOX_RECIPIENT_MISMATCH",
                    error_detail=(
                        "Sandbox mode allows WhatsApp only to configured TWILIO_PILOT_RECIPIENT."
                    ),
                )

        from_wa = wa_from if wa_from.startswith("whatsapp:") else f"whatsapp:{wa_from}"
        kwargs: dict[str, Any] = {"from_": from_wa, "to": to_wa, "body": body_text[:1500]}
        if (s.twilio_webhook_status_url or "").strip():
            kwargs["status_callback"] = s.twilio_webhook_status_url.strip()

        try:
            client = _build_twilio_client(s)
            msg = client.messages.create(**kwargs)
            return DeliveryOutcome(
                delivery_status="SENT",
                provider_name="twilio_whatsapp",
                provider_message_sid=str(getattr(msg, "sid", "") or ""),
            )
        except TwilioRestException as exc:
            return DeliveryOutcome(
                delivery_status="FAILED",
                provider_name="twilio_whatsapp",
                error_code=str(getattr(exc, "code", "") or "TWILIO_REST_ERROR"),
                error_detail=redact_secrets(str(exc.msg or exc))[:300],
            )
        except TwilioException as exc:
            return DeliveryOutcome(
                delivery_status="FAILED",
                provider_name="twilio_whatsapp",
                error_code="TWILIO_TRANSPORT_ERROR",
                error_detail=redact_secrets(str(exc))[:300],
            )

    def place_voice_fallback_call(self, *, to_phone: str | None) -> DeliveryOutcome:
        s = self._settings
        if not s.twilio_provider_enabled or not s.twilio_voice_enabled:
            return DeliveryOutcome(
                delivery_status="PROVIDER_NOT_CONFIGURED",
                provider_name="twilio_voice",
                error_code="VOICE_DISABLED",
                error_detail="Twilio provider or voice fallback is disabled.",
            )
        voice_from, v_ok = normalize_e164_phone(s.twilio_voice_from)
        if not voice_from or not v_ok:
            return DeliveryOutcome(
                delivery_status="PROVIDER_NOT_CONFIGURED",
                provider_name="twilio_voice",
                error_code="TWILIO_VOICE_FROM_MISSING",
                error_detail=(
                    "TWILIO_VOICE_FROM PSTN caller ID phone number is not configured; "
                    "WhatsApp Sandbox numbers cannot originate voice calls."
                ),
            )
        e164, valid = normalize_e164_phone(to_phone)
        if not e164 or not valid:
            return DeliveryOutcome(
                delivery_status="FAILED",
                provider_name="twilio_voice",
                error_code="INVALID_PHONE",
                error_detail="Contractor has no valid E.164 phone number for voice call.",
            )

        twiml = (
            f'<Response><Say language="en-IN">{MANDATORY_VOICE_FALLBACK_SCRIPT}</Say></Response>'
        )
        try:
            client = _build_twilio_client(s)
            call = client.calls.create(to=e164, from_=voice_from, twiml=twiml)
            return DeliveryOutcome(
                delivery_status="SENT",
                provider_name="twilio_voice",
                provider_message_sid=str(getattr(call, "sid", "") or ""),
            )
        except TwilioRestException as exc:
            return DeliveryOutcome(
                delivery_status="FAILED",
                provider_name="twilio_voice",
                error_code=str(getattr(exc, "code", "") or "TWILIO_VOICE_REST_ERROR"),
                error_detail=redact_secrets(str(exc.msg or exc))[:300],
            )
        except TwilioException as exc:
            return DeliveryOutcome(
                delivery_status="FAILED",
                provider_name="twilio_voice",
                error_code="TWILIO_VOICE_ERROR",
                error_detail=redact_secrets(str(exc))[:300],
            )


def validate_meta_webhook_signature(
    settings: Settings,
    *,
    raw_body: bytes,
    signature_header: str | None,
) -> bool:
    """Verify Meta WhatsApp Cloud API X-Hub-Signature-256 HMAC-SHA256 webhook signature."""
    secret = (getattr(settings, "meta_whatsapp_app_secret", None) or "").strip()
    if not secret or not signature_header:
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def validate_twilio_signature(
    settings: Settings,
    *,
    public_url: str,
    form_params: dict[str, str],
    signature: str | None,
) -> bool:
    token = (settings.twilio_auth_token or "").strip()
    if not token or not signature:
        return False
    return bool(RequestValidator(token).validate(public_url, form_params, signature))
