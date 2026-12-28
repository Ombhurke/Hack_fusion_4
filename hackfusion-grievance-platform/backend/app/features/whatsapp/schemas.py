"""Typed Pydantic v2 contracts for LokSuno's shared Twilio WhatsApp integration."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")

WhatsAppProvider = Literal["twilio", "meta_cloud"]
ChannelPreference = Literal["email", "whatsapp", "both"]
WhatsAppFlowKind = Literal[
    "contractor_coordination",
    "citizen_verification",
    "milestone_notification",
    "clarification",
    "uncorrelated",
]
WhatsAppDeliveryStatus = Literal[
    "QUEUED",
    "SENT",
    "DELIVERED",
    "READ",
    "FAILED",
    "RECEIVED",
    "SUPPRESSED",
    "QUARANTINED",
]
MilestoneEventKind = Literal[
    "SUBMITTED",
    "DEPARTMENT_ASSIGNED",
    "WORK_STARTED",
    "IMPORTANT_PROGRESS",
    "VERIFICATION_REQUESTED",
    "DELAY_ESCALATION",
    "RESOLVED",
    "REOPENED",
    "REJECTED",
]
SupportedLang = Literal["en", "hi", "mr"]


def normalize_e164(raw: str | None) -> str | None:
    """Normalize `whatsapp:+91...` or `+91...` to strict E.164, or return None."""
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.lower().startswith("whatsapp:"):
        cleaned = cleaned[9:].strip()
    cleaned = re.sub(r"[\s\-()]", "", cleaned)
    if not E164_RE.match(cleaned):
        return None
    return cleaned


class WhatsAppConfigStatus(BaseModel):
    """Non-secret configuration readiness summary (NEVER includes keys/tokens)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    send_enabled: bool
    live_ready: bool
    provider: WhatsAppProvider = "twilio"
    graph_api_version: str | None = None
    webhook_url: str | None = None
    missing_settings: list[str] = Field(default_factory=list)
    templates_configured: dict[str, bool] = Field(default_factory=dict)
    max_messages_per_day: int
    max_messages_per_case_per_day: int
    max_total_outbound_messages: int | None = None
    allowlist_active: bool = False
    allowlist_count: int = 0
    spend_cap_usd: float
    estimated_unit_cost_usd: float


class CitizenWhatsAppPreferencesDTO(BaseModel):
    """Citizen-facing WhatsApp notification & verification preferences."""

    model_config = ConfigDict(extra="forbid")

    whatsapp_e164: str | None = None
    whatsapp_verified: bool = False
    whatsapp_opt_in: bool = False
    whatsapp_opted_out_at: datetime | None = None
    preferred_language: SupportedLang = "en"
    milestone_events_enabled: bool = True
    verification_requests_enabled: bool = True


class UpdateCitizenWhatsAppPreferencesRequest(BaseModel):
    """Citizen preference update (cannot self-certify `whatsapp_verified`)."""

    model_config = ConfigDict(extra="forbid")

    whatsapp_e164: str | None = None
    whatsapp_opt_in: bool
    preferred_language: SupportedLang = "en"
    milestone_events_enabled: bool = True
    verification_requests_enabled: bool = True

    @field_validator("whatsapp_e164")
    @classmethod
    def _validate_e164(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = normalize_e164(value)
        if normalized is None:
            raise ValueError("Phone number must be valid E.164 format (e.g. +919876543210).")
        return normalized


class WhatsAppInboundAttachmentView(BaseModel):
    """Sanitized view of an inbound WhatsApp attachment and its bounded recovery state.

    Explicitly separates download/format validation (`VALIDATED`) from semantic relevance
    (`unassessed`) and officer-verified proof (`proof_verified=False`). Never leaks tokens
    or internal storage paths.
    """

    model_config = ConfigDict(extra="forbid")

    attachment_id: str
    webhook_event_id: str
    communication_id: str | None = None
    provider_media_id: str | None = None
    filename: str
    declared_mime_type: str | None = None
    verified_mime_type: str | None = None
    size_bytes: int = 0
    sha256_prefix: str | None = None
    exif_stripped: bool = False
    original_status: Literal["VALIDATED", "REJECTED", "FAILED_FETCH", "FAILED_UPLOAD"]
    effective_status: Literal["VALIDATED", "REJECTED", "FAILED_FETCH", "FAILED_UPLOAD"]
    rejection_reason: str | None = None
    http_status: int | None = None
    meta_error_code: str | None = None
    meta_error_subcode: str | None = None
    credential_blocked: bool = False
    fetch_stage: str | None = None
    retry_count: int = 0
    max_retries: int = 5
    can_retry: bool = False
    preview_available: bool = False
    proof_verified: bool = False
    semantic_relevance: Literal["unassessed", "relevant", "irrelevant"] = "unassessed"
    message_blocked: bool = False
    recovered_at: datetime | None = None


class WhatsAppMediaRetryResponse(BaseModel):
    """Sanitized outcome of one bounded, idempotent inbound media recovery attempt."""

    model_config = ConfigDict(extra="forbid")

    attachment_id: str
    outcome: Literal[
        "recovered",
        "already_recovered",
        "already_in_progress",
        "credential_blocked",
        "failed_fetch",
        "failed_upload",
        "rejected",
        "max_attempts_reached",
    ]
    effective_status: Literal["VALIDATED", "REJECTED", "FAILED_FETCH", "FAILED_UPLOAD"]
    retry_count: int
    max_retries: int
    credential_blocked: bool = False
    http_status: int | None = None
    meta_error_code: str | None = None
    meta_error_subcode: str | None = None
    message: str
    attachment: WhatsAppInboundAttachmentView


class WhatsAppMessageView(BaseModel):
    """Sanitized case-linked WhatsApp message record for officer/admin status UI."""

    model_config = ConfigDict(extra="forbid")

    id: str
    direction: Literal["outbound", "inbound"]
    flow_kind: WhatsAppFlowKind
    tracking_ref: str | None = None
    work_order_task_id: str | None = None
    consultation_cycle_id: str | None = None
    workflow_epoch: int | None = None
    case_version: int | None = None
    delivery_status: WhatsAppDeliveryStatus
    provider_message_sid: str | None = None
    template_sid: str | None = None
    masked_counterparty: str | None = None
    body_preview: str = ""
    media_count: int = 0
    attachments: list[WhatsAppInboundAttachmentView] = Field(default_factory=list)
    message_blocked: bool = False
    error_code: str | None = None
    estimated_cost_usd: float = 0.0
    last_status_at: datetime | None = None
    created_at: datetime | None = None


class WhatsAppCaseStatusResponse(BaseModel):
    """Officer/admin view of actual WhatsApp messages and config readiness for one case."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    config_status: WhatsAppConfigStatus
    meta_credential_blocked: bool = False
    messages: list[WhatsAppMessageView] = Field(default_factory=list)


class TwilioSendResult(BaseModel):
    """Typed receipt returned by real WhatsApp provider API (Twilio or Meta Cloud) or test double."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    provider: WhatsAppProvider = "twilio"
    provider_message_sid: str | None = None
    delivery_status: WhatsAppDeliveryStatus
    error_code: str | None = None
    error_detail: str | None = None
    estimated_cost_usd: float = 0.0
    raw_status: str | None = None


ProviderSendResult = TwilioSendResult


class OutboundWhatsAppRequest(BaseModel):
    """Validated outbound request checked against consent, 24h window, templates, and budget."""

    model_config = ConfigDict(extra="forbid")

    to_e164: str
    flow_kind: WhatsAppFlowKind
    idempotency_key: str
    body_text: str = Field(max_length=1600)
    template_sid: str | None = None
    template_name: str | None = None
    template_language: str = "en"
    template_variables: dict[str, Any] = Field(default_factory=dict)
    interactive_buttons: list[dict[str, str]] = Field(default_factory=list)
    media_url: str | None = None
    media_mime_type: str | None = None
    media_filename: str | None = None
    within_24h_window: bool = False
    status_callback_url: str | None = None
    tracking_ref: str | None = None

    @field_validator("to_e164")
    @classmethod
    def _validate_to(cls, value: str) -> str:
        norm = normalize_e164(value)
        if norm is None:
            raise ValueError(f"Invalid E.164 recipient: '{value}'.")
        return norm
