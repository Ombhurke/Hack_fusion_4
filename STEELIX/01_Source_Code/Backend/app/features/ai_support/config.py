"""Environment-based configuration for the Citizen Support AI runtime (A01)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.paths import resolve_repo_root

_REPO_ROOT = resolve_repo_root()
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"


def _read_shared_env_fallback() -> dict[str, str]:
    """Read shared LLM_* values from .env files without overriding LOKSUNO_AI_SUPPORT_*."""
    merged: dict[str, str] = {}
    for env_path in (_REPO_ROOT / ".env", Path(".env")):
        if env_path.exists():
            for k, v in dotenv_values(env_path).items():
                if v is not None and v.strip():
                    merged[k] = v.strip()
    for key in ("LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "GEMINI_API_KEY"):
        val = os.environ.get(key)
        if val is not None and val.strip():
            merged[key] = val.strip()
    return merged


class AiSupportSettings(BaseSettings):
    """Server-side configuration for Citizen Support AI (never exposed to clients)."""

    model_config = SettingsConfigDict(
        env_prefix="LOKSUNO_AI_SUPPORT_",
        env_file=(_REPO_ROOT / ".env", Path(".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    provider: Literal["unconfigured", "gemini", "openai_compatible", "ollama", "fake"] = (
        "unconfigured"
    )
    model: str = "unconfigured"
    api_key: str | None = Field(default=None, repr=False)
    base_url: str = OPENAI_DEFAULT_BASE_URL
    timeout_seconds: float = Field(default=30.0, gt=0.1, le=90.0)
    max_provider_retries: int = Field(default=2, ge=0, le=4)

    # Automatic local Ollama fallback settings
    fallback_enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "auto"
    ollama_timeout_seconds: float = Field(default=75.0, gt=0.1, le=180.0)
    circuit_breaker_failure_threshold: int = Field(default=2, ge=1, le=10)
    circuit_breaker_cooldown_seconds: float = Field(default=30.0, ge=1.0, le=600.0)
    require_persistent_db: bool = False

    # Bounded session & memory limits (per A00 contract)
    auth_session_ttl_hours: int = Field(default=24, ge=1, le=168)
    anon_session_ttl_hours: int = Field(default=2, ge=1, le=24)
    max_memory_turns: int = Field(default=20, ge=2, le=100)
    max_memory_tokens: int = Field(default=8000, ge=500, le=32000)
    max_message_chars: int = Field(default=4000, ge=100, le=8000)

    # Sliding-window rate limits
    rate_limit_messages_per_minute: int = Field(default=20, ge=1, le=120)
    rate_limit_sessions_per_minute: int = Field(default=10, ge=1, le=60)

    # Tool execution & privacy limits
    default_tool_timeout_seconds: float = Field(default=3.0, gt=0.1, le=30.0)
    max_tool_calls_per_turn: int = Field(default=3, ge=1, le=6)
    allow_personal_data_to_cloud_llm: bool = False
    rep_user_ids: str = ""

    # LokSuno Hydrogen: Public Information Lookup & Policy Monitoring (all default OFF)
    public_information_lookup_enabled: bool = False
    policy_monitoring_enabled: bool = False
    policy_publication_enabled: bool = False
    policy_notifications_enabled: bool = False
    # While true, a notice found on the web can be reviewed and rejected but never published.
    policy_lab_dataset_authoritative: bool = True
    policy_olostep_enabled: bool = False
    civic_rights_olostep_enabled: bool = True
    policy_olostep_max_notices: int = Field(default=5, ge=1, le=10)
    policy_olostep_daily_credit_limit: int = Field(default=100, ge=1, le=10_000)
    olostep_api_key: str | None = Field(
        default=None,
        repr=False,
        validation_alias=AliasChoices("OLOSTEP_API_KEY", "olostep_api_key"),
    )
    public_info_model: str = "gemini-2.5-flash"
    public_info_timeout_seconds: float = Field(default=12.0, gt=0.5, le=30.0)
    public_info_max_requests_per_turn: int = Field(default=2, ge=1, le=2)
    public_info_max_concurrency: int = Field(default=4, ge=1, le=32)
    public_info_rate_limit_per_user_per_minute: int = Field(default=6, ge=1, le=60)
    public_info_rate_limit_global_per_minute: int = Field(default=40, ge=1, le=500)
    public_info_circuit_breaker_threshold: int = Field(default=3, ge=1, le=10)
    public_info_circuit_breaker_cooldown_seconds: float = Field(default=30.0, gt=1.0, le=300.0)
    public_info_allowed_hosts: str = (
        "gr.maharashtra.gov.in,maharashtra.gov.in,nanded.gov.in,"
        "nandedwaghalacorporation.in,pib.gov.in,india.gov.in,"
        "myscheme.gov.in,lokrajya.maharashtra.gov.in"
    )
    public_info_reviewer_user_ids: str = ""

    @model_validator(mode="after")
    def _apply_shared_llm_env_defaults(self) -> AiSupportSettings:
        """Reuse LLM_PROVIDER / LLM_API_KEY / LLM_MODEL when LOKSUNO_AI_SUPPORT_* is unset."""
        shared = _read_shared_env_fallback()
        if self.provider == "unconfigured":
            llm_prov = shared.get("LLM_PROVIDER", "").lower()
            if llm_prov in {"gemini", "openai_compatible", "ollama"}:
                self.provider = llm_prov  # type: ignore[assignment]
        if self.model == "unconfigured" and shared.get("LLM_MODEL"):
            self.model = shared["LLM_MODEL"]
        if not self.api_key and shared.get("LLM_API_KEY"):
            self.api_key = shared["LLM_API_KEY"]
        elif not self.api_key and self.provider == "gemini" and shared.get("GEMINI_API_KEY"):
            self.api_key = shared["GEMINI_API_KEY"]
        if self.provider == "gemini" and self.base_url == OPENAI_DEFAULT_BASE_URL:
            self.base_url = GEMINI_OPENAI_BASE_URL
        return self

    @property
    def olostep_ready(self) -> bool:
        return bool(self.policy_olostep_enabled and (self.olostep_api_key or "").strip())

    @property
    def civic_rights_olostep_ready(self) -> bool:
        return bool(self.civic_rights_olostep_enabled and (self.olostep_api_key or "").strip())

    @property
    def effective_base_url(self) -> str:
        if self.provider == "gemini" and self.base_url == OPENAI_DEFAULT_BASE_URL:
            return GEMINI_OPENAI_BASE_URL
        return self.base_url


@lru_cache(maxsize=1)
def get_ai_support_settings() -> AiSupportSettings:
    """Return cached Citizen Support AI settings loaded from environment."""
    return AiSupportSettings()
