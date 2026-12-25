"""Schemas & ports for A07 Dispatch and Reply Processing."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

SendMode = Literal["MANUAL_COPY", "MANUAL_LOGGED", "SANDBOX", "GMAIL_OAUTH"]
SendStatus = Literal[
    "DRAFT",
    "MANUAL_COPY",
    "QUEUED",
    "SENDING",
    "SENT",
    "DELIVERED",
    "UNCERTAIN",
    "RECONCILED_ALREADY_SENT",
    "FAILED",
    "BOUNCED",
]
ReplyCategory = Literal[
    "accepted",
    "declined",
    "blocked",
    "completed",
    "unclear",
    "unrelated",
]
B02AttachmentOutcome = Literal["ACCEPTED", "FAILED", "QUARANTINED"]


class UncertainSendError(RuntimeError):
    """Raised when provider call times out/crashes and may have accepted the send."""

    def __init__(self, detail: str, *, code: str = "send_uncertain") -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class EmailSendReceipt(BaseModel):
    """Provider acceptance receipt returned by EmailProviderPort."""

    model_config = ConfigDict(extra="forbid")

    provider_message_id: str
    provider_thread_id: str
    accepted_at: datetime


class EmailProviderPort(Protocol):
    """Typed outbound mail provider port (sandbox fake OR approved Gmail adapter)."""

    def is_ready(self) -> tuple[bool, str | None]: ...

    def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        body_text: str,
        rfc822_message_id: str,
        message_digest: str,
        thread_id: str | None = None,
    ) -> EmailSendReceipt: ...

    def find_sent_by_rfc822(self, *, rfc822_message_id: str) -> EmailSendReceipt | None: ...


class B02AttachmentResult(BaseModel):
    """Result from B02 attachment ingestion port (including failed/quarantined)."""

    model_config = ConfigDict(extra="forbid")

    attachment_ref: str
    outcome: B02AttachmentOutcome
    c3_evidence_id: str | None = None
    reason: str | None = None


class B02AttachmentPort(Protocol):
    """Port published by B02 to ingest field-reply attachments safely."""

    def ingest_attachment(
        self,
        *,
        case_id: str,
        work_order_id: str,
        attachment_ref: str,
    ) -> B02AttachmentResult: ...


class DispatchCommand(BaseModel):
    """Authorized work-order mail dispatch request."""

    model_config = ConfigDict(extra="forbid")

    work_order_id: str
    task_id: str
    case_id: str
    incident_id: str | None = None
    department_id: str
    dispatch_dedup_key: str
    responsible_party_id: str
    recipient_email: str
    contact_version: str
    message_version: str
    subject: str
    body_text: str
    ack_due_hours: int = Field(default=24, ge=1)
    commitment_due_at: datetime
    max_reminders: int = Field(default=2, ge=0, le=5)
    is_synthetic: bool = False


class DispatchRecordView(BaseModel):
    """Authoritative persisted dispatch state with digest, receipts & timers."""

    model_config = ConfigDict(extra="forbid")

    dispatch_id: str
    work_order_id: str
    task_id: str
    case_id: str
    incident_id: str | None = None
    department_id: str
    dispatch_dedup_key: str
    responsible_party_id: str
    recipient_email: str
    contact_version: str
    message_version: str
    message_digest: str
    send_mode: SendMode
    send_status: SendStatus
    rfc822_message_id: str
    provider_message_id: str | None = None
    provider_thread_id: str | None = None
    ack_due_at: datetime | None = None
    commitment_due_at: datetime | None = None
    ack_wait_id: str | None = None
    commitment_wait_id: str | None = None
    reminder_count: int = 0
    max_reminders: int = 2
    error_code: str | None = None
    error_detail: str | None = None
    status_note: str | None = None
    created_at: datetime
    updated_at: datetime


class InboundReplyWebhook(BaseModel):
    """Normalized inbound field email webhook payload."""

    model_config = ConfigDict(extra="forbid")

    webhook_idempotency_key: str
    sender_email: str
    subject: str = ""
    body_text: str = ""
    rfc822_message_id: str | None = None
    in_reply_to: str | None = None
    provider_thread_id: str | None = None
    provider_message_id: str | None = None
    auto_submitted_header: str | None = None
    precedence_header: str | None = None
    attachment_refs: list[str] = Field(default_factory=list)
    is_bounce_notification: bool = False
    is_delivery_receipt: bool = False


class InboundReplyResult(BaseModel):
    """Audit outcome of processing an inbound field reply or webhook."""

    model_config = ConfigDict(extra="forbid")

    correlation_status: Literal["MATCHED", "QUARANTINED", "DUPLICATE_IGNORED"]
    dispatch_id: str | None = None
    case_id: str | None = None
    quarantine_reason: str | None = None
    reply_category: ReplyCategory | None = None
    sanitized_summary: str
    attachment_results: list[B02AttachmentResult] = Field(default_factory=list)
    proof_verified: bool = False
    completion_requires_proof: bool = False
    escalation_created: bool = False
    buffered_before_wait_commit: bool = False


class DispatchEscalationRecord(BaseModel):
    """Accountable escalation created on bounce, ack expiry, missed commitment, or rework."""

    model_config = ConfigDict(extra="forbid")

    escalation_id: str
    dispatch_id: str
    case_id: str
    task_id: str
    reason_code: str
    owner_id: str
    due_at: datetime
    status: Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"] = "OPEN"
    created_at: datetime
