"""FastAPI application entrypoint for HackFusion."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.admin import router as admin_router
from app.api.v1.citizen import router as citizen_router
from app.api.v1.corrections import router as corrections_router
from app.api.v1.health import router as health_router
from app.api.v1.officer_audit import router as officer_audit_router
from app.api.v1.officer_communication import router as officer_communication_router
from app.api.v1.officer_performance import router as officer_performance_router
from app.api.v1.officer_pivot import router as officer_pivot_router
from app.api.v1.officer_queue import router as officer_queue_router
from app.api.v1.officer_trends_scorecards import router as officer_trends_scorecards_router
from app.api.v1.officer_workload import router as officer_workload_router
from app.api.v1.officer_workload_calendar import router as officer_workload_calendar_router
from app.api.v1.public_grievances import router as public_grievances_router
from app.api.v1.public_transparency import router as public_transparency_router
from app.api.v1.report_exports import router as report_exports_router
from app.api.v1.temporal_geo import router as temporal_geo_router
from app.core.config import Settings, get_settings, validate_production_communications_config
from app.core.langfuse_tracing import shutdown_langfuse
from app.features.access_hierarchy.router import router as access_hierarchy_router
from app.features.activity_timeline.router import router as activity_timeline_router
from app.features.ai_case.router import router as ai_case_router
from app.features.ai_support.router import router as ai_support_router
from app.features.assignments.router import router as assignments_router
from app.features.audit.router import router as audit_router
from app.features.browser_extension.router import router as browser_extension_router
from app.features.bulk_assignment.router import router as bulk_assignment_router
from app.features.communications.router import (
    internal_router as communications_internal_router,
)
from app.features.communications.router import (
    public_router as communications_public_router,
)
from app.features.consent.router import router as consent_router
from app.features.contractor_automation.router import router as contractor_automation_router
from app.features.department_ai.router import router as department_ai_router
from app.features.event_replay.router import router as event_replay_router
from app.features.evidence_derivatives.router import router as evidence_derivatives_router
from app.features.evidence_redaction.router import router as evidence_redaction_router
from app.features.identity_anonymisation.router import router as identity_anonymisation_router
from app.features.internal_notes.router import router as internal_notes_router
from app.features.nearby_support.router import router as nearby_support_router
from app.features.notifications.router import router as notifications_router
from app.features.officer_dashboard.router import router as officer_dashboard_router
from app.features.officer_scheduling.router import router as officer_scheduling_router
from app.features.open311.router import router as open311_router
from app.features.operations_intelligence.router import operations_router
from app.features.predictive_intelligence.router import (
    router as predictive_intelligence_router,
)
from app.features.priority_intelligence.router import router as priority_intelligence_router
from app.features.public_info.router import router as public_info_router
from app.features.reassignment.router import router as reassignment_router
from app.features.retention_policies.router import router as retention_policies_router
from app.features.sla.router import router as sla_router
from app.features.sla_escalation.router import router as sla_escalation_router
from app.features.status_transitions.router import router as status_transitions_router
from app.features.v4_workspace.live_integration import register_v4_integrated_routes
from app.features.voice_bridge import router as voice_bridge_router
from app.features.whatsapp.router import router as whatsapp_router
from app.features.work_orders.router import router as work_orders_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    app_settings = settings or get_settings()
    if (
        app_settings.app_env or ""
    ).strip().lower() == "production" and app_settings.communication_orchestrator_mode != "python":
        prod_errors = validate_production_communications_config(app_settings)
        if prod_errors:
            raise RuntimeError(
                "Refusing to start in production with invalid communications configuration: "
                + "; ".join(prod_errors)
            )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        import threading
        from datetime import UTC, datetime, timedelta

        stop_event = threading.Event()
        sweep_thread: threading.Thread | None = None
        if (
            (app_settings.app_env or "").strip().lower() == "production"
            and (app_settings.communication_orchestrator_mode or "python").strip().lower()
            == "python"
        ):
            from app.features.communications.live_local_dispatch import (
                _should_run_bridge,
                sweep_missing_worker_dispatches,
            )

            if _should_run_bridge(app_settings):
                since_utc = datetime.now(UTC) - timedelta(minutes=2)

                def _embedded_sweep_loop() -> None:
                    log = logging.getLogger("loksuno.embedded_worker")
                    log.info("Started embedded worker-dispatch reconciliation loop")
                    while not stop_event.wait(30.0):
                        try:
                            sweep_missing_worker_dispatches(
                                app_settings, since_utc=since_utc, limit=10
                            )
                        except Exception:
                            log.warning("Embedded worker-dispatch sweep error", exc_info=True)

                sweep_thread = threading.Thread(
                    target=_embedded_sweep_loop,
                    daemon=True,
                    name="loksuno-embedded-sweep",
                )
                sweep_thread.start()
        try:
            yield
        finally:
            stop_event.set()
            if sweep_thread is not None:
                sweep_thread.join(timeout=2.0)
            shutdown_langfuse()

    application = FastAPI(
        title="LokSuno API",
        version=app_settings.app_version,
        docs_url="/docs" if app_settings.app_env != "production" else None,
        redoc_url="/redoc" if app_settings.app_env != "production" else None,
        lifespan=_lifespan,
    )

    if settings is not None:
        application.dependency_overrides[get_settings] = lambda: app_settings

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "X-Actor-Scope",
            "X-Request-ID",
            "X-Support-Session-Token",
        ],
        expose_headers=["Content-Disposition"],
    )

    @application.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        # ServerErrorMiddleware wraps outside CORSMiddleware in Starlette; mirror allowed
        # Origin CORS headers explicitly so browsers display the structured JSON error
        # instead of an opaque "Failed to fetch".
        log = logging.getLogger("loksuno.api")
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        headers: dict[str, str] = {}
        origin = request.headers.get("origin")
        if origin and origin in app_settings.cors_origins:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers["Vary"] = "Origin"
        sqlstate = getattr(exc, "sqlstate", None)
        if sqlstate:
            return JSONResponse(
                status_code=500,
                headers=headers,
                content={
                    "error_code": f"DATABASE_ERROR_{sqlstate}",
                    "detail": (
                        f"Database operation failed (SQLSTATE {sqlstate}). "
                        "No blind retry was executed; inspect backend logs."
                    ),
                },
            )
        return JSONResponse(
            status_code=500,
            headers=headers,
            content={
                "error_code": "INTERNAL_SERVER_ERROR",
                "detail": (
                    "Unexpected server error while processing the request. "
                    "Inspect backend logs before retrying."
                ),
            },
        )

    application.include_router(health_router, prefix="/api/v1")
    application.include_router(health_router)
    application.include_router(citizen_router, prefix="/api/v1")
    application.include_router(browser_extension_router, prefix="/api/v1")
    application.include_router(audit_router, prefix="/api/v1")
    application.include_router(consent_router, prefix="/api/v1")
    application.include_router(officer_dashboard_router, prefix="/api/v1")
    application.include_router(contractor_automation_router, prefix="/api/v1")
    application.include_router(work_orders_router, prefix="/api/v1")
    application.include_router(priority_intelligence_router, prefix="/api/v1")
    application.include_router(officer_scheduling_router, prefix="/api/v1")
    application.include_router(assignments_router, prefix="/api/v1")
    application.include_router(status_transitions_router, prefix="/api/v1")
    application.include_router(sla_router, prefix="/api/v1")
    application.include_router(activity_timeline_router, prefix="/api/v1")
    application.include_router(officer_communication_router, prefix="/api/v1")
    application.include_router(temporal_geo_router, prefix="/api/v1")
    application.include_router(officer_queue_router, prefix="/api/v1")
    application.include_router(officer_workload_router, prefix="/api/v1")
    application.include_router(officer_workload_calendar_router, prefix="/api/v1")
    application.include_router(officer_audit_router, prefix="/api/v1")
    application.include_router(corrections_router, prefix="/api/v1")
    application.include_router(officer_pivot_router, prefix="/api/v1")
    application.include_router(officer_trends_scorecards_router, prefix="/api/v1")
    application.include_router(officer_performance_router, prefix="/api/v1")
    application.include_router(public_transparency_router, prefix="/api/v1")
    application.include_router(public_grievances_router, prefix="/api/v1")
    application.include_router(report_exports_router, prefix="/api/v1")
    application.include_router(identity_anonymisation_router, prefix="/api/v1")
    application.include_router(access_hierarchy_router, prefix="/api/v1")
    application.include_router(evidence_redaction_router, prefix="/api/v1")
    application.include_router(retention_policies_router, prefix="/api/v1")
    application.include_router(evidence_derivatives_router, prefix="/api/v1")
    application.include_router(bulk_assignment_router, prefix="/api/v1")
    application.include_router(sla_escalation_router, prefix="/api/v1")
    application.include_router(reassignment_router, prefix="/api/v1")
    application.include_router(internal_notes_router, prefix="/api/v1")
    application.include_router(nearby_support_router, prefix="/api/v1")
    application.include_router(notifications_router, prefix="/api/v1")
    application.include_router(communications_internal_router)
    application.include_router(communications_internal_router, prefix="/api/v1")
    application.include_router(communications_public_router, prefix="/api/v1")
    application.include_router(event_replay_router, prefix="/api/v1")
    application.include_router(open311_router, prefix="/api/v1")
    application.include_router(ai_case_router, prefix="/api/v1")
    application.include_router(admin_router, prefix="/api/v1")
    application.include_router(ai_support_router, prefix="/api/v1")
    application.include_router(department_ai_router, prefix="/api/v1")
    application.include_router(public_info_router, prefix="/api/v1")
    application.include_router(whatsapp_router, prefix="/api/v1")
    application.include_router(voice_bridge_router, prefix="/api/v1")
    application.include_router(operations_router, prefix="/api/v1")
    application.include_router(predictive_intelligence_router, prefix="/api/v1")
    register_v4_integrated_routes(application)

    return application


app = create_app()
