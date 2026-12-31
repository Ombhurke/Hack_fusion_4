"""Typed Pydantic v2 contracts for LokSuno Stage 7 Voice Integration."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

NANDED_TALUKAS: tuple[str, ...] = (
    "Ardhapur",
    "Bhokar",
    "Biloli",
    "Degloor",
    "Dharmabad",
    "Hadgaon",
    "Himayatnagar",
    "Kandhar",
    "Kinwat",
    "Loha",
    "Mahur",
    "Mudkhed",
    "Mukhed",
    "Naigaon",
    "Nanded",
    "Umri",
)

VoiceObjectiveType = Literal["inbound_intake", "status_enquiry", "clarification", "resolution_verification"]
VoiceTransport = Literal["pstn_phone", "browser_voice"]
VoiceVerificationOutcome = Literal["resolved", "not_resolved", "unsure", "declined"]


class VoiceReadinessResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    integration_enabled: bool
    browser_voice_enabled: bool = False
    pstn_calls_enabled: bool = False
    live_calls_enabled: bool
    whatsapp_send_enabled: bool
    provider_configured: bool
    store_backend: str = "sqlite"
    token_ttl_seconds: int
    daily_call_cap: int = 3
    cooldown_seconds: int = 60
    budget_used_today: int = 0
    budget_remaining_today: int = 3
    active_sessions: int = 0
    unknown_blocked: int = 0
    predefined_call_configured: bool = False
    predefined_call_number_masked: str | None = None


class CitizenPredefinedCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consent_confirmed: bool = False
    language: Literal["en", "hi", "mr"] = "en"
    case_ref: str | None = None


class CitizenPredefinedCallResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    conversation_id: str | None = None
    call_sid: str | None = None
    destination_masked: str
    status: Literal["initiated"]
    budget_remaining_today: int
    note: str


class CitizenVoiceSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["inbound_intake", "status_enquiry", "resolution_verification"]
    case_ref: str | None = None
    case_version: int | None = Field(default=None, ge=1)
    cycle_id: str | None = None
    language: Literal["en", "hi", "mr"] = "en"
    consent_confirmed: bool = False


class OfficerVoiceSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["clarification", "resolution_verification"]
    case_version: int = Field(ge=1)
    cycle_id: str | None = None
    language: Literal["en", "hi", "mr"] = "en"
    consent_confirmed: bool = False


class VoiceSessionTokenResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    transport: VoiceTransport
    objective_type: VoiceObjectiveType
    case_ref: str | None = None
    case_version: int | None = None
    cycle_id: str | None = None
    language: Literal["en", "hi", "mr"] = "en"
    expires_at: datetime
    scoped_capability_hint: str
    signed_url: str | None = None
    dynamic_variables: dict[str, str] = Field(default_factory=dict)
    live_call_dispatched: bool = False
    identity_verified: bool
    sensitive_redacted: bool = False
    note: str


class VoiceSessionBindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: str = Field(min_length=1, max_length=160)


class VoiceToolConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consent_confirmed: bool


class VoiceToolWhatsAppHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recipient_e164: str = Field(min_length=8, max_length=20)
    purpose: Literal["evidence_request", "verification_request", "case_update"]
    explicit_channel_consent: bool = False


class VoiceToolStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: str = Field(min_length=8, max_length=64)


class VoiceIntakeDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: str = Field(min_length=1, max_length=160)
    category_id: str = Field(min_length=1, max_length=40)
    subcategory: str = Field(default="General", min_length=2, max_length=160)
    title: str = Field(min_length=5, max_length=200)
    description: str = Field(min_length=15, max_length=5000)
    taluka: str = Field(min_length=2, max_length=80)
    jurisdiction_id: str | None = None
    locality: str = Field(min_length=2, max_length=200)
    desired_outcome: str | None = Field(default=None, max_length=500)
    explicitly_confirmed: bool = False
    idempotency_key: str = Field(min_length=8, max_length=120)


class VoiceIntakeDraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_id: str
    status: Literal["pending_citizen_review", "submitted"]
    case_ref: str | None = None
    category_id: str
    taluka: str
    explicitly_confirmed: bool
    auto_submitted: bool = False
    notice: str


class ConfirmVoiceDraftSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    human_confirmed: bool = False
    idempotency_key: str = Field(min_length=8, max_length=120)


class VoiceCallSuggestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective_type: Literal["clarification", "resolution_verification"]
    reason_code: str = Field(min_length=2, max_length=80)
    reason_summary: str = Field(min_length=4, max_length=400)
    questions: list[str] = Field(default_factory=list, max_length=8)
    missing_fields: list[str] = Field(default_factory=list, max_length=10)
    authorized_contact_hint: str | None = Field(default=None, max_length=64)
    deadline_at: str | None = Field(default=None, max_length=64)
    source_event_kind: str = Field(default="ai_employee", max_length=64)
    cycle_id: str | None = None


class OfficerSuggestionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "request_callback", "reject"]
    note: str | None = Field(default=None, max_length=300)


class VoiceClarificationResultInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submission_id: str = Field(min_length=1, max_length=160)
    conversation_id: str = Field(min_length=1, max_length=160)
    case_ref: str
    case_version: int = Field(ge=1)
    source: VoiceTransport = "browser_voice"
    explicitly_confirmed: bool
    confirmed_answers: dict[str, str] = Field(default_factory=dict)
    corrections: list[dict[str, str]] = Field(default_factory=list)
    unresolved_fields: list[str] = Field(default_factory=list)
    recorded_at: datetime


class VoiceVerificationResultInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submission_id: str = Field(min_length=1, max_length=160)
    conversation_id: str = Field(min_length=1, max_length=160)
    case_ref: str
    case_version: int = Field(ge=1)
    cycle_id: str
    source: VoiceTransport = "browser_voice"
    outcome: VoiceVerificationOutcome
    explicitly_confirmed: bool
    explanation: str | None = Field(default=None, max_length=400)
    correction_of: str | None = None
    is_late: bool = False
    recorded_at: datetime


class VoiceCaseOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_ref: str
    case_version: int | None = None
    department_id: str | None = None
    sensitive_or_identity_hiding: bool = False
    suggestions: list[dict[str, Any]] = Field(default_factory=list)
    clarifications: list[dict[str, Any]] = Field(default_factory=list)
    verifications: list[dict[str, Any]] = Field(default_factory=list)
    channel_provenance: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_fields: list[str] = Field(default_factory=list)
    auto_closure_allowed: bool = False


class VoiceAdminOperationsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    readiness: VoiceReadinessResponse
    department_id: str | None = None
    suggestions: list[dict[str, Any]] = Field(default_factory=list)
    callbacks: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)


class OfficerVoiceCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=3, max_length=600)
    attached_case_ref: str | None = Field(default=None, max_length=64)
    auto_create_suggestion: bool = True


class UnifiedOutreachPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective_type: Literal["clarification", "status_update", "resolution_feedback"]
    channel: Literal["whatsapp", "voice", "both"] | None = None
    recipient_e164: str | None = Field(default=None, max_length=24)
    whatsapp_opt_in: bool = False
    voice_consent_confirmed: bool = False
    meaningful_update: bool = False
    citizen_requested_voice: bool = False
    cycle_id: str | None = Field(default=None, max_length=120)
    deadline_hours: int = Field(default=24, ge=1, le=168)
    missing_fields: list[str] = Field(default_factory=list, max_length=8)
    idempotency_key: str = Field(min_length=8, max_length=120)


class UnifiedOutreachApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fresh_call_consent_confirmed: bool = False
