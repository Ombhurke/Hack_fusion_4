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

    # Authoritative deployment geographic metadata (statewide Maharashtra scope; no fixed district)
    deployment_district_name: str = ""
    deployment_state_name: str = "Maharashtra"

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

    # Twilio WhatsApp & Outbound Voice Telephony
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_whatsapp_from: str | None = None
    twilio_phone_number: str | None = None

    # ElevenLabs Conversational AI Outbound Calling
    elevenlabs_agent_id: str | None = None
    elevenlabs_agent_phone_number_id: str | None = None
    elevenlabs_webhook_secret: str | None = None
    elevenlabs_api_key: str | None = None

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
