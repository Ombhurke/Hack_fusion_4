"""C1 Event Envelope Contract: Durable workflow events, dedup, and version/scope fencing."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from contracts.v4.common import (
    V4_CONTRACT_VERSION,
    ContractRejectionError,
    ForwardCompatibleV4Model,
    StrictV4Model,
)

C1EventKind = Literal[
    "intake.committed",
    "investigation.completed",
    "incident.linked",
    "work_order.approved",
    "work_order.dispatched",
    "contractor.reply_correlated",
    "proof.packaged",
    "consultation.cycle_started",
    "consultation.reply_received",
    "consultation.timer_expired",
    "decision.committed",
    "dispute.reopen_requested",
    "recurrence.detected",
    "notice.delivery_updated",
]


class C1EventEnvelope(StrictV4Model):
    """Canonical C1 envelope published by A02 and consumed idempotently by all modules."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    event_id: str = Field(min_length=4, max_length=128)
    kind: C1EventKind
    case_id: str = Field(min_length=4, max_length=128)
    epoch: int = Field(ge=1)
    revision: int = Field(ge=1)
    occurred_at: datetime
    received_at: datetime
    correlation_id: str = Field(min_length=4, max_length=128)
    policy_version: str = Field(min_length=2, max_length=64)
    department_code: str | None = Field(default=None, max_length=64)
    incident_id: str | None = Field(default=None, max_length=128)
    task_id: str | None = Field(default=None, max_length=128)
    cycle_id: str | None = Field(default=None, max_length=128)
    idempotency_key: str = Field(min_length=4, max_length=200)


class C1EventConsumerCompat(ForwardCompatibleV4Model):
    """Old consumer adapter accepting additive C1 fields while enforcing core required fields."""

    event_id: str
    kind: C1EventKind
    case_id: str
    epoch: int = Field(ge=1)
    revision: int = Field(ge=1)
    correlation_id: str
    policy_version: str


class C1ConsumerGuard:
    """Reference consumer guard enforcing event deduplication, scope, and current epoch/revision."""

    def __init__(self) -> None:
        self._seen_event_ids: set[str] = set()
        self._seen_idempotency_keys: set[str] = set()

    def validate_and_record(
        self,
        event: C1EventEnvelope,
        *,
        expected_case_id: str,
        min_epoch: int,
        min_revision: int,
        allowed_department_code: str | None = None,
    ) -> None:
        if (
            event.event_id in self._seen_event_ids
            or event.idempotency_key in self._seen_idempotency_keys
        ):
            raise ContractRejectionError(
                "DUPLICATE_EVENT",
                f"Duplicate C1 event '{event.event_id}' rejected by consumer guard.",
            )
        if event.case_id != expected_case_id:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"C1 event case_id '{event.case_id}' does not match '{expected_case_id}'.",
            )
        if (
            allowed_department_code
            and event.department_code
            and event.department_code != allowed_department_code
        ):
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Dept scope mismatch: '{event.department_code}' != '{allowed_department_code}'.",
            )
        if event.epoch < min_epoch:
            raise ContractRejectionError(
                "STALE_CASE_EPOCH",
                f"Stale epoch {event.epoch} < current {min_epoch}.",
            )
        if event.epoch == min_epoch and event.revision < min_revision:
            raise ContractRejectionError(
                "STALE_REVISION",
                f"Stale revision {event.revision} < current {min_revision}.",
            )
        self._seen_event_ids.add(event.event_id)
        self._seen_idempotency_keys.add(event.idempotency_key)
