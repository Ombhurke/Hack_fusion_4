"""C5 Decision Packet & Independent Review Receipt Contract (A08 <-> B07)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import Field

from contracts.v4.common import (
    V4_CONTRACT_VERSION,
    ContractRejectionError,
    DecisionRuleId,
    ForwardCompatibleV4Model,
    StrictV4Model,
)

ReviewDecisionKind = Literal[
    "accept",
    "request_correction",
    "require_site_inspection",
    "escalate",
]


def compute_c5_packet_digest(
    *,
    packet_id: str,
    version: int,
    case_id: str,
    epoch: int,
    rule_id: DecisionRuleId,
    blockers: list[str],
) -> str:
    """Deterministic SHA-256 digest binding reviewer decision strictly to frozen packet facts."""
    payload = json.dumps(
        {
            "packet_id": packet_id,
            "version": version,
            "case_id": case_id,
            "epoch": epoch,
            "rule_id": rule_id,
            "blockers": sorted(blockers),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class C5DecisionPacket(StrictV4Model):
    """Frozen decision packet issued by A08 for B07 independent inspection or officer commit."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    packet_id: str = Field(min_length=4, max_length=128)
    version: int = Field(ge=1)
    case_id: str = Field(min_length=4, max_length=128)
    epoch: int = Field(ge=1)
    rule_id: DecisionRuleId
    blockers: list[str] = Field(default_factory=list)
    allowed_actions: list[str] = Field(default_factory=list)
    digest: str = Field(min_length=32, max_length=128)
    requires_independent_review: bool = False


class C5ReviewDecisionReceipt(StrictV4Model):
    """Scoped reviewer decision bound by digest and expiry returned by B07 to A08."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    packet_id: str = Field(min_length=4, max_length=128)
    version: int = Field(ge=1)
    reviewer_id: str = Field(min_length=2, max_length=128)
    reviewer_role: Literal["supervisor", "independent_reviewer", "platform_admin"]
    decision: ReviewDecisionKind
    decided_at: datetime
    expires_at: datetime
    matching_digest: str = Field(min_length=32, max_length=128)
    rationale: str = Field(min_length=3, max_length=600)
    blocker_codes: list[str] = Field(default_factory=list)


class C5PacketConsumerCompat(ForwardCompatibleV4Model):
    """Forward-compatible C5 consumer adapter."""

    packet_id: str
    version: int = Field(ge=1)
    case_id: str
    epoch: int = Field(ge=1)
    rule_id: DecisionRuleId
    digest: str


def verify_c5_review_against_packet(
    packet: C5DecisionPacket,
    receipt: C5ReviewDecisionReceipt,
    *,
    now: datetime,
    prior_owner_ids: set[str] | None = None,
) -> None:
    """Reject stale, expired, conflicted, or digest-mismatched reviews (R00/R06)."""
    if receipt.packet_id != packet.packet_id or receipt.version != packet.version:
        raise ContractRejectionError(
            "STALE_REVISION",
            f"Review receipt references packet {receipt.packet_id} v{receipt.version}, "
            f"expected {packet.packet_id} v{packet.version}.",
        )
    if receipt.matching_digest != packet.digest:
        raise ContractRejectionError(
            "DIGEST_MISMATCH",
            "Review receipt digest does not match current frozen C5 packet digest.",
        )
    if receipt.expires_at <= now:
        raise ContractRejectionError(
            "CONTRACT_EXPIRED",
            f"Review receipt expired at {receipt.expires_at.isoformat()}.",
        )
    if (
        packet.requires_independent_review
        and prior_owner_ids
        and receipt.reviewer_id in prior_owner_ids
    ):
        raise ContractRejectionError(
            "POLICY_RESTRICTED",
            "Conflicted original owner cannot issue independent review decision.",
        )
