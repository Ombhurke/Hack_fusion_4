"""Provider-neutral WhatsApp transport adapters (Twilio + Meta Cloud API) & SSRF-safe media fetch.

Supports:
- `WHATSAPP_PROVIDER=twilio` (default; retains 100% compatibility with existing Twilio setup)
- `WHATSAPP_PROVIDER=meta_cloud` (official Meta WhatsApp Cloud API Graph endpoint)

All adapters fail closed with zero messages sent unless BOTH `WHATSAPP_ENABLED=true` and
`WHATSAPP_SEND_ENABLED=true` with real server-side credentials.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Protocol

import httpx

from app.core.config import Settings
from app.features.whatsapp.schemas import (
    OutboundWhatsAppRequest,
    TwilioSendResult,
    WhatsAppConfigStatus,
)
from app.features.whatsapp.signature import (
    is_allowed_meta_media_url,
    is_allowed_twilio_media_url,
)

TWILIO_API_BASE = "https://api.twilio.com/2010-04-01"
META_GRAPH_BASE = "https://graph.facebook.com"
_GRAPH_VERSION_RE = re.compile(r"^v\d{2}\.\d$")


class MetaMediaFetchError(RuntimeError):
    """Sanitized Meta Cloud media error without leaking tokens, URLs, or raw dumps."""

    def __init__(
        self,
        *,
        stage: Literal["metadata", "download"],
        http_status: int | None = None,
        meta_error_code: str | None = None,
        meta_error_subcode: str | None = None,
        credential_blocked: bool = False,
        retryable: bool = False,
        sanitized_reason: str | None = None,
    ) -> None:
        self.stage = stage
        self.http_status = http_status
        self.meta_error_code = meta_error_code
        self.meta_error_subcode = meta_error_subcode
        self.credential_blocked = credential_blocked
        self.retryable = retryable
        if sanitized_reason:
            msg = sanitized_reason[:240]
        else:
            code_part = ""
            if meta_error_code:
                code_part = (
                    f", Meta {meta_error_code}/{meta_error_subcode}"
                    if meta_error_subcode
                    else f", Meta {meta_error_code}"
                )
            http_part = f"HTTP {http_status}" if http_status is not None else "network error"
            prefix = "Credential blocked" if credential_blocked else "Meta media fetch failed"
            msg = f"{prefix} ({http_part}{code_part}, {stage})"[:240]
        self.sanitized_reason = msg
        super().__init__(msg)


def _raise_meta_media_http_error(
    resp: httpx.Response,
    *,
    stage: Literal["metadata", "download"],
) -> None:
    http_status = int(resp.status_code)
    meta_code: str | None = None
    meta_subcode: str | None = None
    try:
        ctype = resp.headers.get("content-type", "")
        if "json" in ctype.lower():
            if not getattr(resp, "is_stream_consumed", True):
                resp.read()
            payload = resp.json()
            err = payload.get("error") if isinstance(payload, dict) else None
            if isinstance(err, dict):
                if err.get("code") is not None:
                    meta_code = str(err.get("code"))[:24]
                if err.get("error_subcode") is not None:
                    meta_subcode = str(err.get("error_subcode"))[:24]
    except Exception:
        pass
    credential_blocked = http_status == 401 or meta_code == "190"
    retryable = (not credential_blocked) and http_status in {429, 500, 502, 503, 504}
    raise MetaMediaFetchError(
        stage=stage,
        http_status=http_status,
        meta_error_code=meta_code,
        meta_error_subcode=meta_subcode,
        credential_blocked=credential_blocked,
        retryable=retryable,
    )


def _safe_meta_version(settings: Settings) -> str:
    raw = (settings.meta_whatsapp_graph_api_version or "v27.0").strip()
    return raw if _GRAPH_VERSION_RE.match(raw) else "v27.0"


def _meta_unit_cost(settings: Settings) -> float:
    return float(settings.meta_whatsapp_estimated_unit_cost_usd)


def _twilio_unit_cost(settings: Settings) -> float:
    return float(settings.whatsapp_estimated_unit_cost_usd)


def active_whatsapp_unit_cost_usd(settings: Settings) -> float:
    """Return estimated unit cost separately for Meta Cloud vs Twilio."""
    if settings.whatsapp_provider == "meta_cloud":
        return _meta_unit_cost(settings)
    return _twilio_unit_cost(settings)


def get_whatsapp_config_status(settings: Settings) -> WhatsAppConfigStatus:
    """Inspect active WhatsApp provider readiness without ever exposing secrets."""
    provider = settings.whatsapp_provider
    missing: list[str] = []
    webhook_url: str | None = None

    if provider == "meta_cloud":
        if not (settings.meta_whatsapp_access_token or "").strip():
            missing.append("META_WHATSAPP_ACCESS_TOKEN")
        if not (settings.meta_whatsapp_phone_number_id or "").strip():
            missing.append("META_WHATSAPP_PHONE_NUMBER_ID")
        if not (settings.meta_whatsapp_app_secret or "").strip():
            missing.append("META_WHATSAPP_APP_SECRET")
        if not (settings.meta_whatsapp_verify_token or "").strip():
            missing.append("META_WHATSAPP_VERIFY_TOKEN")
        templates = {
            "contractor_coordination": bool(
                (settings.meta_whatsapp_template_contractor_name or "").strip()
            ),
            "citizen_verification": bool(
                (settings.meta_whatsapp_template_verification_name or "").strip()
            ),
            "milestone_notification": bool(
                (settings.meta_whatsapp_template_status_name or "").strip()
            ),
        }
        base = (settings.twilio_whatsapp_webhook_base_url or "").strip().rstrip("/")
        webhook_url = f"{base}/api/v1/whatsapp/webhooks/meta" if base else "/api/v1/whatsapp/webhooks/meta"
        unit_cost = _meta_unit_cost(settings)
        graph_ver: str | None = _safe_meta_version(settings)
    else:
        graph_ver = None
        if not (settings.twilio_account_sid or "").strip():
            missing.append("TWILIO_ACCOUNT_SID")
        has_api_key = bool(
            (settings.twilio_api_key_sid or "").strip()
            and (settings.twilio_api_key_secret or "").strip()
        )
        has_auth_token = bool((settings.twilio_auth_token or "").strip())
        if not has_api_key and not has_auth_token:
            missing.append("TWILIO_API_KEY_SID/TWILIO_API_KEY_SECRET or TWILIO_AUTH_TOKEN")
        if not (settings.twilio_webhook_auth_token or settings.twilio_auth_token or "").strip():
            missing.append("TWILIO_WEBHOOK_AUTH_TOKEN")
        if not (settings.twilio_whatsapp_sender or "").strip():
            missing.append("TWILIO_WHATSAPP_SENDER")
        if not (settings.twilio_whatsapp_webhook_base_url or "").strip():
            missing.append("TWILIO_WHATSAPP_WEBHOOK_BASE_URL")
        templates = {
            "contractor_coordination": bool(
                (settings.twilio_whatsapp_template_contractor_sid or "").strip()
            ),
            "citizen_verification": bool(
                (settings.twilio_whatsapp_template_verification_sid or "").strip()
            ),
            "milestone_notification": bool(
                (settings.twilio_whatsapp_template_status_sid or "").strip()
            ),
        }
        base = (settings.twilio_whatsapp_webhook_base_url or "").strip().rstrip("/")
        webhook_url = f"{base}/api/v1/whatsapp/webhooks/inbound" if base else "/api/v1/whatsapp/webhooks/inbound"
        unit_cost = _twilio_unit_cost(settings)

    live_ready = bool(
        settings.whatsapp_enabled and settings.whatsapp_send_enabled and not missing
    )
    raw_allow = (settings.whatsapp_recipient_allowlist or "").strip()
    allow_entries = [x.strip() for x in raw_allow.split(",") if x.strip()]
    return WhatsAppConfigStatus(
        enabled=bool(settings.whatsapp_enabled),
        send_enabled=bool(settings.whatsapp_send_enabled),
        live_ready=live_ready,
        provider=provider,
        graph_api_version=graph_ver,
        webhook_url=webhook_url,
        missing_settings=missing,
        templates_configured=templates,
        max_messages_per_day=int(settings.whatsapp_max_messages_per_day),
        max_messages_per_case_per_day=int(settings.whatsapp_max_messages_per_case_per_day),
        max_total_outbound_messages=settings.whatsapp_max_total_outbound_messages,
        allowlist_active=bool(allow_entries),
        allowlist_count=len(allow_entries),
        spend_cap_usd=float(settings.whatsapp_spend_cap_usd),
        estimated_unit_cost_usd=unit_cost,
    )


class TwilioWhatsAppTransport(Protocol):
    """Transport port shared by contractor coordination, verification, and notifications."""

    def send_message(self, request: OutboundWhatsAppRequest) -> TwilioSendResult: ...

    def fetch_media(self, media_url: str, *, max_bytes: int) -> tuple[bytes, str]: ...


class DisabledWhatsAppTransport:
    """Fail-closed adapter returned whenever live sending is disabled or unconfigured."""

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def send_message(self, request: OutboundWhatsAppRequest) -> TwilioSendResult:
        _ = request
        return TwilioSendResult(
            ok=False,
            provider_message_sid=None,
            delivery_status="FAILED",
            error_code="WHATSAPP_DISABLED_OR_UNCONFIGURED",
            error_detail=self._reason,
            estimated_cost_usd=0.0,
        )

    def fetch_media(self, media_url: str, *, max_bytes: int) -> tuple[bytes, str]:
        _ = (media_url, max_bytes)
        raise RuntimeError(f"WhatsApp media fetch disabled: {self._reason}")


class HttpxTwilioWhatsAppTransport:
    """Real Twilio REST API adapter enforcing 24h template policy & SSRF-safe media fetch."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._settings = settings
        self._timeout = timeout_seconds
        self._client = http_client

    def _auth_tuple(self) -> tuple[str, str]:
        key_sid = (self._settings.twilio_api_key_sid or "").strip()
        key_sec = (self._settings.twilio_api_key_secret or "").strip()
        if key_sid and key_sec:
            return (key_sid, key_sec)
        acct = (self._settings.twilio_account_sid or "").strip()
        tok = (self._settings.twilio_auth_token or "").strip()
        return (acct, tok)

    def _format_whatsapp_addr(self, raw: str) -> str:
        s = raw.strip()
        return s if s.lower().startswith("whatsapp:") else f"whatsapp:{s}"

    def send_message(self, request: OutboundWhatsAppRequest) -> TwilioSendResult:
        status = get_whatsapp_config_status(self._settings)
        if not status.live_ready:
            return TwilioSendResult(
                ok=False,
                delivery_status="FAILED",
                error_code="WHATSAPP_NOT_READY",
                error_detail=f"Missing/disabled: {', '.join(status.missing_settings) or 'send latch off'}",
            )

        # Enforce WhatsApp 24-hour customer service window: outside 24h requires approved ContentSid.
        if not request.within_24h_window and not request.template_sid:
            return TwilioSendResult(
                ok=False,
                delivery_status="SUPPRESSED",
                error_code="TEMPLATE_REQUIRED_OUTSIDE_24H_WINDOW",
                error_detail="Outbound message outside 24h customer window requires an approved ContentSid.",
            )

        acct_sid = (self._settings.twilio_account_sid or "").strip()
        sender = self._format_whatsapp_addr(self._settings.twilio_whatsapp_sender or "")
        recipient = self._format_whatsapp_addr(request.to_e164)
        url = f"{TWILIO_API_BASE}/Accounts/{acct_sid}/Messages.json"

        form: dict[str, str] = {
            "From": sender,
            "To": recipient,
        }
        if request.template_sid:
            form["ContentSid"] = request.template_sid.strip()
            if request.template_variables:
                form["ContentVariables"] = json.dumps(request.template_variables)
        else:
            form["Body"] = request.body_text
        if request.status_callback_url:
            form["StatusCallback"] = request.status_callback_url.strip()

        def _do_post(client: httpx.Client) -> httpx.Response:
            return client.post(
                url,
                data=form,
                auth=self._auth_tuple(),
                timeout=self._timeout,
            )

        try:
            if self._client is not None:
                resp = _do_post(self._client)
            else:
                with httpx.Client() as client:
                    resp = _do_post(client)
        except httpx.HTTPError as exc:
            return TwilioSendResult(
                ok=False,
                delivery_status="FAILED",
                error_code="TWILIO_NETWORK_ERROR",
                error_detail=type(exc).__name__,
            )

        try:
            body: dict[str, Any] = resp.json()
        except ValueError:
            body = {}

        if resp.status_code in {200, 201}:
            sid = str(body.get("sid") or "").strip() or None
            raw_st = str(body.get("status") or "queued").lower()
            mapped = "QUEUED" if raw_st in {"queued", "accepted"} else ("SENT" if raw_st in {"sending", "sent"} else "DELIVERED")
            return TwilioSendResult(
                ok=True,
                provider_message_sid=sid,
                delivery_status=mapped,  # type: ignore[arg-type]
                estimated_cost_usd=float(self._settings.whatsapp_estimated_unit_cost_usd),
                raw_status=raw_st,
            )

        return TwilioSendResult(
            ok=False,
            delivery_status="FAILED",
            error_code=str(body.get("code") or f"HTTP_{resp.status_code}"),
            error_detail=str(body.get("message") or "Twilio API rejected message")[:240],
        )

    def fetch_media(self, media_url: str, *, max_bytes: int) -> tuple[bytes, str]:
        """Bounded, SSRF-safe media download strictly from allowed Twilio HTTPS hosts."""
        allowed, reason = is_allowed_twilio_media_url(
            media_url,
            allowed_hosts=self._settings.whatsapp_media_allowed_hosts,
        )
        if not allowed:
            raise PermissionError(f"Blocked unsafe WhatsApp media URL: {reason}")

        def _do_stream(client: httpx.Client) -> tuple[bytes, str]:
            with client.stream(
                "GET",
                media_url,
                auth=self._auth_tuple(),
                timeout=self._timeout,
                follow_redirects=False,
            ) as resp:
                resp.raise_for_status()
                ctype = resp.headers.get("content-type", "application/octet-stream").split(";", 1)[0].strip()
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"Media exceeds maximum allowed size ({max_bytes} bytes).")
                    chunks.append(chunk)
                return (b"".join(chunks), ctype)

        if self._client is not None:
            return _do_stream(self._client)
        with httpx.Client() as client:
            return _do_stream(client)


def build_whatsapp_transport(settings: Settings) -> TwilioWhatsAppTransport:
    """Return active provider adapter (`meta_cloud` or `twilio`) when live-ready, else disabled."""
    status = get_whatsapp_config_status(settings)
    if not status.live_ready:
        reason = (
            "Live WhatsApp sending disabled."
            if not (settings.whatsapp_enabled and settings.whatsapp_send_enabled)
            else f"Missing settings: {', '.join(status.missing_settings)}"
        )
        return DisabledWhatsAppTransport(reason)
    if settings.whatsapp_provider == "meta_cloud":
        return HttpxMetaCloudWhatsAppTransport(settings)
    return HttpxTwilioWhatsAppTransport(settings)


WhatsAppTransport = TwilioWhatsAppTransport


class HttpxMetaCloudWhatsAppTransport:
    """Official Meta WhatsApp Cloud API adapter with 24h template policy & SSRF-safe media fetch.

    Never logs or returns access tokens or raw Authorization headers.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 12.0,
    ) -> None:
        self._settings = settings
        self._timeout = timeout_seconds
        self._client = http_client

    def _bearer_headers(self) -> dict[str, str]:
        token = (self._settings.meta_whatsapp_access_token or "").strip()
        return {"Authorization": f"Bearer {token}"}

    def _meta_recipient(self, e164: str) -> str:
        # Meta Graph Cloud API expects digits without leading '+' (e.g. "919876543210").
        return e164.strip().removeprefix("whatsapp:").strip().lstrip("+")

    def _build_payload(self, request: OutboundWhatsAppRequest) -> dict[str, Any] | None:
        recipient = self._meta_recipient(request.to_e164)
        base: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient,
        }

        # Outside 24h customer service window -> approved UTILITY template ONLY.
        if not request.within_24h_window:
            tpl_name = (request.template_name or "").strip()
            if not tpl_name:
                return None
            components: list[dict[str, Any]] = []
            # Ordered numeric keys ("1", "2", "3") map to Meta template body parameters.
            body_keys = sorted(
                (k for k in request.template_variables.keys() if k.isdigit() and k != "4"),
                key=int,
            )
            if body_keys:
                components.append(
                    {
                        "type": "body",
                        "parameters": [
                            # Meta rejects template parameters with newlines, tabs or long gaps.
                            {
                                "type": "text",
                                "text": " ".join(str(request.template_variables[k]).split())[:180],
                            }
                            for k in body_keys
                        ],
                    }
                )
            # Dynamic quick-reply payloads bound to exact verification cycle_id ("4").
            if request.flow_kind == "citizen_verification" and request.template_variables.get("4"):
                cycle_id = str(request.template_variables["4"]).strip()
                components.append(
                    {
                        "type": "button",
                        "sub_type": "quick_reply",
                        "index": "0",
                        "parameters": [{"type": "payload", "payload": f"verify:{cycle_id}:YES"}],
                    }
                )
                components.append(
                    {
                        "type": "button",
                        "sub_type": "quick_reply",
                        "index": "1",
                        "parameters": [{"type": "payload", "payload": f"verify:{cycle_id}:NO"}],
                    }
                )
            tpl_obj: dict[str, Any] = {
                "name": tpl_name,
                "language": {"code": (request.template_language or "en").strip()},
            }
            if components:
                tpl_obj["components"] = components
            base["type"] = "template"
            base["template"] = tpl_obj
            return base

        # Inside 24h window: allow interactive quick-reply buttons, safe media link, or free-form text.
        if request.interactive_buttons:
            btns = [
                {
                    "type": "reply",
                    "reply": {
                        "id": str(b["id"])[:256],
                        "title": str(b["title"])[:20],
                    },
                }
                for b in request.interactive_buttons[:3]
                if b.get("id") and b.get("title")
            ]
            if btns:
                base["type"] = "interactive"
                base["interactive"] = {
                    "type": "button",
                    "body": {"text": request.body_text[:1024]},
                    "action": {"buttons": btns},
                }
                return base

        if request.media_url:
            allowed, _reason = is_allowed_meta_media_url(
                request.media_url,
                allowed_hosts=f"{self._settings.meta_whatsapp_media_allowed_hosts},{self._settings.whatsapp_media_allowed_hosts}",
            )
            if not allowed:
                return None
            mime = (request.media_mime_type or "").lower()
            mtype = "image" if mime.startswith("image/") else "document"
            media_obj: dict[str, Any] = {"link": request.media_url.strip()}
            if request.body_text:
                media_obj["caption"] = request.body_text[:1024]
            if mtype == "document" and request.media_filename:
                media_obj["filename"] = request.media_filename[:120]
            base["type"] = mtype
            base[mtype] = media_obj
            return base

        base["type"] = "text"
        base["text"] = {"preview_url": False, "body": request.body_text[:1600]}
        return base

    def send_message(self, request: OutboundWhatsAppRequest) -> TwilioSendResult:
        status = get_whatsapp_config_status(self._settings)
        if not status.live_ready or self._settings.whatsapp_provider != "meta_cloud":
            return TwilioSendResult(
                ok=False,
                provider="meta_cloud",
                delivery_status="FAILED",
                error_code="WHATSAPP_NOT_READY",
                error_detail=f"Missing/disabled: {', '.join(status.missing_settings) or 'send latch off'}",
            )

        payload = self._build_payload(request)
        if payload is None:
            err = (
                "DISALLOWED_MEDIA_URL"
                if (request.within_24h_window and request.media_url)
                else "TEMPLATE_REQUIRED_OUTSIDE_24H_WINDOW"
            )
            return TwilioSendResult(
                ok=False,
                provider="meta_cloud",
                delivery_status="SUPPRESSED",
                error_code=err,
                error_detail=(
                    "Outbound media URL failed allowlist guard."
                    if err == "DISALLOWED_MEDIA_URL"
                    else "Outbound message outside 24h customer window requires an approved Meta utility template name."
                ),
            )

        version = _safe_meta_version(self._settings)
        phone_id = (self._settings.meta_whatsapp_phone_number_id or "").strip()
        url = f"{META_GRAPH_BASE}/{version}/{phone_id}/messages"
        headers = {**self._bearer_headers(), "Content-Type": "application/json"}

        def _do_post(client: httpx.Client) -> httpx.Response:
            return client.post(url, headers=headers, json=payload, timeout=self._timeout)

        try:
            if self._client is not None:
                resp = _do_post(self._client)
            else:
                with httpx.Client() as client:
                    resp = _do_post(client)
        except httpx.HTTPError as exc:
            return TwilioSendResult(
                ok=False,
                provider="meta_cloud",
                delivery_status="FAILED",
                error_code="META_NETWORK_ERROR",
                error_detail=type(exc).__name__,
            )

        try:
            body: dict[str, Any] = resp.json()
        except ValueError:
            body = {}

        if resp.status_code in {200, 201}:
            msgs = body.get("messages") if isinstance(body, dict) and isinstance(body.get("messages"), list) else []
            first = msgs[0] if (msgs and isinstance(msgs[0], dict)) else {}
            wamid = str(first.get("id") or "").strip() or None
            raw_st = str(first.get("message_status") or "accepted").lower()
            if not wamid or raw_st in {"failed", "rejected"}:
                # A malformed success may still represent a send. Stop automatic
                # retries until a human reconciles the receipt with the provider.
                return TwilioSendResult(
                    ok=False, provider="meta_cloud", delivery_status="SUPPRESSED",
                    error_code="META_RECEIPT_UNCONFIRMED",
                    error_detail="Verify the provider receipt before retrying this dispatch.",
                )
            # Meta HTTP 200/201 with a wamid means ACCEPTED/SENT — never map to 'QUEUED'
            # (whatsapp_dispatch_attempts_status_check rejects 'QUEUED' and causes rollback loops!).
            mapped = "SENT"
            return TwilioSendResult(
                ok=True,
                provider="meta_cloud",
                provider_message_sid=wamid,
                delivery_status=mapped,  # type: ignore[arg-type]
                estimated_cost_usd=_meta_unit_cost(self._settings) if not request.within_24h_window else 0.0,
                raw_status=raw_st,
            )

        err_obj = body.get("error") if isinstance(body.get("error"), dict) else {}
        err_code = str(err_obj.get("code") or f"HTTP_{resp.status_code}")
        err_msg = str(err_obj.get("message") or "Meta Cloud API rejected message")[:200]
        # Treat Meta OAuth/auth error 190 (and HTTP 401) as credential-blocked, NEVER transient retry.
        is_credential_blocked = err_code == "190" or resp.status_code == 401
        return TwilioSendResult(
            ok=False,
            provider="meta_cloud",
            delivery_status="SUPPRESSED" if is_credential_blocked else "FAILED",
            error_code=err_code,
            error_detail=(
                f"Credential blocked (Meta error {err_code}): {err_msg}"
                if is_credential_blocked
                else err_msg
            )[:200],
        )

    def fetch_media_by_id(self, media_id: str, *, max_bytes: int) -> tuple[bytes, str]:
        """Two-step authenticated Meta media download: resolve Graph URL, validate host, stream."""
        clean_id = (media_id or "").strip()
        if not clean_id or not re.match(r"^[A-Za-z0-9_.\-]+$", clean_id):
            raise ValueError("Invalid Meta media_id format.")
        version = _safe_meta_version(self._settings)
        meta_url = f"{META_GRAPH_BASE}/{version}/{clean_id}"
        headers = self._bearer_headers()

        def _resolve_and_stream(client: httpx.Client) -> tuple[bytes, str]:
            try:
                info = client.get(meta_url, headers=headers, timeout=self._timeout, follow_redirects=False)
            except httpx.RequestError as exc:
                raise MetaMediaFetchError(
                    stage="metadata",
                    retryable=True,
                    sanitized_reason=f"Meta media fetch failed ({type(exc).__name__}, metadata)",
                ) from exc
            if info.status_code >= 400:
                _raise_meta_media_http_error(info, stage="metadata")
            data = info.json()
            dl_url = str(data.get("url") or "").strip()
            declared_mime = str(data.get("mime_type") or "application/octet-stream").strip()
            allowed, reason = is_allowed_meta_media_url(
                dl_url,
                allowed_hosts=self._settings.meta_whatsapp_media_allowed_hosts,
            )
            if not allowed:
                raise PermissionError(f"Blocked unsafe Meta media URL: {reason}")
            try:
                with client.stream(
                    "GET",
                    dl_url,
                    headers=headers,
                    timeout=self._timeout,
                    follow_redirects=False,
                ) as resp:
                    if resp.status_code >= 400:
                        _raise_meta_media_http_error(resp, stage="download")
                    ctype = (
                        resp.headers.get("content-type", declared_mime).split(";", 1)[0].strip()
                        or declared_mime
                    )
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValueError(f"Media exceeds maximum allowed size ({max_bytes} bytes).")
                        chunks.append(chunk)
                    return (b"".join(chunks), ctype)
            except httpx.RequestError as exc:
                raise MetaMediaFetchError(
                    stage="download",
                    retryable=True,
                    sanitized_reason=f"Meta media fetch failed ({type(exc).__name__}, download)",
                ) from exc

        if self._client is not None:
            return _resolve_and_stream(self._client)
        with httpx.Client() as client:
            return _resolve_and_stream(client)

    def fetch_media(self, media_url: str, *, max_bytes: int) -> tuple[bytes, str]:
        """Bounded, SSRF-safe media download strictly from allowed Meta HTTPS hosts."""
        allowed, reason = is_allowed_meta_media_url(
            media_url,
            allowed_hosts=self._settings.meta_whatsapp_media_allowed_hosts,
        )
        if not allowed:
            raise PermissionError(f"Blocked unsafe Meta media URL: {reason}")

        def _do_stream(client: httpx.Client) -> tuple[bytes, str]:
            with client.stream(
                "GET",
                media_url,
                headers=self._bearer_headers(),
                timeout=self._timeout,
                follow_redirects=False,
            ) as resp:
                resp.raise_for_status()
                ctype = resp.headers.get("content-type", "application/octet-stream").split(";", 1)[0].strip()
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"Media exceeds maximum allowed size ({max_bytes} bytes).")
                    chunks.append(chunk)
                return (b"".join(chunks), ctype)

        if self._client is not None:
            return _do_stream(self._client)
        with httpx.Client() as client:
            return _do_stream(client)
