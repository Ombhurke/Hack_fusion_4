"""Application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
_DEFAULT_EVIDENCE_MIME_TYPES = [
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/pdf",
]


def _parse_string_list(value: Any, default: list[str], field_label: str) -> list[str]:
    if value is None or value == "":
        return list(default)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            import json

            parsed = json.loads(stripped)
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in stripped.split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError(f"{field_label} must be a list or comma-separated string")


class Settings(BaseSettings):
    """Runtime configuration for the HackFusion backend service."""

    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", Path(".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "hackfusion-api"
    app_version: str = "0.1.0"
    app_env: str = "development"
    app_log_level: str = "INFO"

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: Annotated[list[str], NoDecode] = _DEFAULT_CORS_ORIGINS

    # Authoritative deployment geographic metadata (strictly Nanded district & its 16 talukas)
    deployment_district_name: str = "Nanded"
    deployment_state_name: str = "Maharashtra"
    # LokSuno Nyaya — Module 1 Protected Grievance Foundation (fail-closed by default).
    # Do NOT enable real sensitive-case intake until authorized human handling and
    # confidentiality safeguards are verified.
    nyaya_module1_enabled: bool = False
    nyaya_module2_enabled: bool = False
    nyaya_module3_enabled: bool = False
    nyaya_module4_enabled: bool = False
    nyaya_module5_enabled: bool = False
    nyaya_live_referrals_enabled: bool = False

    # When True, enforces strict HackFusion 4.0 compliance profile:
    # - disables admin department_routing_overrides (category_master is strictly canonical)
    # - restricts active intake/routing geography to the 16 supplied Nanded talukas
    hackfusion_strict_profile: bool = True

    # Citizen Phone OTP Verification & Staged Rollout Policy
    # Fail-closed by default: no Twilio credit spent or SMS sent unless BOTH
    # phone_otp_enabled=True and phone_otp_send_enabled=True with real credentials.
    phone_otp_enabled: bool = False
    phone_otp_send_enabled: bool = False
    phone_otp_provider: Literal["unavailable", "twilio_verify", "supabase_auth"] = "unavailable"
    twilio_verify_service_sid: str | None = None
    phone_otp_ttl_seconds: int = 600
    phone_otp_resend_cooldown_seconds: int = 60
    phone_otp_max_attempts: int = 5
    phone_otp_hourly_limit: int = 5
    phone_otp_per_number_hourly_limit: int = 3
    # Optional persistent global cap on outbound OTP attempts across all accounts/numbers.
    # Counts reserved, accepted, and uncertain (timeout) sends; never resets at midnight.
    phone_otp_max_total_attempts: int | None = None
    # Optional comma-separated exact E.164 test recipient allowlist (fail-closed when non-empty).
    phone_otp_recipient_allowlist: str = ""

    # Shared WhatsApp Integration (fail-closed defaults; NEVER spends credits or sends unless BOTH
    # whatsapp_enabled=True and whatsapp_send_enabled=True with real server-side credentials).
    # Provider: "twilio" (default for compatibility) or "meta_cloud" (Meta Cloud API; "meta" works too).
    whatsapp_enabled: bool = False
    whatsapp_send_enabled: bool = False
    whatsapp_provider: Literal["twilio", "meta_cloud"] = "twilio"
    twilio_webhook_auth_token: str | None = None
    twilio_whatsapp_sender: str | None = None
    twilio_whatsapp_webhook_base_url: str | None = None
    twilio_whatsapp_template_contractor_sid: str | None = None
    twilio_whatsapp_template_verification_sid: str | None = None
    twilio_whatsapp_template_status_sid: str | None = None
    # Meta WhatsApp Cloud API (server-side only; never expose secrets to frontend or logs)
    # Graph API v27.0 is the current latest supported version (v21.0 retires Jan 21, 2027).
    meta_whatsapp_access_token: str | None = None
    meta_whatsapp_phone_number_id: str | None = None
    meta_whatsapp_display_number: str | None = None
    meta_whatsapp_app_secret: str | None = None
    meta_whatsapp_verify_token: str | None = None
    meta_whatsapp_graph_api_version: str = "v27.0"
    meta_whatsapp_business_account_id: str | None = None
    meta_whatsapp_template_contractor_name: str | None = None
    meta_whatsapp_template_verification_name: str | None = None
    meta_whatsapp_template_status_name: str | None = None
    meta_whatsapp_template_language: str = "en"
    meta_whatsapp_media_allowed_hosts: str = "lookaside.fbsbx.com,graph.facebook.com"
    meta_whatsapp_estimated_unit_cost_usd: float = 0.0040
    # Shared WhatsApp guardrails & budgets
    whatsapp_max_messages_per_day: int = 50
    whatsapp_max_messages_per_case_per_day: int = 5
    # Optional hard total outbound cap across a controlled test run (never resets at midnight UTC).
    whatsapp_max_total_outbound_messages: int | None = None
    # Optional comma-separated exact E.164 recipient allowlist (fail-closed when non-empty).
    whatsapp_recipient_allowlist: str = ""
    # Explicit narrow opt-in permitting allowlisted WhatsApp delivery while keeping
    # HACKFUSION_STRICT_PROFILE=true (16 Nanded talukas only; Voice PSTN still blocked).
    whatsapp_allow_allowlisted_in_strict_profile: bool = False
    whatsapp_media_max_bytes: int = 10_485_760
    whatsapp_media_allowed_hosts: str = "api.twilio.com,media.twiliocdn.com"
    whatsapp_spend_cap_usd: float = 1.50
    whatsapp_estimated_unit_cost_usd: float = 0.0085

    # Stage 7 Voice Integration (fail-closed defaults; never places live calls unless explicitly enabled)
    # Browser voice (free/interactive WebRTC/WS Sahayak) is gated separately from paid outbound PSTN calls.
    voice_integration_enabled: bool = False
    voice_browser_enabled: bool = False
    voice_live_calls_enabled: bool = False
    voice_webhook_secret: str | None = None
    voice_elevenlabs_api_key: str | None = None
    voice_elevenlabs_agent_id: str | None = None
    voice_elevenlabs_phone_number_id: str | None = None
    # Single predefined E.164 destination allowed for the citizen portal "Call me" control.
    voice_predefined_call_number: str = ""
    voice_token_ttl_seconds: int = 900
    voice_bridge_store_backend: Literal["sqlite", "postgres"] = "sqlite"
    voice_bridge_db_path: str = ""
    voice_daily_call_cap: int = 3
    voice_cooldown_seconds: int = 60
    # Staged enrollment rollout:
    # - "optional": existing & new citizens can submit once profile fields + email are complete;
    #               phone_verified stays strictly false until real OTP is completed.
    # - "new_users_only": accounts created before citizen_enrollment_cutoff_at retain access;
    #                     new enrollments MUST verify phone OTP before submitting.
    # - "required": strict gate — all citizens MUST verify phone OTP before submitting.
    citizen_phone_verification_policy: Literal["optional", "new_users_only", "required"] = (
        "optional"
    )
    citizen_enrollment_cutoff_at: str | None = None

    # Hosted Supabase & database separation (POC-01 / M1)
    supabase_project_ref: str | None = None
    supabase_url: str | None = None
    supabase_publishable_key: str | None = None
    supabase_secret_key: str | None = None
    # Privileged migration/import connection ONLY; never use for citizen/officer queries
    supabase_migration_database_url: str | None = None
    # Restricted runtime connection role (NOSUPERUSER, NOBYPASSRLS)
    database_url: str | None = None

    # C1 Evidence Storage settings (private Supabase Storage bucket)
    evidence_storage_bucket: str = "Greviance_uploads"
    evidence_max_file_size_mb: int = 10
    evidence_allowed_mime_types: Annotated[list[str], NoDecode] = _DEFAULT_EVIDENCE_MIME_TYPES
    evidence_signed_url_ttl_seconds: int = 60
    evidence_max_files_per_grievance: int = 5

    # Phase 4R Resolution & Dispute Lifecycle Evidence Settings
    # Keep complaint evidence rules separate; video remains explicitly gated until
    # a dedicated private media bucket & server-side metadata sanitizer (ffmpeg) exist.
    lifecycle_evidence_max_files_per_attempt: int = 5
    dispute_evidence_max_files_per_dispute: int = 3
    resolution_image_max_file_size_mb: int = 10
    resolution_image_max_dimension_px: int = 8000
    resolution_video_evidence_enabled: bool = False
    resolution_video_max_file_size_mb: int = 25
    resolution_video_max_duration_seconds: int = 60
    lifecycle_staging_ttl_hours: int = 24

    # G6/G7 Geographical Heatmap & Area Drawing configuration
    heatmap_min_cell_threshold: int = 2
    heatmap_grid_size_deg: float = 0.005
    cross_citizen_heatmap_enabled: bool = False
    area_search_max_vertices: int = 100
    area_search_max_area_sq_km: float = 250.0

    # I2 Geocoding provider abstraction & Nominatim usage-policy controls
    geocoding_provider: str = "nominatim"
    geocoding_nominatim_base_url: str = "https://nominatim.openstreetmap.org"
    geocoding_user_agent: str = (
        "LokSuno-Citizen-Portal/1.0 (+https://github.com/Ombhurke/Hack_fusion_4)"
    )
    geocoding_contact_email: str = "grievance-ops@loksuno.example"
    geocoding_timeout_seconds: float = 8.0
    geocoding_min_interval_seconds: float = 1.0
    geocoding_cache_ttl_seconds: int = 86400
    geocoding_cache_max_entries: int = 512

    # P7 / P4 Public Transparency & Disclosure Governance
    p4_anonymisation_enabled: bool = False
    allow_public_synthetic_demo: bool = False
    public_min_cell_threshold: int = 5
    public_max_date_range_days: int = 366
    public_max_filter_dimensions: int = 2

    # I6 / P6 Public Grievance API & Rate Limiting
    p6_public_record_disclosure_enabled: bool = False
    public_rate_limiter_backend: str = "unavailable"
    public_rate_limit_requests_per_minute: int = 30
    public_grievance_max_page_size: int = 25
    public_grievance_max_page: int = 40
    trust_proxy_headers: bool = False

    # I5 Authorised Report Export Service
    p6_export_policy_enabled: bool = False
    report_export_max_rows: int = 5000
    report_export_max_bytes: int = 5 * 1024 * 1024
    report_export_ttl_seconds: int = 300
    report_export_max_date_range_days: int = 366

    # B01 Case Intelligence & Department AI Model Runtimes
    llm_provider: str = ""
    llm_api_key: str | None = None
    llm_model: str = "gemini-2.5-flash"
    llm_timeout_seconds: float = 15.0
    llm_max_retries: int = 2
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str | None = None
    local_vllm_base_url: str | None = None
    speech_provider: str = ""
    speech_api_key: str | None = None
    workflow_worker_min_job_interval_seconds: float = 0.0
    workflow_worker_max_concurrency: int = 4
    workflow_worker_per_department_concurrency: int = 1
    workflow_worker_per_provider_concurrency: int = 4
    workflow_worker_lease_seconds: int = 120
    workflow_worker_heartbeat_interval_seconds: float = 30.0
    workflow_worker_aging_priority_boost_seconds: float = 300.0
    enable_deterministic_intake_fast_path: bool = False

    # D1 Batch B: Explicit proactive monitoring controls (disabled by default)
    proactive_monitoring_enabled: bool = False
    proactive_interval_seconds: float | None = None
    proactive_max_cases_per_cycle: int = 5
    proactive_scan_batch_size: int = 100
    proactive_cooldown_seconds: float = 900.0
    # Comma-separated official department codes in AI scope (empty = derive dynamically from DB)
    ai_enabled_department_codes: str = ""

    # Phase 5 Department Gmail OAuth & Mailbox Integration
    gmail_oauth_client_id: str | None = None
    gmail_oauth_client_secret: str | None = None
    gmail_oauth_redirect_uri: str | None = None
    gmail_pubsub_topic: str | None = None
    gmail_pubsub_verification_token: str | None = None
    department_secret_master_key: str | None = None
    department_email_send_budget_bytes: int = 10 * 1024 * 1024
    department_email_claim_ttl_hours: int = 72
    mailbox_full_sync_max_messages: int = 500
    mailbox_poll_interval_seconds: float = 60.0
    mailbox_poll_max_threads_per_cycle: int = 10

    # I3 Outbound Notification SMTP Transport (preserved rollback path)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_use_tls: bool = True
    smtp_timeout_seconds: float = 10.0

    # Preferred Transactional Email Transport — Resend (requires verified domain & API key)
    resend_api_key: str | None = None
    resend_from_email: str | None = None
    resend_base_url: str = "https://api.resend.com"
    resend_timeout_seconds: float = 10.0

    # Development / Demo Outbound Email Delivery Override (disabled by default; fail-closed)
    email_delivery_mode: Literal["disabled", "sandbox", "live"] = "disabled"
    email_sandbox_allowlist: str = ""
    # Explicit narrow opt-in permitting allowlisted SANDBOX Gmail delivery while keeping
    # HACKFUSION_STRICT_PROFILE=true (16 Nanded talukas only, WhatsApp/Voice still blocked).
    email_allow_sandbox_in_strict_profile: bool = False

    # Group 3: Twilio WhatsApp Business API & Programmable Voice Call Fallback
    twilio_provider_enabled: bool = False
    twilio_sandbox_mode: bool = True
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_api_key_sid: str | None = None
    twilio_api_key_secret: str | None = None
    twilio_whatsapp_from: str | None = None
    twilio_pilot_recipient: str | None = None
    twilio_voice_from: str | None = None
    twilio_phone_number: str | None = None
    twilio_voice_enabled: bool = True
    twilio_request_timeout_seconds: float = 10.0
    twilio_webhook_inbound_url: str | None = None
    twilio_webhook_status_url: str | None = None
    twilio_media_public_base_url: str | None = None
    contractor_portal_base_url: str = "http://127.0.0.1:5173"
    frontend_base_url: str | None = None
    contractor_confirmation_timeout_hours: int = 2
    automated_contractor_calling_enabled: bool = False
    evidence_max_gps_distance_meters: float = 150.0
    contractor_call_max_retries: int = 2
    contractor_call_retry_cooldown_minutes: int = 30

    # Phase 6 Department Knowledge RAG & Related-Incident Matching
    embedding_provider: str = ""
    embedding_api_key: str | None = None
    embedding_model: str = "gemini-embedding-001"
    embedding_version: str = "v1beta"
    embedding_dimensions: int = 768
    embedding_timeout_seconds: float = 12.0
    enable_cnn_image_similarity: bool = False
    image_embedding_provider: str = ""
    image_embedding_model: str = ""

    # Phase 4/A09 Explicit Dispute Policy Profile (default keeps municipality supervisor review)
    dispute_policy_profile: Literal["municipality", "contest"] = "municipality"

    # Langfuse Observability & Tracing (optional; fail-open, PII-redacted)
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_base_url: str | None = None
    langfuse_host: str | None = None
    langfuse_enabled: bool | None = None
    langfuse_environment: str | None = None

    # Arize AX Observability (arize-otel + OpenInference; coexists with Langfuse)
    arize_space_id: str | None = None
    arize_api_key: str | None = None
    arize_project_name: str = "loksuno-grievance-platform"
    arize_endpoint: str | None = None
    arize_enabled: bool | None = None

    # LangSmith Observability (RunTree; supports regional endpoints e.g. AWS US)
    langsmith_api_key: str | None = None
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    langsmith_project: str = "loksuno-grievance-platform"
    langsmith_tracing: bool | None = None

    # n8n Central Communication Orchestration (rollback-safe feature flag)
    communication_orchestrator_mode: Literal["python", "n8n", "shadow"] = "python"
    n8n_base_url: str = "https://grievance.app.n8n.cloud"
    n8n_webhook_url: str | None = None
    n8n_webhook_secret: str | None = None
    n8n_dispatcher_header_secret: str | None = None
    n8n_api_key: str | None = None
    n8n_request_timeout_seconds: float = 10.0
    communications_internal_token: str | None = None
    communications_action_token_secret: str | None = None
    communications_action_token_ttl_hours: int = 24
    worker_email_ack_timeout_minutes: int = 30
    worker_whatsapp_ack_timeout_minutes: int = 30
    worker_contact_tz: str = "Asia/Kolkata"
    worker_contact_start_hour: int = 8
    worker_contact_end_hour: int = 20
    public_app_base_url: str = "http://localhost:5173"
    public_api_base_url: str = "http://127.0.0.1:8000"

    # ElevenLabs Conversational AI Outbound Calling
    elevenlabs_agent_id: str | None = None
    elevenlabs_agent_phone_number_id: str | None = None
    elevenlabs_webhook_secret: str | None = None
    elevenlabs_api_key: str | None = None

    @field_validator("whatsapp_provider", mode="before")
    @classmethod
    def _normalize_whatsapp_provider(cls, value: Any) -> Any:
        return "meta_cloud" if str(value).strip().lower() == "meta" else value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> list[str]:
        return _parse_string_list(value, _DEFAULT_CORS_ORIGINS, "cors_origins")

    @field_validator("evidence_allowed_mime_types", mode="before")
    @classmethod
    def _parse_evidence_mimes(cls, value: Any) -> list[str]:
        return [
            item.lower()
            for item in _parse_string_list(
                value, _DEFAULT_EVIDENCE_MIME_TYPES, "evidence_allowed_mime_types"
            )
        ]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


def _is_insecure_or_local_url(url: str) -> bool:
    low = (url or "").strip().lower()
    if not low.startswith("https://"):
        return True
    from urllib.parse import urlparse

    host = (urlparse(low).hostname or "").strip().lower()
    return (
        not host
        or host in {"localhost", "127.0.0.1", "0.0.0.0"}
        or host.endswith(".local")
        or host.endswith(".example")
    )


def validate_production_communications_config(settings: Settings) -> list[str]:
    """Return structured validation errors for production URLs & communication secrets.

    Never includes secret values or raw URLs with query strings in error text.
    """
    if (settings.app_env or "").strip().lower() != "production":
        return []
    errs: list[str] = []
    for name in ("public_api_base_url", "public_app_base_url", "n8n_base_url"):
        val = (getattr(settings, name, None) or "").strip()
        if not val or _is_insecure_or_local_url(val):
            errs.append(f"{name.upper()} must be a non-local HTTPS URL in production.")
    geo_email = (settings.geocoding_contact_email or "").strip().lower()
    if not geo_email or geo_email.endswith(".example") or geo_email.endswith(".local"):
        errs.append("GEOCODING_CONTACT_EMAIL must be a real contact email in production.")
    if (settings.email_delivery_mode or "").strip().lower() == "sandbox":
        errs.append("EMAIL_DELIVERY_MODE=sandbox is forbidden in production.")
    for email_key in ("smtp_from_email", "resend_from_email"):
        addr = (getattr(settings, email_key, None) or "").strip().lower()
        if addr and (addr.endswith(".local") or addr.endswith(".example")):
            errs.append(f"{email_key.upper()} cannot use a .local or .example domain.")
    if settings.communication_orchestrator_mode != "python":
        wh_url = (settings.n8n_webhook_url or "").strip()
        if not wh_url or _is_insecure_or_local_url(wh_url):
            errs.append("N8N_WEBHOOK_URL must be a non-local HTTPS URL when orchestration is on.")
        if len((settings.n8n_webhook_secret or "").strip()) < 16:
            errs.append("N8N_WEBHOOK_SECRET (>=16 chars) is required in production.")
        if len((settings.communications_internal_token or "").strip()) < 16:
            errs.append("COMMUNICATIONS_INTERNAL_TOKEN (>=16 chars) is required in production.")
        if len((settings.communications_action_token_secret or "").strip()) < 16:
            errs.append(
                "COMMUNICATIONS_ACTION_TOKEN_SECRET (>=16 chars) is required in production."
            )
    return errs
