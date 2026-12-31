"""Health and readiness check endpoints."""

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from app.core.config import Settings, get_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Typed response payload for service availability checks."""

    status: str
    service: str
    environment: str
    version: str


class ReadinessResponse(BaseModel):
    """Typed response payload for dependency-backed readiness probes."""

    status: str
    database: str
    service: str


@router.get("/health", response_model=HealthResponse, summary="Service liveness check")
def read_health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return current API process liveness metadata."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        environment=settings.app_env,
        version=settings.app_version,
    )


@router.get(
    "/compliance/profile",
    summary="Explicit HackFusion strict-profile activation status",
)
def read_compliance_profile(settings: Settings = Depends(get_settings)) -> dict[str, object]:
    """Expose explicit strict-profile and Nanded-16 taluka restriction status."""
    from app.services.canonical_catalog_service import get_profile_activation_status

    return get_profile_activation_status(settings)


@router.get("/ready", response_model=ReadinessResponse, summary="Service readiness probe")
def read_readiness(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> ReadinessResponse:
    """Verify database connectivity before reporting service ready."""
    if not settings.database_url:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(
            status="not_ready",
            database="unconfigured",
            service=settings.app_name,
        )
    try:
        import psycopg

        with psycopg.connect(settings.database_url, connect_timeout=3) as conn:
            conn.execute("SELECT 1").fetchone()
        return ReadinessResponse(
            status="ready",
            database="ok",
            service=settings.app_name,
        )
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(
            status="not_ready",
            database="unreachable",
            service=settings.app_name,
        )
