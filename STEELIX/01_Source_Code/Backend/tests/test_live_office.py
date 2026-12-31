"""Tests for read-only Admin Live Office & Grievance Digital Twin."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import get_settings
from app.features.department_ai.dependencies import get_department_operations_service
from app.features.department_ai.live_office_routes import (
    get_live_office_service,
    live_office_router,
)
from app.features.department_ai.live_office_service import (
    CAPABILITY_REGISTRY,
    STATION_LABELS,
    STATION_ORDER,
    LiveOfficeService,
    _mask_phone,
    _safe_table_query,
    map_activity_to_station_and_label,
)


def _make_actor(email: str = "tester@example.com") -> AuthenticatedCitizen:
    return AuthenticatedCitizen(
        user_id=UUID("00000000-0000-0000-0000-000000000001"),
        email=email,
    )


def _make_test_app(scope: str) -> TestClient:
    app = FastAPI()
    app.include_router(live_office_router, prefix="/api/v1")

    class FakeOpsService:
        def get_dashboard(self, _actor: AuthenticatedCitizen) -> SimpleNamespace:
            return SimpleNamespace(scope=scope)

    class FakeLiveOfficeService:
        def list_departments(self):
            return {"items": [], "snapshot_watermark": "2026-12-28T00:00:00+00:00"}

        def get_department_snapshot(self, *_args, **_kwargs):
            raise AssertionError("Should not reach service for non-admin")

        def get_station_detail(self, *_args, **_kwargs):
            raise AssertionError("Should not reach service for non-admin")

        def get_case_timeline(self, *_args, **_kwargs):
            raise AssertionError("Should not reach service for non-admin")

    app.dependency_overrides[get_current_citizen] = _make_actor
    app.dependency_overrides[get_department_operations_service] = lambda: FakeOpsService()
    app.dependency_overrides[get_live_office_service] = lambda: FakeLiveOfficeService()
    return TestClient(app)


def test_non_admin_rejected_on_all_live_office_routes() -> None:
    for scope in ("citizen", "officer", "supervisor", "department_admin"):
        client = _make_test_app(scope)
        for path in (
            "/api/v1/admin/live-office/departments",
            "/api/v1/admin/live-office/departments/D002",
            "/api/v1/admin/live-office/departments/D002/stations/comms",
            "/api/v1/admin/live-office/departments/D002/cases/LS-2026-34B4FD2D/timeline",
        ):
            resp = client.get(path)
            assert resp.status_code == 403, f"Expected 403 for scope={scope} on {path}"


def test_platform_admin_allowed_to_list_departments() -> None:
    client = _make_test_app("platform_admin")
    resp = client.get("/api/v1/admin/live-office/departments")
    assert resp.status_code == 200
    assert resp.json()["items"] == []


def test_activity_mapping_keeps_waiting_and_failure_off_avatar() -> None:
    assert map_activity_to_station_and_label(workflow_cursor="a07:AWAITING_FIELD_RESPONSE") == (
        "comms",
        "Awaiting Reply",
    )
    assert map_activity_to_station_and_label(workflow_cursor="a06:AWAITING_OFFICER_APPROVAL") == (
        "officer_review",
        "Awaiting Approval",
    )
    assert map_activity_to_station_and_label(
        workflow_cursor="b05:AWAITING_CITIZEN_VERIFICATION"
    ) == ("feedback", "Awaiting Feedback")
    assert map_activity_to_station_and_label(job_status="FAILED") == (
        "queue",
        "Retry Scheduled",
    )
    assert map_activity_to_station_and_label(job_status="DEAD_LETTER") == (
        "officer_review",
        "Blocked (Dead Letter)",
    )
    assert map_activity_to_station_and_label(
        job_status="DEAD_LETTER", canonical_status="CLOSED"
    ) == ("queue", "Archived Failure")
    assert map_activity_to_station_and_label(
        event_type="department_employee.work_started"
    ) == ("avatar", "Work Started")
    assert map_activity_to_station_and_label(
        event_type="department_ai.work_dispatched"
    ) == ("queue", "Work Dispatched")
    assert map_activity_to_station_and_label(
        event_type="tool.detect_related_incidents"
    ) == ("evidence", "Tool: detect_related_incidents")
    assert map_activity_to_station_and_label(canonical_status="SUBMITTED") == (
        "intake",
        "Awaiting Triage",
    )
    assert map_activity_to_station_and_label(
        canonical_status="SUBMITTED", job_status="LEASED", job_type="classify_and_route"
    ) == ("intake", "Classifying Issue")


def test_field_ops_station_and_automation_capabilities() -> None:
    assert "field_ops" in STATION_ORDER
    assert STATION_LABELS["field_ops"] == "Field & Contractor Desk"

    by_id = {c.capability_id: c for c in CAPABILITY_REGISTRY}
    assert "field_ops.contractor_dispatch" in by_id
    assert "comms.whatsapp.meta_cloud" in by_id
    assert "comms.voice.fallback" in by_id
    assert "comms.email.transactional" in by_id

    meta = by_id["comms.whatsapp.meta_cloud"]
    assert meta.check_availability(
        {
            "whatsapp_provider": "meta_cloud",
            "whatsapp_enabled": True,
            "whatsapp_send_enabled": True,
            "meta_whatsapp_has_token": True,
            "meta_whatsapp_has_phone_id": False,
        }
    )[0] == "degraded"
    assert meta.check_availability(
        {
            "whatsapp_provider": "meta_cloud",
            "whatsapp_enabled": True,
            "whatsapp_send_enabled": True,
            "meta_whatsapp_has_token": True,
            "meta_whatsapp_has_phone_id": True,
            "whatsapp_active_windows": 2,
        }
    ) == ("ready", None)
    assert meta.check_availability(
        {"whatsapp_provider": "meta_cloud", "whatsapp_enabled": False}
    )[0] == "not_configured"

    voice = by_id["comms.voice.fallback"]
    assert voice.check_availability({"voice_integration_enabled": False})[0] == "not_configured"
    assert (
        voice.check_availability(
            {
                "voice_integration_enabled": True,
                "voice_has_el_key": True,
                "voice_live_calls_enabled": False,
            }
        )[0]
        == "degraded"
    )
    assert (
        voice.check_availability(
            {
                "voice_integration_enabled": True,
                "voice_has_el_key": True,
                "voice_live_calls_enabled": True,
            }
        )
        == ("ready", None)
    )

    email_tx = by_id["comms.email.transactional"]
    assert (
        email_tx.check_availability({"email_delivery_mode": "sandbox", "email_has_resend": True})[0]
        == "degraded"
    )
    assert (
        email_tx.check_availability({"email_delivery_mode": "live", "email_has_resend": True})
        == ("ready", None)
    )

    assert map_activity_to_station_and_label(event_type="contractor.assigned") == (
        "field_ops",
        "Contractor Event",
    )
    assert map_activity_to_station_and_label(event_type="field_visit.scheduled") == (
        "field_ops",
        "Visit Scheduled",
    )
    assert _mask_phone("+919022434807") == "+91******4807"
    assert _mask_phone("123") == "****"


def test_safe_table_query_rolls_back_savepoint_on_error() -> None:
    calls: list[str] = []

    class FakeConn:
        def execute(self, sql: str, _params: tuple = ()):
            calls.append(sql)
            if sql.startswith("SELECT"):
                raise RuntimeError("missing table")
            return SimpleNamespace(fetchall=lambda: [])

    assert _safe_table_query(FakeConn(), "sp_test", "SELECT 1") == []
    assert calls[0] == "SAVEPOINT sp_test"
    assert "ROLLBACK TO SAVEPOINT sp_test" in calls
    assert "RELEASE SAVEPOINT sp_test" in calls


def test_field_ops_route_enforces_platform_admin() -> None:
    client = _make_test_app("officer")
    resp = client.get("/api/v1/admin/live-office/departments/D005/stations/field_ops")
    assert resp.status_code == 403


def test_capability_registry_exposes_whatsapp_slot_as_not_available() -> None:
    by_id = {c.capability_id: c for c in CAPABILITY_REGISTRY}
    assert "comms.gmail.email" in by_id
    assert "comms.whatsapp.read" in by_id
    wa = by_id["comms.whatsapp.read"]
    assert wa.station_id == "comms"
    assert wa.channel == "whatsapp"
    assert wa.provider == "twilio"
    avail, reason = wa.check_availability({"gmail_connected": True})
    assert avail == "not_available"
    assert reason and "Twilio WhatsApp" in reason

    gmail = by_id["comms.gmail.email"]
    assert gmail.check_availability({"gmail_connected": True}) == ("ready", None)
    assert gmail.check_availability({"gmail_connected": False})[0] == "not_configured"


def _has_real_db() -> bool:
    settings = get_settings()
    return bool(settings.database_url)


@pytest.mark.skipif(not _has_real_db(), reason="No real database URL configured")
def test_real_db_isolation_and_control_case_preserved() -> None:
    from fastapi import HTTPException

    svc = LiveOfficeService()

    depts = svc.list_departments()
    codes = {d.department_code for d in depts.items}
    assert "D001" in codes
    assert "D002" in codes

    snap_d002 = svc.get_department_snapshot("D002")
    snap_d001 = svc.get_department_snapshot("D001")
    assert snap_d002.department_code == "D002"
    assert snap_d001.department_code == "D001"
    assert snap_d002.read_only is True

    d002_refs = {g.tracking_ref for g in snap_d002.grievances}
    d001_refs = {g.tracking_ref for g in snap_d001.grievances}
    assert d002_refs.isdisjoint(d001_refs)

    comms = svc.get_station_detail("D002", "comms")
    assert comms.read_only is True
    assert comms.station_id == "comms"
    cap_map = {c.capability_id: c.availability for c in comms.capabilities}
    assert cap_map["comms.whatsapp.read"] == "not_available"

    # Control case LS-2026-34B4FD2D belongs to D002 and must remain untouched.
    timeline = svc.get_case_timeline("D002", "LS-2026-34B4FD2D")
    assert timeline.read_only is True
    assert timeline.tracking_ref == "LS-2026-34B4FD2D"
    assert timeline.department_code == "D002"
    assert timeline.canonical_status == "RESOLUTION_PENDING_REVIEW"
    assert timeline.epoch == 1
    assert timeline.effective_citizen_outcome == "unsure"
    assert len(timeline.communications) == 4
    tool_events = [e for e in timeline.events if e.source_table == "app.department_ai_tool_invocations"]
    assert len(tool_events) == 6
    assert all(e.link_path and e.link_path.startswith("/admin/executions/") for e in tool_events)

    # Queue Board reconciles open vs closed-case DEAD_LETTER and never sets next_wake_at on DEAD_LETTER.
    queue_detail = svc.get_station_detail("D002", "queue")
    open_dlq = [q for q in queue_detail.queue if q.status == "DEAD_LETTER" and not q.is_archived]
    closed_dlq = [q for q in queue_detail.queue if q.status == "DEAD_LETTER" and q.is_archived]
    assert len(open_dlq) == snap_d002.counts.failed_or_dlq_jobs
    assert len(closed_dlq) == snap_d002.counts.closed_case_failed_jobs
    assert all(q.next_wake_at is None for q in closed_dlq)
    assert snap_d002.counts.waiting_cases >= snap_d002.counts.armed_waits
    if not snap_d002.employee.active_tasks:
        assert snap_d002.employee.worker_freshness == "unknown"
        assert snap_d002.employee.daemon_heartbeat_available is False

    # D004 is unconfigured and renders cleanly without error.
    snap_d004 = svc.get_department_snapshot("D004")
    assert snap_d004.department_code == "D004"
    assert snap_d004.employee.status == "unconfigured"
    assert snap_d004.counts.total_grievances == 0

    # Department-wide totals must NOT change when case search filters the list.
    snap_d002_filtered = svc.get_department_snapshot("D002", search="LS-2026-34B4FD2D")
    assert snap_d002_filtered.grievances_total == 1
    assert snap_d002_filtered.counts.total_grievances == snap_d002.counts.total_grievances

    # Fresh D003 case LS-2026-FAD1944B: verify armed wait, memory recall=0 vs proposal pending_review,
    # worker jobs, and incremental cursor polling returns zero duplicates.
    fad = svc.get_case_timeline("D003", "LS-2026-FAD1944B")
    assert fad.department_code == "D003"
    assert fad.tracking_ref == "LS-2026-FAD1944B"
    assert fad.events_total == len(fad.events)
    assert fad.active_wait_summary and "OFFICER_WORK_ORDER_APPROVAL" in fad.active_wait_summary
    wait_evts = [e for e in fad.events if e.category == "wait"]
    assert len(wait_evts) >= 1
    job_evts = [e for e in fad.events if e.category == "job"]
    assert len(job_evts) >= 3
    mem_evts = [e for e in fad.events if e.category == "memory"]
    recalls = [e for e in mem_evts if e.memory_kind == "recall"]
    proposals = [e for e in mem_evts if e.memory_kind == "proposal"]
    assert len(recalls) == 1 and recalls[0].retrieved_count == 0
    assert recalls[0].status == "empty_recall"
    assert len(proposals) == 1 and proposals[0].memory_review_status == "pending_review"
    # Cursor polling from latest_cursor yields zero duplicates
    assert fad.latest_cursor is not None
    fad_after = svc.get_case_timeline("D003", "LS-2026-FAD1944B", after_cursor=fad.latest_cursor)
    assert fad_after.events == []

    # Control case LS-2026-34B4FD2D also has durable waits in timeline
    w_ctrl = [e for e in timeline.events if e.category == "wait"]
    assert len(w_ctrl) >= 4

    # Cross-department probe must return 404 (never leak D002 case under D001).
    with pytest.raises(HTTPException) as exc_info:
        svc.get_case_timeline("D001", "LS-2026-34B4FD2D")
    assert exc_info.value.status_code == 404
