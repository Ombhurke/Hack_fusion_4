"""Strict role-scoped and external-export redaction for A10 traces."""

from __future__ import annotations

import re
from datetime import datetime

from contracts.v4.c7_notices_and_traces import C7ExternalSanitizedTrace

from .schemas import RoleRedactionView, UnifiedExecutionTraceRecord

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"\b(?:\+?91[-\s]?)?[6-9]\d{9}\b")
_SECRET_RE = re.compile(r"(?:sk-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]+|AIza[A-Za-z0-9_-]{8,})")
_GPS_RE = re.compile(r"[-+]?\d{1,2}\.\d{4,}\s*,\s*[-+]?\d{1,3}\.\d{4,}")

_FORBIDDEN_FIELDS = frozenset(
    {
        "raw_prompt",
        "system_prompt",
        "chain_of_thought",
        "thought",
        "secret",
        "api_key",
        "token",
        "citizen_email",
        "citizen_phone",
        "gps",
        "latitude",
        "longitude",
        "private_complaint",
    }
)


def sanitize_trace_summary(raw_text: str, *, max_len: int = 320) -> str:
    """Strip emails, phone numbers, credentials, and high-precision GPS from trace strings."""
    cleaned = _EMAIL_RE.sub("[redacted-email]", raw_text)
    cleaned = _PHONE_RE.sub("[redacted-phone]", cleaned)
    cleaned = _SECRET_RE.sub("[redacted-secret]", cleaned)
    cleaned = _GPS_RE.sub("[redacted-coords]", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned or "Operational trace summary unavailable."


def redact_trace_for_role(
    record: UnifiedExecutionTraceRecord,
    *,
    role_scope: RoleRedactionView,
) -> UnifiedExecutionTraceRecord:
    """Apply role-specific redaction without leaking private reasoning, PII, or credentials."""
    if role_scope == "public_synthetic_sanitized" and (
        not record.is_synthetic or not record.approved_for_external_export
    ):
        raise ValueError(
            "EXTERNAL_EXPORT_BLOCKED: Public trace viewer accepts only synthetic approved traces."
        )

    sanitized_receipts: list[dict[str, str]] = []
    for receipt in record.tool_receipts:
        safe_item: dict[str, str] = {}
        for k, v in receipt.items():
            if k.lower() in _FORBIDDEN_FIELDS:
                continue
            if role_scope == "citizen_owner" and k.lower() in {"internal_actor_id", "node_debug"}:
                continue
            safe_item[k] = sanitize_trace_summary(v, max_len=160)
        sanitized_receipts.append(safe_item)

    safe_events = (
        [e for e in record.recovery_events if "internal" not in e.lower()]
        if role_scope == "citizen_owner"
        else [sanitize_trace_summary(e, max_len=160) for e in record.recovery_events]
    )

    return record.model_copy(
        update={
            "tool_receipts": sanitized_receipts,
            "recovery_events": safe_events,
            "private_summary_redacted": sanitize_trace_summary(record.private_summary_redacted),
            "source_limitations": [
                sanitize_trace_summary(s, max_len=180) for s in record.source_limitations
            ],
        }
    )


def build_c7_sanitized_trace(
    record: UnifiedExecutionTraceRecord,
    *,
    action_id: str,
    trace_id: str,
    occurred_at: datetime,
) -> C7ExternalSanitizedTrace:
    """Construct strict C7ExternalSanitizedTrace strictly from approved synthetic trace data."""
    if not record.is_synthetic or not record.approved_for_external_export:
        raise ValueError(
            "EXTERNAL_EXPORT_BLOCKED: Only synthetic approved traces can be exported externally."
        )
    return C7ExternalSanitizedTrace(
        action_id=action_id,
        trace_id=trace_id,
        epoch=record.correlation.epoch,
        visibility="public_synthetic_sanitized",
        redacted_summary=sanitize_trace_summary(record.private_summary_redacted, max_len=480),
        executed_tools=[sanitize_trace_summary(t, max_len=80) for t in record.executed_tools],
        decision_rule_id=record.decision_rule_id,
        occurred_at=occurred_at,
        no_private_payload=True,
    )
