"""Hard backend security, isolation, access-control, and redaction guards for Nyaya Module 1."""

from __future__ import annotations

import re
import uuid
from typing import Any

PROTECTED_TRACKS = frozenset({"SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"})

_SENSITIVE_KEYS = frozenset(
    {
        "complaint_text",
        "raw_text",
        "description",
        "message",
        "email",
        "phone",
        "whatsapp_phone",
        "citizen_email",
        "citizen_phone",
        "citizen_name",
        "full_name",
        "display_name",
        "address",
        "precise_location",
        "latitude",
        "longitude",
        "lat",
        "lng",
        "lon",
        "gps",
        "password",
        "token",
        "access_token",
        "secret",
        "authorization",
        "confidential_storage_key",
    }
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")


def is_nyaya_protected_track(routing_track: str | None) -> bool:
    return (routing_track or "").strip().upper() in PROTECTED_TRACKS


def assert_contractor_dispatch_allowed(grievance: dict[str, Any]) -> bool:
    """Block sensitive/uncertain Nyaya cases from ordinary contractor assignment."""
    return not (
        bool(grievance.get("nyaya_protected_case"))
        or is_nyaya_protected_track(grievance.get("nyaya_routing_track"))
    )


def assert_work_order_allowed(grievance: dict[str, Any]) -> bool:
    """Block sensitive/uncertain Nyaya cases from ordinary work-order generation."""
    return assert_contractor_dispatch_allowed(grievance)


def assert_public_feed_visible(grievance: dict[str, Any]) -> bool:
    """Block sensitive/uncertain Nyaya cases from public maps, dashboards, and feeds."""
    if bool(grievance.get("nyaya_protected_case")):
        return False
    if is_nyaya_protected_track(grievance.get("nyaya_routing_track")):
        return False
    if bool(grievance.get("identity_hiding")):
        return False
    return True


def assert_auto_duplicate_link_allowed(grievance: dict[str, Any]) -> bool:
    """Block automatic duplicate linking for sensitive/uncertain Nyaya cases."""
    return not (
        bool(grievance.get("nyaya_protected_case"))
        or is_nyaya_protected_track(grievance.get("nyaya_routing_track"))
    )


def assert_citizen_voting_allowed(grievance: dict[str, Any]) -> bool:
    """Block citizen majority voting/support groups for sensitive/uncertain Nyaya cases."""
    return not (
        bool(grievance.get("nyaya_protected_case"))
        or is_nyaya_protected_track(grievance.get("nyaya_routing_track"))
    )


def assert_auto_close_allowed(grievance: dict[str, Any]) -> bool:
    """Never permit automatic or 7-day silence-based resolution for Nyaya cases."""
    if bool(grievance.get("nyaya_protected_case")):
        return False
    if is_nyaya_protected_track(grievance.get("nyaya_routing_track")):
        return False
    if bool(grievance.get("is_sensitive")):
        return False
    return bool(grievance.get("auto_resolution_allowed", False))


def assert_external_comms_allowed(
    grievance: dict[str, Any],
    *,
    authorized_nyaya_actor: bool = False,
) -> bool:
    """Block unauthorized external communication (email/WhatsApp/voice/AI cloud)."""
    if bool(grievance.get("nyaya_protected_case")) or is_nyaya_protected_track(
        grievance.get("nyaya_routing_track")
    ):
        return bool(authorized_nyaya_actor)
    return True


def can_access_protected_case(
    *,
    actor_user_id: uuid.UUID,
    actor_role: str,
    case_owner_id: uuid.UUID,
    is_nyaya_specialist: bool = False,
) -> bool:
    """Strict case-level authorization for sensitive Nyaya cases.

    Ordinary officers AND ordinary platform administrators do NOT automatically
    gain access to confidential complaint details.
    """
    if actor_user_id == case_owner_id:
        return True
    if is_nyaya_specialist:
        return True
    # Explicitly deny ordinary 'officer', 'admin', and other 'citizen' actors
    _ = actor_role
    return False


def _scrub_string(value: str) -> str:
    value = _EMAIL_RE.sub("[REDACTED_EMAIL]", value)
    value = _PHONE_RE.sub("[REDACTED_PHONE]", value)
    return value


def redact_nyaya_payload(payload: Any) -> Any:
    """Recursively strip confidential complaint content, PII, and precise GPS."""
    if isinstance(payload, dict):
        sanitized: dict[str, Any] = {}
        for k, v in payload.items():
            key_lower = str(k).strip().lower()
            if key_lower in _SENSITIVE_KEYS:
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = redact_nyaya_payload(v)
        return sanitized
    if isinstance(payload, list):
        return [redact_nyaya_payload(item) for item in payload]
    if isinstance(payload, str):
        return _scrub_string(payload)
    return payload
