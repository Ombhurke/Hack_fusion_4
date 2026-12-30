"""Cryptographic token, webhook signature, E.164 phone & contact-hours helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import Settings

_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")
_DIGITS_RE = re.compile(r"\D+")


class CommunicationAuthError(PermissionError):
    """Raised when an internal token, action token, or webhook signature is invalid."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    pad = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + pad)


def issue_action_token(
    *,
    secret: str,
    assignment_id: str,
    worker_id: str,
    action: str,
    ttl_hours: int = 24,
    now_epoch: int | None = None,
) -> str:
    """Issue an HMAC-SHA256 signed expiring token scoped to one assignment/worker/action."""
    if not secret or len(secret) < 16:
        raise ValueError("COMMUNICATIONS_ACTION_TOKEN_SECRET must be at least 16 characters.")
    issued = int(now_epoch if now_epoch is not None else time.time())
    payload = {
        "aid": assignment_id,
        "wid": worker_id,
        "act": action.upper(),
        "iat": issued,
        "exp": issued + max(1, int(ttl_hours)) * 3600,
    }
    body_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(secret.encode("utf-8"), body_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{body_b64}.{_b64url_encode(sig)}"


def verify_action_token(
    *,
    secret: str,
    token: str,
    now_epoch: int | None = None,
) -> dict[str, Any]:
    """Verify HMAC-SHA256 signature and expiration of a worker action token."""
    if not secret:
        raise CommunicationAuthError("Action token verification secret is not configured.")
    parts = (token or "").strip().split(".")
    if len(parts) != 2:
        raise CommunicationAuthError("Malformed action token.")
    body_b64, sig_b64 = parts
    expected_sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), body_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected_sig, sig_b64):
        raise CommunicationAuthError("Invalid action token signature.")
    try:
        payload = json.loads(_b64url_decode(body_b64).decode("utf-8"))
    except Exception as exc:
        raise CommunicationAuthError("Invalid action token payload.") from exc
    if not isinstance(payload, dict):
        raise CommunicationAuthError("Invalid action token payload.")
    now_ts = int(now_epoch if now_epoch is not None else time.time())
    exp = int(payload.get("exp") or 0)
    if exp <= now_ts:
        raise CommunicationAuthError("Action token has expired.")
    action = str(payload.get("act") or "").upper()
    if action not in {"ACCEPT", "DECLINE", "CLARIFY"}:
        raise CommunicationAuthError("Action token grants an unsupported action.")
    if not payload.get("aid") or not payload.get("wid"):
        raise CommunicationAuthError("Action token is missing assignment/worker scope.")
    return payload


def verify_internal_service_token(*, expected: str | None, provided: str | None) -> None:
    """Constant-time verification of internal service-to-service Bearer token."""
    if not expected or not expected.strip():
        raise CommunicationAuthError("COMMUNICATIONS_INTERNAL_TOKEN is not configured.")
    raw = (provided or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    if not raw or not hmac.compare_digest(expected.strip(), raw):
        raise CommunicationAuthError("Invalid internal communication service token.")


def sign_n8n_webhook_payload(*, secret: str, raw_body: bytes, timestamp: str) -> str:
    """Produce HMAC-SHA256 signature header for outbound FastAPI -> n8n webhook requests."""
    msg = f"{timestamp}.".encode("ascii") + raw_body
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def verify_n8n_webhook_signature(
    *,
    secret: str | None,
    raw_body: bytes,
    signature_header: str | None,
    tolerance_seconds: int = 300,
    now_epoch: int | None = None,
) -> tuple[int, str]:
    """Verify LokSuno HMAC-SHA256 `X-LokSuno-Signature` (`t=<unix>,v1=<64-hex>`).

    Returns ``(timestamp, body_sha256_hex)`` on success; raises ``CommunicationAuthError``
    without including the secret, signature, or raw body in the error message.
    """
    clean_secret = (secret or "").strip()
    if len(clean_secret) < 16:
        raise CommunicationAuthError("N8N_WEBHOOK_SECRET is not configured.")
    raw_sig = (signature_header or "").strip()
    if not raw_sig:
        raise CommunicationAuthError("Missing X-LokSuno-Signature header.")
    parts: dict[str, str] = {}
    for item in raw_sig.split(","):
        if "=" not in item:
            raise CommunicationAuthError("Malformed X-LokSuno-Signature header.")
        k, v = item.split("=", 1)
        parts[k.strip()] = v.strip()
    ts_str = parts.get("t", "")
    v1 = parts.get("v1", "")
    if not ts_str.isdigit() or not re.fullmatch(r"[a-fA-F0-9]{64}", v1):
        raise CommunicationAuthError("Malformed X-LokSuno-Signature header.")
    ts = int(ts_str)
    now_ts = int(now_epoch if now_epoch is not None else time.time())
    if abs(now_ts - ts) > max(1, int(tolerance_seconds)):
        raise CommunicationAuthError("Stale X-LokSuno-Signature timestamp.")
    msg = f"{ts_str}.".encode("ascii") + raw_body
    expected = hmac.new(clean_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, v1.lower()):
        raise CommunicationAuthError("Invalid X-LokSuno-Signature digest.")
    return ts, hashlib.sha256(raw_body).hexdigest()


def verify_twilio_signature(
    *,
    auth_token: str | None,
    url: str,
    params: dict[str, str],
    signature_header: str | None,
) -> bool:
    """Validate official Twilio `X-Twilio-Signature` (HMAC-SHA1 over URL + sorted params)."""
    if not auth_token or not signature_header:
        return False
    data = url
    for key in sorted(params.keys()):
        data += f"{key}{params[key]}"
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature_header.strip())


def verify_elevenlabs_signature(
    *,
    webhook_secret: str | None,
    raw_body: bytes,
    signature_header: str | None,
    tolerance_seconds: int = 300,
    now_epoch: int | None = None,
) -> bool:
    """Validate official ElevenLabs `ElevenLabs-Signature` (`t=<unix>,v0=<hex>`)."""
    if not webhook_secret or not signature_header:
        return False
    parts: dict[str, str] = {}
    for item in signature_header.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            parts[k.strip()] = v.strip()
    ts_str = parts.get("t", "")
    v0 = parts.get("v0", "")
    if not ts_str.isdigit() or not v0:
        return False
    ts = int(ts_str)
    now_ts = int(now_epoch if now_epoch is not None else time.time())
    if abs(now_ts - ts) > tolerance_seconds:
        return False
    signed = f"{ts}.".encode("ascii") + raw_body
    expected = hmac.new(webhook_secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v0)


def normalize_e164_phone(raw_phone: str | None, *, default_country_code: str = "+91") -> str | None:
    """Normalize valid phone numbers into strict E.164 format; return None if invalid."""
    if not raw_phone:
        return None
    cleaned = raw_phone.strip()
    if cleaned.lower().startswith("whatsapp:"):
        cleaned = cleaned[9:].strip()
    if cleaned.startswith("+"):
        candidate = "+" + _DIGITS_RE.sub("", cleaned[1:])
        return candidate if _E164_RE.match(candidate) else None
    digits = _DIGITS_RE.sub("", cleaned)
    if len(digits) == 10 and digits[0] in "6789":
        candidate = f"{default_country_code}{digits}"
        return candidate if _E164_RE.match(candidate) else None
    if len(digits) == 12 and digits.startswith("91"):
        candidate = f"+{digits}"
        return candidate if _E164_RE.match(candidate) else None
    return None


def is_within_contact_hours(
    settings: Settings,
    *,
    at_time: datetime | None = None,
) -> bool:
    """Return True iff `at_time` falls within permitted local worker calling hours."""
    tz_name = (getattr(settings, "worker_contact_tz", None) or "Asia/Kolkata").strip()
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    ref = at_time or datetime.now(UTC)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    local_dt = ref.astimezone(tz)
    start_h = max(0, min(23, int(getattr(settings, "worker_contact_start_hour", 8))))
    end_h = max(1, min(24, int(getattr(settings, "worker_contact_end_hour", 20))))
    return start_h <= local_dt.hour < end_h
