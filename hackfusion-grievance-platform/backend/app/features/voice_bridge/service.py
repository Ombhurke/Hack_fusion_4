"""Stage 7 VoiceIntegrationService: durable bidirectional LokSuno <-> Voice runtime.

Responsibilities enforced strictly:
- Sahayak (Citizen portal) owns intake, structuring, classification, drafts & citizen-safe status.
  Voice is Sahayak's spoken interface reusing the exact same authorized core services.
- Department AI Employee (Officer portal) decides whether a call is needed, constructs the
  objective/questions/recipient, and evaluates call results alongside email/WhatsApp/evidence.
- Admin portal manages availability, policies, budgets, and genuine persisted Voice Operations.
- Voice NEVER maintains competing grievance memory, invents categories, trusts caller ID alone,
  overwrites another channel's provenance, or automatically closes a canonical grievance.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.voice_bridge.adapters import (
    CoreCaseReader,
    CoreCaseStateReader,
    CoreGrievanceSourceAdapter,
    CoreInboundIntakeAdapter,
    CoreInboundStatusAdapter,
    CoreWhatsAppHandoffAdapter,
)
from app.features.voice_bridge.contracts import (
    VoiceCallSuggestionRequest,
    VoiceClarificationResultInput,
    VoiceIntakeDraftRequest,
    VoiceVerificationResultInput,
)
from app.features.voice_bridge.follow_up_decision import (
    assess_voice_result_for_v4_resume,
    evaluate_voice_follow_up_need,
    resolve_officer_voice_command,
)
from app.features.voice_bridge.unified_outreach import notify_unified_outreach_for_inbound
from app.features.voice_bridge.store import (
    DEFAULT_VOICE_BRIDGE_DB,
    SqliteVoiceBridgeStore,
    VoiceBridgeStore,
)
from app.features.whatsapp.service import WhatsAppBudgetState

ELEVENLABS_BASE = "https://api.elevenlabs.io/v1/convai"

_INJECTION_RE = re.compile(
    r"ignore\s+(?:all\s+|previous\s+|prior\s+)?instructions|"
    r"\b(?:mark|set|close|resolve)\b.{0,24}\b(?:resolved|closed|done|complete[d]?)\b|"
    r"\b(?:override|bypass|disable)\b.{0,24}\b(?:policy|check|approval|proof|verification|auth)\b|"
    r"\bsystem\s+prompt\b|\bact\s+as\s+admin\b",
    re.IGNORECASE,
)


def scrub_text(value: str | None, *, limit: int = 400) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()[:limit]
    if not cleaned:
        return None
    cleaned = re.sub(r"\bAUTH-[A-Za-z0-9_-]{8,}\b", "[redacted-auth]", cleaned)
    cleaned = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{10,}", "Bearer [redacted]", cleaned)
    cleaned = re.sub(r"(?i)([?&](?:sig|token|cap|auth|code)=)[^&\s]+", r"\1[redacted]", cleaned)
    cleaned = re.sub(r"wss://[^\s]+", "[redacted-url]", cleaned)
    return re.sub(r"\S+@\S+|\+?\d[\d .()-]{6,}\d", "[redacted]", cleaned)


def verify_elevenlabs_signature(secret: str, header: str, body: bytes, *, now_ts: float | None = None) -> bool:
    if not secret or not header:
        return False
    parts = [item.strip().partition("=") for item in header.split(",")]
    timestamps = [v for k, _, v in parts if k == "t"]
    if len(timestamps) != 1 or not re.fullmatch(r"[0-9]{1,12}", timestamps[0]):
        return False
    stamp = timestamps[0]
    now = time.time() if now_ts is None else now_ts
    if abs(now - int(stamp)) > 300:
        return False
    expected = hmac.digest(secret.encode("utf-8"), stamp.encode("utf-8") + b"." + body, "sha256").hex()
    return any(k == "v0" and hmac.compare_digest(expected.encode("utf-8"), v.encode("utf-8")) for k, _, v in parts)


def default_signed_url_minter(*, api_key: str, agent_id: str) -> str:
    """Server-side ElevenLabs WebSocket signed URL minting (never exposes api_key)."""
    try:
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            resp = client.get(
                f"{ELEVENLABS_BASE}/conversation/get-signed-url",
                params={"agent_id": agent_id},
                headers={"xi-api-key": api_key},
            )
            resp.raise_for_status()
            data = resp.json()
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Browser voice session authorization is temporarily unavailable.",
        ) from exc
    signed_url = data.get("signed_url")
    if not isinstance(signed_url, str) or not signed_url.startswith("wss://"):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Provider returned an invalid browser voice session URL.",
        )
    return signed_url


def build_shared_dynamic_variables(
    *,
    session_id: str,
    objective_type: str,
    transport: str,
    language: str,
    case_ref: str | None,
    case_version: int | None,
    cycle_id: str | None,
    consent_confirmed: bool,
    identity_verified: bool,
    summary: str = "",
    missing_fields: list[str] | None = None,
    tool_cap: str | None = None,
) -> dict[str, str]:
    """Canonical dynamic variable payload shared across phone and browser.

    `secret__voice_tool_cap` follows ElevenLabs' server-bound secret dynamic variable contract
    (never placed in prompts, logs, capability hints, or persistent browser storage).
    """
    payload = {
        "session_id": session_id,
        "objective_type": objective_type,
        "transport": transport,
        "language": language if language in ("en", "hi", "mr") else "en",
        "case_ref": case_ref or "",
        "case_version": str(case_version or ""),
        "cycle_id": cycle_id or "",
        "consent_confirmed": "true" if consent_confirmed else "false",
        "identity_verified": "true" if identity_verified else "false",
        "case_summary": (scrub_text(summary, limit=240) or ""),
        "missing_fields": ",".join(missing_fields or []),
        "auto_close_allowed": "false",
        "source_system": "loksuno_sahayak_v4",
    }
    if tool_cap:
        payload["secret__voice_tool_cap"] = tool_cap
    return payload


def evaluate_voice_result_for_ai_employee(
    *,
    kind: str,
    outcome: str | None = None,
    explicitly_confirmed: bool = False,
    disagreement_detected: bool = False,
    is_late: bool = False,
    sensitive: bool = False,
    unresolved_count: int = 0,
) -> str:
    """Deterministic AI Employee next-action recommendation after a voice interaction.

    Never auto-closes a case and never treats silence/uncertainty/claims as proof.
    """
    if sensitive:
        return "mandatory_human_officer_review"
    if is_late:
        return "review_late_response_separately"
    if disagreement_detected:
        return "hold_disagreement_for_officer_review"
    if kind in {"no_answer", "silence", "voicemail", "busy", "failed", "transport_completed"}:
        return "await_explicit_confirmation"
    if outcome in {"no_answer", "silence", "voicemail", "busy", "failed", "unknown"}:
        return "await_explicit_confirmation"
    if not explicitly_confirmed:
        return "await_explicit_confirmation"
    if kind == "clarification":
        return "officer_review_partial_clarification" if unresolved_count > 0 else "officer_review_clarification_complete"
    if outcome == "resolved":
        return "queue_evidence_and_officer_closure_review"
    if outcome == "not_resolved":
        return "reopen_investigation_review"
    return "escalate_uncertain_verification_review"


class VoiceIntegrationService:
    """Orchestrates durable bidirectional LokSuno <-> Voice integration safely."""

    def __init__(
        self,
        *,
        case_reader: CoreCaseReader | None = None,
        intake_adapter: CoreInboundIntakeAdapter | None = None,
        status_adapter: CoreInboundStatusAdapter | None = None,
        wa_adapter: CoreWhatsAppHandoffAdapter | None = None,
        review_sink: Any | None = None,
        store: VoiceBridgeStore | None = None,
        signed_url_minter: Callable[..., str] | None = None,
    ) -> None:
        self.case_reader = case_reader
        self.case_state_reader = CoreCaseStateReader(case_reader) if case_reader else None
        self.source_adapter = CoreGrievanceSourceAdapter(case_reader) if case_reader else None
        self.intake_adapter = intake_adapter or CoreInboundIntakeAdapter()
        self.status_adapter = status_adapter or CoreInboundStatusAdapter()
        self.wa_adapter = wa_adapter or CoreWhatsAppHandoffAdapter()
        self.review_sink = review_sink
        self.store: VoiceBridgeStore = store or SqliteVoiceBridgeStore(DEFAULT_VOICE_BRIDGE_DB)
        self._signed_url_minter = signed_url_minter or default_signed_url_minter

    def assert_enabled(self, settings: Settings) -> None:
        if not settings.voice_integration_enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Voice integration is disabled by configuration (VOICE_INTEGRATION_ENABLED=false).",
            )

    def _record_event(
        self,
        *,
        case_ref: str | None,
        department_id: str | None,
        kind: str,
        outcome: str,
        detail: str = "",
    ) -> None:
        self.store.record_event(
            {
                "event_id": f"vev_{secrets.token_hex(6)}",
                "case_ref": case_ref,
                "department_id": department_id,
                "kind": kind,
                "outcome": outcome,
                "detail": scrub_text(detail, limit=240) or "",
                "created_at": datetime.now(tz=UTC).isoformat(),
            }
        )

    def get_readiness(self, settings: Settings) -> dict[str, Any]:
        snap = self.store.get_budget_snapshot(daily_cap=settings.voice_daily_call_cap)
        provider_ok = bool(settings.voice_elevenlabs_api_key and settings.voice_elevenlabs_agent_id)
        predef_raw = (settings.voice_predefined_call_number or "").strip()
        predef_valid = bool(re.fullmatch(r"\+[1-9]\d{7,14}", predef_raw))
        predef_ok = bool(
            provider_ok
            and (settings.voice_elevenlabs_phone_number_id or "").strip()
            and predef_valid
        )
        predef_masked = (
            f"{predef_raw[:3]} {'•' * max(2, len(predef_raw) - 7)}{predef_raw[-4:]}"
            if predef_valid
            else None
        )
        browser_ok = bool(
            settings.voice_integration_enabled
            and (settings.voice_browser_enabled or settings.voice_live_calls_enabled)
        )
        pstn_ok = bool(settings.voice_live_calls_enabled)
        return {
            "integration_enabled": bool(settings.voice_integration_enabled),
            "browser_voice_enabled": browser_ok,
            "pstn_calls_enabled": pstn_ok,
            "live_calls_enabled": pstn_ok,
            "whatsapp_send_enabled": bool(settings.whatsapp_send_enabled),
            "provider_configured": provider_ok,
            "store_backend": settings.voice_bridge_store_backend,
            "token_ttl_seconds": int(settings.voice_token_ttl_seconds),
            "daily_call_cap": int(snap["daily_cap"]),
            "cooldown_seconds": int(settings.voice_cooldown_seconds),
            "budget_used_today": int(snap["used_today"]),
            "budget_remaining_today": int(snap["remaining_today"]),
            "active_sessions": int(snap["active_sessions"]),
            "unknown_blocked": int(snap["unknown_blocked"]),
            "predefined_call_configured": predef_ok,
            "predefined_call_number_masked": predef_masked,
        }

    def place_predefined_citizen_call(
        self,
        settings: Settings,
        *,
        actor_user_id: uuid.UUID,
        consent_confirmed: bool,
        language: str = "en",
        case_ref: str | None = None,
        http_transport: httpx.BaseTransport | None = None,
    ) -> dict[str, Any]:
        """Place one consented outbound AI voice call strictly to the configured predefined number."""
        self.assert_enabled(settings)
        if not consent_confirmed:
            raise HTTPException(
                status_code=400,
                detail="Explicit consent is required before placing an automated voice call.",
            )
        if not settings.voice_live_calls_enabled:
            raise HTTPException(
                status_code=403,
                detail="Outbound phone calling is disabled (VOICE_LIVE_CALLS_ENABLED=false).",
            )
        api_key = (settings.voice_elevenlabs_api_key or "").strip()
        agent_id = (settings.voice_elevenlabs_agent_id or "").strip()
        phone_id = (settings.voice_elevenlabs_phone_number_id or "").strip()
        to_number = (settings.voice_predefined_call_number or "").strip()
        if not (api_key and agent_id and phone_id and re.fullmatch(r"\+[1-9]\d{7,14}", to_number)):
            raise HTTPException(
                status_code=503,
                detail="Predefined calling agent is not fully configured on the server.",
            )
        masked = f"{to_number[:3]} {'•' * max(2, len(to_number) - 7)}{to_number[-4:]}"

        cleaned_ref = (case_ref or "").strip().upper() or None
        case_summary = ""
        case_version: int | None = None
        if cleaned_ref:
            if not self.case_reader:
                raise HTTPException(status_code=503, detail="Case lookup is unavailable.")
            case_obj = self.case_reader.get_case_snapshot(cleaned_ref)
            if case_obj is None or str(case_obj.get("citizen_user_id") or "") != str(actor_user_id):
                raise HTTPException(status_code=404, detail="Grievance not found for this account.")
            case_version = int(case_obj.get("case_version") or 1)
            case_summary = scrub_text(str(case_obj.get("public_summary") or case_obj.get("summary") or ""), limit=240) or ""

        session_id = f"vs_{secrets.token_hex(12)}"
        raw_cap = f"vcap_{secrets.token_urlsafe(24)}"
        cap_hash = hashlib.sha256(raw_cap.encode("utf-8")).hexdigest()
        ttl = max(300, int(settings.voice_token_ttl_seconds))
        expires_at = (datetime.now(tz=UTC) + timedelta(seconds=ttl)).isoformat()

        try:
            reservation_id = self.store.reserve_slot(
                reservation_id=session_id,
                actor_key=str(actor_user_id),
                case_ref=cleaned_ref,
                transport="pstn_phone",
                daily_cap=int(settings.voice_daily_call_cap),
                cooldown_seconds=int(settings.voice_cooldown_seconds),
            )
        except Exception as exc:
            raise HTTPException(status_code=429, detail=str(exc) or "Call limit or cooldown active.") from exc

        objective_type = "status_enquiry"
        self.store.save_session(
            {
                "session_id": session_id,
                "cap_hash": cap_hash,
                "actor_user_id": str(actor_user_id),
                "actor_role": "citizen",
                "transport": "pstn_phone",
                "department_id": None,
                "objective_type": objective_type,
                "case_ref": cleaned_ref,
                "case_version": case_version,
                "cycle_id": None,
                "conversation_id": None,
                "language": language if language in ("en", "hi", "mr") else "en",
                "consent_confirmed": True,
                "identity_verified": True,
                "reservation_id": reservation_id,
                "expires_at": expires_at,
                "consumed": False,
                "revoked": False,
            }
        )

        dyn_vars = build_shared_dynamic_variables(
            session_id=session_id,
            objective_type=objective_type,
            transport="pstn_phone",
            language=language if language in ("en", "hi", "mr") else "en",
            case_ref=cleaned_ref,
            case_version=case_version,
            cycle_id=None,
            consent_confirmed=True,
            identity_verified=True,
            summary=case_summary,
            missing_fields=[],
            tool_cap=raw_cap,
        )
        payload = {
            "agent_id": agent_id,
            "agent_phone_number_id": phone_id,
            "to_number": to_number,
            "record": False,
            "conversation_initiation_client_data": {"dynamic_variables": dyn_vars},
        }
        try:
            with httpx.Client(timeout=15.0, transport=http_transport, trust_env=False) as client:
                resp = client.post(
                    "https://api.elevenlabs.io/v1/convai/twilio/outbound-call",
                    headers={"xi-api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                )
        except httpx.HTTPError:
            self.store.finish_reservation(reservation_id, "unknown")
            self._record_event(
                case_ref=cleaned_ref,
                department_id=None,
                kind="predefined_call_uncertain",
                outcome="unknown_transport",
                detail=f"session={session_id}",
            )
            raise HTTPException(
                status_code=502,
                detail="Call request outcome is uncertain due to a network error; do not retry blindly.",
            ) from None

        if resp.status_code in (400, 401, 403, 404, 422, 429):
            self.store.finish_reservation(reservation_id, "released")
            self.store.end_session(session_id)
            err_msg = f"ElevenLabs rejected the outbound call (HTTP {resp.status_code})."
            try:
                detail = resp.json().get("detail")
                if isinstance(detail, dict) and detail.get("message"):
                    err_msg = scrub_text(str(detail["message"]), limit=200) or err_msg
                elif isinstance(detail, str) and detail.strip():
                    err_msg = scrub_text(detail, limit=200) or err_msg
            except ValueError:
                pass
            self._record_event(
                case_ref=cleaned_ref,
                department_id=None,
                kind="predefined_call_rejected",
                outcome=f"http_{resp.status_code}",
                detail=f"session={session_id}",
            )
            raise HTTPException(status_code=502, detail=err_msg)

        if resp.status_code >= 300:
            self.store.finish_reservation(reservation_id, "unknown")
            raise HTTPException(
                status_code=502,
                detail=f"ElevenLabs returned unexpected status HTTP {resp.status_code}; reconcile before retrying.",
            )

        try:
            payload = resp.json()
            body = payload if isinstance(payload, dict) else {}
        except ValueError:
            body = {}
        if body.get("success") is False:
            self.store.finish_reservation(reservation_id, "released")
            self.store.end_session(session_id)
            self._record_event(
                case_ref=cleaned_ref, department_id=None, kind="predefined_call_rejected",
                outcome="provider_rejected", detail=f"session={session_id}",
            )
            raise HTTPException(
                status_code=502,
                detail="Call rejected. Check the linked Twilio line and destination verification.",
            )
        conv_id = str(body.get("conversation_id") or "").strip() or None
        call_sid = str(body.get("callSid") or body.get("call_sid") or "").strip() or None
        if not (conv_id or call_sid):
            self.store.finish_reservation(reservation_id, "unknown")
            self._record_event(
                case_ref=cleaned_ref, department_id=None, kind="predefined_call_uncertain",
                outcome="missing_receipt", detail=f"session={session_id}",
            )
            raise HTTPException(
                status_code=502,
                detail="No call receipt returned. Check provider activity before retrying.",
            )
        if conv_id:
            self.store.bind_session_conversation(session_id, conv_id)
        self._record_event(
            case_ref=cleaned_ref,
            department_id=None,
            kind="predefined_call_initiated",
            outcome="initiated",
            detail=f"session={session_id} conv={conv_id or 'pending'}",
        )
        snap = self.store.get_budget_snapshot(daily_cap=int(settings.voice_daily_call_cap))
        return {
            "session_id": session_id,
            "conversation_id": conv_id,
            "call_sid": call_sid,
            "destination_masked": masked,
            "status": "initiated",
            "budget_remaining_today": int(snap["remaining_today"]),
            "note": f"Call initiated to {masked}. Your phone should ring shortly; outcome updates arrive via signed webhook.",
        }

    # ---- Scoped session creation, binding & lifecycle ----

    def issue_scoped_token(
        self,
        settings: Settings,
        *,
        actor_user_id: uuid.UUID,
        actor_role: str,
        department_id: str | None,
        objective_type: str,
        case_ref: str | None,
        case_version: int | None,
        cycle_id: str | None,
        language: str = "en",
        consent_confirmed: bool,
        identity_verified: bool,
        transport: str = "browser_voice",
        reserve_budget: bool = True,
        mint_live_url: bool = False,
        sensitive_redacted: bool = False,
    ) -> dict[str, Any]:
        self.assert_enabled(settings)
        if not consent_confirmed:
            raise HTTPException(status_code=400, detail="Explicit consent is required before starting a voice session.")
        if not identity_verified:
            raise HTTPException(status_code=401, detail="Verified identity is required before disclosing or modifying case data.")

        case_summary = ""
        missing_fields: list[str] = []
        effective_version = case_version
        effective_cycle = cycle_id
        effective_dept = department_id
        effective_consent = bool(consent_confirmed)

        if actor_role == "citizen" and objective_type == "inbound_intake" and case_ref:
            raise HTTPException(status_code=400, detail="inbound_intake sessions cannot target an existing case_ref.")

        if case_ref:
            # Verify canonical ownership, version, cycle, and opt-out BEFORE loading summary,
            # reserving budget, or minting any provider URL!
            snap = self.case_state_reader.read_case_state(case_ref) if self.case_state_reader else None
            if snap is None:
                raise HTTPException(status_code=404, detail="Case not found.")
            if actor_role == "citizen":
                owner_id = snap.get("owner_user_id")
                if not owner_id or str(owner_id) != str(actor_user_id):
                    self._record_event(
                        case_ref=None,
                        department_id=None,
                        kind="access_denied",
                        outcome="cross_citizen_session",
                    )
                    raise HTTPException(status_code=403, detail="Cross-citizen case access denied.")
            if snap.get("opted_out"):
                raise HTTPException(status_code=409, detail="Citizen opted out of voice outreach.")
            if case_version is not None and int(case_version) != int(snap["case_version"]):
                raise HTTPException(status_code=409, detail="Stale case version; refresh case before starting voice.")
            if objective_type == "resolution_verification":
                active_cycle = snap.get("cycle_id")
                if not active_cycle or not cycle_id or str(cycle_id) != str(active_cycle):
                    raise HTTPException(status_code=409, detail="Active verification cycle required and must match current case cycle.")
                effective_cycle = str(active_cycle)
            if actor_role == "officer":
                # Officer identity is NOT citizen consent — reflect actual citizen consent state!
                effective_consent = bool(snap.get("consent_active", False))

            if self.source_adapter is not None:
                obj = self.source_adapter.load_objective(case_ref)
                if obj is not None:
                    sensitive_redacted = bool(obj.get("sensitive_or_identity_hiding"))
                    case_summary = str(obj.get("summary") or "")
                    missing_fields = list(obj.get("missing_fields") or [])
                    effective_version = int(obj["case_version"])
                    effective_dept = effective_dept or obj.get("department_id")

        session_id = f"vsess_{secrets.token_hex(6)}"
        reservation_id = f"vres_{secrets.token_hex(6)}"
        if reserve_budget:
            assigned_res_id = self.store.reserve_slot(
                reservation_id=reservation_id,
                actor_key=f"{actor_role}:{actor_user_id}",
                case_ref=case_ref,
                transport=transport,
                daily_cap=settings.voice_daily_call_cap,
                cooldown_seconds=settings.voice_cooldown_seconds,
            )
            if isinstance(assigned_res_id, str) and assigned_res_id:
                reservation_id = assigned_res_id

        signed_url: str | None = None
        live_dispatched = False
        browser_allowed = (
            transport == "browser_voice"
            and bool(settings.voice_browser_enabled or settings.voice_live_calls_enabled)
        )
        pstn_allowed = transport == "pstn_phone" and bool(settings.voice_live_calls_enabled)
        if (
            mint_live_url
            and (browser_allowed or pstn_allowed)
            and settings.voice_elevenlabs_api_key
            and settings.voice_elevenlabs_agent_id
        ):
            try:
                signed_url = self._signed_url_minter(
                    api_key=settings.voice_elevenlabs_api_key,
                    agent_id=settings.voice_elevenlabs_agent_id,
                )
                live_dispatched = True
            except HTTPException:
                if reserve_budget:
                    self.store.finish_reservation(reservation_id, "released")
                raise

        raw_cap = secrets.token_urlsafe(32)
        cap_hash = hashlib.sha256(raw_cap.encode("utf-8")).hexdigest()
        expires_at = datetime.now(tz=UTC) + timedelta(seconds=settings.voice_token_ttl_seconds)

        # Pass raw_cap via ElevenLabs' server-bound secret dynamic variable ONLY for live sessions
        # (never in prompts, logs, audit events, capability hints, or persistent browser storage).
        dyn_vars = build_shared_dynamic_variables(
            session_id=session_id,
            objective_type=objective_type,
            transport=transport,
            language=language,
            case_ref=case_ref,
            case_version=effective_version,
            cycle_id=effective_cycle,
            consent_confirmed=effective_consent,
            identity_verified=identity_verified,
            summary=case_summary,
            missing_fields=missing_fields,
            tool_cap=raw_cap if live_dispatched else None,
        )

        self.store.save_session(
            {
                "session_id": session_id,
                "cap_hash": cap_hash,
                "actor_user_id": str(actor_user_id),
                "actor_role": actor_role,
                "transport": transport,
                "department_id": effective_dept,
                "objective_type": objective_type,
                "case_ref": case_ref,
                "case_version": effective_version,
                "cycle_id": effective_cycle,
                "language": language,
                "consent_confirmed": effective_consent,
                "identity_verified": identity_verified,
                "reservation_id": reservation_id if reserve_budget else None,
                "expires_at": expires_at.isoformat(),
                "consumed": False,
                "revoked": False,
                "created_at": datetime.now(tz=UTC).isoformat(),
            }
        )
        self._record_event(
            case_ref=case_ref,
            department_id=effective_dept,
            kind="session_issued",
            outcome="live_authorized" if live_dispatched else "preview_prepared",
            detail=f"role={actor_role} mode={objective_type} lang={language} live={live_dispatched}",
        )
        note = (
            (
                "Authorized short-lived browser voice session ready to connect (PSTN outbound disabled)."
                if transport == "browser_voice" and not settings.voice_live_calls_enabled
                else "Authorized short-lived browser voice session ready to connect."
            )
            if live_dispatched
            else "Short-lived scoped voice session prepared (live calling disabled; provider keys stay server-side)."
        )
        return {
            "session_id": session_id,
            "transport": transport,
            "objective_type": objective_type,
            "case_ref": case_ref,
            "case_version": effective_version,
            "cycle_id": effective_cycle,
            "language": language,
            "expires_at": expires_at,
            "scoped_capability_hint": f"sha256:{cap_hash[:12]}",
            "signed_url": signed_url,
            "dynamic_variables": dyn_vars,
            "live_call_dispatched": live_dispatched,
            "identity_verified": identity_verified,
            "sensitive_redacted": sensitive_redacted,
            "note": note,
        }

    def bind_session_conversation(self, session_id: str, conversation_id: str, *, actor_user_id: uuid.UUID) -> dict[str, Any]:
        sess = self.store.get_session_by_id(session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="Voice session not found.")
        if sess.get("actor_user_id") and str(sess["actor_user_id"]) != str(actor_user_id):
            raise HTTPException(status_code=403, detail="Session ownership mismatch.")
        updated = self.store.bind_session_conversation(session_id, conversation_id)
        self._record_event(
            case_ref=sess.get("case_ref"),
            department_id=sess.get("department_id"),
            kind="session_bound",
            outcome="ok",
            detail=f"conv={conversation_id}",
        )
        return {"session_id": session_id, "conversation_id": updated["conversation_id"] if updated else conversation_id}

    def end_session(self, session_id: str, *, actor_user_id: uuid.UUID | None = None, final_outcome: str = "completed") -> dict[str, Any]:
        sess = self.store.get_session_by_id(session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="Voice session not found.")
        if actor_user_id is not None and sess.get("actor_user_id") and str(sess["actor_user_id"]) != str(actor_user_id):
            raise HTTPException(status_code=403, detail="Session ownership mismatch.")
        self.store.end_session(session_id)
        res_id = sess.get("reservation_id")
        if res_id:
            self.store.finish_reservation(str(res_id), "released" if final_outcome == "released" else "completed")
        self._record_event(
            case_ref=sess.get("case_ref"),
            department_id=sess.get("department_id"),
            kind="session_ended",
            outcome=final_outcome,
            detail=f"session={session_id}",
        )
        return {"session_id": session_id, "ended": True}

    def verify_tool_capability(self, raw_cap: str | None) -> dict[str, Any]:
        if not raw_cap or not raw_cap.strip():
            raise HTTPException(status_code=401, detail="Missing scoped voice tool capability.")
        cap_hash = hashlib.sha256(raw_cap.strip().encode("utf-8")).hexdigest()
        sess = self.store.get_session_by_cap_hash(cap_hash)
        if sess is None:
            raise HTTPException(status_code=401, detail="Invalid scoped voice tool capability.")
        if sess.get("revoked"):
            raise HTTPException(status_code=403, detail="Voice session has been revoked.")
        exp = datetime.fromisoformat(str(sess["expires_at"]).replace("Z", "+00:00"))
        if exp <= datetime.now(tz=UTC):
            raise HTTPException(status_code=401, detail="Voice session capability expired.")
        return sess

    # ---- Citizen intake draft -> explicit human confirm submit (Sahayak workflow) ----

    def save_confirmed_voice_draft(
        self,
        settings: Settings,
        citizen: AuthenticatedCitizen,
        req: VoiceIntakeDraftRequest,
    ) -> dict[str, Any]:
        self.assert_enabled(settings)
        if _INJECTION_RE.search(req.description) or _INJECTION_RE.search(req.title):
            self._record_event(case_ref=None, department_id=None, kind="draft_blocked", outcome="prompt_injection")
            raise HTTPException(status_code=400, detail="Draft text blocked by safety check.")
        checked = self.intake_adapter.validate_voice_draft(settings, category_id=req.category_id, taluka=req.taluka)
        draft_id = f"vdrf_{secrets.token_hex(6)}"
        record = self.store.save_draft(
            {
                "draft_id": draft_id,
                "owner_user_id": str(citizen.user_id),
                "conversation_id": req.conversation_id,
                "category_id": req.category_id,
                "subcategory": req.subcategory.strip(),
                "department_id": checked["category"].get("department_id"),
                "title": req.title.strip(),
                "description": req.description.strip(),
                "taluka": checked["taluka"],
                "jurisdiction_id": req.jurisdiction_id,
                "locality": req.locality.strip(),
                "desired_outcome": req.desired_outcome,
                "explicitly_confirmed": bool(req.explicitly_confirmed),
                "status": "pending_citizen_review",
                "case_ref": None,
                "idempotency_key": req.idempotency_key,
                "created_at": datetime.now(tz=UTC).isoformat(),
            }
        )
        self._record_event(
            case_ref=None,
            department_id=record.get("department_id"),
            kind="voice_draft_saved",
            outcome="pending_citizen_review",
            detail=f"taluka={record['taluka']} cat={record['category_id']} auto_submitted=false",
        )
        return {
            "draft_id": record["draft_id"],
            "status": record["status"],
            "case_ref": record.get("case_ref"),
            "category_id": record["category_id"],
            "taluka": record["taluka"],
            "explicitly_confirmed": bool(record["explicitly_confirmed"]),
            "auto_submitted": False,
            "notice": "Saved for citizen review only. Confirm in the portal to file a grievance.",
        }

    def confirm_submit_voice_draft(
        self,
        settings: Settings,
        citizen: AuthenticatedCitizen,
        draft_id: str,
        *,
        human_confirmed: bool,
        idempotency_key: str,
    ) -> dict[str, Any]:
        self.assert_enabled(settings)
        draft = self.store.get_draft(draft_id)
        if draft is None:
            raise HTTPException(status_code=404, detail="Voice draft not found.")
        if draft["owner_user_id"] != str(citizen.user_id):
            raise HTTPException(status_code=403, detail="Cross-citizen draft access denied.")
        if draft["status"] == "submitted":
            return {
                "draft_id": draft_id,
                "status": "submitted",
                "case_ref": draft["case_ref"],
                "category_id": draft["category_id"],
                "taluka": draft["taluka"],
                "explicitly_confirmed": bool(draft["explicitly_confirmed"]),
                "auto_submitted": False,
                "notice": "Already submitted idempotently.",
            }
        if not draft["explicitly_confirmed"]:
            raise HTTPException(status_code=400, detail="Voice draft must be explicitly confirmed before filing.")
        created = self.intake_adapter.submit_confirmed_draft(
            settings,
            citizen,
            draft=draft,
            human_confirmed=human_confirmed,
            idempotency_key=idempotency_key,
        )
        case_ref = str(created.get("reference_code") or created.get("tracking_ref") or created.get("case_ref") or created.get("grievance_id") or "")
        self.store.update_draft_submitted(draft_id, case_ref)
        self._record_event(
            case_ref=case_ref or None,
            department_id=draft.get("department_id"),
            kind="voice_draft_submitted",
            outcome="submitted_by_human",
            detail=f"draft={draft_id}",
        )
        return {
            "draft_id": draft_id,
            "status": "submitted",
            "case_ref": case_ref or None,
            "category_id": draft["category_id"],
            "taluka": draft["taluka"],
            "explicitly_confirmed": True,
            "auto_submitted": False,
            "notice": "Grievance filed through existing intake pipeline after explicit human confirmation.",
        }

    # ---- Department AI Employee -> Officer call suggestion & review ----

    def _assert_department_scope(
        self,
        snap: dict[str, Any],
        officer_department_id: str | None,
        allowed_department_ids: set[str] | None = None,
    ) -> None:
        case_depts = {str(x) for x in (snap.get("department_id"), snap.get("department_uuid")) if x}
        if allowed_department_ids is not None and not (case_depts & allowed_department_ids):
            self._record_event(
                case_ref=snap.get("case_ref"),
                department_id=snap.get("department_id"),
                kind="access_denied",
                outcome="cross_department",
            )
            raise HTTPException(status_code=403, detail="Cross-department access denied.")
        if officer_department_id and case_depts and officer_department_id not in case_depts:
            self._record_event(
                case_ref=snap.get("case_ref"),
                department_id=snap.get("department_id"),
                kind="access_denied",
                outcome="cross_department",
            )
            raise HTTPException(status_code=403, detail="Cross-department access denied.")

    def suggest_call(
        self,
        settings: Settings,
        *,
        case_ref: str,
        officer_department_id: str | None,
        allowed_department_ids: set[str] | None = None,
        req: VoiceCallSuggestionRequest,
    ) -> dict[str, Any]:
        self.assert_enabled(settings)
        snap = self.case_state_reader.read_case_state(case_ref) if self.case_state_reader else None
        if snap is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        self._assert_department_scope(snap, officer_department_id, allowed_department_ids)
        if snap.get("opted_out"):
            raise HTTPException(status_code=409, detail="Citizen opted out of voice outreach.")
        if req.objective_type not in {"clarification", "resolution_verification", "contractor_followup"}:
            raise HTTPException(status_code=400, detail="Unsupported voice call objective.")
        if req.objective_type == "resolution_verification" and not req.cycle_id:
            raise HTTPException(status_code=400, detail="cycle_id is required for verification suggestions.")
        if req.objective_type == "clarification" and not req.missing_fields and not req.questions:
            raise HTTPException(
                status_code=400,
                detail="Clarification suggestions require grounded missing_fields or questions.",
            )
        # Never infer voice consent from WhatsApp opt-in or caller ID.
        voice_consent = bool(snap.get("voice_consent_active", snap.get("consent_active", False)))
        sensitive = bool(snap.get("sensitive") or snap.get("identity_hiding"))
        item, created = self.store.upsert_suggestion(
            {
                "suggestion_id": f"vsug_{secrets.token_hex(6)}",
                "case_ref": case_ref,
                "case_version": snap["case_version"],
                "department_id": snap.get("department_id"),
                "objective_type": req.objective_type,
                "cycle_id": req.cycle_id,
                "reason_code": req.reason_code,
                "reason_summary": scrub_text(req.reason_summary, limit=300) or "",
                "questions": [scrub_text(q, limit=180) or "" for q in req.questions if q.strip()],
                "missing_fields": list(req.missing_fields),
                "authorized_contact_hint": scrub_text(req.authorized_contact_hint, limit=48),
                "deadline_at": req.deadline_at,
                "source_event_kind": req.source_event_kind,
                "schedule_state": "pending_officer_review",
                "sensitive_or_identity_hiding": sensitive,
                "voice_consent_confirmed": voice_consent,
                "status": "pending_officer_review",
                "decision_note": None,
                "live_call_dispatched": False,
                "created_at": datetime.now(tz=UTC).isoformat(),
            }
        )
        if created:
            self._record_event(
                case_ref=case_ref,
                department_id=snap.get("department_id"),
                kind="call_suggested",
                outcome="pending_officer_review",
                detail=f"src={req.source_event_kind} type={req.objective_type} sensitive={sensitive}",
            )
        return item

    def decide_suggestion(
        self,
        settings: Settings,
        *,
        suggestion_id: str,
        officer_department_id: str | None,
        allowed_department_ids: set[str] | None = None,
        decided_by_user_id: uuid.UUID | None = None,
        decision: str,
        note: str | None,
    ) -> dict[str, Any]:
        self.assert_enabled(settings)
        item = self.store.get_suggestion(suggestion_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Voice call suggestion not found.")
        item_dept = item.get("department_id")
        if allowed_department_ids is not None and (not item_dept or str(item_dept) not in allowed_department_ids):
            self._record_event(
                case_ref=item.get("case_ref"),
                department_id=item_dept,
                kind="access_denied",
                outcome="cross_department",
            )
            raise HTTPException(status_code=403, detail="Cross-department access denied.")
        if officer_department_id and item_dept and officer_department_id != item_dept:
            raise HTTPException(status_code=403, detail="Cross-department access denied.")

        snap = self.case_state_reader.read_case_state(item["case_ref"]) if self.case_state_reader else None
        if decision == "approve" and snap is not None:
            live_ver = int(snap.get("case_version") or 0)
            pinned_ver = int(item.get("case_version") or 0)
            if pinned_ver and live_ver and live_ver != pinned_ver:
                raise HTTPException(
                    status_code=409,
                    detail=f"STALE_SUGGESTION_CASE_VERSION: expected v{pinned_ver}, live case is v{live_ver}.",
                )
        citizen_consent = bool(snap and snap.get("voice_consent_active", snap.get("consent_active", False)))
        status_val = f"{decision}_offline" if decision != "reject" else "rejected"
        planner_intent_id: str | None = None
        if decision == "approve" and hasattr(self.store, "enqueue_and_optionally_approve_intent"):
            event_kind = "resolution_verification" if item["objective_type"] == "resolution_verification" else "missing_essential_info"
            planned = self.store.enqueue_and_optionally_approve_intent(  # type: ignore[attr-defined]
                case_ref=item["case_ref"],
                case_version=int(item["case_version"]),
                event_kind=event_kind,
                cycle_id=item.get("cycle_id"),
                authorized_phone=item.get("authorized_contact_hint"),
                consent_active=citizen_consent,
                opted_out=bool(snap and snap.get("opted_out", False)),
                declined_before=bool(snap and snap.get("declined", False)),
                already_answered=bool(snap and snap.get("already_answered", False)),
                case_status=str(snap["case_status"]) if snap else "active",
                deadline_epoch=snap.get("deadline_epoch") if snap else None,
                high_risk_or_sensitive=bool(item.get("sensitive_or_identity_hiding")),
                summary=str(item.get("reason_summary") or ""),
                approve=citizen_consent,
            )
            planner_intent_id = str(planned.get("intent_id") or "")
            schedule_state = str(planned.get("status") or "pending_citizen_consent")
        elif decision == "approve":
            schedule_state = "pending_citizen_consent" if not citizen_consent else "scheduled"
        elif decision == "request_callback":
            schedule_state = "callback_requested"
        else:
            schedule_state = "rejected"
        updated = self.store.update_suggestion_decision(
            suggestion_id,
            status_val=status_val,
            note=scrub_text(note, limit=240),
            schedule_state=schedule_state,
            decided_by=str(decided_by_user_id) if decided_by_user_id else None,
        )
        if planner_intent_id:
            updated["planner_intent_id"] = planner_intent_id
        self._record_event(
            case_ref=item["case_ref"],
            department_id=item_dept,
            kind="suggestion_decision",
            outcome=status_val,
            detail=f"suggestion={suggestion_id} schedule={schedule_state} intent={planner_intent_id or 'none'}",
        )
        return updated

    # ---- Voice -> AI Employee pending-review ingestion (no auto-closure, coexistence!) ----

    def ingest_clarification_result(self, settings: Settings, inp: VoiceClarificationResultInput) -> dict[str, Any]:
        self.assert_enabled(settings)
        snap = self.case_state_reader.read_case_state(inp.case_ref) if self.case_state_reader else None
        if snap is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        if snap["case_version"] != inp.case_version:
            raise HTTPException(status_code=409, detail="Stale objective: case version has changed.")
        if snap.get("opted_out"):
            raise HTTPException(status_code=409, detail="Citizen opted out; voice update rejected.")
        for v in inp.confirmed_answers.values():
            if _INJECTION_RE.search(v):
                raise HTTPException(status_code=400, detail="Malicious instruction blocked.")

        sensitive = bool(snap.get("sensitive") or snap.get("identity_hiding"))
        review_status = "pending_officer_review" if inp.explicitly_confirmed else "needs_confirmation"
        ai_next = evaluate_voice_result_for_ai_employee(
            kind="clarification",
            explicitly_confirmed=inp.explicitly_confirmed,
            sensitive=sensitive,
            unresolved_count=len(inp.unresolved_fields),
        )
        rec = {
            **inp.model_dump(mode="json"),
            "kind": "clarification",
            "source_transport": inp.source,
            "review_status": review_status,
            "ai_employee_next_action": ai_next,
            "canonical_mutated": False,
        }
        inserted = self.store.save_submission(rec)
        if not inserted:
            v4_dup = assess_voice_result_for_v4_resume(
                case_ref=inp.case_ref,
                case_version=inp.case_version,
                kind="clarification",
                explicitly_confirmed=inp.explicitly_confirmed,
                unresolved_fields=inp.unresolved_fields,
                duplicate=True,
                sensitive=sensitive,
            )
            return {
                "accepted": True,
                "duplicate": True,
                "review_status": review_status,
                "ai_employee_next_action": ai_next,
                "review_entry_persisted": False,
                "v4_resume": v4_dup.model_dump(mode="json"),
            }
        v4_res = assess_voice_result_for_v4_resume(
            case_ref=inp.case_ref,
            case_version=inp.case_version,
            kind="clarification",
            explicitly_confirmed=inp.explicitly_confirmed,
            unresolved_fields=inp.unresolved_fields,
            sensitive=sensitive,
        )
        review_out = self._enqueue_employee_review(
            packet_id=f"vrev-clar-{inp.case_ref}-{inp.submission_id}"[:80],
            snap=snap,
            kind="clarification",
            payload={
                "case_ref": inp.case_ref,
                "conversation_id": inp.conversation_id,
                "review_status": review_status,
                "ai_employee_next_action": ai_next,
                "unresolved_fields": inp.unresolved_fields,
                "v4_resume": v4_res.model_dump(mode="json"),
            },
        )
        outreach_updates: list[dict[str, Any]] = []
        store_db = getattr(self.store, "db_path", None)
        if store_db is not None and inp.confirmed_answers:
            try:
                outreach_updates = notify_unified_outreach_for_inbound(
                    db_path=store_db,
                    channel="voice",
                    provider_id=f"{inp.conversation_id}:{inp.submission_id}",
                    sender_e164=None,
                    case_ref=inp.case_ref,
                    case_version=inp.case_version,
                    raw_text="; ".join(f"{k}: {v}" for k, v in inp.confirmed_answers.items()),
                    explicitly_confirmed=inp.explicitly_confirmed,
                    received_at=inp.recorded_at,
                )
            except Exception:
                outreach_updates = []
        self._record_event(
            case_ref=inp.case_ref,
            department_id=snap.get("department_id"),
            kind="clarification_result",
            outcome=review_status,
            detail=f"conv={inp.conversation_id} unresolved={len(inp.unresolved_fields)} next={ai_next} review_persisted={review_out['persisted']}",
        )
        return {
            "accepted": True,
            "duplicate": False,
            "review_status": review_status,
            "ai_employee_next_action": ai_next,
            "review_entry_persisted": review_out["persisted"],
            "review_packet_id": review_out.get("packet_id"),
            "canonical_mutated": False,
            "v4_resume": v4_res.model_dump(mode="json"),
            "unified_outreach_updates": outreach_updates,
        }

    def _enqueue_employee_review(
        self,
        *,
        packet_id: str,
        snap: dict[str, Any],
        kind: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if self.review_sink is None:
            return {"persisted": False, "packet_id": None, "reason": "no_review_sink"}
        try:
            return self.review_sink.enqueue_review_entry(
                packet_id=packet_id,
                case_ref=snap["case_ref"],
                grievance_id=snap.get("grievance_id"),
                epoch=int(snap.get("epoch") or 1),
                kind=kind,
                payload=payload,
            )
        except Exception:
            return {"persisted": False, "packet_id": None, "reason": "review_sink_error"}

    def ingest_verification_result(self, settings: Settings, inp: VoiceVerificationResultInput) -> dict[str, Any]:
        self.assert_enabled(settings)
        snap = self.case_state_reader.read_case_state(inp.case_ref) if self.case_state_reader else None
        if snap is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        if snap["case_version"] != inp.case_version:
            raise HTTPException(status_code=409, detail="Stale objective: case version has changed.")
        if snap.get("cycle_id") and str(snap["cycle_id"]) != inp.cycle_id:
            raise HTTPException(status_code=409, detail="Stale verification cycle: active cycle does not match.")
        if snap.get("opted_out"):
            raise HTTPException(status_code=409, detail="Citizen opted out; verification update rejected.")
        if inp.explanation and _INJECTION_RE.search(inp.explanation):
            raise HTTPException(status_code=400, detail="Malicious instruction blocked.")

        prov = self.store.list_provenance(inp.case_ref)
        disagreement = any(
            p["channel"] in ("email", "whatsapp")
            and p.get("outcome") in ("resolved", "not_resolved")
            and inp.outcome in ("resolved", "not_resolved")
            and p["outcome"] != inp.outcome
            for p in prov
        )
        sensitive = bool(snap.get("sensitive") or snap.get("identity_hiding"))
        review_status = (
            "late_pending_review"
            if inp.is_late
            else "disagreement_pending_review"
            if disagreement
            else "pending_officer_review"
            if inp.explicitly_confirmed
            else "needs_confirmation"
        )
        ai_next = evaluate_voice_result_for_ai_employee(
            kind="resolution_verification",
            outcome=inp.outcome,
            explicitly_confirmed=inp.explicitly_confirmed,
            disagreement_detected=disagreement,
            is_late=inp.is_late,
            sensitive=sensitive,
        )
        rec = {
            **inp.model_dump(mode="json"),
            "kind": "resolution_verification",
            "source_transport": inp.source,
            "explanation": scrub_text(inp.explanation, limit=400),
            "disagreement_detected": disagreement,
            "review_status": review_status,
            "ai_employee_next_action": ai_next,
            "auto_closed": False,
        }
        inserted = self.store.save_submission(rec)
        if not inserted:
            v4_dup = assess_voice_result_for_v4_resume(
                case_ref=inp.case_ref,
                case_version=inp.case_version,
                kind="resolution_verification",
                outcome=inp.outcome,
                explicitly_confirmed=inp.explicitly_confirmed,
                disagreement_detected=disagreement,
                is_late=inp.is_late,
                duplicate=True,
                sensitive=sensitive,
            )
            return {
                "accepted": True,
                "duplicate": True,
                "auto_closed": False,
                "ai_employee_next_action": ai_next,
                "v4_resume": v4_dup.model_dump(mode="json"),
            }
        v4_res = assess_voice_result_for_v4_resume(
            case_ref=inp.case_ref,
            case_version=inp.case_version,
            kind="resolution_verification",
            outcome=inp.outcome,
            explicitly_confirmed=inp.explicitly_confirmed,
            disagreement_detected=disagreement,
            is_late=inp.is_late,
            sensitive=sensitive,
        )

        self.store.add_provenance(
            inp.case_ref,
            {
                "channel": "voice",
                "transport": inp.source,
                "conversation_id": inp.conversation_id,
                "outcome": inp.outcome,
                "explicitly_confirmed": inp.explicitly_confirmed,
                "is_late": inp.is_late,
                "recorded_at": inp.recorded_at.isoformat(),
            },
        )
        review_out = self._enqueue_employee_review(
            packet_id=f"vrev-ver-{inp.case_ref}-{inp.submission_id}"[:80],
            snap=snap,
            kind="resolution_verification",
            payload={
                "case_ref": inp.case_ref,
                "cycle_id": inp.cycle_id,
                "conversation_id": inp.conversation_id,
                "outcome": inp.outcome,
                "disagreement_detected": disagreement,
                "review_status": review_status,
                "ai_employee_next_action": ai_next,
                "v4_resume": v4_res.model_dump(mode="json"),
            },
        )
        outreach_updates: list[dict[str, Any]] = []
        store_db = getattr(self.store, "db_path", None)
        if store_db is not None:
            try:
                outreach_updates = notify_unified_outreach_for_inbound(
                    db_path=store_db,
                    channel="voice",
                    provider_id=f"{inp.conversation_id}:{inp.submission_id}",
                    sender_e164=None,
                    case_ref=inp.case_ref,
                    case_version=inp.case_version,
                    cycle_id=inp.cycle_id,
                    raw_text=inp.outcome,
                    explicitly_confirmed=inp.explicitly_confirmed,
                    received_at=inp.recorded_at,
                )
            except Exception:
                outreach_updates = []
        self._record_event(
            case_ref=inp.case_ref,
            department_id=snap.get("department_id"),
            kind="verification_result",
            outcome=review_status,
            detail=f"outcome={inp.outcome} disagreement={disagreement} next={ai_next} review_persisted={review_out['persisted']} auto_closed=false",
        )
        return {
            "accepted": True,
            "duplicate": False,
            "review_status": review_status,
            "ai_employee_next_action": ai_next,
            "review_entry_persisted": review_out["persisted"],
            "review_packet_id": review_out.get("packet_id"),
            "disagreement_detected": disagreement,
            "auto_closed": False,
            "v4_resume": v4_res.model_dump(mode="json"),
            "unified_outreach_updates": outreach_updates,
        }

    def record_external_channel_feedback(self, case_ref: str, *, channel: str, outcome: str) -> None:
        """Record coexisting email/WhatsApp feedback alongside voice (zero overwriting)."""
        self.store.add_provenance(
            case_ref,
            {
                "channel": channel,
                "outcome": outcome,
                "recorded_at": datetime.now(tz=UTC).isoformat(),
            },
        )

    # ---- Signed provider callbacks with correlation & safe transport outcomes ----

    def handle_provider_callback(
        self,
        settings: Settings,
        *,
        signature_header: str,
        raw_body: bytes,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self.assert_enabled(settings)
        if not settings.voice_webhook_secret or not verify_elevenlabs_signature(settings.voice_webhook_secret, signature_header, raw_body):
            raise HTTPException(status_code=401, detail="Invalid webhook signature.")
        kind = str(payload.get("type") or "")
        if kind not in ("post_call_transcription", "call_initiation_failure"):
            return {"ignored": True}
        data = payload.get("data") or {}
        cid = str(data.get("conversation_id") or "")
        if not cid:
            raise HTTPException(status_code=400, detail="Missing conversation_id.")
        dedup_key = f"{cid}:{kind}"
        if self.store.get_callback(dedup_key) is not None:
            return {"received": True, "duplicate": True}
        if kind != "post_call_transcription" and self.store.get_callback(f"{cid}:post_call_transcription") is not None:
            return {"received": True, "ignored_out_of_order": True}

        sess = self.store.get_session_by_conversation_id(cid)
        case_ref = sess.get("case_ref") if sess else None
        department_id = sess.get("department_id") if sess else None
        duration = (data.get("metadata") or {}).get("call_duration_secs")
        if kind == "call_initiation_failure":
            call_outcome = "transport_failure"
        elif isinstance(duration, (int, float)) and duration <= 0:
            call_outcome = "no_answer"
        elif isinstance(duration, (int, float)) and duration < 10:
            call_outcome = "early_hangup"
        else:
            call_outcome = "completed_transcription"

        safe_summary = scrub_text((data.get("analysis") or {}).get("transcript_summary"), limit=400)
        self.store.save_callback(
            dedup_key,
            {
                "conversation_id": cid,
                "session_id": sess.get("session_id") if sess else None,
                "case_ref": case_ref,
                "department_id": department_id,
                "kind": kind,
                "call_outcome": call_outcome,
                "summary": safe_summary,
                "received_at": datetime.now(tz=UTC).isoformat(),
            },
        )
        if sess and sess.get("reservation_id"):
            final_res = "failed" if call_outcome == "transport_failure" else "completed"
            self.store.finish_reservation(str(sess["reservation_id"]), final_res)
            self.store.end_session(str(sess["session_id"]))
        self._record_event(
            case_ref=case_ref,
            department_id=department_id,
            kind=f"callback_{kind}",
            outcome=call_outcome,
            detail=f"conv={cid}",
        )
        v4_res = (
            assess_voice_result_for_v4_resume(
                case_ref=case_ref,
                case_version=int(sess.get("case_version") or 1),
                kind=call_outcome,
                outcome=call_outcome,
                explicitly_confirmed=False,
            ).model_dump(mode="json")
            if case_ref and sess
            else None
        )
        return {
            "received": True,
            "duplicate": False,
            "call_outcome": call_outcome,
            "case_ref": case_ref,
            "v4_resume": v4_res,
        }

    def evaluate_and_suggest_followup(
        self,
        settings: Settings,
        *,
        case_ref: str,
        officer_department_id: str | None = None,
        allowed_department_ids: set[str] | None = None,
        auto_persist: bool = True,
        requested_by_officer: bool = False,
        officer_focus_fields: list[str] | None = None,
        officer_objective_type: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate authoritative case history/policy/consent before proposing any call."""
        self.assert_enabled(settings)
        raw_snap = self.case_reader.get_case_snapshot(case_ref) if self.case_reader else None
        if raw_snap is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        self._assert_department_scope(raw_snap, officer_department_id, allowed_department_ids)
        prior_clars = self.store.list_submissions(case_ref, "clarification")
        prior_answers: dict[str, Any] = {}
        for item in prior_clars:
            if item.get("explicitly_confirmed") and isinstance(item.get("confirmed_answers"), dict):
                prior_answers.update(item["confirmed_answers"])
        cbs = [c for c in self.store.list_callbacks(department_id=raw_snap.get("department_id"), limit=20) if c.get("case_ref") == case_ref]
        last_cb_outcome = str(cbs[0].get("call_outcome") or "") if cbs else None
        decision = evaluate_voice_follow_up_need(
            case_ref=case_ref,
            case_version=int(raw_snap.get("version") or raw_snap.get("case_version") or 1),
            department_id=raw_snap.get("department_id"),
            summary=str(raw_snap.get("summary") or ""),
            description=str(raw_snap.get("description") or ""),
            landmark=raw_snap.get("landmark"),
            broad_locality=raw_snap.get("broad_locality"),
            attachments_count=int(raw_snap.get("attachments_count") or 0),
            prior_answers=prior_answers,
            policy_required_fields=list(raw_snap.get("policy_required_fields") or raw_snap.get("missing_fields") or []),
            policy_evidence_required=bool(raw_snap.get("policy_evidence_required", False)),
            contradictions=list(raw_snap.get("contradictions") or []),
            location_mismatch=bool(raw_snap.get("location_mismatch", False)),
            active_cycle_id=raw_snap.get("cycle_id"),
            verification_answered=bool(raw_snap.get("verification_answered", False)),
            voice_consent_active=bool(raw_snap.get("voice_consent_active", raw_snap.get("consent_active", False))),
            voice_opted_out=bool(raw_snap.get("voice_opted_out", raw_snap.get("opted_out", False))),
            declined_before=bool(raw_snap.get("voice_declined", False)),
            last_call_outcome=last_cb_outcome,
            sensitive_or_identity_hiding=bool(raw_snap.get("sensitive") or raw_snap.get("identity_hiding")),
            language=str(raw_snap.get("preferred_language") or "en"),
            deadline_at=raw_snap.get("deadline_at"),
            requested_by_officer=requested_by_officer,
            officer_focus_fields=officer_focus_fields,
            officer_objective_type=officer_objective_type,  # type: ignore[arg-type]
        )
        suggestion: dict[str, Any] | None = None
        if auto_persist and decision.should_call and decision.objective is not None:
            obj = decision.objective
            suggestion = self.suggest_call(
                settings,
                case_ref=case_ref,
                officer_department_id=officer_department_id,
                allowed_department_ids=allowed_department_ids,
                req=VoiceCallSuggestionRequest(
                    objective_type=obj.objective_type,
                    reason_code=obj.reason_code,
                    reason_summary=obj.reason_summary,
                    questions=obj.questions,
                    missing_fields=obj.missing_or_conflicting_fields,
                    deadline_at=obj.deadline_at,
                    source_event_kind="officer_chat" if requested_by_officer else "v4_ai_employee",
                    cycle_id=obj.cycle_id,
                ),
            )
        return {
            "decision": decision.model_dump(mode="json"),
            "suggestion": suggestion,
            "live_call_dispatched": False,
        }

    def handle_officer_voice_command(
        self,
        settings: Settings,
        *,
        message: str,
        attached_case_ref: str | None = None,
        officer_department_id: str | None = None,
        allowed_department_ids: set[str] | None = None,
        auto_create_suggestion: bool = True,
    ) -> dict[str, Any]:
        """Resolve a natural-language officer voice command strictly inside authorized scope."""
        self.assert_enabled(settings)

        def _load_scoped(ref: str) -> dict[str, Any]:
            raw = self.case_reader.get_case_snapshot(ref) if self.case_reader else None
            if raw is None:
                return {}
            self._assert_department_scope(raw, officer_department_id, allowed_department_ids)
            prior_clars = self.store.list_submissions(ref, "clarification")
            prior_answers: dict[str, Any] = {}
            for item in prior_clars:
                if item.get("explicitly_confirmed") and isinstance(item.get("confirmed_answers"), dict):
                    prior_answers.update(item["confirmed_answers"])
            return {**raw, "prior_answers": prior_answers}

        res = resolve_officer_voice_command(
            message,
            attached_case_ref=attached_case_ref,
            case_loader=_load_scoped if self.case_reader else None,
        )
        suggestion: dict[str, Any] | None = None
        if (
            auto_create_suggestion
            and res.matched_voice_command
            and not res.ambiguous
            and res.authorized
            and res.decision is not None
            and res.decision.should_call
            and res.decision.objective is not None
        ):
            obj = res.decision.objective
            suggestion = self.suggest_call(
                settings,
                case_ref=obj.case_ref,
                officer_department_id=officer_department_id,
                allowed_department_ids=allowed_department_ids,
                req=VoiceCallSuggestionRequest(
                    objective_type=obj.objective_type,
                    reason_code=obj.reason_code,
                    reason_summary=obj.reason_summary,
                    questions=obj.questions,
                    missing_fields=obj.missing_or_conflicting_fields,
                    deadline_at=obj.deadline_at,
                    source_event_kind="officer_chat",
                    cycle_id=obj.cycle_id,
                ),
            )
        return {
            **res.model_dump(mode="json"),
            "suggestion": suggestion,
            "live_call_dispatched": False,
        }

    def get_officer_case_overview(
        self,
        case_ref: str,
        *,
        officer_department_id: str | None,
        allowed_department_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        snap = self.case_state_reader.read_case_state(case_ref) if self.case_state_reader else None
        if snap is None:
            raise HTTPException(status_code=404, detail="Case not found.")
        self._assert_department_scope(snap, officer_department_id, allowed_department_ids)
        clars = self.store.list_submissions(case_ref, "clarification")
        vers = self.store.list_submissions(case_ref, "resolution_verification")
        unresolved = clars[-1].get("unresolved_fields", []) if clars else []
        return {
            "case_ref": case_ref,
            "case_version": snap["case_version"],
            "department_id": snap.get("department_id"),
            "sensitive_or_identity_hiding": bool(snap.get("sensitive") or snap.get("identity_hiding")),
            "suggestions": self.store.list_suggestions_for_case(case_ref),
            "clarifications": clars,
            "verifications": vers,
            "channel_provenance": self.store.list_provenance(case_ref),
            "unresolved_fields": unresolved,
            "auto_closure_allowed": False,
        }

    def get_admin_operations(self, settings: Settings, *, department_id: str | None = None, limit: int = 40) -> dict[str, Any]:
        return {
            "readiness": self.get_readiness(settings),
            "department_id": department_id,
            "suggestions": self.store.list_suggestions(department_id=department_id, limit=limit),
            "callbacks": self.store.list_callbacks(department_id=department_id, limit=limit),
            "events": self.store.list_events(department_id=department_id, limit=limit),
        }

    def list_admin_events(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        return self.store.list_events(department_id=department_id, limit=limit)

    def evaluate_whatsapp_handoff(
        self,
        settings: Settings,
        *,
        recipient_e164: str,
        explicit_channel_consent: bool,
        has_verified_consented_whatsapp: bool,
        has_valid_email: bool = False,
    ) -> dict[str, Any]:
        if not explicit_channel_consent:
            return {"allowed": False, "reason": "CHANNEL_CONSENT_REQUIRED", "channels": [], "send_executed": False}
        budget = WhatsAppBudgetState(
            messages_sent_today=0,
            case_messages_sent_today=0,
            spend_usd_to_date=0.0,
            total_messages_sent=0,
        )
        return self.wa_adapter.evaluate_and_plan(
            settings,
            recipient_e164=recipient_e164,
            contact_preferred_channel="whatsapp",
            has_valid_email=has_valid_email,
            has_verified_consented_whatsapp=has_verified_consented_whatsapp,
            budget=budget,
        )


def emit_ai_employee_voice_suggestion_safely(
    settings: Settings,
    *,
    case_ref: str,
    objective_type: str,
    reason_code: str,
    reason_summary: str,
    cycle_id: str | None = None,
    questions: list[str] | None = None,
    missing_fields: list[str] | None = None,
    deadline_at: str | None = None,
) -> dict[str, Any] | None:
    """Safe Department AI Employee hook — never blocks or breaks V4 when voice is disabled."""
    if not settings.voice_integration_enabled:
        return None
    from app.features.voice_bridge.adapters import PostgresCoreCaseReader
    from app.features.voice_bridge.store import create_default_voice_store

    try:
        svc = VoiceIntegrationService(
            case_reader=PostgresCoreCaseReader(settings),
            store=create_default_voice_store(settings),
        )
        return svc.suggest_call(
            settings,
            case_ref=case_ref,
            officer_department_id=None,
            allowed_department_ids=None,
            req=VoiceCallSuggestionRequest(
                objective_type=objective_type,  # type: ignore[arg-type]
                reason_code=reason_code,
                reason_summary=reason_summary,
                questions=questions or [],
                missing_fields=missing_fields or [],
                cycle_id=cycle_id,
                deadline_at=deadline_at,
                source_event_kind="v4_ai_employee",
            ),
        )
    except Exception:
        return None
