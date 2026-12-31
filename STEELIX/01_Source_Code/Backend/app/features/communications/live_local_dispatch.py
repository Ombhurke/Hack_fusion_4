"""Post-commit n8n Cloud dispatch bridge for local/pre-cutover live testing.

Architecture invariants:
  - Python stays the single source of truth (PostgreSQL reads for citizen, dept, worker,
    location, status, and consent).
  - n8n Cloud stays the single outbound delivery owner (Gmail OAuth2 WsnEGsqvdS8xW9T4 +
    Meta WhatsApp Cloud VAXIJj8vHouny688) using the EXACT frozen templates from
    `n8n/workflows/02`, `03`, and `04` (zero template format drift, zero duplicate Python sender).
  - Automatically steps aside when `COMMUNICATION_ORCHESTRATOR_MODE == 'n8n'` (once
    `PUBLIC_API_BASE_URL` is deployed) or during unit tests (`APP_ENV == 'test'`).
  - Citizen messages NEVER leak worker names, phones, assignment IDs, work-order details,
    exact GPS/Google Maps links, or contractor portal links; signed receipt/feedback link
    is issued ONLY when status is `RESOLVED` or `CLOSED`.
  - Worker assignments resolve dynamically from `app.field_contacts` by `department_id`
    (zero hardcoded names, zero cross-department fallback).
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.core.paths import resolve_repo_root

logger = logging.getLogger("loksuno.live_local_dispatch")

GMAIL_WF_ID = "WsnEGsqvdS8xW9T4"
META_WA_WF_ID = "VAXIJj8vHouny688"
DIRECT_DELIVERY_PATH = "/webhook/loksuno-direct-delivery"

REPO_ROOT = resolve_repo_root()
WF_DIR = REPO_ROOT / "n8n" / "workflows"

_SENT_KEYS_LOCK = threading.Lock()
_SENT_KEYS: dict[str, None] = {}
_MAX_SENT_KEYS = 2000
_NODE_BIN_CHECKED = False
_NODE_AVAILABLE = False
_META_TPL_CACHE_LOCK = threading.Lock()
_META_TPL_CACHE: dict[tuple[str, str], tuple[bool, float]] = {}
_META_TPL_CACHE_TTL_SECONDS = 300.0


def _get_meta_template_approved_cached(
    settings: Settings, template_name: str, template_language: str
) -> bool:
    """Check Meta template approval status with a 5-min in-memory cache (never throws)."""
    name = (template_name or "").strip()
    lang = (template_language or "en").strip()
    if not name or (settings.app_env or "").strip().lower() == "test":
        return False
    now_mono = time.monotonic()
    key = (name, lang)
    with _META_TPL_CACHE_LOCK:
        cached = _META_TPL_CACHE.get(key)
        if cached is not None and cached[1] > now_mono:
            return cached[0]
    approved = False
    try:
        from app.features.communications.service import _check_meta_template_approved

        approved = bool(_check_meta_template_approved(settings, name, lang))
    except Exception:
        approved = False
    with _META_TPL_CACHE_LOCK:
        _META_TPL_CACHE[key] = (approved, now_mono + _META_TPL_CACHE_TTL_SECONDS)
    return approved


def _lookup_wa_service_window(conn: Any, phone_e164: str) -> tuple[bool, bool]:
    """Return `(has_open_24h_window, explicitly_opted_out)` from `app.whatsapp_service_windows`."""
    if not phone_e164:
        return False, False
    try:
        conn.execute("SAVEPOINT sp_lld_wa_win")
        row = conn.execute(
            """
            SELECT expires_at > now(), COALESCE(opt_out_status, 'active')
            FROM app.whatsapp_service_windows
            WHERE recipient_address = %s
            ORDER BY expires_at DESC
            LIMIT 1
            """,
            (phone_e164,),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT sp_lld_wa_win")
        if row is None:
            return False, False
        is_open = bool(row[0])
        opt_out = str(row[1] or "").lower() == "opted_out"
        return (is_open and not opt_out), opt_out
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_lld_wa_win")
        except Exception:
            pass
        return False, False


def _try_advisory_lock(conn: Any, lock_key: str) -> bool:
    """Best-effort Postgres advisory transaction lock to prevent cross-process duplicate sends."""
    try:
        conn.execute("SAVEPOINT sp_lld_adv_lock")
        row = conn.execute(
            "SELECT pg_try_advisory_xact_lock(hashtext(%s))",
            (lock_key,),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT sp_lld_adv_lock")
        return True if row is None else bool(row[0])
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_lld_adv_lock")
        except Exception:
            pass
        return True


def _channel_already_dispatched(
    conn: Any,
    *,
    assignment_id: uuid.UUID,
    channel: str,
) -> bool:
    """Return True if an ASSIGNMENT_DISPATCH row already exists in a live/queued state."""
    try:
        conn.execute("SAVEPOINT sp_lld_chan_chk")
        row = conn.execute(
            """
            SELECT 1 FROM app.contractor_communication_logs
            WHERE assignment_id = %s
              AND event_stage = 'ASSIGNMENT_DISPATCH'
              AND channel = %s
              AND delivery_status IN ('QUEUED', 'SENT', 'DELIVERED')
            LIMIT 1
            """,
            (assignment_id, channel),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT sp_lld_chan_chk")
        return row is not None
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_lld_chan_chk")
        except Exception:
            pass
        return False


def _update_comm_log_result(
    settings: Settings,
    *,
    idempotency_key: str,
    delivery_status: str,
    provider_message_sid: str | None = None,
    error_code: str | None = None,
    error_detail: str | None = None,
) -> None:
    """Update a claimed `app.contractor_communication_logs` row with actual dispatch outcome."""
    try:
        with open_backend_service_transaction(settings) as conn:
            conn.execute(
                """
                UPDATE app.contractor_communication_logs
                SET delivery_status = %s,
                    provider_message_sid = COALESCE(%s, provider_message_sid),
                    error_code = %s,
                    error_detail = %s
                WHERE idempotency_key = %s
                """,
                (
                    delivery_status,
                    provider_message_sid,
                    error_code[:64] if error_code else None,
                    error_detail[:500] if error_detail else None,
                    idempotency_key,
                ),
            )
    except Exception as exc:
        logger.warning("live_local_comm_log_update_failed err=%s", type(exc).__name__)

_BLOCKED_EMAIL_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "demo.local",
    "test.local",
)
_BLOCKED_EMAIL_SUFFIXES = (".local", ".invalid", ".test", ".example")


def _is_blocked_placeholder_email(email: str | None) -> bool:
    """Reject placeholder/demo addresses even when EMAIL_DELIVERY_MODE=live."""
    addr = (email or "").strip().lower()
    if not addr or "@" not in addr:
        return True
    _, domain = addr.rsplit("@", 1)
    if not domain or "." not in domain:
        return True
    if domain in _BLOCKED_EMAIL_DOMAINS:
        return True
    return domain.endswith(_BLOCKED_EMAIL_SUFFIXES)


def _is_email_suppressed(conn: Any, email: str) -> bool:
    """Check app.notification_suppressions cleanly inside a savepoint."""
    try:
        conn.execute("SAVEPOINT sp_lld_sup_chk")
        row = conn.execute(
            "SELECT 1 FROM app.notification_suppressions WHERE lower(email) = lower(%s) LIMIT 1",
            (email,),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT sp_lld_sup_chk")
        return row is not None
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_lld_sup_chk")
        except Exception:
            pass
        return False


def _has_node() -> bool:
    global _NODE_BIN_CHECKED, _NODE_AVAILABLE
    if not _NODE_BIN_CHECKED:
        import shutil

        _NODE_AVAILABLE = bool(shutil.which("node"))
        _NODE_BIN_CHECKED = True
    return _NODE_AVAILABLE


def _load_n8n_mcp_credentials() -> tuple[str | None, str | None]:
    """Read n8n MCP endpoint & bearer auth from env or local ignored `.env` (never logged)."""
    url = (os.getenv("N8N_Server_URL") or "").strip()
    tok = (os.getenv("N8N_access_Token") or "").strip()
    if url and tok:
        return url, f"Bearer {tok}" if not tok.lower().startswith("bearer ") else tok
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k == "N8N_Server_URL" and not url:
                url = v
            elif k == "N8N_access_Token" and not tok:
                tok = v
    if url and tok:
        return url, f"Bearer {tok}" if not tok.lower().startswith("bearer ") else tok
    return None, None


def _allowlist_from_env(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(x).strip().lower() for x in raw if str(x).strip()]
    return [x.strip().lower() for x in str(raw).split(",") if x.strip()]


def _phone_allowlist(settings: Settings) -> set[str]:
    raw = getattr(settings, "whatsapp_recipient_allowlist", None) or os.getenv(
        "WHATSAPP_RECIPIENT_ALLOWLIST", ""
    )
    items = _allowlist_from_env(raw)
    return {re.sub(r"[\s-]", "", x) for x in items if x}


def _email_allowlist(settings: Settings) -> list[str]:
    raw = getattr(settings, "email_sandbox_allowlist", None) or os.getenv(
        "EMAIL_SANDBOX_ALLOWLIST", ""
    )
    return _allowlist_from_env(raw)


def _norm_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[\s-]", "", str(raw).strip())
    if re.fullmatch(r"\+?[1-9]\d{7,14}", cleaned):
        return cleaned if cleaned.startswith("+") else f"+{cleaned}"
    return None


def _safe_public_https_url(u: Any) -> str:
    from urllib.parse import urlparse

    s = str(u or "").strip()
    if not s.lower().startswith("https://"):
        return ""
    host = (urlparse(s).hostname or "").strip().lower()
    if not host or "." not in host or host.startswith("127.") or host == "0.0.0.0" or host.endswith(".local"):
        return ""
    return s


def _safe_http_url(u: Any) -> str:
    s = str(u or "").strip()
    return s if re.match(r"^https?://", s, flags=re.IGNORECASE) else ""


def _clean_text(v: Any, limit: int = 400) -> str:
    return re.sub(r"\s+", " ", str("" if v is None else v)).strip()[:limit]


def _render_citizen_email_py(r: dict[str, Any], trig: dict[str, Any]) -> dict[str, Any]:
    import html as _html

    esc = _html.escape
    ev = trig.get("event") or trig
    ref = str(r.get("tracking_ref") or r.get("grievance_id") or "N/A")
    event_type = str(ev.get("event_type") or "grievance.status_changed")
    raw_status = str(r.get("status") or (ev.get("safe_payload") or {}).get("to_status") or "").upper()
    is_submitted = event_type == "grievance.submitted" or raw_status in {"REPORTED", "SUBMITTED"}
    is_resolved = event_type == "grievance.resolved" or raw_status in {"RESOLVED", "CLOSED"}
    status_label = raw_status or ("REPORTED" if is_submitted else ("RESOLVED" if is_resolved else "UPDATED"))
    citizen_name = str(r.get("recipient_name") or "Citizen").strip() or "Citizen"
    dept = str(r.get("department_name") or "Concerned Municipal Department")
    summary = str(r.get("safe_summary") or f"Official status update regarding grievance {ref}.")
    updated_at = str(r.get("updated_at") or ev.get("occurred_at") or "")
    links = ev.get("action_links") or {}
    track_url = _safe_http_url(r.get("track_url") or links.get("track"))
    receipt_url = _safe_http_url(r.get("receipt_url") or links.get("receipt"))
    primary_url = (receipt_url or track_url) if is_resolved else track_url
    primary_label = "VIEW RESOLUTION &amp; CONFIRM" if (is_resolved and receipt_url) else "TRACK GRIEVANCE"
    plain_label = "VIEW RESOLUTION & CONFIRM" if (is_resolved and receipt_url) else "TRACK GRIEVANCE"
    if is_resolved and receipt_url:
        context_msg = "Open your signed receipt link to confirm resolution and rate the work."
    elif is_submitted:
        context_msg = "Your grievance has been registered and routed for departmental review."
    else:
        context_msg = "Your grievance status has progressed. Check the portal for latest details."
    subject = f"LokSuno Update \u2013 Grievance {ref}"
    button_block = (
        f'<p style="margin:24px 0"><a href="{esc(primary_url)}" style="display:inline-block;background:#0f2a4a;color:#ffffff;text-decoration:none;font-weight:700;letter-spacing:0.03em;padding:12px 24px;border-radius:6px">{primary_label}</a></p>'
        f'<p style="font-size:12px;color:#52606d;word-break:break-all">Direct link: <a href="{esc(primary_url)}" style="color:#0f2a4a">{esc(primary_url)}</a></p>'
        if primary_url
        else ""
    )
    updated_row = (
        f'<tr><td style="padding:10px 12px;background:#f0f4f8;font-weight:600;border-bottom:1px solid #d9e2ec">Last Updated</td><td style="padding:10px 12px;border-bottom:1px solid #d9e2ec">{esc(updated_at)}</td></tr>'
        if updated_at
        else ""
    )
    html = (
        '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:620px;margin:0 auto;border:1px solid #d9e2ec;border-radius:8px;overflow:hidden;color:#102a43;background:#ffffff">'
        '<div style="background:#0f2a4a;color:#ffffff;padding:18px 24px">'
        '<div style="font-size:11px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.85">LokSuno Civic Grievance Redressal Portal</div>'
        f'<h2 style="margin:6px 0 0;font-size:19px;font-weight:600">{esc(subject)}</h2>'
        "</div>"
        '<div style="padding:24px;line-height:1.6;font-size:14px">'
        f'<p style="margin-top:0">Dear {esc(citizen_name)},</p>'
        f"<p>LokSuno update for grievance <strong>{esc(ref)}</strong>: Current status is <strong>{esc(status_label)}</strong>. {esc(context_msg)} Please check the LokSuno portal for details.</p>"
        '<table style="width:100%;border-collapse:collapse;margin:18px 0;font-size:13px;border:1px solid #d9e2ec">'
        f'<tr><td style="padding:10px 12px;background:#f0f4f8;font-weight:600;width:36%;border-bottom:1px solid #d9e2ec">Grievance ID</td><td style="padding:10px 12px;border-bottom:1px solid #d9e2ec"><strong>{esc(ref)}</strong></td></tr>'
        f'<tr><td style="padding:10px 12px;background:#f0f4f8;font-weight:600;border-bottom:1px solid #d9e2ec">Current Status</td><td style="padding:10px 12px;border-bottom:1px solid #d9e2ec">{esc(status_label)}</td></tr>'
        f'<tr><td style="padding:10px 12px;background:#f0f4f8;font-weight:600;border-bottom:1px solid #d9e2ec">Department</td><td style="padding:10px 12px;border-bottom:1px solid #d9e2ec">{esc(dept)}</td></tr>'
        f"{updated_row}"
        f'<tr><td style="padding:10px 12px;background:#f0f4f8;font-weight:600;vertical-align:top">Issue Description</td><td style="padding:10px 12px">{esc(summary)}</td></tr>'
        "</table>"
        f"{button_block}"
        '<p style="margin-bottom:0">Yours sincerely,<br/><strong>LokSuno Grievance Redressal Cell</strong></p>'
        "</div>"
        '<div style="background:#f8fafc;border-top:1px solid #d9e2ec;padding:12px 24px;font-size:11px;color:#627d98">'
        "Automated official notification from LokSuno. Please retain your Grievance ID for future correspondence."
        "</div></div>"
    )
    text_lines = [
        "LokSuno Civic Grievance Redressal Portal",
        subject,
        "",
        f"Dear {citizen_name},",
        f"LokSuno update for grievance {ref}: Current status is {status_label}. {context_msg} Please check the LokSuno portal for details.",
        "",
        f"Grievance ID: {ref}",
        f"Current Status: {status_label}",
        f"Department: {dept}",
    ]
    if updated_at:
        text_lines.append(f"Last Updated: {updated_at}")
    text_lines.append(f"Issue Description: {summary}")
    if primary_url:
        text_lines.append(f"{plain_label}: {primary_url}")
    text_lines.extend(["", "Yours sincerely,", "LokSuno Grievance Redressal Cell"])
    return {
        "to": r.get("recipient_email"),
        "subject": subject,
        "html": html,
        "text": "\n".join(text_lines),
        "delivery_mode": ev.get("delivery_mode") or "sandbox",
        "sandbox_allowlist": [r["recipient_email"]] if r.get("recipient_email") else [],
        "event_id": ev.get("event_id") or f"citizen-email-{ref}",
        "correlation_id": ev.get("correlation_id"),
        "grievance_id": r.get("grievance_id") or (ev.get("safe_payload") or {}).get("grievance_id"),
        "recipient_id": r.get("recipient_id"),
        "is_resolved": is_resolved,
        "track_url": track_url or None,
        "receipt_url": receipt_url or None,
    }


def _render_citizen_wa_py(r: dict[str, Any], trig: dict[str, Any]) -> dict[str, Any]:
    ev = trig.get("event") or trig
    ref = _clean_text(r.get("tracking_ref") or r.get("grievance_id") or "N/A", 64)
    citizen_name = _clean_text(r.get("recipient_name") or "Citizen", 80) or "Citizen"
    dept = _clean_text(r.get("department_name") or "Concerned Municipal Department", 120)
    event_type = str(ev.get("event_type") or "grievance.status_changed").lower()
    raw_status = _clean_text(r.get("status") or (ev.get("safe_payload") or {}).get("to_status") or "", 40).upper()
    is_resolved = event_type == "grievance.resolved" or raw_status in {"RESOLVED", "CLOSED"}
    is_registered = event_type == "grievance.submitted" or raw_status in {"SUBMITTED", "REPORTED"}
    is_assigned = event_type == "grievance.assigned" or raw_status == "ASSIGNED"
    is_inspection = "inspection" in event_type or raw_status == "INSPECTION_COMPLETED"
    is_work_done = raw_status == "RESOLUTION_PENDING_REVIEW" or "work_completed" in event_type
    status_label = raw_status or (
        "REPORTED" if is_registered else ("RESOLVED" if is_resolved else ("ASSIGNED" if is_assigned else "IN_PROGRESS"))
    )
    short_issue = _clean_text(r.get("issue_title") or r.get("safe_summary") or f"Grievance {ref}", 140)
    default_prog = (
        f"Logged and forwarded to {dept} for review."
        if is_registered
        else (
            f"Assigned to {dept} for action."
            if is_assigned
            else (
                "Site inspection has been completed."
                if is_inspection
                else ("Field work completed and awaiting officer verification." if is_work_done else f"Update recorded by {dept}.")
            )
        )
    )
    progress_update = _clean_text(r.get("progress_update") or r.get("safe_summary") or default_prog, 280)
    intro_line = (
        "Your grievance has been successfully registered."
        if is_registered
        else (
            f"Your grievance has been assigned to {dept}."
            if is_assigned
            else (
                "An inspection update has been recorded for your grievance."
                if is_inspection
                else (
                    "Work on your grievance has been completed and is under officer review."
                    if is_work_done
                    else "There is a new update on your grievance."
                )
            )
        )
    )
    links = ev.get("action_links") or {}
    public_track = _safe_public_https_url(r.get("track_url") or links.get("track"))
    public_receipt = _safe_public_https_url(r.get("receipt_url") or links.get("receipt"))
    provided = r.get("template_body_params")
    if isinstance(provided, list) and len(provided) >= 3:
        params = [_clean_text(v, 900) for v in provided[:3]]
    else:
        tpl_action = (
            (f"Confirm resolution: {public_receipt}" if public_receipt else "Please sign in to LokSuno to confirm resolution.")
            if is_resolved
            else (f"Track status: {public_track}" if public_track else "Please sign in to LokSuno to view progress.")
        )
        params = [ref, status_label, _clean_text(f"{progress_update} {tpl_action}", 900)]
    tpl = f"{r['template_name']}|{r['template_language']}" if r.get("template_name") and r.get("template_language") else ""
    body_lines = (
        [
            "*LOKSUNO | GRIEVANCE RESOLVED*",
            "",
            "Your grievance has been successfully resolved!",
            "",
            f"*Grievance ID:* {ref}",
            f"*Resolution:* {progress_update}",
            "",
            "Please review the resolution and confirm whether the issue has been fixed.",
            "",
            "*View Resolution & Confirm:*",
            public_receipt or "Open your LokSuno portal to view the signed receipt and confirm.",
            "",
            "Thank you for using LokSuno!",
            "",
            "_LokSuno Grievance Redressal Cell_",
        ]
        if is_resolved
        else [
            "*LOKSUNO | GRIEVANCE UPDATE*",
            "",
            f"Dear {citizen_name},",
            "",
            intro_line,
            "",
            f"*Grievance ID:* {ref}",
            f"*Issue:* {short_issue}",
            f"*Current Status:* {status_label}",
            "",
            "*Latest Update:*",
            progress_update,
            "",
            "*Track Your Grievance:*",
            public_track or "Open your LokSuno portal to track live status.",
            "",
            "Thank you for helping us improve civic services.",
            "",
            "_LokSuno Grievance Redressal Cell_",
        ]
    )
    return {
        "delivery_mode": ev.get("delivery_mode") or "sandbox",
        "allowed": bool(r.get("allowed")),
        "channel": "whatsapp",
        "whatsapp_opt_in": r.get("allowed") is True,
        "recipient_phone_e164": r.get("recipient_phone_e164") or "",
        "phone_number_id": r.get("phone_number_id") or "",
        "template": tpl,
        "template_approved": r.get("template_approved") is True,
        "template_body_params": params,
        "within_24h_window": (r.get("within_24h_window") is True) or (ev.get("within_24h_window") is True),
        "text_body": "\n".join(body_lines),
        "event_id": ev.get("event_id") or f"citizen-wa-{r.get('grievance_id') or 'case'}",
        "correlation_id": ev.get("correlation_id"),
    }


def _render_contractor_email_py(r: dict[str, Any], trig: dict[str, Any]) -> dict[str, Any]:
    import html as _html

    esc = _html.escape
    ev = trig.get("event") or trig
    links = r.get("action_links") or {}
    accept_url = _safe_http_url(links.get("accept"))
    decline_url = _safe_http_url(links.get("decline"))
    clarify_url = _safe_http_url(links.get("clarify"))
    map_url = _safe_http_url(r.get("map_url"))
    portal_url = _safe_http_url(r.get("portal_url"))
    contractor_name = str(r.get("recipient_name") or "Contractor").strip() or "Contractor"
    ref = str(r.get("tracking_ref") or r.get("grievance_id") or "N/A")
    assign_id = str(r.get("assignment_id") or ev.get("assignment_id") or "N/A")
    wo = str(r.get("work_order_number") or ev.get("work_order_id") or ref)
    dept = str(r.get("department_name") or "Municipal Department")
    loc_text = str(r.get("location_text") or "See portal / map link")
    req_action = str(
        r.get("required_action")
        or "Confirm assignment (ACCEPT / DECLINE / CLARIFY) within 2 hours and upload BEFORE/AFTER completion photos (150 m EXIF GPS verification)."
    )
    summary = str(r.get("safe_summary") or "A civic grievance work order has been assigned for site inspection and resolution.")
    subject = f"LokSuno Work Assignment \u2013 {wo}"
    rows = [
        ("Grievance ID", ref),
        ("Assignment ID", assign_id),
        ("Work Order ID", wo),
        ("Department", dept),
        ("Work Description", summary),
        ("Location", loc_text),
    ]
    if r.get("visit_window"):
        rows.append(("Scheduled Visit", str(r["visit_window"])))
    if r.get("deadline_at"):
        rows.append(("Completion Deadline", str(r["deadline_at"])))
    rows.append(("Required Action", req_action))
    table_rows_html = "".join(
        f'<tr><td style="padding:10px 12px;background:#f0f4f8;font-weight:600;width:36%;border-bottom:1px solid #d9e2ec;vertical-align:top">{esc(k)}</td>'
        f'<td style="padding:10px 12px;border-bottom:1px solid #d9e2ec">{esc(v)}</td></tr>'
        for k, v in rows
    )
    map_row_html = (
        f'<tr><td style="padding:10px 12px;background:#f0f4f8;font-weight:600;border-bottom:1px solid #d9e2ec">Google Maps</td><td style="padding:10px 12px;border-bottom:1px solid #d9e2ec"><a href="{esc(map_url)}" style="color:#0f2a4a;font-weight:600">Open Exact Location in Google Maps</a></td></tr>'
        if map_url
        else ""
    )
    portal_block = (
        f'<p style="margin:24px 0"><a href="{esc(portal_url)}" style="display:inline-block;background:#0f2a4a;color:#ffffff;text-decoration:none;font-weight:700;letter-spacing:0.03em;padding:12px 24px;border-radius:6px">OPEN CONTRACTOR PORTAL</a></p>'
        f'<p style="font-size:12px;color:#52606d;word-break:break-all">Direct portal link: <a href="{esc(portal_url)}" style="color:#0f2a4a">{esc(portal_url)}</a></p>'
        '<p style="font-size:12px;color:#52606d">Use this authenticated portal to accept/decline/clarify and upload <strong>BEFORE</strong> and <strong>AFTER</strong> geo-tagged photos (verified within <strong>150 metres EXIF GPS</strong> of the site).</p>'
        if portal_url
        else ""
    )
    btns = [
        f'<a href="{esc(accept_url)}" style="display:inline-block;background:#1f6f43;color:#ffffff;text-decoration:none;font-weight:600;padding:9px 15px;border-radius:5px;margin-right:8px">Accept</a>' if accept_url else "",
        f'<a href="{esc(decline_url)}" style="display:inline-block;background:#9b2c2c;color:#ffffff;text-decoration:none;font-weight:600;padding:9px 15px;border-radius:5px;margin-right:8px">Decline</a>' if decline_url else "",
        f'<a href="{esc(clarify_url)}" style="display:inline-block;background:#486581;color:#ffffff;text-decoration:none;font-weight:600;padding:9px 15px;border-radius:5px">Request Clarification</a>' if clarify_url else "",
    ]
    action_buttons = "".join(b for b in btns if b)
    action_block = f'<p style="margin:18px 0">Quick decision links: {action_buttons}</p>' if action_buttons else ""
    html = (
        '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:620px;margin:0 auto;border:1px solid #d9e2ec;border-radius:8px;overflow:hidden;color:#102a43;background:#ffffff">'
        '<div style="background:#0f2a4a;color:#ffffff;padding:18px 24px">'
        '<div style="font-size:11px;letter-spacing:0.08em;text-transform:uppercase;opacity:0.85">LokSuno Civic Grievance Redressal Portal</div>'
        f'<h2 style="margin:6px 0 0;font-size:19px;font-weight:600">{esc(subject)}</h2>'
        "</div>"
        '<div style="padding:24px;line-height:1.6;font-size:14px">'
        f'<p style="margin-top:0">Dear {esc(contractor_name)},</p>'
        f"<p>LokSuno field task update for case <strong>{esc(ref)}</strong>. Assignment ID: <strong>{esc(assign_id)}</strong>. Please review the details below and respond within <strong>2 hours</strong>.</p>"
        f'<table style="width:100%;border-collapse:collapse;margin:18px 0;font-size:13px;border:1px solid #d9e2ec">{table_rows_html}{map_row_html}</table>'
        f"{portal_block}{action_block}"
        '<p style="font-size:13px;color:#334e68">If no response is received within 2 hours, this assignment escalates to the concerned officer for manual follow-up. Officer verification remains mandatory before closure.</p>'
        '<p style="margin-bottom:0">Regards,<br/><strong>LokSuno Operations &amp; Works Cell</strong></p>'
        "</div>"
        '<div style="background:#f8fafc;border-top:1px solid #d9e2ec;padding:12px 24px;font-size:11px;color:#627d98">'
        "Official automated work-order assignment from LokSuno."
        "</div></div>"
    )
    text_lines = [
        "LokSuno Civic Grievance Redressal Portal",
        subject,
        "",
        f"Dear {contractor_name},",
        f"LokSuno field task update for case {ref}. Assignment ID: {assign_id}. Required action: {req_action}. Please open your LokSuno contractor link to confirm or upload completion proof.",
        "",
        *[f"{k}: {v}" for k, v in rows],
    ]
    if map_url:
        text_lines.append(f"Google Maps: {map_url}")
    if portal_url:
        text_lines.append(f"OPEN CONTRACTOR PORTAL: {portal_url}")
    if accept_url:
        text_lines.append(f"Accept: {accept_url}")
    if decline_url:
        text_lines.append(f"Decline: {decline_url}")
    if clarify_url:
        text_lines.append(f"Request Clarification: {clarify_url}")
    text_lines.extend(
        ["", "Respond within 2 hours. Unanswered assignments escalate to the officer.", "Regards,", "LokSuno Operations & Works Cell"]
    )
    return {
        "to": r.get("recipient_email"),
        "subject": subject,
        "html": html,
        "text": "\n".join(text_lines),
        "delivery_mode": ev.get("delivery_mode") or "sandbox",
        "sandbox_allowlist": [r["recipient_email"]] if r.get("recipient_email") else [],
        "event_id": ev.get("event_id") or f"assign-email-{r.get('assignment_id') or ref}",
        "correlation_id": ev.get("correlation_id"),
        "assignment_id": r.get("assignment_id") or ev.get("assignment_id"),
        "work_order_id": r.get("work_order_number") or ev.get("work_order_id"),
        "grievance_id": r.get("grievance_id") or ev.get("grievance_id"),
        "recipient_id": r.get("recipient_id"),
        "portal_url": portal_url or None,
        "map_url": map_url or None,
    }


def _render_contractor_wa_py(r: dict[str, Any], trig: dict[str, Any]) -> dict[str, Any]:
    ev = trig.get("event") or trig
    contractor_name = _clean_text(r.get("recipient_name") or "Contractor", 80) or "Contractor"
    ref = _clean_text(r.get("tracking_ref") or r.get("grievance_id") or "N/A", 64)
    assign_id = _clean_text(r.get("assignment_id") or ev.get("assignment_id") or "N/A", 80)
    work_order = _clean_text(r.get("work_order_number") or ev.get("work_order_id") or "Assigned on acceptance", 64)
    task_desc = _clean_text(r.get("safe_summary") or "Civic maintenance work order assigned for site inspection and repair.", 260)
    loc_text = _clean_text(r.get("location_text") or "See Google Maps link below", 160)
    map_url = _safe_public_https_url(r.get("map_url"))
    visit_window = _clean_text(r.get("visit_window") or "As per department schedule", 80)
    deadline_at = _clean_text(r.get("deadline_at") or "See contractor portal", 80)
    portal_url = _safe_public_https_url(r.get("portal_url"))
    provided = r.get("template_body_params")
    if isinstance(provided, list) and len(provided) >= 3:
        params = [_clean_text(v, 900) for v in provided[:3]]
    else:
        tpl_parts = [
            "Accept, decline or clarify within 2 hours",
            f"Work: {task_desc}",
            f"Location: {loc_text}",
            f"Map: {map_url}" if map_url else "",
            f"Portal: {portal_url}" if portal_url else "",
        ]
        params = [ref, assign_id, _clean_text(" | ".join(p for p in tpl_parts if p), 900)]
    tpl = f"{r['template_name']}|{r['template_language']}" if r.get("template_name") and r.get("template_language") else ""
    body_lines = [
        "*LOKSUNO | NEW WORK ASSIGNMENT*",
        "",
        f"Namaste {contractor_name},",
        "",
        "A new civic maintenance assignment has been assigned to you.",
        "",
        "*WORK DETAILS*",
        f"Grievance ID: {ref}",
        f"Assignment ID: {assign_id}",
        f"Work Order: {work_order}",
        "",
        "*TASK DESCRIPTION*",
        task_desc,
        "",
        "*LOCATION*",
        loc_text,
    ]
    if map_url:
        body_lines.extend(["", "\U0001f4cd *Google Maps:*", map_url])
    body_lines.extend(
        [
            "",
            "*WORK SCHEDULE*",
            f"Visit: {visit_window}",
            f"Deadline: {deadline_at}",
            "",
            "*ACTION REQUIRED*",
            "Please accept, decline or request clarification within *2 HOURS*.",
            "",
            "*OPEN YOUR CONTRACTOR PORTAL*",
            portal_url or "Check your official assignment email for your authenticated portal link.",
            "",
            "After accepting the assignment, upload BEFORE and AFTER photographs upon completion. The photographs will undergo 150-metre EXIF GPS location verification.",
            "",
            "_LokSuno Operations & Works Cell_",
        ]
    )
    return {
        "delivery_mode": ev.get("delivery_mode") or "sandbox",
        "allowed": bool(r.get("allowed")),
        "channel": "whatsapp",
        "whatsapp_opt_in": r.get("allowed") is True,
        "recipient_phone_e164": r.get("recipient_phone_e164") or "",
        "phone_number_id": r.get("phone_number_id") or "",
        "template": tpl,
        "template_approved": r.get("template_approved") is True,
        "template_body_params": params,
        "within_24h_window": (r.get("within_24h_window") is True) or (ev.get("within_24h_window") is True),
        "text_body": "\n".join(body_lines),
        "event_id": ev.get("event_id") or f"contractor-wa-{r.get('assignment_id') or 'task'}",
        "correlation_id": ev.get("correlation_id"),
    }


def _render_n8n_js_node(
    wf_filename: str,
    node_name: str,
    input_json: dict[str, Any],
    trig_json: dict[str, Any],
) -> dict[str, Any]:
    """Render the EXACT frozen Email/WhatsApp template via Node.js locally or pure Python on Render."""
    wf_path = WF_DIR / wf_filename
    if _has_node() and wf_path.exists():
        wf = json.loads(wf_path.read_text(encoding="utf-8"))
        js = next(n["parameters"]["jsCode"] for n in wf["nodes"] if n["name"] == node_name)
        harness = (
            f"const $input={{first:()=>({{json:{json.dumps(input_json)}}})}};"
            f"const $=(_)=>({{first:()=>({{json:{json.dumps(trig_json)}}})}});"
            f"const res=(()=>{{{js}}})();"
            f"console.log(JSON.stringify(res[0].json));"
        )
        proc = subprocess.run(
            ["node", "-e", harness], capture_output=True, text=True, timeout=10, check=True
        )
        return json.loads(proc.stdout)
    if wf_filename == "02_citizen_email_notifications.json":
        if "Template" in node_name:
            return _render_citizen_email_py(input_json, trig_json)
        return _render_citizen_wa_py(input_json, trig_json)
    if wf_filename == "03_worker_assignment_email.json":
        return _render_contractor_email_py(input_json, trig_json)
    if wf_filename == "04_contractor_communication_orchestrator.json":
        return _render_contractor_wa_py(input_json, trig_json)
    raise RuntimeError(f"No renderer available for {wf_filename} :: {node_name}")


class _N8nMcpRunner:
    def __init__(self, url: str, auth: str) -> None:
        self._url = url
        self._auth = auth
        self._sid: str | None = None
        self._seq = 0
        self._post(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "loksuno-live-dispatch", "version": "1.0"},
                },
            }
        )

    def _post(self, payload: dict[str, Any]) -> str:
        headers = {
            "Authorization": self._auth,
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self._sid:
            headers["Mcp-Session-Id"] = self._sid
        req = Request(
            self._url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urlopen(req, timeout=25) as resp:
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if sid:
                self._sid = sid
            return resp.read().decode("utf-8", "replace")

    def execute_subworkflow(self, workflow_id: str, inputs: dict[str, Any]) -> str | None:
        self._seq += 1
        raw = self._post(
            {
                "jsonrpc": "2.0",
                "id": self._seq,
                "method": "tools/call",
                "params": {
                    "name": "execute_workflow",
                    "arguments": {
                        "workflowId": workflow_id,
                        "executionMode": "manual",
                        "triggerNodeName": "When Called by Another Workflow",
                        "inputs": {"workflowInputs": inputs},
                    },
                },
            }
        )
        for line in raw.splitlines():
            if line.startswith("data: "):
                data = json.loads(line[6:])
                txt = data["result"]["content"][0]["text"]
                return str(json.loads(txt).get("executionId") or "") or None
        return None


def _load_direct_webhook_config(settings: Settings) -> tuple[str, str, str] | None:
    """Return `(webhook_url, header_secret, hmac_secret)` for n8n Direct Delivery Bridge."""
    base = (getattr(settings, "n8n_base_url", None) or os.getenv("N8N_BASE_URL") or "").strip().rstrip("/")
    header_secret = (
        getattr(settings, "n8n_dispatcher_header_secret", None)
        or os.getenv("N8N_DISPATCHER_HEADER_SECRET")
        or ""
    ).strip()
    hmac_secret = (
        getattr(settings, "n8n_webhook_secret", None)
        or os.getenv("N8N_WEBHOOK_SECRET")
        or ""
    ).strip()
    if base and base.lower().startswith("https://") and header_secret and len(hmac_secret) >= 16:
        return f"{base}{DIRECT_DELIVERY_PATH}", header_secret, hmac_secret
    return None


class _N8nDirectWebhookRunner:
    """Calls published n8n Cloud Direct Delivery Bridge over HTTPS (zero MCP/Node needed)."""

    def __init__(self, webhook_url: str, header_secret: str, hmac_secret: str) -> None:
        self._url = webhook_url
        self._header_secret = header_secret
        self._hmac_secret = hmac_secret

    def execute_subworkflow(self, workflow_id: str, inputs: dict[str, Any]) -> str | None:
        from app.features.communications.security import sign_n8n_webhook_payload

        if workflow_id == GMAIL_WF_ID:
            channel = "email"
        elif workflow_id == META_WA_WF_ID:
            channel = "whatsapp"
        else:
            raise ValueError(f"Unsupported direct delivery workflow ID: {workflow_id}")
        body_bytes = json.dumps(
            {"channel": channel, "payload": inputs}, separators=(",", ":")
        ).encode("utf-8")
        sig = sign_n8n_webhook_payload(
            secret=self._hmac_secret,
            raw_body=body_bytes,
            timestamp=str(int(time.time())),
        )
        req = Request(
            self._url,
            data=body_bytes,
            headers={
                "Content-Type": "application/json",
                "X-HackFusion-Webhook-Secret": self._header_secret,
                "X-LokSuno-Signature": sig,
            },
            method="POST",
        )
        with urlopen(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                data = json.loads(raw)
                return str(data.get("execution_id") or data.get("message_id") or "") or None
            except ValueError:
                return None


def _create_n8n_runner(settings: Settings) -> Any | None:
    """Prefer MCP runner when local MCP creds are set; otherwise use HTTPS webhook bridge."""
    url, auth = _load_n8n_mcp_credentials()
    if url and auth:
        return _N8nMcpRunner(url, auth)
    wh_cfg = _load_direct_webhook_config(settings)
    if wh_cfg is not None:
        return _N8nDirectWebhookRunner(*wh_cfg)
    return None


def _should_run_bridge(settings: Settings) -> bool:
    if (settings.app_env or "").strip().lower() == "test":
        return False
    if (settings.communication_orchestrator_mode or "python").strip().lower() == "n8n":
        return False
    url, auth = _load_n8n_mcp_credentials()
    if url and auth:
        return True
    return _load_direct_webhook_config(settings) is not None


def _claim_once(key: str) -> bool:
    with _SENT_KEYS_LOCK:
        if key in _SENT_KEYS:
            return False
        if len(_SENT_KEYS) >= _MAX_SENT_KEYS:
            oldest = next(iter(_SENT_KEYS))
            _SENT_KEYS.pop(oldest, None)
        _SENT_KEYS[key] = None
        return True


def _fetch_citizen_email_sanctioned(
    settings: Settings,
    citizen_uid: uuid.UUID,
    *,
    known_email: str | None = None,
    conn: Any | None = None,
) -> str | None:
    """Resolve citizen email via JWT claim, RPC, or sanctioned Supabase Auth Admin API."""
    if known_email and "@" in known_email:
        return known_email.strip().lower()
    # 1. Preferred: least-privilege SECURITY DEFINER RPC (once Phase 1A migration is applied)
    try:
        if conn is not None:
            conn.execute("SAVEPOINT sp_lld_email_rpc")
            try:
                row = conn.execute(
                    "SELECT email FROM app.resolve_notification_contact(%s) LIMIT 1",
                    (citizen_uid,),
                ).fetchone()
                conn.execute("RELEASE SAVEPOINT sp_lld_email_rpc")
                if row and row[0]:
                    return str(row[0]).strip().lower()
            except Exception:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT sp_lld_email_rpc")
                except Exception:
                    pass
        else:
            with open_backend_service_transaction(settings) as rpc_conn:
                row = rpc_conn.execute(
                    "SELECT email FROM app.resolve_notification_contact(%s) LIMIT 1",
                    (citizen_uid,),
                ).fetchone()
                if row and row[0]:
                    return str(row[0]).strip().lower()
    except Exception:
        pass
    # 2. Fallback: sanctioned Supabase Auth Admin REST endpoint (no superuser SQL needed)
    supa_url = (
        getattr(settings, "supabase_url", None) or os.getenv("SUPABASE_URL") or ""
    ).strip().rstrip("/")
    supa_key = (
        getattr(settings, "supabase_secret_key", None) or os.getenv("SUPABASE_SECRET_KEY") or ""
    ).strip()
    if supa_url and supa_key:
        try:
            req = Request(
                f"{supa_url}/auth/v1/admin/users/{citizen_uid}",
                headers={"Authorization": f"Bearer {supa_key}", "apikey": supa_key},
                method="GET",
            )
            with urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
                em = str(data.get("email") or "").strip().lower()
                if em and "@" in em:
                    return em
        except Exception as exc:
            logger.warning("supabase_auth_email_lookup_failed err=%s", type(exc).__name__)
    return None


def _is_local_dev_env(settings: Settings) -> bool:
    return (getattr(settings, "app_env", "") or "").strip().lower() in {"development", "local"}


def _build_work_instructions(
    note: str | None,
    public_summary: str | None,
    title: str | None,
    tracking_ref: str,
    *,
    is_sensitive: bool = False,
) -> str:
    """Build meaningful worker instructions that always satisfy DB length >= 5."""
    clean_note = str(note or "").strip()
    if is_sensitive:
        base_desc = f"Inspect and resolve assigned grievance {tracking_ref}."
    else:
        base_desc = str(
            public_summary or title or f"Inspect and resolve grievance {tracking_ref}."
        ).strip()
    if len(base_desc) < 5:
        base_desc = f"Inspect and resolve grievance {tracking_ref}."
    if len(clean_note) >= 10:
        return clean_note[:600]
    if clean_note:
        return f"{base_desc} (Officer note: {clean_note})"[:600]
    return base_desc[:600]


def _ensure_citizen_wa_links_local(
    body_text: str,
    *,
    is_local_dev: bool,
    is_resolved: bool,
    track_url: str | None,
    receipt_url: str | None,
) -> str:
    """Inject real local dev tracking/receipt URLs into citizen WA text without touching n8n 02."""
    if not is_local_dev:
        return body_text
    lines: list[str] = []
    if is_resolved and receipt_url and receipt_url not in body_text:
        lines.append(f"*VIEW RESOLUTION & CONFIRM:*\n{receipt_url}")
    if track_url and track_url not in body_text:
        label = "*Track Your Grievance:*"
        lines.append(f"{label}\n{track_url}")
    if not lines:
        return body_text
    block = "\n\n".join(lines)
    for marker in ("Thank you for using LokSuno!", "Thank you for helping us improve civic services.", "_LokSuno Grievance Redressal Cell_"):
        if marker in body_text:
            return body_text.replace(marker, f"{block}\n\n{marker}", 1)
    return f"{body_text}\n\n{block}"


def _ensure_contractor_wa_links_local(
    body_text: str,
    *,
    is_local_dev: bool,
    portal_url: str | None,
    verify_url: str | None,
) -> str:
    """Replace the fallback email hint with real local portal/verify URLs during dev only."""
    if not is_local_dev or not portal_url:
        return body_text
    replacement = portal_url
    if verify_url and verify_url not in body_text:
        replacement = (
            f"{portal_url}\n\n"
            f"*VERIFY WORK & UPLOAD PROOF:*\n{verify_url}"
        )
    fallback = "Check your official assignment email for your authenticated portal link."
    if fallback in body_text:
        return body_text.replace(fallback, replacement, 1)
    if portal_url not in body_text:
        marker = "_LokSuno Operations & Works Cell_"
        if marker in body_text:
            return body_text.replace(
                marker, f"*OPEN YOUR CONTRACTOR PORTAL*\n{replacement}\n\n{marker}", 1
            )
        return f"{body_text}\n\n*OPEN YOUR CONTRACTOR PORTAL*\n{replacement}"
    return body_text


def _format_verify_url(portal_url: str | None) -> str | None:
    if not portal_url:
        return None
    sep = "&" if "?" in portal_url else "?"
    return f"{portal_url}{sep}step=verify#verify-work"


def _dispatch_citizen_sync(
    settings: Settings,
    *,
    grievance_id: uuid.UUID,
    status_label: str,
    event_type: str,
    note: str | None = None,
    known_citizen_email: str | None = None,
) -> dict[str, Any]:
    """Fetch citizen & grievance from DB and trigger frozen n8n Email + WhatsApp workflows."""
    if _create_n8n_runner(settings) is None:
        return {"skipped": "n8n_unconfigured"}

    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT g.tracking_ref, g.title, g.public_summary, g.status, g.updated_at,
                   g.is_sensitive, g.identity_hiding, d.department_name,
                   g.citizen_user_id, up.display_name, up.contact_phone
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.user_profiles up ON up.id = g.citizen_user_id
            WHERE g.id = %s
            LIMIT 1
            """,
            (grievance_id,),
        ).fetchone()
        if row is None:
            return {"skipped": "grievance_not_found"}

        (
            tracking_ref,
            title,
            public_summary,
            cur_status,
            updated_at,
            is_sens,
            hide_id,
            dept_name,
            citizen_uid,
            citizen_name,
            citizen_phone,
        ) = row

        # Respect explicit consent revocation (allow default on first submit only if not revoked).
        revoked = conn.execute(
            """
            SELECT 1 FROM app.consent_records
            WHERE actor_user_id = %s
              AND purpose = 'NOTIFICATION_UPDATES'
              AND (grievance_id IS NULL OR grievance_id = %s)
              AND status = 'REVOKED'
            LIMIT 1
            """,
            (citizen_uid, grievance_id),
        ).fetchone()
        if revoked is not None:
            return {"skipped": "consent_revoked"}

        # Check verified WhatsApp preference & explicit opt-out before falling back to profile.
        wa_opted_out = False
        pref_phone: str | None = None
        try:
            conn.execute("SAVEPOINT sp_lld_wa_pref")
            p_row = conn.execute(
                """
                SELECT whatsapp_e164, whatsapp_opt_in, whatsapp_opted_out_at,
                       milestone_events_enabled
                FROM app.citizen_notification_preferences
                WHERE user_id = %s
                LIMIT 1
                """,
                (citizen_uid,),
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT sp_lld_wa_pref")
            if p_row is not None:
                p_phone, p_opt_in, p_opt_out_at, p_milestone = p_row
                if not bool(p_opt_in) or p_opt_out_at is not None or not bool(p_milestone):
                    wa_opted_out = True
                elif p_phone:
                    pref_phone = str(p_phone)
        except Exception:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT sp_lld_wa_pref")
            except Exception:
                pass

        effective_phone = "" if wa_opted_out else (_norm_phone(pref_phone or citizen_phone) or "")
        cit_wa_open, cit_wa_db_opt_out = _lookup_wa_service_window(conn, effective_phone)
        if cit_wa_db_opt_out:
            wa_opted_out = True
            effective_phone = ""

        citizen_email = _fetch_citizen_email_sanctioned(
            settings,
            citizen_uid,
            known_email=known_citizen_email,
            conn=conn,
        )
        email_suppressed = (
            _is_email_suppressed(conn, citizen_email) if citizen_email else False
        )

    cit_tpl_name = str(
        getattr(settings, "meta_whatsapp_template_status_name", "loksuno_case_update")
        or "loksuno_case_update"
    )
    cit_tpl_lang = str(getattr(settings, "meta_whatsapp_template_language", "en") or "en")
    cit_tpl_approved = _get_meta_template_approved_cached(settings, cit_tpl_name, cit_tpl_lang)
    cit_within_24h = cit_wa_open or (_is_local_dev_env(settings) and not cit_tpl_approved)

    eff_status = str(status_label or cur_status or "REPORTED").upper()
    if eff_status == "SUBMITTED":
        eff_status = "REPORTED"
    is_resolved = eff_status in {"RESOLVED", "CLOSED"} or event_type == "grievance.resolved"

    app_base = (
        getattr(settings, "frontend_base_url", None)
        or getattr(settings, "public_app_base_url", None)
        or "http://127.0.0.1:5173"
    ).strip().rstrip("/")
    track_url: str | None = None
    try:
        from app.features.contractor_automation.service import issue_citizen_track_link

        track_url = issue_citizen_track_link(settings, tracking_ref=str(tracking_ref))
    except Exception:
        track_url = None
    if not track_url and _is_local_dev_env(settings):
        track_url = f"{app_base}/track?{urlencode({'ref': str(tracking_ref)})}"
    receipt_url: str | None = None
    if is_resolved:
        try:
            from app.features.contractor_automation.service import issue_citizen_receipt_link

            receipt_url = issue_citizen_receipt_link(settings, tracking_ref=str(tracking_ref))
        except Exception:
            receipt_url = None

    safe_summary = (
        f"There is an update on grievance {tracking_ref}. Please sign in to LokSuno for details."
        if (is_sens or hide_id)
        else (
            str(note or "").strip()
            or str(public_summary or title or f"Update on grievance {tracking_ref}.")
        )[:320]
    )
    safe_title = (
        f"Grievance {tracking_ref}"
        if (is_sens or hide_id)
        else str(title or f"Grievance {tracking_ref}")[:140]
    )

    event_id = f"local-{event_type}:{grievance_id}:{eff_status}"
    corr_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-local:{event_id}"))
    trig = {
        "event": {
            "event_id": event_id,
            "event_type": event_type,
            "correlation_id": corr_id,
            "delivery_mode": "sandbox",
            "safe_payload": {"to_status": eff_status},
        }
    }
    common_input: dict[str, Any] = {
        "allowed": True,
        "recipient_id": str(citizen_uid),
        "recipient_name": str(citizen_name or "Citizen"),
        "recipient_email": str(citizen_email or "").strip().lower(),
        "recipient_phone_e164": effective_phone,
        "phone_number_id": str(getattr(settings, "meta_whatsapp_phone_number_id", "") or ""),
        "grievance_id": str(grievance_id),
        "tracking_ref": str(tracking_ref),
        "status": eff_status,
        "updated_at": (
            updated_at.strftime("%Y-%m-%d %H:%M UTC")
            if isinstance(updated_at, datetime)
            else datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
        ),
        "department_name": str(dept_name),
        "issue_title": safe_title,
        "safe_summary": safe_summary,
        "progress_update": safe_summary,
        "track_url": track_url,
        "receipt_url": receipt_url,
        "template_name": cit_tpl_name,
        "template_language": cit_tpl_lang,
        "template_approved": cit_tpl_approved,
        "within_24h_window": cit_within_24h,
    }

    runner = _create_n8n_runner(settings)
    if runner is None:
        return {"skipped": "n8n_unconfigured"}
    results: dict[str, Any] = {"tracking_ref": str(tracking_ref), "status": eff_status}

    email_allow = _email_allowlist(settings)
    em_mode = (getattr(settings, "email_delivery_mode", "disabled") or "disabled").strip().lower()
    recip_email = common_input["recipient_email"]
    if not recip_email:
        results["email_skipped"] = "missing_email"
    elif em_mode == "disabled":
        results["email_skipped"] = "email_delivery_disabled"
    elif email_suppressed:
        results["email_skipped"] = "suppressed"
    elif _is_blocked_placeholder_email(recip_email):
        results["email_skipped"] = "placeholder_domain"
    elif em_mode == "sandbox" and recip_email not in email_allow:
        results["email_skipped"] = "outside_sandbox_allowlist"
    else:
        em_payload = _render_n8n_js_node(
            "02_citizen_email_notifications.json",
            "Render Citizen Template (EN/HI/MR)",
            common_input,
            trig,
        )
        eid_em = runner.execute_subworkflow(
            GMAIL_WF_ID,
            {
                "to": em_payload["to"],
                "subject": em_payload["subject"],
                "html": em_payload["html"],
                "text": em_payload["text"],
                "delivery_mode": "live" if em_mode == "live" else "sandbox",
                "sandbox_allowlist": email_allow,
                "event_id": em_payload["event_id"],
                "correlation_id": em_payload["correlation_id"],
            },
        )
        results["email_execution_id"] = eid_em

    wa_phone = common_input["recipient_phone_e164"]
    wa_allowed_nums = _phone_allowlist(settings)
    if wa_opted_out:
        results["whatsapp_skipped"] = "opted_out"
    elif not (
        getattr(settings, "whatsapp_enabled", False)
        and getattr(settings, "whatsapp_send_enabled", False)
    ):
        results["whatsapp_skipped"] = "whatsapp_disabled"
    elif not wa_phone:
        results["whatsapp_skipped"] = "missing_phone"
    elif wa_allowed_nums and wa_phone.lower() not in wa_allowed_nums:
        results["whatsapp_skipped"] = "outside_wa_allowlist"
    else:
        wa_payload = _render_n8n_js_node(
            "02_citizen_email_notifications.json",
            "Shape Citizen WhatsApp Payload",
            common_input,
            {"event": {**trig["event"], "delivery_mode": "live"}},
        )
        if wa_payload.get("text_body"):
            wa_payload["text_body"] = _ensure_citizen_wa_links_local(
                str(wa_payload["text_body"]),
                is_local_dev=_is_local_dev_env(settings),
                is_resolved=is_resolved,
                track_url=track_url,
                receipt_url=receipt_url,
            )
        eid_wa = runner.execute_subworkflow(META_WA_WF_ID, wa_payload)
        results["whatsapp_execution_id"] = eid_wa

    logger.info(
        "live_local_citizen_dispatch ref=%s status=%s email_eid=%s email_skip=%s "
        "wa_eid=%s wa_skip=%s",
        tracking_ref,
        eff_status,
        results.get("email_execution_id"),
        results.get("email_skipped"),
        results.get("whatsapp_execution_id"),
        results.get("whatsapp_skipped"),
    )
    return results


def _dispatch_worker_sync(
    settings: Settings,
    *,
    grievance_id: uuid.UUID,
    officer_user_id: uuid.UUID,
    note: str | None = None,
) -> dict[str, Any]:
    """Dynamically resolve department worker(s) and dispatch frozen Email + WhatsApp."""
    if _create_n8n_runner(settings) is None:
        return {"skipped": "n8n_unconfigured"}

    from app.features.contractor_automation.safety_helpers import build_google_maps_url
    from app.features.contractor_automation.service import (
        _lookup_grievance_coords,
        ensure_department_worker_assignment_in_tx,
        issue_contractor_portal_link,
        notify_officer_no_worker_in_tx,
        resolve_department_workers,
    )
    from app.features.contractor_automation.transports import (
        mask_email_for_display,
        mask_phone_for_display,
    )

    with open_backend_service_transaction(settings) as conn:
        if not _try_advisory_lock(conn, f"loksuno-wrk-disp:{grievance_id}"):
            return {"skipped": "dispatch_in_progress"}

        g_row = conn.execute(
            """
            SELECT g.tracking_ref, g.title, g.public_summary, g.department_id,
                   g.jurisdiction_id, g.is_sensitive, g.identity_hiding,
                   d.department_name,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                       'Not specified'
                   ),
                   g.sla_due_at
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            WHERE g.id = %s
            LIMIT 1
            """,
            (grievance_id,),
        ).fetchone()
        if g_row is None:
            return {"skipped": "grievance_not_found"}

        (
            tracking_ref,
            title,
            public_summary,
            dept_id,
            jur_id,
            is_sens,
            hide_id,
            dept_name,
            loc_label,
            sla_due_at,
        ) = g_row

        workers = resolve_department_workers(conn, department_id=dept_id, jurisdiction_id=jur_id)
        if not workers:
            notify_officer_no_worker_in_tx(
                conn,
                officer_user_id=officer_user_id,
                grievance_id=grievance_id,
                tracking_ref=str(tracking_ref),
                department_id=dept_id,
                department_name=str(dept_name),
            )
            return {"skipped": "no_active_department_worker", "officer_alerted": True}

        map_url: str | None = None
        if not (is_sens or hide_id):
            lat, lon, sens_flag = _lookup_grievance_coords(conn, grievance_id)
            if not sens_flag:
                map_url = build_google_maps_url(lat, lon)

        suppressed_emails: set[str] = set()
        for w in workers:
            wem = str(w.get("email") or "").strip().lower()
            if wem and _is_email_suppressed(conn, wem):
                suppressed_emails.add(wem)

        # Persist/reuse one real active `app.contractor_assignments` row so the portal link
        # and WhatsApp/email ACCEPT/DECLINE replies resolve against authoritative DB state.
        # Respects `uq_contractor_assignment_active_grievance` (1 active row per grievance).
        primary_worker = workers[0]
        instructions = _build_work_instructions(
            note,
            public_summary,
            title,
            str(tracking_ref),
            is_sensitive=bool(is_sens or hide_id),
        )
        assignment_id, assigned_worker_id, assignment_created = (
            ensure_department_worker_assignment_in_tx(
                conn,
                settings=settings,
                grievance_id=grievance_id,
                department_id=dept_id,
                worker_id=primary_worker["id"],
                officer_user_id=officer_user_id,
                work_instructions=instructions,
                sla_due_at=sla_due_at if isinstance(sla_due_at, datetime) else None,
            )
        )
        matched_worker = next(
            (w for w in workers if w["id"] == assigned_worker_id), primary_worker
        )
        workers_to_notify = [matched_worker]
        email_already_sent = _channel_already_dispatched(
            conn, assignment_id=assignment_id, channel="EMAIL"
        )
        wa_already_sent = _channel_already_dispatched(
            conn, assignment_id=assignment_id, channel="WHATSAPP"
        )
        matched_phone = _norm_phone(matched_worker.get("whatsapp_phone")) or ""
        wrk_wa_open, wrk_wa_db_opt_out = _lookup_wa_service_window(conn, matched_phone)

    wrk_tpl_name = str(
        getattr(
            settings,
            "meta_whatsapp_template_contractor_name",
            "loksuno_contracter_task",
        )
        or "loksuno_contracter_task"
    )
    wrk_tpl_lang = str(getattr(settings, "meta_whatsapp_template_language", "en") or "en")
    wrk_tpl_approved = _get_meta_template_approved_cached(settings, wrk_tpl_name, wrk_tpl_lang)
    is_local_dev = _is_local_dev_env(settings)
    wrk_within_24h = wrk_wa_open or (is_local_dev and not wrk_tpl_approved)
    if not wrk_wa_open and not wrk_tpl_approved and matched_phone and not wrk_wa_db_opt_out:
        logger.warning(
            "live_local_wa_window_unconfirmed ref=%s assignment_id=%s local_attempt=%s",
            tracking_ref,
            assignment_id,
            is_local_dev,
        )

    runner = _create_n8n_runner(settings)
    if runner is None:
        return {"skipped": "n8n_unconfigured"}
    email_allow = _email_allowlist(settings)
    em_mode = (getattr(settings, "email_delivery_mode", "disabled") or "disabled").strip().lower()
    wa_allowed_nums = _phone_allowlist(settings)
    dispatched: list[dict[str, Any]] = []

    for worker in workers_to_notify:
        assign_id = str(assignment_id)
        wo_num = f"WO-{tracking_ref}"
        portal_url: str | None = None
        try:
            portal_url = issue_contractor_portal_link(settings, assignment_id=assign_id)
        except Exception:
            portal_url = None

        w_email = str(worker.get("email") or "").strip().lower()
        w_phone = _norm_phone(worker.get("whatsapp_phone")) or ""
        w_opt_in = str(worker.get("whatsapp_opt_in_status") or "").lower() == "opted_in"
        event_id = f"local-worker-assign:{grievance_id}:{worker['id']}"
        corr_id = str(uuid.uuid5(uuid.NAMESPACE_URL, event_id))
        inp: dict[str, Any] = {
            "allowed": True,
            "recipient_id": str(worker["id"]),
            "recipient_name": str(worker.get("full_name") or "Contractor"),
            "recipient_email": w_email,
            "recipient_phone_e164": w_phone,
            "phone_number_id": str(getattr(settings, "meta_whatsapp_phone_number_id", "") or ""),
            "grievance_id": str(grievance_id),
            "tracking_ref": str(tracking_ref),
            "assignment_id": assign_id,
            "work_order_number": wo_num,
            "department_name": str(dept_name),
            "location_text": (
                "Restricted (view inside contractor portal)"
                if (is_sens or hide_id)
                else str(loc_label)
            ),
            "map_url": map_url,
            "portal_url": portal_url,
            "visit_window": "As per department schedule",
            "deadline_at": (
                sla_due_at.strftime("%Y-%m-%d %H:%M UTC")
                if isinstance(sla_due_at, datetime)
                else "See contractor portal"
            ),
            "required_action": (
                "Confirm assignment (ACCEPT / DECLINE / CLARIFY) within 2 hours and "
                "upload BEFORE/AFTER completion photos (150 m EXIF GPS verification)."
            ),
            "safe_summary": (
                f"Work order {wo_num} assigned for case {tracking_ref}."
                if (is_sens or hide_id)
                else _build_work_instructions(
                    note, public_summary, title, str(tracking_ref)
                )[:320]
            ),
            "template_name": wrk_tpl_name,
            "template_language": wrk_tpl_lang,
            "template_approved": wrk_tpl_approved,
            "within_24h_window": wrk_within_24h,
        }
        trig = {
            "event": {
                "event_id": event_id,
                "event_type": "contractor.assigned",
                "correlation_id": corr_id,
                "delivery_mode": "sandbox",
            }
        }
        entry: dict[str, Any] = {
            "worker_id": str(worker["id"]),
            "assignment_id": assign_id,
            "assignment_created": assignment_created,
            "department": str(dept_name),
        }
        email_eid: str | None = None
        wa_eid: str | None = None
        em_claim_key = f"auto-assign:{assign_id}:email"
        wa_claim_key = f"auto-assign:{assign_id}:wa"

        def _claim_channel_row(
            channel: str,
            claim_key: str,
            recipient_masked: str,
            subject_val: str | None,
            provider_name: str,
            err_code: str | None = None,
            err_detail: str | None = None,
        ) -> bool:
            try:
                with open_backend_service_transaction(settings) as cl_conn:
                    if _channel_already_dispatched(
                        cl_conn, assignment_id=assignment_id, channel=channel
                    ):
                        return False
                    cl_conn.execute("SAVEPOINT sp_lld_claim")
                    try:
                        row = cl_conn.execute(
                            """
                            INSERT INTO app.contractor_communication_logs (
                                assignment_id, grievance_id, audience, channel, event_stage,
                                recipient_masked, subject, body_preview, delivery_status,
                                provider_name, error_code, error_detail, idempotency_key
                            )
                            VALUES (
                                %s, %s, 'CONTRACTOR', %s, 'ASSIGNMENT_DISPATCH',
                                %s, %s, %s, 'QUEUED', %s, %s, %s, %s
                            )
                            ON CONFLICT (idempotency_key) DO NOTHING
                            RETURNING id
                            """,
                            (
                                assignment_id,
                                grievance_id,
                                channel,
                                recipient_masked,
                                subject_val,
                                f"Starting n8n dispatch for {tracking_ref}",
                                provider_name,
                                err_code,
                                err_detail,
                                claim_key,
                            ),
                        ).fetchone()
                        cl_conn.execute("RELEASE SAVEPOINT sp_lld_claim")
                        return row is not None
                    except Exception:
                        cl_conn.execute("ROLLBACK TO SAVEPOINT sp_lld_claim")
                        return True
            except Exception:
                return True

        if email_already_sent:
            entry["email_skipped"] = "already_dispatched"
        elif not w_email or not worker.get("email_valid"):
            entry["email_skipped"] = "invalid_or_missing_email"
        elif em_mode == "disabled":
            entry["email_skipped"] = "email_delivery_disabled"
        elif w_email in suppressed_emails:
            entry["email_skipped"] = "suppressed"
        elif _is_blocked_placeholder_email(w_email):
            entry["email_skipped"] = "placeholder_domain"
        elif em_mode == "sandbox" and w_email not in email_allow:
            entry["email_skipped"] = "outside_sandbox_allowlist"
        elif not _claim_channel_row(
            "EMAIL",
            em_claim_key,
            mask_email_for_display(w_email),
            f"LokSuno Work Assignment – {wo_num}",
            "gmail_oauth2",
        ):
            entry["email_skipped"] = "already_dispatched"
        else:
            try:
                em_payload = _render_n8n_js_node(
                    "03_worker_assignment_email.json", "Compose Assignment Email", inp, trig
                )
                email_eid = runner.execute_subworkflow(
                    GMAIL_WF_ID,
                    {
                        "to": em_payload["to"],
                        "subject": em_payload["subject"],
                        "html": em_payload["html"],
                        "text": em_payload["text"],
                        "delivery_mode": "live" if em_mode == "live" else "sandbox",
                        "sandbox_allowlist": email_allow,
                        "event_id": em_payload["event_id"],
                        "correlation_id": em_payload["correlation_id"],
                    },
                )
                entry["email_execution_id"] = email_eid
                _update_comm_log_result(
                    settings,
                    idempotency_key=em_claim_key,
                    delivery_status="QUEUED",
                    provider_message_sid=f"n8n-exec:{email_eid}" if email_eid else None,
                )
            except Exception as exc:
                entry["email_error"] = type(exc).__name__
                _update_comm_log_result(
                    settings,
                    idempotency_key=em_claim_key,
                    delivery_status="FAILED",
                    error_code=type(exc).__name__,
                    error_detail=f"n8n Gmail dispatch failed: {type(exc).__name__}",
                )
                logger.warning(
                    "live_local_worker_email_failed ref=%s err=%s",
                    tracking_ref,
                    type(exc).__name__,
                    exc_info=True,
                )

        wa_err_code: str | None = None
        wa_err_detail: str | None = None
        if not wrk_wa_open and not wrk_tpl_approved:
            wa_err_code = "WA_24H_WINDOW_UNCONFIRMED"
            wa_err_detail = (
                "No active 24h inbound window in DB and template still pending; "
                "Meta may drop free-form message until worker messages sandbox number."
            )

        if wa_already_sent:
            entry["whatsapp_skipped"] = "already_dispatched"
        elif wrk_wa_db_opt_out:
            entry["whatsapp_skipped"] = "opted_out"
        elif not (
            getattr(settings, "whatsapp_enabled", False)
            and getattr(settings, "whatsapp_send_enabled", False)
        ):
            entry["whatsapp_skipped"] = "whatsapp_disabled"
        elif not w_phone:
            entry["whatsapp_skipped"] = "missing_phone"
        elif not w_opt_in:
            entry["whatsapp_skipped"] = "not_opted_in"
        elif wa_allowed_nums and w_phone.lower() not in wa_allowed_nums:
            entry["whatsapp_skipped"] = "outside_wa_allowlist"
        elif not wrk_tpl_approved and not wrk_within_24h:
            entry["whatsapp_skipped"] = "outside_24h_window_template_pending"
        elif not _claim_channel_row(
            "WHATSAPP",
            wa_claim_key,
            mask_phone_for_display(w_phone),
            None,
            "meta_cloud_whatsapp",
            err_code=wa_err_code,
            err_detail=wa_err_detail,
        ):
            entry["whatsapp_skipped"] = "already_dispatched"
        else:
            try:
                wa_payload = _render_n8n_js_node(
                    "04_contractor_communication_orchestrator.json",
                    "Shape Contractor WhatsApp Payload",
                    inp,
                    {"event": {**trig["event"], "delivery_mode": "live"}},
                )
                if wa_payload.get("text_body"):
                    wa_payload["text_body"] = _ensure_contractor_wa_links_local(
                        str(wa_payload["text_body"]),
                        is_local_dev=is_local_dev,
                        portal_url=portal_url,
                        verify_url=_format_verify_url(portal_url),
                    )
                wa_eid = runner.execute_subworkflow(META_WA_WF_ID, wa_payload)
                entry["whatsapp_execution_id"] = wa_eid
                if wa_err_code:
                    entry["whatsapp_warning"] = wa_err_code
                _update_comm_log_result(
                    settings,
                    idempotency_key=wa_claim_key,
                    delivery_status="QUEUED",
                    provider_message_sid=f"n8n-exec:{wa_eid}" if wa_eid else None,
                    error_code=wa_err_code,
                    error_detail=wa_err_detail,
                )
            except Exception as exc:
                entry["whatsapp_error"] = type(exc).__name__
                _update_comm_log_result(
                    settings,
                    idempotency_key=wa_claim_key,
                    delivery_status="FAILED",
                    error_code=type(exc).__name__,
                    error_detail=f"n8n WhatsApp dispatch failed: {type(exc).__name__}",
                )
                logger.warning(
                    "live_local_worker_wa_failed ref=%s err=%s",
                    tracking_ref,
                    type(exc).__name__,
                    exc_info=True,
                )

        # Persist whatsapp_dispatches correlation row for Meta inbound ACCEPT.
        if wa_eid:
            try:
                with open_backend_service_transaction(settings) as log_conn:
                    log_conn.execute("SAVEPOINT sp_lld_wa_disp")
                    try:
                        from_num_id = str(
                            getattr(settings, "meta_whatsapp_phone_number_id", "") or "meta"
                        )
                        log_conn.execute(
                            """
                            INSERT INTO app.whatsapp_dispatches (
                                dispatch_idempotency_key, grievance_id, department_id,
                                contact_id, work_order_id, from_address, recipient_address,
                                body_text, status, provider, flow_kind, tracking_ref,
                                provider_message_sid, sent_at
                            )
                            VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s,
                                'QUEUED', 'meta_cloud', 'contractor_coordination', %s, %s, now()
                            )
                            ON CONFLICT (dispatch_idempotency_key) DO NOTHING;
                            """,
                            (
                                f"n8n-auto-wa:{assign_id}:{wa_eid}",
                                grievance_id,
                                dept_id,
                                worker["id"],
                                assign_id,
                                from_num_id,
                                w_phone,
                                f"LokSuno assignment {tracking_ref}",
                                str(tracking_ref),
                                f"n8n-exec:{wa_eid}",
                            ),
                        )
                        log_conn.execute("RELEASE SAVEPOINT sp_lld_wa_disp")
                    except Exception:
                        log_conn.execute("ROLLBACK TO SAVEPOINT sp_lld_wa_disp")
            except Exception as exc:
                logger.warning("live_local_worker_log_failed err=%s", type(exc).__name__)
        dispatched.append(entry)

    logger.info("live_local_worker_dispatch ref=%s count=%d", tracking_ref, len(dispatched))
    return {"tracking_ref": str(tracking_ref), "dispatched": dispatched}


def schedule_citizen_lifecycle_notification(
    settings: Settings | None,
    *,
    grievance_id: uuid.UUID,
    status_label: str,
    event_type: str,
    note: str | None = None,
    dedupe_key: str | None = None,
    known_citizen_email: str | None = None,
) -> None:
    """Fire-and-forget post-commit citizen Email + WhatsApp via n8n Cloud."""
    if settings is None or not _should_run_bridge(settings):
        return
    key = dedupe_key or f"cit:{event_type}:{grievance_id}:{status_label.upper()}"
    if not _claim_once(key):
        return

    def _run() -> None:
        try:
            _dispatch_citizen_sync(
                settings,
                grievance_id=grievance_id,
                status_label=status_label,
                event_type=event_type,
                note=note,
                known_citizen_email=known_citizen_email,
            )
        except Exception as exc:
            logger.warning(
                "live_local_citizen_dispatch_failed gid=%s err=%s",
                grievance_id,
                type(exc).__name__,
                exc_info=True,
            )

    threading.Thread(target=_run, daemon=True, name="loksuno-cit-dispatch").start()


def sweep_missing_worker_dispatches(
    settings: Settings | None,
    *,
    since_utc: datetime,
    limit: int = 10,
) -> int:
    """Durable reconciliation sweep catching any newly approved grievance missed by a thread/node.

    Strictly scoped to status transitions recorded at/after `since_utc` (zero historical spam),
    idempotent across all workers/processes via advisory lock + `contractor_communication_logs`.
    """
    if settings is None or not _should_run_bridge(settings):
        return 0
    handled = 0
    with open_backend_service_transaction(settings) as conn:
        candidates = conn.execute(
            """
            SELECT DISTINCT ON (g.id)
                   g.id,
                   COALESCE(g.assigned_officer_id, h.changed_by_user_id) AS officer_id,
                   h.safe_note
            FROM app.grievance_status_history h
            JOIN app.grievances g ON g.id = h.grievance_id
            WHERE h.to_status IN ('ASSIGNED', 'IN_PROGRESS')
              AND h.reason_code IN (
                  'OFFICER_ACCEPTED_FOR_PROCESSING',
                  'OFFICER_ASSIGNED',
                  'BULK_ASSIGNED'
              )
              AND h.created_at >= %s
              AND g.status IN ('ASSIGNED', 'IN_PROGRESS')
              AND COALESCE(g.assigned_officer_id, h.changed_by_user_id) IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM app.contractor_communication_logs l
                  WHERE l.grievance_id = g.id
                    AND l.event_stage = 'ASSIGNMENT_DISPATCH'
                    AND l.delivery_status IN ('QUEUED', 'SENT', 'DELIVERED')
              )
            ORDER BY g.id, h.created_at DESC
            LIMIT %s
            """,
            (since_utc, max(1, min(int(limit), 25))),
        ).fetchall()
    for gid, oid, note in candidates:
        try:
            res = _dispatch_worker_sync(
                settings,
                grievance_id=gid,
                officer_user_id=oid,
                note=str(note) if note else None,
            )
            if res.get("dispatched"):
                handled += 1
        except Exception as exc:
            logger.warning(
                "worker_dispatch_reconcile_failed gid=%s err=%s",
                gid,
                type(exc).__name__,
                exc_info=True,
            )
    return handled


def schedule_department_worker_dispatch(
    settings: Settings | None,
    *,
    grievance_id: uuid.UUID,
    officer_user_id: uuid.UUID,
    note: str | None = None,
    dedupe_key: str | None = None,
) -> None:
    """Persist real assignment synchronously, then dispatch Email + WhatsApp via n8n Cloud."""
    if settings is None or not _should_run_bridge(settings):
        return
    key = dedupe_key or f"wrk:assign:{grievance_id}"
    if not _claim_once(key):
        return

    # Persist `app.contractor_assignments` synchronously so reload/restart never loses it.
    try:
        from app.features.contractor_automation.service import (
            ensure_department_worker_assignment_in_tx,
            resolve_department_workers,
        )

        with open_backend_service_transaction(settings) as conn:
            g_row = conn.execute(
                """
                SELECT g.tracking_ref, g.title, g.public_summary,
                       g.department_id, g.jurisdiction_id, g.sla_due_at,
                       g.is_sensitive, g.identity_hiding
                FROM app.grievances g
                WHERE g.id = %s
                LIMIT 1
                """,
                (grievance_id,),
            ).fetchone()
            if g_row is not None:
                tref, title, summary, dept_id, jur_id, sla_due, is_sens, hide_id = g_row
                workers = resolve_department_workers(
                    conn, department_id=dept_id, jurisdiction_id=jur_id
                )
                if workers:
                    ensure_department_worker_assignment_in_tx(
                        conn,
                        settings=settings,
                        grievance_id=grievance_id,
                        department_id=dept_id,
                        worker_id=workers[0]["id"],
                        officer_user_id=officer_user_id,
                        work_instructions=_build_work_instructions(
                            note,
                            summary,
                            title,
                            str(tref),
                            is_sensitive=bool(is_sens or hide_id),
                        ),
                        sla_due_at=sla_due if isinstance(sla_due, datetime) else None,
                    )
    except Exception as exc:
        logger.warning(
            "live_local_worker_assign_persist_failed gid=%s err=%s",
            grievance_id,
            type(exc).__name__,
            exc_info=True,
        )

    def _run() -> None:
        try:
            _dispatch_worker_sync(
                settings,
                grievance_id=grievance_id,
                officer_user_id=officer_user_id,
                note=note,
            )
        except Exception as exc:
            logger.warning(
                "live_local_worker_dispatch_failed gid=%s err=%s",
                grievance_id,
                type(exc).__name__,
                exc_info=True,
            )

    threading.Thread(target=_run, daemon=True, name="loksuno-wrk-dispatch").start()


def _compose_worker_accepted_messages(
    *,
    worker_name: str,
    tracking_ref: str,
    assignment_id: str,
    work_order_number: str,
    department_name: str,
    task_description: str,
    location_text: str,
    map_url: str | None,
    visit_str: str,
    deadline_str: str,
    portal_url: str | None,
    verify_url: str | None,
) -> tuple[str, str, str, str]:
    """Compose worker post-ACCEPT confirmation WhatsApp & branded HTML/text Email."""
    import html as _html

    esc = _html.escape
    wa_lines = [
        "*LOKSUNO | WORK ASSIGNMENT CONFIRMED*",
        "",
        f"Namaste {worker_name},",
        "",
        "Thank you for accepting this civic maintenance assignment.",
        "",
        "*WORK DETAILS*",
        f"Grievance ID: {tracking_ref}",
        f"Assignment ID: {assignment_id}",
        f"Work Order: {work_order_number}",
        "Status: ACCEPTED",
        "",
        "*TASK DESCRIPTION*",
        task_description,
        "",
        "*LOCATION*",
        location_text,
    ]
    if map_url:
        wa_lines.extend(["", "📍 *Google Maps:*", map_url])
    wa_lines.extend(
        [
            "",
            "*WORK SCHEDULE*",
            f"Visit: {visit_str}",
            f"Deadline: {deadline_str}",
            "",
            "*ACTION REQUIRED*",
            "Please proceed to the site, start work, and submit completion proof before the deadline.",
        ]
    )
    if portal_url:
        wa_lines.extend(["", "*OPEN YOUR CONTRACTOR PORTAL*", portal_url])
    if verify_url:
        wa_lines.extend(["", "*VERIFY WORK & UPLOAD PROOF*", verify_url])
    wa_lines.extend(
        [
            "",
            "Upload original BEFORE and AFTER photographs upon completion. The photographs will "
            "undergo 150-metre EXIF GPS location verification and mandatory officer review.",
            "",
            "_LokSuno Operations & Works Cell_",
        ]
    )
    wa_text = "\n".join(wa_lines)

    subject = f"LokSuno Assignment Confirmed – {work_order_number}"
    maps_row = (
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Google Maps</td>'
        f'<td style="padding:8px 12px;border:1px solid #d9e2ec">'
        f'<a href="{esc(map_url)}" style="color:#0f2a4a;font-weight:600">Open Exact Location in Google Maps</a>'
        f"</td></tr>"
        if map_url
        else ""
    )
    btn_portal = (
        f'<a href="{esc(portal_url)}" style="display:inline-block;background:#0f2a4a;color:#ffffff;'
        f'text-decoration:none;font-weight:700;padding:12px 20px;border-radius:6px;margin-right:8px">'
        f"OPEN CONTRACTOR PORTAL</a>"
        if portal_url
        else ""
    )
    btn_verify = (
        f'<a href="{esc(verify_url)}" style="display:inline-block;background:#146c43;color:#ffffff;'
        f'text-decoration:none;font-weight:700;padding:12px 20px;border-radius:6px">'
        f"VERIFY WORK &amp; UPLOAD PROOF</a>"
        if verify_url
        else ""
    )
    direct_links = ""
    if portal_url:
        direct_links += (
            f'<p style="font-size:12px;color:#52606d;word-break:break-all">'
            f'Portal link: <a href="{esc(portal_url)}">{esc(portal_url)}</a></p>'
        )
    if verify_url:
        direct_links += (
            f'<p style="font-size:12px;color:#52606d;word-break:break-all">'
            f'Verify work link: <a href="{esc(verify_url)}">{esc(verify_url)}</a></p>'
        )
    em_html = (
        '<div style="font-family:Arial,sans-serif;max-width:620px;margin:0 auto;'
        'border:1px solid #d9e2ec;border-radius:8px;overflow:hidden;color:#102a43">'
        '<div style="background:#0f2a4a;color:#ffffff;padding:18px 24px">'
        '<div style="font-size:11px;letter-spacing:0.08em;opacity:0.85">'
        "LOKSUNO CIVIC GRIEVANCE REDRESSAL PORTAL</div>"
        f'<h2 style="margin:6px 0 0;font-size:20px">{esc(subject)}</h2></div>'
        '<div style="padding:20px 24px;font-size:14px;line-height:1.5">'
        f"<p>Namaste {esc(worker_name)},</p>"
        "<p>Thank you for accepting this municipal work assignment. "
        "Use the links below to mark work started and submit geo-tagged BEFORE and AFTER proof.</p>"
        '<table style="width:100%;border-collapse:collapse;font-size:13px;margin:16px 0">'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Grievance ID</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(tracking_ref)}</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Assignment ID</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(assignment_id)}</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Work Order</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(work_order_number)}</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Department</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(department_name)}</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Status</td><td style="padding:8px 12px;border:1px solid #d9e2ec">ACCEPTED</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Task Description</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(task_description)}</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Location</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(location_text)}</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Scheduled Visit</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(visit_str)}</td></tr>'
        f'<tr><td style="padding:8px 12px;border:1px solid #d9e2ec;font-weight:600">Completion Deadline</td><td style="padding:8px 12px;border:1px solid #d9e2ec">{esc(deadline_str)}</td></tr>'
        f"{maps_row}</table>"
        f'<p style="margin:20px 0">{btn_portal}{btn_verify}</p>'
        f"{direct_links}"
        "<p style='font-size:12px;color:#52606d'>Original BEFORE and AFTER photos undergo "
        "150-metre EXIF GPS verification and mandatory officer review before closure.</p>"
        "<p>Regards,<br><strong>LokSuno Operations &amp; Works Cell</strong></p>"
        "</div></div>"
    )
    return wa_text, subject, em_html, wa_text.replace("*", "").replace("_", "")


def _dispatch_worker_accepted_sync(
    settings: Settings,
    *,
    assignment_id: uuid.UUID,
) -> dict[str, Any]:
    """Send post-ACCEPT confirmation Email + WhatsApp with portal & verify-work links."""
    if _create_n8n_runner(settings) is None:
        return {"skipped": "n8n_unconfigured"}

    from app.features.contractor_automation.safety_helpers import build_google_maps_url
    from app.features.contractor_automation.service import (
        _lookup_grievance_coords,
        _record_comm_log,
        issue_contractor_portal_link,
    )
    from app.features.contractor_automation.transports import (
        DeliveryOutcome,
        mask_email_for_display,
        mask_phone_for_display,
    )

    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT a.id, a.grievance_id, g.tracking_ref, g.department_id, d.department_name,
                   a.work_instructions,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                       'Not specified'
                   ),
                   g.is_sensitive, g.identity_hiding,
                   a.visit_date, a.visit_window_start, a.visit_window_end,
                   a.resolution_deadline,
                   fc.full_name, fc.email, fc.email_valid,
                   fc.whatsapp_phone, fc.whatsapp_opt_in_status
            FROM app.contractor_assignments a
            JOIN app.grievances g ON g.id = a.grievance_id
            JOIN app.departments d ON d.id = a.department_id
            JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
            WHERE a.id = %s
            LIMIT 1;
            """,
            (assignment_id,),
        ).fetchone()
        if row is None:
            return {"skipped": "assignment_not_found"}
        (
            aid,
            gid,
            tracking_ref,
            _dept_id,
            dept_name,
            work_inst,
            loc_label,
            is_sens,
            hide_id,
            v_date,
            v_start,
            v_end,
            res_dl,
            w_name,
            w_email_raw,
            w_email_valid,
            w_phone_raw,
            w_opt_in_raw,
        ) = row
        map_url: str | None = None
        if not (is_sens or hide_id):
            lat, lon, sens_flag = _lookup_grievance_coords(conn, gid)
            if not sens_flag:
                map_url = build_google_maps_url(lat, lon)
        w_email = str(w_email_raw or "").strip().lower()
        email_suppressed = _is_email_suppressed(conn, w_email) if w_email else False

    assign_id = str(aid)
    wo_num = f"WO-{tracking_ref}"
    portal_url: str | None = None
    try:
        portal_url = issue_contractor_portal_link(settings, assignment_id=assign_id)
    except Exception:
        portal_url = None
    verify_url = _format_verify_url(portal_url)
    visit_str = (
        f"{v_date.isoformat()}, {v_start.strftime('%H:%M')} - {v_end.strftime('%H:%M')}"
        if v_date and v_start and v_end
        else "As per department schedule"
    )
    deadline_str = (
        res_dl.strftime("%Y-%m-%d %H:%M UTC")
        if isinstance(res_dl, datetime)
        else "See contractor portal"
    )
    wa_text, subject, em_html, em_text = _compose_worker_accepted_messages(
        worker_name=str(w_name or "Contractor"),
        tracking_ref=str(tracking_ref),
        assignment_id=assign_id,
        work_order_number=wo_num,
        department_name=str(dept_name),
        task_description=(
            f"Accepted work order {wo_num} for case {tracking_ref}."
            if (is_sens or hide_id)
            else str(work_inst or f"Inspect and resolve grievance {tracking_ref}.")[:320]
        ),
        location_text=(
            "Restricted (view inside contractor portal)"
            if (is_sens or hide_id)
            else str(loc_label)
        ),
        map_url=map_url,
        visit_str=visit_str,
        deadline_str=deadline_str,
        portal_url=portal_url,
        verify_url=verify_url,
    )

    runner = _create_n8n_runner(settings)
    if runner is None:
        return {"skipped": "n8n_unconfigured"}
    email_allow = _email_allowlist(settings)
    em_mode = (getattr(settings, "email_delivery_mode", "disabled") or "disabled").strip().lower()
    wa_allowed_nums = _phone_allowlist(settings)
    w_phone = _norm_phone(w_phone_raw) or ""
    w_opt_in = str(w_opt_in_raw or "").lower() == "opted_in"
    out: dict[str, Any] = {
        "assignment_id": assign_id,
        "tracking_ref": str(tracking_ref),
        "portal_url_present": bool(portal_url),
        "verify_url_present": bool(verify_url),
    }

    email_eid: str | None = None
    wa_eid: str | None = None
    if not w_email or not bool(w_email_valid):
        out["email_skipped"] = "invalid_or_missing_email"
    elif em_mode == "disabled":
        out["email_skipped"] = "email_delivery_disabled"
    elif email_suppressed:
        out["email_skipped"] = "suppressed"
    elif _is_blocked_placeholder_email(w_email):
        out["email_skipped"] = "placeholder_domain"
    elif em_mode == "sandbox" and w_email not in email_allow:
        out["email_skipped"] = "outside_sandbox_allowlist"
    else:
        email_eid = runner.execute_subworkflow(
            GMAIL_WF_ID,
            {
                "to": w_email,
                "subject": subject,
                "html": em_html,
                "text": em_text,
                "delivery_mode": "live" if em_mode == "live" else "sandbox",
                "sandbox_allowlist": email_allow,
                "event_id": f"local-worker-accepted:{assign_id}",
                "correlation_id": str(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-accepted:{assign_id}")
                ),
            },
        )
        out["email_execution_id"] = email_eid

    if not (
        getattr(settings, "whatsapp_enabled", False)
        and getattr(settings, "whatsapp_send_enabled", False)
    ):
        out["whatsapp_skipped"] = "whatsapp_disabled"
    elif not w_phone:
        out["whatsapp_skipped"] = "missing_phone"
    elif not w_opt_in:
        out["whatsapp_skipped"] = "not_opted_in"
    elif wa_allowed_nums and w_phone.lower() not in wa_allowed_nums:
        out["whatsapp_skipped"] = "outside_wa_allowlist"
    else:
        tpl_name = str(
            getattr(
                settings,
                "meta_whatsapp_template_contractor_name",
                "loksuno_contracter_task",
            )
            or "loksuno_contracter_task"
        )
        tpl_lang = str(getattr(settings, "meta_whatsapp_template_language", "en") or "en")
        wa_eid = runner.execute_subworkflow(
            META_WA_WF_ID,
            {
                "delivery_mode": "live",
                "allowed": True,
                "channel": "whatsapp",
                "whatsapp_opt_in": True,
                "recipient_phone_e164": w_phone,
                "phone_number_id": str(getattr(settings, "meta_whatsapp_phone_number_id", "") or ""),
                "template": f"{tpl_name}|{tpl_lang}",
                "template_approved": False,
                "template_body_params": [],
                "within_24h_window": True,
                "text_body": wa_text,
                "event_id": f"local-worker-accepted:{assign_id}",
                "correlation_id": str(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-accepted:{assign_id}")
                ),
            },
        )
        out["whatsapp_execution_id"] = wa_eid

    if email_eid or wa_eid:
        try:
            with open_backend_service_transaction(settings) as log_conn:
                if email_eid:
                    _record_comm_log(
                        log_conn,
                        assignment_id=aid,
                        grievance_id=gid,
                        audience="CONTRACTOR",
                        channel="EMAIL",
                        event_stage="ASSIGNMENT_CONFIRMED",
                        recipient_masked=mask_email_for_display(w_email),
                        subject=subject,
                        body_preview=f"Confirmed assignment email with verify link (exec {email_eid})",
                        outcome=DeliveryOutcome(
                            delivery_status="QUEUED",
                            provider_name="gmail_oauth2",
                            provider_message_sid=f"n8n-exec:{email_eid}",
                        ),
                        idempotency_key=f"auto-accept:{assign_id}:email:{email_eid}",
                    )
                if wa_eid:
                    _record_comm_log(
                        log_conn,
                        assignment_id=aid,
                        grievance_id=gid,
                        audience="CONTRACTOR",
                        channel="WHATSAPP",
                        event_stage="ASSIGNMENT_CONFIRMED",
                        recipient_masked=mask_phone_for_display(w_phone),
                        subject=None,
                        body_preview=f"Confirmed assignment WA with verify link (exec {wa_eid})",
                        outcome=DeliveryOutcome(
                            delivery_status="QUEUED",
                            provider_name="meta_cloud_whatsapp",
                            provider_message_sid=f"n8n-exec:{wa_eid}",
                        ),
                        idempotency_key=f"auto-accept:{assign_id}:wa:{wa_eid}",
                    )
        except Exception as exc:
            logger.warning("live_local_accepted_log_failed err=%s", type(exc).__name__)
    return out


def schedule_worker_accepted_confirmation(
    settings: Settings | None,
    *,
    assignment_id: uuid.UUID,
) -> None:
    """Fire-and-forget post-ACCEPT Email + WhatsApp confirmation with verify-work link."""
    if settings is None or not _should_run_bridge(settings):
        return
    key = f"wrk:accepted:{assignment_id}"
    if not _claim_once(key):
        return

    def _run() -> None:
        try:
            _dispatch_worker_accepted_sync(settings, assignment_id=assignment_id)
        except Exception as exc:
            logger.warning("live_local_worker_accepted_failed err=%s", type(exc).__name__)

    threading.Thread(target=_run, daemon=True, name="loksuno-wrk-accepted").start()
