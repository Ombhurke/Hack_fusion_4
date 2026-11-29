"""Application settings loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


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

    # Hosted Supabase & database separation (POC-01 / M1)
    supabase_project_ref: str | None = None
    supabase_url: str | None = None
    supabase_publishable_key: str | None = None
    supabase_secret_key: str | None = None
    # Privileged migration/import connection ONLY; never use for citizen/officer queries
    supabase_migration_database_url: str | None = None
    # Restricted runtime connection role (NOSUPERUSER, NOBYPASSRLS)
    database_url: str | None = None

    # G6/G7 Geographical Heatmap & Area Drawing configuration
    heatmap_min_cell_threshold: int = 2
    heatmap_grid_size_deg: float = 0.005
    cross_citizen_heatmap_enabled: bool = False
    area_search_max_vertices: int = 100
    area_search_max_area_sq_km: float = 250.0

    # I2 Geocoding provider abstraction & Nominatim usage-policy controls
    geocoding_provider: str = "nominatim"
    geocoding_nominatim_base_url: str = "https://nominatim.openstreetmap.org"
    geocoding_user_agent: str = "LokSuno-Citizen-Portal/1.0 (+https://github.com/Ombhurke/Hack_fusion_4)"
    geocoding_contact_email: str = "grievance-ops@loksuno.example"
    geocoding_timeout_seconds: float = 8.0
    geocoding_min_interval_seconds: float = 1.0
    geocoding_cache_ttl_seconds: int = 86400
    geocoding_cache_max_entries: int = 512

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> list[str]:
        if value is None or value == "":
            return list(_DEFAULT_CORS_ORIGINS)
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                import json

                parsed = json.loads(stripped)
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("cors_origins must be a list of origins or comma-separated string")


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
