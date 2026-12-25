"""Shared canonical types, virtual clock, rule IDs, and forward-compatibility helpers (A01)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

V4_CONTRACT_VERSION = "1.0.0"
IST_ZONE = ZoneInfo("Asia/Kolkata")
PILOT_FREEZE_INSTANT = datetime(2026, 12, 25, 9, 0, 0, tzinfo=IST_ZONE)


class StrictV4Model(BaseModel):
    """Strict producer/validator model rejecting unknown fields or enum values."""

    model_config = ConfigDict(extra="forbid")


class ForwardCompatibleV4Model(BaseModel):
    """Forward-compatible consumer model accepting additive non-breaking fields safely."""

    model_config = ConfigDict(extra="ignore")


class ContractRejectionError(ValueError):
    """Raised when an unknown required enum, stale epoch/version, or digest mismatch fails."""

    def __init__(self, code: ContractErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


LocaleCode = Literal["en", "hi", "mr"]

CanonicalCaseStatus = Literal[
    "DRAFT",
    "SUBMITTED",
    "TRIAGE_PENDING",
    "NEEDS_CLARIFICATION",
    "ASSIGNED",
    "IN_PROGRESS",
    "RESOLUTION_PENDING_REVIEW",
    "RESOLVED",
    "REOPENED",
    "CLOSED",
]

DecisionRuleId = Literal[
    "R00",  # Scope / obsolete epoch / changed approval
    "R01",  # Risk / urgent / sensitive / identity-restricted
    "R02",  # Owner / missing authority or task owner
    "R03",  # Proof / incomplete or contradictory evidence
    "R04",  # Dissent / recorded correction or unresolved claim
    "R05",  # Waiting / active consultation or observation
    "R06",  # Review / missing, stale, or conflicted review
    "R07",  # Silence / no response distinct from unreachable
    "R08",  # Digital / permitted routine digital auto-correction
    "R09",  # Physical / verified human decision + all gates
    "R10",  # Await officer approval when ready
    "R99",  # Invalid / unsupported state fallback -> human reviewer
]

ContractErrorCode = Literal[
    "UNKNOWN_REQUIRED_ENUM",
    "STALE_CASE_EPOCH",
    "STALE_REVISION",
    "SCOPE_MISMATCH",
    "DIGEST_MISMATCH",
    "DUPLICATE_EVENT",
    "CONTRACT_EXPIRED",
    "NO_ELIGIBLE_CONTRACTOR",
    "MISSING_REQUIRED_PROOF",
    "DEPENDENCY_CYCLE_DETECTED",
    "PREREQUISITE_NOT_MET",
    "POLICY_RESTRICTED",
    "PROVIDER_UNAVAILABLE",
]


class V4ErrorEnvelope(StrictV4Model):
    """Typed error returned across C1-C7 interfaces."""

    error_code: ContractErrorCode
    message: str = Field(min_length=3, max_length=500)
    rule_id: DecisionRuleId | None = None
    retryable: bool = False
    case_id: str | None = None
    expected_version: int | None = None
    actual_version: int | None = None


class VirtualClock:
    """Deterministic virtual clock anchored in Asia/Kolkata (default: 2026-12-25 IST)."""

    def __init__(self, initial_time: datetime = PILOT_FREEZE_INSTANT) -> None:
        if initial_time.tzinfo is None:
            self._now = initial_time.replace(tzinfo=IST_ZONE)
        else:
            self._now = initial_time.astimezone(IST_ZONE)

    def now(self) -> datetime:
        return self._now

    def advance(
        self,
        *,
        days: int = 0,
        hours: int = 0,
        minutes: int = 0,
        seconds: int = 0,
    ) -> datetime:
        self._now = self._now + timedelta(
            days=days,
            hours=hours,
            minutes=minutes,
            seconds=seconds,
        )
        return self._now
