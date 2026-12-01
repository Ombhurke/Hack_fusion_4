"""Environment-based configuration for the Citizen Support AI runtime (A01)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[4]


class AiSupportSettings(BaseSettings):
    """Server-side configuration for Citizen Support AI (never exposed to clients)."""

    model_config = SettingsConfigDict(
        env_prefix="LOKSUNO_AI_SUPPORT_",
        env_file=(_REPO_ROOT / ".env", Path(".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    provider: Literal["unconfigured", "openai_compatible", "fake"] = "unconfigured"
    model: str = "unconfigured"
    api_key: str | None = Field(default=None, repr=False)
    base_url: str = "https://api.openai.com/v1"
    timeout_seconds: float = Field(default=12.0, gt=0.1, le=60.0)
    max_provider_retries: int = Field(default=1, ge=0, le=3)

    # Bounded session & memory limits (per A00 contract)
    auth_session_ttl_hours: int = Field(default=24, ge=1, le=168)
    anon_session_ttl_hours: int = Field(default=2, ge=1, le=24)
    max_memory_turns: int = Field(default=20, ge=2, le=100)
    max_memory_tokens: int = Field(default=8000, ge=500, le=32000)
    max_message_chars: int = Field(default=4000, ge=100, le=8000)

    # Sliding-window rate limits
    rate_limit_messages_per_minute: int = Field(default=20, ge=1, le=120)
    rate_limit_sessions_per_minute: int = Field(default=10, ge=1, le=60)

    # Tool execution limits
    default_tool_timeout_seconds: float = Field(default=3.0, gt=0.1, le=30.0)
    max_tool_calls_per_turn: int = Field(default=3, ge=1, le=6)


@lru_cache(maxsize=1)
def get_ai_support_settings() -> AiSupportSettings:
    """Return cached Citizen Support AI settings loaded from environment."""
    return AiSupportSettings()
