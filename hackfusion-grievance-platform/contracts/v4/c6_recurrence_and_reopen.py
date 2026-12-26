"""C6 Recurrence & Dispute Reopen Outcome Contract (A09 <-> B08)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from contracts.v4.common import V4_CONTRACT_VERSION, ForwardCompatibleV4Model, StrictV4Model

ReopenOutcomeKind = Literal[
    "REOPENED_NEW_EPOCH",
    "ROUTED_TO_SUPERVISOR_REVIEW",
    "REJECTED_STALE_OR_DUPLICATE",
    "ESCALATED_UNSTAFFED_QUEUE",
]


class C6RecurrenceOrDisputeEvent(StrictV4Model):
    """Canonical C6 packet connecting B08 recurrence monitoring and A09 dispute reopening."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    dispute_or_recurrence_id: str = Field(min_length=4, max_length=128)
    kind: Literal["citizen_dispute", "recurrence_candidate"]
    case_id: str = Field(min_length=4, max_length=128)
    prior_resolution_id: str = Field(min_length=4, max_length=128)
    prior_epoch: int = Field(ge=1)
    current_epoch: int = Field(ge=1)
    eligible_owner_id: str | None = Field(default=None, max_length=128)
    prior_owner_excluded: bool = False
    outcome: ReopenOutcomeKind
    cancelled_work_order_ids: list[str] = Field(default_factory=list)
    recorded_at: datetime
    no_fanout_reopening: Literal[True] = True


class C6ConsumerCompat(ForwardCompatibleV4Model):
    """Old consumer adapter accepting additive C6 fields without breaking epoch guards."""

    dispute_or_recurrence_id: str
    case_id: str
    prior_resolution_id: str
    current_epoch: int = Field(ge=1)
    outcome: ReopenOutcomeKind
    no_fanout_reopening: Literal[True] = True
