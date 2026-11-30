"""FastAPI application entrypoint for HackFusion."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.citizen import router as citizen_router
from app.api.v1.corrections import router as corrections_router
from app.api.v1.health import router as health_router
from app.api.v1.officer_audit import router as officer_audit_router
from app.api.v1.officer_performance import router as officer_performance_router
from app.api.v1.officer_pivot import router as officer_pivot_router
from app.api.v1.officer_queue import router as officer_queue_router
from app.api.v1.officer_trends_scorecards import router as officer_trends_scorecards_router
from app.api.v1.officer_workload import router as officer_workload_router
from app.api.v1.officer_workload_calendar import router as officer_workload_calendar_router
from app.core.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    app_settings = settings or get_settings()

    application = FastAPI(
        title="LokSuno API",
        version=app_settings.app_version,
        docs_url="/docs" if app_settings.app_env != "production" else None,
        redoc_url="/redoc" if app_settings.app_env != "production" else None,
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: app_settings

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["Content-Disposition"],
    )

    application.include_router(health_router, prefix="/api/v1")
    application.include_router(health_router)
    application.include_router(citizen_router, prefix="/api/v1")
    application.include_router(officer_queue_router, prefix="/api/v1")
    application.include_router(officer_workload_router, prefix="/api/v1")
    application.include_router(officer_workload_calendar_router, prefix="/api/v1")
    application.include_router(officer_audit_router, prefix="/api/v1")
    application.include_router(corrections_router, prefix="/api/v1")
    application.include_router(officer_pivot_router, prefix="/api/v1")
    application.include_router(officer_trends_scorecards_router, prefix="/api/v1")
    application.include_router(officer_performance_router, prefix="/api/v1")

    return application


app = create_app()
