"""Strict Meta WhatsApp Cloud API webhook payload parser and normalizer.

Verifies `object == 'whatsapp_business_account'` and exact `metadata.phone_number_id`
match so cross-account or misconfigured webhook events are never accepted. Extracts
both inbound messages (text, template quick-reply button, interactive reply, media)
and outbound delivery status updates (with Meta pricing metadata for cost ledger
reconciliation).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.features.ai_case.guardrails import redact_secrets
from app.features.whatsapp.schemas import normalize_e164


@dataclass(frozen=True)
class NormalizedMetaMediaItem:
    media_id: str
    mime_type: str
    filename: str | None = None
    sha256: str | None = None


@dataclass(frozen=True)
class NormalizedMetaInboundMessage:
    message_id: str
    phone_number_id: str
    from_e164: str | None
    body_text: str
    button_payload: str | None
    reply_to_message_id: str | None
    message_type: str
    provider_timestamp: datetime
    media_items: tuple[NormalizedMetaMediaItem, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class NormalizedMetaStatusEvent:
    message_id: str
    phone_number_id: str
    recipient_e164: str | None
    raw_status: str
    provider_timestamp: datetime
    error_code: str | None = None
    error_title: str | None = None
    pricing_billable: bool | None = None
    pricing_category: str | None = None
    pricing_model: str | None = None


@dataclass(frozen=True)
class ParsedMetaWebhookEnvelope:
    accepted: bool
    inbound_messages: tuple[NormalizedMetaInboundMessage, ...]
    status_events: tuple[NormalizedMetaStatusEvent, ...]
    ignored_mismatched_phone_ids: int = 0
    reason: str = ""


def _parse_unix_ts(raw: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(str(raw).strip()), tz=UTC)
    except (TypeError, ValueError, OSError):
        return datetime.now(UTC)


def _normalize_meta_phone(raw: Any) -> str | None:
    if not raw:
        return None
    s = str(raw).strip()
    if s and not s.startswith("+"):
        s = f"+{s}"
    return normalize_e164(s)


def parse_meta_webhook_payload(
    payload: dict[str, Any],
    *,
    expected_phone_number_id: str | None,
) -> ParsedMetaWebhookEnvelope:
    """Parse and validate a Meta Cloud API `messages` webhook JSON payload."""
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return ParsedMetaWebhookEnvelope(
            accepted=False,
            inbound_messages=(),
            status_events=(),
            reason="unsupported_webhook_object",
        )
    exp_pid = (expected_phone_number_id or "").strip()
    if not exp_pid:
        return ParsedMetaWebhookEnvelope(
            accepted=False,
            inbound_messages=(),
            status_events=(),
            reason="missing_configured_phone_number_id",
        )

    inbound: list[NormalizedMetaInboundMessage] = []
    statuses: list[NormalizedMetaStatusEvent] = []
    mismatched = 0

    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict) or change.get("field") != "messages":
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            meta = value.get("metadata") if isinstance(value.get("metadata"), dict) else {}
            pid = str(meta.get("phone_number_id") or "").strip()
            if not pid or pid != exp_pid:
                mismatched += 1
                continue

            for msg in value.get("messages") or []:
                if not isinstance(msg, dict):
                    continue
                msg_id = str(msg.get("id") or "").strip()
                if not msg_id:
                    continue
                mtype = str(msg.get("type") or "unknown").strip().lower()
                from_e164 = _normalize_meta_phone(msg.get("from"))
                ctx = msg.get("context") if isinstance(msg.get("context"), dict) else {}
                reply_to = str(ctx.get("id") or "").strip() or None
                ts = _parse_unix_ts(msg.get("timestamp"))

                body_text = ""
                button_payload: str | None = None
                media_items: list[NormalizedMetaMediaItem] = []

                if mtype == "text":
                    t_obj = msg.get("text") if isinstance(msg.get("text"), dict) else {}
                    body_text = str(t_obj.get("body") or "")
                elif mtype == "button":
                    b_obj = msg.get("button") if isinstance(msg.get("button"), dict) else {}
                    button_payload = str(b_obj.get("payload") or "").strip() or None
                    body_text = str(b_obj.get("text") or button_payload or "")
                elif mtype == "interactive":
                    i_obj = msg.get("interactive") if isinstance(msg.get("interactive"), dict) else {}
                    itype = str(i_obj.get("type") or "").lower()
                    if itype == "button_reply" and isinstance(i_obj.get("button_reply"), dict):
                        br = i_obj["button_reply"]
                        button_payload = str(br.get("id") or "").strip() or None
                        body_text = str(br.get("title") or button_payload or "")
                    elif itype == "list_reply" and isinstance(i_obj.get("list_reply"), dict):
                        lr = i_obj["list_reply"]
                        button_payload = str(lr.get("id") or "").strip() or None
                        body_text = str(lr.get("title") or button_payload or "")
                elif mtype in {"image", "document", "audio", "video"}:
                    m_obj = msg.get(mtype) if isinstance(msg.get(mtype), dict) else {}
                    mid = str(m_obj.get("id") or "").strip()
                    mime = str(m_obj.get("mime_type") or "application/octet-stream").strip().lower()
                    fname = str(m_obj.get("filename") or "").strip() or None
                    m_sha = str(m_obj.get("sha256") or "").strip() or None
                    body_text = str(m_obj.get("caption") or "")
                    if mid:
                        media_items.append(
                            NormalizedMetaMediaItem(
                                media_id=mid,
                                mime_type=mime[:120],
                                filename=fname[:160] if fname else None,
                                sha256=m_sha[:128] if m_sha else None,
                            )
                        )

                inbound.append(
                    NormalizedMetaInboundMessage(
                        message_id=msg_id,
                        phone_number_id=pid,
                        from_e164=from_e164,
                        body_text=redact_secrets(body_text)[:1600],
                        button_payload=button_payload[:200] if button_payload else None,
                        reply_to_message_id=reply_to,
                        message_type=mtype,
                        provider_timestamp=ts,
                        media_items=tuple(media_items),
                    )
                )

            for st in value.get("statuses") or []:
                if not isinstance(st, dict):
                    continue
                msg_id = str(st.get("id") or "").strip()
                raw_status = str(st.get("status") or "").strip().lower()
                if not msg_id or not raw_status:
                    continue
                errs = st.get("errors") if isinstance(st.get("errors"), list) else []
                first_err = errs[0] if (errs and isinstance(errs[0], dict)) else {}
                err_code = str(first_err.get("code") or "").strip() or None
                err_title = str(first_err.get("title") or first_err.get("message") or "").strip() or None
                pricing = st.get("pricing") if isinstance(st.get("pricing"), dict) else {}
                billable_val = pricing.get("billable")
                billable = bool(billable_val) if isinstance(billable_val, bool) else None
                statuses.append(
                    NormalizedMetaStatusEvent(
                        message_id=msg_id,
                        phone_number_id=pid,
                        recipient_e164=_normalize_meta_phone(st.get("recipient_id")),
                        raw_status=raw_status,
                        provider_timestamp=_parse_unix_ts(st.get("timestamp")),
                        error_code=err_code[:64] if err_code else None,
                        error_title=redact_secrets(err_title)[:200] if err_title else None,
                        pricing_billable=billable,
                        pricing_category=(
                            str(pricing.get("category") or "").strip()[:64] or None
                        ),
                        pricing_model=(
                            str(pricing.get("pricing_model") or "").strip()[:64] or None
                        ),
                    )
                )

    return ParsedMetaWebhookEnvelope(
        accepted=True,
        inbound_messages=tuple(inbound),
        status_events=tuple(statuses),
        ignored_mismatched_phone_ids=mismatched,
        reason="ok" if (inbound or statuses or not mismatched) else "phone_number_id_mismatch",
    )
