"""Strict Pydantic v2 schemas for LokSuno n8n communication orchestration."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

CommunicationChannel = Literal["email", "whatsapp", "voice_call", "in_app"]
RecipientType = Literal["citizen", "worker", "officer"]

WorkerAckState = Literal[
    "PENDING",
    "EMAIL_SENT",
    "WHATSAPP_SENT",
    "CALL_INITIATED",
    "ACCEPTED",
    "DECLINED",
    "CLARIFICATION_REQUESTED",
    "NO_RESPONSE",
    "FAILED",
    "ESCALATED",
]

DeliveryTrackingStatus = Literal["QUEUED", "SENT", "DELIVERED", "READ", "FAILED"]

WorkerDecisionAction = Literal["ACCEPT", "DECLINE", "CLARIFY"]

ElevenLabsCallResult = Literal[
    "ACCEPTED",
    "DECLINED",
    "REQUEST_CLARIFICATION",
    "NO_RESPONSE",
    "CALL_FAILED",
    "CALL_NOT_ANSWERED",
    "UNCERTAIN_RESPONSE",
]

TERMINAL_ACK_STATES = frozenset({"ACCEPTED", "DECLINED"})
STOP_ESCALATION_STATES = frozenset({"ACCEPTED", "DECLINED", "CLARIFICATION_REQUESTED"})


class RecipientInfo(BaseModel):
    """Sanitized recipient metadata passed to the communication router."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    language: Literal["en", "hi", "mr"] = "en"
    whatsapp_opt_in: bool = False


class GrievanceSummaryInfo(BaseModel):
    """Case summary scoped strictly to recipient audience (never leaks private fields)."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., min_length=1, max_length=128)
    tracking_ref: str | None = Field(default=None, max_length=64)
    category: str | None = Field(default=None, max_length=160)
    status: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=1200)
    location: str | None = Field(default=None, max_length=300)
    map_url: str | None = Field(default=None, max_length=500)
    priority: str | None = Field(default=None, max_length=32)
    department_name: str | None = Field(default=None, max_length=200)
    instructions: str | None = Field(default=None, max_length=1200)


class ScheduleInfo(BaseModel):
    """Optional visit and deadline timing for worker assignments."""

    model_config = ConfigDict(extra="ignore")

    visit_at: datetime | None = None
    deadline_at: datetime | None = None
    ack_deadline_at: datetime | None = None


class CommunicationEventPayload(BaseModel):
    """Structured event contract exchanged between FastAPI and n8n Central Router."""

    model_config = ConfigDict(extra="ignore")

    event_id: str = Field(..., min_length=4, max_length=160)
    event_type: str = Field(..., min_length=3, max_length=128)
    recipient_type: RecipientType
    correlation_id: str = Field(..., min_length=4, max_length=160)
    assignment_id: str | None = Field(default=None, max_length=128)
    work_order_id: str | None = Field(default=None, max_length=128)
    recipient: RecipientInfo
    grievance: GrievanceSummaryInfo
    schedule: ScheduleInfo | None = None
    template_key: str | None = Field(default=None, max_length=128)
    subject_override: str | None = Field(default=None, max_length=240)
    body_text_override: str | None = Field(default=None, max_length=8000)
    body_html_override: str | None = Field(default=None, max_length=16000)
    action_links: dict[str, str] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CommunicationEventAck(BaseModel):
    """Acknowledgement returned to callers emitting a communication event."""

    event_id: str
    correlation_id: str
    event_type: str
    orchestrator_mode: Literal["python", "n8n", "shadow"]
    dispatch_status: Literal["DISPATCHED", "SHADOW_LOGGED", "LOCAL_PYTHON", "FAILED", "PENDING"]
    duplicate: bool = False
    assignment_id: str | None = None
    acknowledgement_status: WorkerAckState | None = None
    detail: str | None = None


class WorkerAckStateResponse(BaseModel):
    """Authoritative centralized communication state for a worker assignment."""

    assignment_id: str
    work_order_id: str | None = None
    grievance_id: str | None = None
    worker_id: str | None = None
    worker_name: str | None = None
    worker_phone_e164: str | None = None
    whatsapp_opt_in: bool = False
    acknowledgement_status: WorkerAckState = "PENDING"
    delivery_status: DeliveryTrackingStatus = "QUEUED"
    last_channel: CommunicationChannel | None = None
    should_stop_escalation: bool = False
    can_send_whatsapp: bool = False
    can_initiate_voice_call: bool = False
    within_contact_hours: bool = True
    reassignment_required: bool = False
    officer_alert_required: bool = False
    clarification_note: str | None = None
    escalation_reason: str | None = None
    provider_message_id: str | None = None
    twilio_call_sid: str | None = None
    elevenlabs_conversation_id: str | None = None
    decision_source: str | None = None
    decided_at: datetime | None = None
    version: int = 1
    updated_at: datetime


class RecordWorkerAckRequest(BaseModel):
    """Authoritative decision update from signed email link, WhatsApp, or voice call."""

    model_config = ConfigDict(extra="forbid")

    decision: WorkerAckState
    channel: CommunicationChannel
    idempotency_key: str = Field(..., min_length=4, max_length=160)
    correlation_id: str | None = Field(default=None, max_length=160)
    provider_message_id: str | None = Field(default=None, max_length=160)
    twilio_call_sid: str | None = Field(default=None, max_length=128)
    elevenlabs_conversation_id: str | None = Field(default=None, max_length=160)
    clarification_note: str | None = Field(default=None, max_length=1000)
    explicit_confirmation: bool = False
    transcript_summary: str | None = Field(default=None, max_length=1200)
    decision_source: str | None = Field(default=None, max_length=80)


class RecordWorkerAckResponse(BaseModel):
    """Result after recording (or idempotently ignoring) a worker acknowledgement."""

    assignment_id: str
    acknowledgement_status: WorkerAckState
    delivery_status: DeliveryTrackingStatus
    duplicate_ignored: bool = False
    should_stop_escalation: bool = False
    reassignment_required: bool = False
    officer_alert_required: bool = False
    version: int
    detail: str


class DeliveryStatusWebhookRequest(BaseModel):
    """Delivery-status update from n8n, SMTP, Twilio, or ElevenLabs.

    Delivery status is ALWAYS stored separately from acknowledgement status.
    """

    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(..., min_length=4, max_length=160)
    event_id: str | None = Field(default=None, max_length=160)
    assignment_id: str | None = Field(default=None, max_length=128)
    work_order_id: str | None = Field(default=None, max_length=128)
    grievance_id: str | None = Field(default=None, max_length=128)
    recipient_id: str | None = Field(default=None, max_length=128)
    channel: CommunicationChannel
    delivery_status: DeliveryTrackingStatus
    acknowledgement_progress: (
        Literal["EMAIL_SENT", "WHATSAPP_SENT", "CALL_INITIATED", "FAILED"] | None
    ) = None
    provider_message_id: str | None = Field(default=None, max_length=160)
    call_sid: str | None = Field(default=None, max_length=128)
    conversation_id: str | None = Field(default=None, max_length=160)
    error_code: str | None = Field(default=None, max_length=80)
    error_summary: str | None = Field(default=None, max_length=400)
    correlation_id: str | None = Field(default=None, max_length=160)


class DeliveryStatusWebhookResponse(BaseModel):
    """Acknowledgement for delivery status ingestion."""

    recorded: bool
    duplicate: bool = False
    assignment_id: str | None = None
    delivery_status: DeliveryTrackingStatus
    acknowledgement_status: WorkerAckState | None = None


class EscalationRequest(BaseModel):
    """Escalation signal raised after unacknowledged timeout or provider failure."""

    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(..., min_length=4, max_length=160)
    assignment_id: str = Field(..., min_length=1, max_length=128)
    work_order_id: str | None = Field(default=None, max_length=128)
    grievance_id: str | None = Field(default=None, max_length=128)
    reason: str = Field(..., min_length=3, max_length=500)
    channel_failed: CommunicationChannel | None = None
    error_code: str | None = Field(default=None, max_length=80)
    correlation_id: str | None = Field(default=None, max_length=160)


class EscalationResponse(BaseModel):
    """Outcome of escalation handling."""

    assignment_id: str
    acknowledgement_status: WorkerAckState
    escalated: bool
    skipped_already_decided: bool = False
    duplicate: bool = False
    officer_alert_required: bool = True
    detail: str


class ElevenLabsCallOutcomeRequest(BaseModel):
    """Structured explicit decision submitted by ElevenLabs webhook tool or post-call."""

    model_config = ConfigDict(extra="ignore")

    assignment_id: str = Field(..., min_length=1, max_length=128)
    conversation_id: str = Field(..., min_length=1, max_length=160)
    call_sid: str | None = Field(default=None, max_length=128)
    result: ElevenLabsCallResult
    explicit_confirmation: bool = False
    clarification_note: str | None = Field(default=None, max_length=1000)
    transcript_summary: str | None = Field(default=None, max_length=1200)
    failure_reason: str | None = Field(default=None, max_length=400)


class CommunicationReadinessResponse(BaseModel):
    """Boolean-only configuration readiness snapshot (zero secret values exposed)."""

    orchestrator_mode: Literal["python", "n8n", "shadow"]
    n8n_webhook_configured: bool
    n8n_api_key_configured: bool
    internal_token_configured: bool
    action_token_secret_configured: bool
    smtp_configured: bool
    gmail_oauth_configured: bool
    twilio_credentials_configured: bool
    twilio_whatsapp_from_configured: bool
    twilio_voice_number_configured: bool
    elevenlabs_api_key_configured: bool
    elevenlabs_agent_configured: bool
    elevenlabs_phone_number_id_configured: bool
    elevenlabs_webhook_secret_configured: bool
    resend_api_key_configured: bool = False
    resend_from_email_configured: bool = False
    resend_domain_verified: bool = False
    production_ready: bool = False
    config_errors: list[str] = Field(default_factory=list)
    contact_timezone: str
    contact_window_hours: str


class ResolveDispatchRequest(BaseModel):
    """Pull-based dispatch resolution request from n8n.

    Strictly forbids caller-supplied contact fields (`extra="forbid"`):
    recipients, emails, phones, and opt-in flags are ALWAYS resolved from PostgreSQL.
    """

    model_config = ConfigDict(extra="forbid")

    audience: Literal["citizen", "officer", "field_delegate", "contractor"]
    channel: CommunicationChannel
    grievance_id: str | None = Field(default=None, max_length=64)
    delegation_id: str | None = Field(default=None, max_length=64)
    contractor_assignment_id: str | None = Field(default=None, max_length=64)
    event_kind: Literal["milestone", "verification", "operational"] = "milestone"
    escalate_if_missing: bool = False


class ResolveDispatchResponse(BaseModel):
    """Authoritative backend-resolved dispatch decision returned to n8n."""

    allowed: bool
    audience: Literal["citizen", "officer", "field_delegate", "contractor", "escalation_admin"]
    channel: CommunicationChannel
    skip_reason: str | None = None
    detail: str | None = None
    recipient_id: str | None = None
    recipient_name: str | None = None
    recipient_email: str | None = None
    recipient_phone_e164: str | None = None
    language: Literal["en", "hi", "mr"] = "en"
    grievance_id: str | None = None
    tracking_ref: str | None = None
    status: str | None = None
    updated_at: datetime | None = None
    assignment_id: str | None = None
    work_order_number: str | None = None
    is_sensitive: bool = False
    identity_hiding: bool = False
    safe_subject: str | None = None
    safe_summary: str | None = None
    department_name: str | None = None
    location_text: str | None = None
    required_action: str | None = None
    visit_window: str | None = None
    deadline_at: datetime | None = None
    map_url: str | None = None
    portal_url: str | None = None
    track_url: str | None = None
    receipt_url: str | None = None
    template_name: str | None = None
    template_language: str = "en"
    template_approved: bool = False
    template_body_params: list[str] = Field(default_factory=list)
    within_24h_window: bool = False
    phone_number_id: str | None = None
    agent_id: str | None = None
    agent_phone_number_id: str | None = None
    voice_case_ref: str | None = None
    voice_case_version: str | None = None
    voice_cycle_id: str | None = None
    email_provider: Literal["gmail_oauth2", "resend"] = "gmail_oauth2"
    action_links: dict[str, str] = Field(default_factory=dict)


class VerifyWebhookRequest(BaseModel):
    """Protected backend-assisted HMAC-SHA256 verification request from n8n ingress."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=4, max_length=160)
    correlation_id: str | None = Field(default=None, max_length=160)
    signature_header: str = Field(..., min_length=10, max_length=256)
    raw_body: str = Field(..., min_length=2, max_length=131072)


class VerifyWebhookResponse(BaseModel):
    """Minimal, PII-free HMAC verification verdict (never echoes signature or body)."""

    valid: bool
    duplicate: bool = False
    event_id: str
    verified_timestamp: int
    body_sha256: str
