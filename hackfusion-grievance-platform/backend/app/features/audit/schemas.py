"""Pydantic v2 DTOs and metadata sanitization for immutable audit events (LS-204 P1)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AuditActorKind = Literal["citizen", "officer", "supervisor", "agent", "system"]
AuditOutcome = Literal["SUCCEEDED", "DENIED", "FAILED"]

_FORBIDDEN_METADATA_FRAGMENTS: tuple[str, ...] = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "email",
    "phone",
    "mobile",
    "raw_complaint_text",
    "complaint_text",
    "description",
    "exact_point",
    "latitude",
    "longitude",
    "reporter_display_name",
    "reporter_contact_hint",
)


def _strip_control_chars(value: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value).strip()


def _is_forbidden_key(key: str) -> bool:
    lowered = key.strip().lower()
    return any(fragment in lowered for fragment in _FORBIDDEN_METADATA_FRAGMENTS)


def _sanitize_value(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "[TRUNCATED]"
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        return _strip_control_chars(value)[:240]
    if isinstance(value, list | tuple):
        return [_sanitize_value(item, depth + 1) for item in list(value)[:20]]
    if isinstance(value, dict):
        return sanitize_audit_metadata(value, _depth=depth + 1)
    return _strip_control_chars(str(value))[:240]


def sanitize_audit_metadata(
    raw: dict[str, Any] | None,
    *,
    _depth: int = 0,
) -> dict[str, Any]:
    """Strip sensitive/PII keys and control bytes so audit metadata stays safe."""
    if not raw or _depth > 4:
        return {}
    cleaned: dict[str, Any] = {}
    for raw_key, val in list(raw.items())[:30]:
        key = _strip_control_chars(str(raw_key))[:64]
        if not key or _is_forbidden_key(key):
            continue
        cleaned[key] = _sanitize_value(val, _depth)
    return cleaned


class AuditEventInput(BaseModel):
    """Server-side append-only audit event payload."""

    model_config = ConfigDict(extra="forbid")

    grievance_id: uuid.UUID | None = None
    actor_user_id: uuid.UUID | None = None
    actor_kind: AuditActorKind
    action: str = Field(..., min_length=3, max_length=80)
    target_table: str = Field(..., min_length=3, max_length=80)
    target_id: str = Field(..., min_length=1, max_length=120)
    policy_version: str | None = Field(default=None, max_length=64)
    outcome: AuditOutcome = "SUCCEEDED"
    safe_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("action", "target_table", "target_id")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        cleaned = _strip_control_chars(value)
        if not cleaned:
            raise ValueError("Audit identifier fields cannot be blank.")
        return cleaned

    @field_validator("safe_metadata", mode="before")
    @classmethod
    def _clean_metadata(cls, value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("safe_metadata must be a JSON object.")
        return sanitize_audit_metadata(value)


class AuditEventItem(BaseModel):
    """Read-only projection of an immutable app.audit_events record."""

    id: uuid.UUID
    grievance_id: uuid.UUID | None
    actor_user_id: uuid.UUID | None
    actor_kind: AuditActorKind
    action: str
    target_table: str
    target_id: str
    policy_version: str | None
    outcome: AuditOutcome
    safe_metadata: dict[str, Any]
    occurred_at: datetime


class AuditEventListResponse(BaseModel):
    """Chronological read-only audit trail for a citizen-owned grievance."""

    grievance_id: uuid.UUID
    tracking_ref: str
    items: list[AuditEventItem]


def build_ai_system_audit_metadata(
    *,
    model: str,
    confidence: float | None,
    reasoning: str,
    specialist_id: str,
    specialist_role: str | None = None,
    case_id: str | None = None,
    department_id: str | None = None,
    version: int | None = None,
    epoch: int | None = None,
    specialist_revision: str | None = None,
    idempotency_key: str | None = None,
    policy_rule: str | None = None,
    source_ids: list[str] | tuple[str, ...] = (),
    tool_calls: list[str] | tuple[str, ...] = (),
    timestamp: datetime | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build HackFusion-compliant `AI_SYSTEM` metadata sanitized for `app.audit_events`.

    Preserves PostgreSQL's `actor_kind IN ('citizen','officer','supervisor','agent','system')`
    CHECK constraint while carrying the full required `AI_SYSTEM` audit structure inside
    `safe_metadata` (zero hidden chain-of-thought, zero PII, honest `confidence=None` for
    deterministic steps rather than inventing probabilistic scores).
    """
    from datetime import UTC
    from datetime import datetime as _dt

    ts = (timestamp or _dt.now(UTC)).isoformat()
    payload: dict[str, Any] = {
        "actor": "AI_SYSTEM",
        "model": _strip_control_chars(str(model or "deterministic-policy-v1"))[:120],
        "confidence": (
            round(max(0.0, min(1.0, float(confidence))), 3)
            if confidence is not None
            else None
        ),
        "confidence_is_deterministic": confidence is None,
        "timestamp": ts,
        "reasoning": _strip_control_chars(str(reasoning or ""))[:240],
        "specialist_id": _strip_control_chars(str(specialist_id))[:64],
    }
    if specialist_role:
        payload["specialist_role"] = _strip_control_chars(str(specialist_role))[:80]
    if case_id:
        payload["case_id"] = _strip_control_chars(str(case_id))[:120]
    if department_id:
        payload["department_id"] = _strip_control_chars(str(department_id))[:64]
    if version is not None:
        payload["version"] = int(version)
    if epoch is not None:
        payload["epoch"] = int(epoch)
    if specialist_revision:
        payload["specialist_revision"] = _strip_control_chars(str(specialist_revision))[:64]
    if idempotency_key:
        payload["idempotency_key"] = _strip_control_chars(str(idempotency_key))[:120]
    if policy_rule:
        payload["policy_rule"] = _strip_control_chars(str(policy_rule))[:80]
    if source_ids:
        payload["source_ids"] = [str(s)[:80] for s in list(source_ids)[:12]]
    if tool_calls:
        payload["tool_calls"] = [str(t)[:80] for t in list(tool_calls)[:12]]
    if extra:
        for k, v in extra.items():
            if k not in payload:
                payload[k] = v
    return sanitize_audit_metadata(payload)
