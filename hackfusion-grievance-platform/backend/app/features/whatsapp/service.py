"""Shared Twilio WhatsApp coordination, citizen verification, and milestone outbox service.

Single reusable service (zero duplicate WhatsApp stacks):
- Channel selection respects contact preference & consent without duplicating dispatches.
- Respects daily caps, per-case caps, spend cap, 24h template policy, and opt-out state.
- Status updates move strictly monotonically (`QUEUED -> SENT -> DELIVERED -> READ` or `FAILED`).
- Never auto-closes physical/sensitive cases or bypasses officer review.
- In-app notifications continue working unaffected whenever WhatsApp is disabled or fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.features.grievance_messages import grievance_url, template_detail
from app.features.whatsapp.schemas import (
    ChannelPreference,
    MilestoneEventKind,
    OutboundWhatsAppRequest,
    SupportedLang,
    TwilioSendResult,
    WhatsAppDeliveryStatus,
    normalize_e164,
)
from app.features.whatsapp.signature import (
    is_allowed_twilio_media_url,
    mask_e164,
    verify_twilio_signature,
)
from app.features.whatsapp.templates import (
    build_contractor_assignment_message,
    build_milestone_message,
    build_verification_message,
    build_whatsapp_dedup_key,
)
from app.features.whatsapp.transport import (
    TwilioWhatsAppTransport,
    active_whatsapp_unit_cost_usd,
    build_whatsapp_transport,
    get_whatsapp_config_status,
)

# Monotonic rank so out-of-order Twilio status callbacks never regress DELIVERED/READ -> SENT.
_STATUS_RANK: dict[str, int] = {
    "QUEUED": 1,
    "SENT": 2,
    "DELIVERED": 3,
    "READ": 4,
    "FAILED": 5,
    "SUPPRESSED": 5,
}


def map_twilio_status(raw: str | None) -> WhatsAppDeliveryStatus:
    s = (raw or "").strip().lower()
    if s in {"queued", "accepted"}:
        return "QUEUED"
    if s in {"sending", "sent"}:
        return "SENT"
    if s == "delivered":
        return "DELIVERED"
    if s == "read":
        return "READ"
    if s in {"failed", "undelivered", "canceled"}:
        return "FAILED"
    return "QUEUED"


def should_advance_delivery_status(current: str, incoming: str) -> bool:
    """Only advance monotonically; terminal FAILED does not overwrite READ/DELIVERED."""
    cur = current.upper()
    inc = incoming.upper()
    if cur == inc:
        return False
    if cur in {"DELIVERED", "READ"} and inc == "FAILED":
        return False
    return _STATUS_RANK.get(inc, 0) > _STATUS_RANK.get(cur, 0)


def select_dispatch_channels(
    *,
    contact_preferred_channel: ChannelPreference,
    officer_requested_channel: ChannelPreference | None,
    has_valid_email: bool,
    has_verified_consented_whatsapp: bool,
) -> list[str]:
    """Choose permitted dispatch channel(s) without duplicating dispatches by default."""
    requested = officer_requested_channel or contact_preferred_channel
    if requested == "both":
        channels: list[str] = []
        if has_valid_email:
            channels.append("email")
        if has_verified_consented_whatsapp:
            channels.append("whatsapp")
        return channels
    if requested == "whatsapp":
        if has_verified_consented_whatsapp:
            return ["whatsapp"]
        return ["email"] if has_valid_email else []
    if has_valid_email:
        return ["email"]
    return ["whatsapp"] if has_verified_consented_whatsapp else []


@dataclass(frozen=True)
class WhatsAppBudgetState:
    messages_sent_today: int
    case_messages_sent_today: int
    spend_usd_to_date: float
    total_messages_sent: int = 0


def parse_recipient_allowlist(settings: Settings) -> frozenset[str] | None:
    """Return normalized exact E.164 allowlist when configured, else None (unrestricted)."""
    raw = (getattr(settings, "whatsapp_recipient_allowlist", "") or "").strip()
    if not raw:
        return None
    normalized: set[str] = set()
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        norm = normalize_e164(p)
        if norm:
            normalized.add(norm)
    # Fail closed if someone configured a non-empty allowlist containing only invalid entries.
    return frozenset(normalized)


def is_recipient_allowlisted(settings: Settings, to_e164: str) -> bool:
    """Return True iff allowlist is unset or recipient exactly matches an allowlisted E.164."""
    allow = parse_recipient_allowlist(settings)
    if allow is None:
        return True
    norm = normalize_e164(to_e164)
    return bool(norm and norm in allow)


def is_whatsapp_allowlisted_override_active(settings: Settings) -> bool:
    """Explicit narrow opt-in permitting allowlisted WhatsApp sends under strict Nanded profile.

    Requires ALL of:
    - WHATSAPP_ALLOW_ALLOWLISTED_IN_STRICT_PROFILE=true
    - APP_ENV != 'production'
    - Non-empty valid E.164 WHATSAPP_RECIPIENT_ALLOWLIST
    """
    if not bool(getattr(settings, "whatsapp_allow_allowlisted_in_strict_profile", False)):
        return False
    if (getattr(settings, "app_env", "") or "").strip().lower() == "production":
        return False
    allow = parse_recipient_allowlist(settings)
    return bool(allow)


def map_meta_status(raw: str | None) -> WhatsAppDeliveryStatus:
    """Map Meta Cloud API status callback strings onto shared monotonic statuses."""
    return map_twilio_status(raw)


def check_budget_and_rate_limits(
    settings: Settings,
    budget: WhatsAppBudgetState,
) -> tuple[bool, str | None]:
    """Fail-closed total test cap, daily, per-case, and spend-cap guard protecting provider credits."""
    total_cap = getattr(settings, "whatsapp_max_total_outbound_messages", None)
    if total_cap is not None and budget.total_messages_sent >= int(total_cap):
        return (False, "TOTAL_TEST_CAP_REACHED")
    if budget.messages_sent_today >= int(settings.whatsapp_max_messages_per_day):
        return (False, "DAILY_MESSAGE_CAP_REACHED")
    if budget.case_messages_sent_today >= int(settings.whatsapp_max_messages_per_case_per_day):
        return (False, "PER_CASE_DAILY_CAP_REACHED")
    projected = budget.spend_usd_to_date + active_whatsapp_unit_cost_usd(settings)
    if projected > float(settings.whatsapp_spend_cap_usd):
        cap_err = (
            "META_SPEND_CAP_REACHED"
            if settings.whatsapp_provider == "meta_cloud"
            else "TWILIO_SPEND_CAP_REACHED"
        )
        return (False, cap_err)
    return (True, None)


class WhatsAppCoordinationService:
    """Reusable orchestration facade over transport, templates, budget, and webhook checks."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: TwilioWhatsAppTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport or build_whatsapp_transport(settings)
        self._seen_webhook_keys: set[str] = set()
        self._sent_idempotency_keys: set[str] = set()

    def status_summary(self) -> dict[str, Any]:
        return get_whatsapp_config_status(self._settings).model_dump(mode="json")

    def _status_callback_url(self) -> str | None:
        base = (self._settings.twilio_whatsapp_webhook_base_url or "").strip().rstrip("/")
        return f"{base}/api/v1/whatsapp/webhooks/status" if base else None

    def dispatch_contractor_message(
        self,
        *,
        tracking_ref: str,
        work_order_id: str,
        to_e164: str,
        whatsapp_verified: bool,
        whatsapp_consent: bool,
        summary: str,
        proof_required_label: str,
        within_24h_window: bool,
        budget: WhatsAppBudgetState,
    ) -> TwilioSendResult:
        if not whatsapp_verified or not whatsapp_consent:
            return TwilioSendResult(
                ok=False,
                delivery_status="SUPPRESSED",
                error_code="CONTACT_WHATSAPP_NOT_VERIFIED_OR_CONSENTED",
                error_detail="Contractor WhatsApp number requires verification and consent.",
            )
        if not is_recipient_allowlisted(self._settings, to_e164):
            return TwilioSendResult(
                ok=False,
                delivery_status="SUPPRESSED",
                error_code="RECIPIENT_NOT_ALLOWLISTED",
                error_detail="Recipient is outside WHATSAPP_RECIPIENT_ALLOWLIST.",
            )
        allowed, limit_err = check_budget_and_rate_limits(self._settings, budget)
        if not allowed:
            return TwilioSendResult(ok=False, delivery_status="SUPPRESSED", error_code=limit_err)
        dedup = build_whatsapp_dedup_key(
            event_id=f"{work_order_id}:dispatch",
            recipient_e164=to_e164,
            template_key="contractor_coordination",
        )
        if dedup in self._sent_idempotency_keys:
            return TwilioSendResult(
                ok=True,
                delivery_status="QUEUED",
                error_code="DUPLICATE_DISPATCH_SUPPRESSED",
            )
        body = build_contractor_assignment_message(
            tracking_ref=tracking_ref,
            work_order_id=work_order_id,
            summary=summary,
            proof_required_label=proof_required_label,
        )
        res = self._transport.send_message(
            OutboundWhatsAppRequest(
                to_e164=to_e164,
                flow_kind="contractor_coordination",
                idempotency_key=dedup,
                body_text=body,
                template_sid=self._settings.twilio_whatsapp_template_contractor_sid,
                template_name=self._settings.meta_whatsapp_template_contractor_name,
                template_language=self._settings.meta_whatsapp_template_language,
                template_variables={
                    "1": tracking_ref,
                    "2": work_order_id,
                    "3": proof_required_label,
                },
                within_24h_window=within_24h_window,
                status_callback_url=self._status_callback_url(),
                tracking_ref=tracking_ref,
            )
        )
        if res.ok:
            self._sent_idempotency_keys.add(dedup)
        return res

    def dispatch_citizen_verification(
        self,
        *,
        tracking_ref: str,
        cycle_id: str,
        issue_short: str,
        deadline_label: str,
        to_e164: str,
        whatsapp_verified: bool,
        whatsapp_opt_in: bool,
        verification_requests_enabled: bool,
        lang: SupportedLang,
        within_24h_window: bool,
        budget: WhatsAppBudgetState,
    ) -> TwilioSendResult:
        if not whatsapp_verified or not whatsapp_opt_in or not verification_requests_enabled:
            return TwilioSendResult(
                ok=False,
                delivery_status="SUPPRESSED",
                error_code="CITIZEN_WHATSAPP_OPTED_OUT_OR_UNVERIFIED",
            )
        if not is_recipient_allowlisted(self._settings, to_e164):
            return TwilioSendResult(
                ok=False,
                delivery_status="SUPPRESSED",
                error_code="RECIPIENT_NOT_ALLOWLISTED",
            )
        allowed, limit_err = check_budget_and_rate_limits(self._settings, budget)
        if not allowed:
            return TwilioSendResult(ok=False, delivery_status="SUPPRESSED", error_code=limit_err)
        dedup = build_whatsapp_dedup_key(
            event_id=f"{cycle_id}:verify",
            recipient_e164=to_e164,
            template_key="citizen_verification",
        )
        if dedup in self._sent_idempotency_keys:
            return TwilioSendResult(
                ok=True,
                delivery_status="QUEUED",
                error_code="DUPLICATE_VERIFICATION_SUPPRESSED",
            )
        url = grievance_url(self._settings.public_app_base_url, tracking_ref)
        body = build_verification_message(
            portal_url=url,
            tracking_ref=tracking_ref,
            issue_short=issue_short,
            deadline_label=deadline_label,
            lang=lang,
        )
        res = self._transport.send_message(
            OutboundWhatsAppRequest(
                to_e164=to_e164,
                flow_kind="citizen_verification",
                idempotency_key=dedup,
                body_text=body,
                template_sid=self._settings.twilio_whatsapp_template_verification_sid,
                template_name=self._settings.meta_whatsapp_template_verification_name,
                template_language=lang or self._settings.meta_whatsapp_template_language,
                template_variables={
                    "1": tracking_ref,
                    "2": template_detail(issue_short[:80], url),
                    "3": deadline_label,
                    "4": cycle_id,
                },
                interactive_buttons=[
                    {"id": f"verify:{cycle_id}:YES", "title": "Yes, resolved"},
                    {"id": f"verify:{cycle_id}:NO", "title": "No, still open"},
                ],
                within_24h_window=within_24h_window,
                status_callback_url=self._status_callback_url(),
                tracking_ref=tracking_ref,
            )
        )
        if res.ok:
            self._sent_idempotency_keys.add(dedup)
        return res

    def dispatch_milestone_notification(
        self,
        *,
        event_id: str,
        tracking_ref: str,
        event_kind: MilestoneEventKind,
        to_e164: str,
        whatsapp_verified: bool,
        whatsapp_opt_in: bool,
        milestone_events_enabled: bool,
        lang: SupportedLang,
        portal_url: str | None,
        within_24h_window: bool,
        budget: WhatsAppBudgetState,
    ) -> TwilioSendResult:
        if not whatsapp_verified or not whatsapp_opt_in or not milestone_events_enabled:
            return TwilioSendResult(
                ok=False,
                delivery_status="SUPPRESSED",
                error_code="CITIZEN_OPTED_OUT_OR_UNVERIFIED",
            )
        if not is_recipient_allowlisted(self._settings, to_e164):
            return TwilioSendResult(
                ok=False,
                delivery_status="SUPPRESSED",
                error_code="RECIPIENT_NOT_ALLOWLISTED",
            )
        allowed, limit_err = check_budget_and_rate_limits(self._settings, budget)
        if not allowed:
            return TwilioSendResult(ok=False, delivery_status="SUPPRESSED", error_code=limit_err)
        dedup = build_whatsapp_dedup_key(
            event_id=event_id,
            recipient_e164=to_e164,
            template_key=f"milestone:{event_kind}",
        )
        if dedup in self._sent_idempotency_keys:
            return TwilioSendResult(
                ok=True,
                delivery_status="QUEUED",
                error_code="DUPLICATE_NOTIFICATION_SUPPRESSED",
            )
        # Keep the compatibility argument, but only use the configured case URL.
        portal_url = grievance_url(self._settings.public_app_base_url, tracking_ref)
        body = build_milestone_message(
            tracking_ref=tracking_ref,
            event_kind=event_kind,
            lang=lang,
            portal_url=portal_url,
        )
        res = self._transport.send_message(
            OutboundWhatsAppRequest(
                to_e164=to_e164,
                flow_kind="milestone_notification",
                idempotency_key=dedup,
                body_text=body,
                template_sid=self._settings.twilio_whatsapp_template_status_sid,
                template_name=self._settings.meta_whatsapp_template_status_name,
                template_language=lang or self._settings.meta_whatsapp_template_language,
                template_variables={"1": tracking_ref, "2": template_detail(event_kind, portal_url)},
                within_24h_window=within_24h_window,
                status_callback_url=self._status_callback_url(),
                tracking_ref=tracking_ref,
            )
        )
        if res.ok:
            self._sent_idempotency_keys.add(dedup)
        return res

    def validate_webhook(
        self,
        *,
        full_url: str,
        form_params: dict[str, str],
        signature: str | None,
    ) -> bool:
        token = (
            self._settings.twilio_webhook_auth_token
            or self._settings.twilio_auth_token
            or ""
        ).strip()
        return verify_twilio_signature(
            auth_token=token,
            full_url=full_url,
            params=form_params,
            provided_signature=signature,
        )

    def intake_inbound_webhook_event(
        self,
        *,
        message_sid: str,
        form_params: dict[str, str],
    ) -> dict[str, Any]:
        """Fast idempotent inbound webhook intake (validates media URLs before async ingest)."""
        dedup_key = f"inbound:{message_sid}"
        if dedup_key in self._seen_webhook_keys:
            return {"accepted": True, "duplicate": True, "message_sid": message_sid}
        self._seen_webhook_keys.add(dedup_key)

        num_media = int(form_params.get("NumMedia") or 0)
        media_checks: list[dict[str, Any]] = []
        for idx in range(max(0, min(num_media, 10))):
            m_url = form_params.get(f"MediaUrl{idx}", "")
            m_type = form_params.get(f"MediaContentType{idx}", "application/octet-stream")
            ok, reason = is_allowed_twilio_media_url(
                m_url,
                allowed_hosts=self._settings.whatsapp_media_allowed_hosts,
            )
            media_checks.append(
                {
                    "index": idx,
                    "content_type": m_type,
                    "url_allowed": ok,
                    "reason": reason,
                }
            )
        return {
            "accepted": True,
            "duplicate": False,
            "message_sid": message_sid,
            "from_masked": mask_e164(form_params.get("From")),
            "media_checks": media_checks,
            "recorded_at": datetime.now(UTC).isoformat(),
        }

    def intake_status_callback(
        self,
        *,
        message_sid: str,
        message_status: str,
    ) -> dict[str, Any]:
        mapped = map_twilio_status(message_status)
        dedup_key = f"status:{message_sid}:{mapped}"
        if dedup_key in self._seen_webhook_keys:
            return {"accepted": True, "duplicate": True, "status": mapped}
        self._seen_webhook_keys.add(dedup_key)
        return {
            "accepted": True,
            "duplicate": False,
            "message_sid": message_sid,
            "status": mapped,
            "recorded_at": datetime.now(UTC).isoformat(),
        }
