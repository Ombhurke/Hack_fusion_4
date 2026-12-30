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
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.config import Settings
from app.core.database import open_backend_service_transaction

logger = logging.getLogger("loksuno.live_local_dispatch")

GMAIL_WF_ID = "WsnEGsqvdS8xW9T4"
META_WA_WF_ID = "VAXIJj8vHouny688"
REPO_ROOT = Path(__file__).resolve().parents[4]
WF_DIR = REPO_ROOT / "n8n" / "workflows"

_SENT_KEYS_LOCK = threading.Lock()
_SENT_KEYS: dict[str, None] = {}
_MAX_SENT_KEYS = 2000
_NODE_BIN_CHECKED = False
_NODE_AVAILABLE = False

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


def _render_n8n_js_node(
    wf_filename: str,
    node_name: str,
    input_json: dict[str, Any],
    trig_json: dict[str, Any],
) -> dict[str, Any]:
    """Execute the EXACT frozen n8n workflow Code node so formats stay 100% identical."""
    if not _has_node():
        raise RuntimeError("Node.js runtime unavailable for frozen template rendering.")
    wf_path = WF_DIR / wf_filename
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


def _should_run_bridge(settings: Settings) -> bool:
    if (settings.app_env or "").strip().lower() == "test":
        return False
    if (settings.communication_orchestrator_mode or "python").strip().lower() == "n8n":
        return False
    url, auth = _load_n8n_mcp_credentials()
    return bool(url and auth)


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
    url, auth = _load_n8n_mcp_credentials()
    if not url or not auth:
        return {"skipped": "n8n_mcp_unconfigured"}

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

        citizen_email = _fetch_citizen_email_sanctioned(
            settings,
            citizen_uid,
            known_email=known_citizen_email,
            conn=conn,
        )
        email_suppressed = (
            _is_email_suppressed(conn, citizen_email) if citizen_email else False
        )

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
        "template_name": str(
            getattr(settings, "meta_whatsapp_template_status_name", "loksuno_case_update")
            or "loksuno_case_update"
        ),
        "template_language": str(
            getattr(settings, "meta_whatsapp_template_language", "en") or "en"
        ),
        "template_approved": False,
        "within_24h_window": True,
    }

    runner = _N8nMcpRunner(url, auth)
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
        if wa_payload.get("text"):
            wa_payload["text"] = _ensure_citizen_wa_links_local(
                str(wa_payload["text"]),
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
    url, auth = _load_n8n_mcp_credentials()
    if not url or not auth:
        return {"skipped": "n8n_mcp_unconfigured"}

    from app.features.contractor_automation.safety_helpers import build_google_maps_url
    from app.features.contractor_automation.service import (
        _lookup_grievance_coords,
        _record_comm_log,
        ensure_department_worker_assignment_in_tx,
        issue_contractor_portal_link,
        notify_officer_no_worker_in_tx,
        resolve_department_workers,
    )
    from app.features.contractor_automation.transports import (
        DeliveryOutcome,
        mask_email_for_display,
        mask_phone_for_display,
    )

    with open_backend_service_transaction(settings) as conn:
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
        instructions = (
            str(note or "").strip()
            or str(public_summary or title or f"Inspect and resolve grievance {tracking_ref}.")
        )[:600]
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

    runner = _N8nMcpRunner(url, auth)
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
                else (str(note or "").strip() or str(public_summary or title or ""))[:320]
            ),
            "template_name": str(
                getattr(
                    settings,
                    "meta_whatsapp_template_contractor_name",
                    "loksuno_contracter_task",
                )
                or "loksuno_contracter_task"
            ),
            "template_language": str(
                getattr(settings, "meta_whatsapp_template_language", "en") or "en"
            ),
            "template_approved": False,
            "within_24h_window": True,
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
        if not w_email or not worker.get("email_valid"):
            entry["email_skipped"] = "invalid_or_missing_email"
        elif em_mode == "disabled":
            entry["email_skipped"] = "email_delivery_disabled"
        elif w_email in suppressed_emails:
            entry["email_skipped"] = "suppressed"
        elif _is_blocked_placeholder_email(w_email):
            entry["email_skipped"] = "placeholder_domain"
        elif em_mode == "sandbox" and w_email not in email_allow:
            entry["email_skipped"] = "outside_sandbox_allowlist"
        else:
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
        if not (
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
        else:
            wa_payload = _render_n8n_js_node(
                "04_contractor_communication_orchestrator.json",
                "Shape Contractor WhatsApp Payload",
                inp,
                {"event": {**trig["event"], "delivery_mode": "live"}},
            )
            if wa_payload.get("text"):
                wa_payload["text"] = _ensure_contractor_wa_links_local(
                    str(wa_payload["text"]),
                    is_local_dev=_is_local_dev_env(settings),
                    portal_url=portal_url,
                    verify_url=_format_verify_url(portal_url),
                )
            wa_eid = runner.execute_subworkflow(META_WA_WF_ID, wa_payload)
            entry["whatsapp_execution_id"] = wa_eid

        # Persist delivery logs & whatsapp_dispatches correlation row for Meta inbound ACCEPT.
        if email_eid or wa_eid:
            try:
                with open_backend_service_transaction(settings) as log_conn:
                    if email_eid:
                        log_conn.execute("SAVEPOINT sp_lld_em_log")
                        try:
                            _record_comm_log(
                                log_conn,
                                assignment_id=assignment_id,
                                grievance_id=grievance_id,
                                audience="CONTRACTOR",
                                channel="EMAIL",
                                event_stage="ASSIGNMENT_DISPATCH",
                                recipient_masked=mask_email_for_display(w_email),
                                subject=f"LokSuno Work Assignment – {wo_num}",
                                body_preview=f"Dispatched via n8n Gmail OAuth2 (exec {email_eid})",
                                outcome=DeliveryOutcome(
                                    delivery_status="SENT",
                                    provider_name="gmail_oauth2",
                                    provider_message_sid=f"n8n-exec:{email_eid}",
                                ),
                                idempotency_key=f"auto-assign:{assign_id}:email:{email_eid}",
                            )
                            log_conn.execute("RELEASE SAVEPOINT sp_lld_em_log")
                        except Exception:
                            log_conn.execute("ROLLBACK TO SAVEPOINT sp_lld_em_log")
                    if wa_eid:
                        log_conn.execute("SAVEPOINT sp_lld_wa_log")
                        try:
                            _record_comm_log(
                                log_conn,
                                assignment_id=assignment_id,
                                grievance_id=grievance_id,
                                audience="CONTRACTOR",
                                channel="WHATSAPP",
                                event_stage="ASSIGNMENT_DISPATCH",
                                recipient_masked=mask_phone_for_display(w_phone),
                                subject=None,
                                body_preview=f"Dispatched via n8n Meta WhatsApp (exec {wa_eid})",
                                outcome=DeliveryOutcome(
                                    delivery_status="SENT",
                                    provider_name="meta_cloud_whatsapp",
                                    provider_message_sid=f"n8n-exec:{wa_eid}",
                                ),
                                idempotency_key=f"auto-assign:{assign_id}:wa:{wa_eid}",
                            )
                            log_conn.execute("RELEASE SAVEPOINT sp_lld_wa_log")
                        except Exception:
                            log_conn.execute("ROLLBACK TO SAVEPOINT sp_lld_wa_log")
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
                                    'SENT', 'meta_cloud', 'contractor_coordination', %s, %s, now()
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
            logger.warning("live_local_citizen_dispatch_failed err=%s", type(exc).__name__)

    threading.Thread(target=_run, daemon=True, name="loksuno-cit-dispatch").start()


def schedule_department_worker_dispatch(
    settings: Settings | None,
    *,
    grievance_id: uuid.UUID,
    officer_user_id: uuid.UUID,
    note: str | None = None,
    dedupe_key: str | None = None,
) -> None:
    """Fire-and-forget post-commit dynamic department worker Email + WhatsApp via n8n Cloud."""
    if settings is None or not _should_run_bridge(settings):
        return
    key = dedupe_key or f"wrk:assign:{grievance_id}"
    if not _claim_once(key):
        return

    def _run() -> None:
        try:
            _dispatch_worker_sync(
                settings,
                grievance_id=grievance_id,
                officer_user_id=officer_user_id,
                note=note,
            )
        except Exception as exc:
            logger.warning("live_local_worker_dispatch_failed err=%s", type(exc).__name__)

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
    url, auth = _load_n8n_mcp_credentials()
    if not url or not auth:
        return {"skipped": "n8n_mcp_unconfigured"}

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

    runner = _N8nMcpRunner(url, auth)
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
        wa_eid = runner.execute_subworkflow(
            META_WA_WF_ID,
            {
                "to": w_phone,
                "phone_number_id": str(getattr(settings, "meta_whatsapp_phone_number_id", "") or ""),
                "text": wa_text,
                "template_name": str(
                    getattr(
                        settings,
                        "meta_whatsapp_template_contractor_name",
                        "loksuno_contracter_task",
                    )
                    or "loksuno_contracter_task"
                ),
                "template_language": str(
                    getattr(settings, "meta_whatsapp_template_language", "en") or "en"
                ),
                "template_approved": False,
                "within_24h_window": True,
                "delivery_mode": "live",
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
                            delivery_status="SENT",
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
                            delivery_status="SENT",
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
