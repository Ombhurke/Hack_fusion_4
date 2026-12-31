"""Twilio `X-Twilio-Signature` validation and SSRF-safe media URL verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
from collections.abc import Mapping
from urllib.parse import urlparse


def compute_twilio_signature(
    *,
    auth_token: str,
    full_url: str,
    params: Mapping[str, str],
) -> str:
    """Compute official Twilio HMAC-SHA1 signature (`base64(hmac_sha1(token, url + sorted_kv))`)."""
    data = full_url
    for key in sorted(params.keys()):
        data += f"{key}{params[key]}"
    digest = hmac.new(
        auth_token.encode("utf-8"),
        data.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_twilio_signature(
    *,
    auth_token: str | None,
    full_url: str | None,
    params: Mapping[str, str],
    provided_signature: str | None,
) -> bool:
    """Validate Twilio webhook signature (uses official SDK when installed, else exact spec)."""
    if not auth_token or not full_url or not provided_signature:
        return False
    # Prefer official SDK RequestValidator when present in environment.
    try:
        from twilio.request_validator import RequestValidator  # type: ignore[import-not-found]

        return bool(RequestValidator(auth_token).validate(full_url, dict(params), provided_signature))
    except ImportError:
        expected = compute_twilio_signature(
            auth_token=auth_token,
            full_url=full_url,
            params=params,
        )
        return hmac.compare_digest(expected, provided_signature.strip())


def is_allowed_twilio_media_url(
    url: str | None,
    *,
    allowed_hosts: str = "api.twilio.com,media.twiliocdn.com",
) -> tuple[bool, str]:
    """Verify media URL uses HTTPS on an explicitly allowed Twilio CDN host (SSRF guard)."""
    if not url or not url.strip():
        return (False, "empty_media_url")
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        return (False, "media_url_must_use_https")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return (False, "missing_media_host")
    # Reject raw IP literals (prevents loopback / link-local / metadata SSRF).
    try:
        ipaddress.ip_address(host)
        return (False, "ip_literal_media_host_forbidden")
    except ValueError:
        pass
    allowed = {h.strip().lower() for h in allowed_hosts.split(",") if h.strip()}
    if host not in allowed and not any(host.endswith(f".{h}") for h in allowed):
        return (False, f"disallowed_media_host:{host}")
    return (True, "allowed")


def mask_e164(phone: str | None) -> str | None:
    """Mask phone number for safe logs and officer/admin summaries."""
    if not phone:
        return None
    s = phone.strip()
    if s.lower().startswith("whatsapp:"):
        s = s[9:].strip()
    if len(s) <= 5:
        return "***"
    return f"{s[:3]}****{s[-3:]}"


def compute_meta_signature(*, app_secret: str, raw_body: bytes) -> str:
    """Compute Meta `X-Hub-Signature-256` HMAC-SHA256 digest (`sha256=<hex>`)."""
    digest = hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def verify_meta_signature(
    *,
    app_secret: str | None,
    raw_body: bytes,
    provided_signature: str | None,
) -> bool:
    """Validate Meta `X-Hub-Signature-256` against exact raw request bytes (fail-closed)."""
    if not app_secret or not provided_signature:
        return False
    sig = provided_signature.strip()
    if not sig.startswith("sha256=") or len(sig) != 71:
        return False
    expected = compute_meta_signature(app_secret=app_secret.strip(), raw_body=raw_body)
    return hmac.compare_digest(expected.lower(), sig.lower())


def verify_meta_hub_challenge(
    *,
    mode: str | None,
    verify_token: str | None,
    expected_token: str | None,
    challenge: str | None,
) -> str | None:
    """Validate Meta GET webhook subscription handshake (constant-time token compare)."""
    if (mode or "").strip() != "subscribe":
        return None
    exp = (expected_token or "").strip()
    got = (verify_token or "").strip()
    if not exp or not got or not challenge:
        return None
    if not hmac.compare_digest(exp.encode("utf-8"), got.encode("utf-8")):
        return None
    return challenge


def is_allowed_meta_media_url(
    url: str | None,
    *,
    allowed_hosts: str = "lookaside.fbsbx.com,graph.facebook.com",
) -> tuple[bool, str]:
    """Verify Meta Graph media URL uses HTTPS on an allowed Meta host (SSRF guard)."""
    return is_allowed_twilio_media_url(url, allowed_hosts=allowed_hosts)
