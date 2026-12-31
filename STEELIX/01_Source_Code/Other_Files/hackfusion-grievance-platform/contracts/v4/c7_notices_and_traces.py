"""C7 Milestone Notification Delivery & Sanitized External Trace Contract (A10 <-> B04)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from contracts.v4.common import V4_CONTRACT_VERSION, ForwardCompatibleV4Model, StrictV4Model

DeliveryChannel = Literal["in_app", "email", "sms", "webhook_disabled"]
ReceiptStatus = Literal["queued", "sent", "delivered", "failed", "uncertain", "suppressed"]
TraceVisibility = Literal["citizen_owner", "staff_scoped", "public_synthetic_sanitized"]


class C7NotificationReceipt(StrictV4Model):
    """Canonical C7 notice delivery state distinguishing 'sent' from 'delivered'."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    action_id: str = Field(min_length=4, max_length=128)
    logical_notice_id: str = Field(min_length=4, max_length=128)
    channel: DeliveryChannel
    audience_key: str = Field(min_length=3, max_length=160)
    visibility: TraceVisibility
    redacted_facts: dict[str, str] = Field(default_factory=dict)
    receipt_status: ReceiptStatus
    recorded_at: datetime
    delivered_at: datetime | None = None
    error_class: str | None = Field(default=None, max_length=120)
    template_revision: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _sent_must_not_claim_delivered_without_timestamp(self) -> C7NotificationReceipt:
        if self.receipt_status == "delivered" and self.delivered_at is None:
            raise ValueError("Delivered C7 receipt requires explicit delivered_at timestamp.")
        if self.receipt_status == "sent" and self.delivered_at is not None:
            raise ValueError("Receipt status 'sent' must remain distinct from 'delivered'.")
        return self


class C7ExternalSanitizedTrace(StrictV4Model):
    """Redacted external trace export excluding private complaints, PII, GPS, and secrets."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    action_id: str = Field(min_length=4, max_length=128)
    trace_id: str = Field(min_length=4, max_length=128)
    epoch: int = Field(ge=1)
    visibility: Literal["public_synthetic_sanitized"] = "public_synthetic_sanitized"
    redacted_summary: str = Field(min_length=3, max_length=500)
    executed_tools: list[str] = Field(default_factory=list)
    decision_rule_id: str | None = Field(default=None, max_length=16)
    occurred_at: datetime
    no_private_payload: Literal[True] = True


class C7ConsumerCompat(ForwardCompatibleV4Model):
    """Forward-compatible C7 consumer adapter."""

    action_id: str
    channel: DeliveryChannel
    receipt_status: ReceiptStatus
    visibility: TraceVisibility
