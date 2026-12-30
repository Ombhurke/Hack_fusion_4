"""Feedback and dispatch boundaries shared by the worker and officer review."""

from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.features.v4_investigation.autonomous_execution import (
    evaluate_autonomous_execution_eligibility,
)
from app.features.v4_workspace.lifecycle_service import evaluate_final_resolution_gate
from app.features.voice_bridge.service import VoiceIntegrationService
from app.jobs.workflow_worker import PostgresWorkflowWorker


@pytest.mark.parametrize(
    ("reply", "conflict", "ok"),
    [
        (None, False, False),
        ("partial", False, False),
        ("unresolved", False, False),
        ("unsure", False, False),
        ("confirm", True, False),
        ("confirm", False, True),
    ],
)
def test_officer_cannot_override_current_feedback(reply, conflict, ok):
    gate = evaluate_final_resolution_gate(
        official_status="RESOLUTION_PENDING_REVIEW",
        photo_required=True,
        is_sensitive=False,
        rubric_version="repair",
        current_epoch=1,
        current_cycle_id="current",
        current_cycle_status="ACTIVE",
        effective_citizen_outcome=reply,
        has_late_or_conflicting_reply=conflict,
        finalized_evidence_count=1,
        adequate_inbound_evidence_count=0,
        override_dispute=True,
        top_role="officer",
    )
    assert gate.canResolve is ok


def test_master_disables_routine_dispatch_even_with_verified_contact():
    result = evaluate_autonomous_execution_eligibility(
        priority="MEDIUM",
        is_sensitive=False,
        identity_hiding=False,
        active_policy_version="V4",
        jurisdiction_id="taluka",
        eligible_officer_id="officer",
        has_verified_coordination_contact=True,
        auto_resolution_allowed=False,
    )
    assert not result.eligible
    assert "AUTO_RESOLUTION_DISABLED_BY_POLICY" in result.blockers


@pytest.mark.parametrize("body", [{"success": False}, {}, {"success": True}])
def test_unconfirmed_provider_response_is_not_a_success(body):
    store = MagicMock()
    store.reserve_slot.return_value = "reservation"
    settings = Settings(
        _env_file=None,
        voice_integration_enabled=True,
        voice_live_calls_enabled=True,
        voice_elevenlabs_api_key="test",
        voice_elevenlabs_agent_id="agent",
        voice_elevenlabs_phone_number_id="line",
        voice_predefined_call_number="+12025550123",
    )
    with pytest.raises(HTTPException) as error:
        VoiceIntegrationService(store=store).place_predefined_citizen_call(
            settings,
            actor_user_id=uuid4(),
            consent_confirmed=True,
            http_transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
        )
    assert error.value.status_code == 502
    store.finish_reservation.assert_called_once_with(
        "reservation", "released" if body.get("success") is False else "unknown"
    )


def test_paused_voice_job_releases_lease_without_marking_complete(monkeypatch):
    worker = PostgresWorkflowWorker(Settings(_env_file=None))
    tx = MagicMock()
    monkeypatch.setattr("app.jobs.workflow_worker.open_backend_service_transaction", tx)
    monkeypatch.setattr(
        "app.features.contractor_automation.service.process_contractor_voice_fallback_job",
        lambda *args, **kwargs: {"outcome": "CHANNEL_PAUSED", "called": False},
    )
    job = MagicMock(id=uuid4(), idempotency_key="voice", attempt_count=1, lease_owner="owner")
    assert worker._run_contractor_voice_fallback_job(job) == "deferred"
    query, params = tx.return_value.__enter__.return_value.execute.call_args.args
    assert "status = 'PENDING'" in query
    assert params[-3:] == (str(job.id), "owner", 1)


def test_automated_assignment_requires_a_feedback_cycle_even_with_evidence():
    gate = evaluate_final_resolution_gate(
        official_status="RESOLUTION_PENDING_REVIEW",
        photo_required=False,
        is_sensitive=False,
        rubric_version="water",
        current_epoch=2,
        current_cycle_id=None,
        current_cycle_status=None,
        effective_citizen_outcome=None,
        has_late_or_conflicting_reply=False,
        finalized_evidence_count=1,
        adequate_inbound_evidence_count=0,
        requires_citizen_feedback=True,
    )
    assert not gate.canResolve


@pytest.mark.parametrize(
    "reason", ["no_matching_dispatch", "protected", "missing_attachment", "duplicate", "eligible"]
)
def test_automatic_feedback_only_opens_once_for_an_eligible_claim(monkeypatch, reason):
    from datetime import UTC, datetime

    from app.features.v4_workspace import automatic_feedback as feedback

    conn = MagicMock()
    row = (
        "thread",
        "reference",
        "citizen",
        "dept",
        1,
        datetime.now(UTC),
        None,
        None,
        "photo",
        "V4",
        "dispatch",
        None,
        "ASSIGNED",
    )
    conn.execute.return_value.fetchone.side_effect = [
        None if reason == "no_matching_dispatch" else row,
        (1,) if reason == "duplicate" else None,
        (2,),
        (3,),
    ]
    monkeypatch.setattr(feedback, "_policy_requires_review", lambda *_: reason == "protected")
    wait = MagicMock()
    monkeypatch.setattr(feedback, "ensure_active_consultation_wait_in_tx", wait)
    cycle = feedback.request_completion_feedback(
        conn,
        Settings(_env_file=None, whatsapp_enabled=False),
        case_id="case",
        epoch=2,
        task_id="task",
        channel="email",
        has_attachment=reason != "missing_attachment",
    )
    writes = [q.args for q in conn.execute.call_args_list if "UPDATE app.grievances" in q.args[0]]
    if reason == "eligible":
        assert cycle == "cyc-auto-dispatch"
        assert [params[0] for _, params in writes] == ["IN_PROGRESS", "RESOLUTION_PENDING_REVIEW"]
        assert wait.call_args.kwargs["cycle_id"] == cycle
        assert wait.call_args.kwargs["epoch"] == 2
    else:
        assert cycle is None
        assert not writes
        wait.assert_not_called()


@pytest.mark.parametrize("kind,expected", [("system", 403), ("officer", 503)])
def test_v4_transition_requires_officer_and_available_feedback_check(kind, expected):
    from app.features.status_transitions.schemas import TransitionRequest
    from app.features.status_transitions.service import apply_status_transition_in_tx

    conn = MagicMock()
    gid = uuid4()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (
        gid,
        "ref",
        "RESOLUTION_PENDING_REVIEW",
        3,
        True,
        None,
        None,
        uuid4(),
        uuid4(),
        False,
        False,
        "V4",
    )
    thread = MagicMock()
    thread.fetchone.return_value = (1, True)
    conn.execute.side_effect = [thread, RuntimeError("database unavailable")]
    with pytest.raises(HTTPException) as error:
        apply_status_transition_in_tx(
            conn,
            grievance_lookup_sql="g.id = %s",
            grievance_lookup_val=gid,
            actor_user_id=uuid4(),
            actor_kind=kind,
            confidence=1,
            payload=TransitionRequest(to_status="RESOLVED", reason_code="WORK_COMPLETE"),
        )
    assert error.value.status_code == expected


@pytest.mark.parametrize(
    "source, accuracy, consent, expected",
    [
        ("BROWSER_GPS_CONFIRMED", 25, True, True),
        ("BROWSER_GPS_CONFIRMED", 151, True, False),
        ("BROWSER_GPS_CONFIRMED", None, True, False),
        ("BROWSER_GPS_CONFIRMED", 8, False, False),
        ("LOCALITY_FALLBACK", None, False, False),
        ("MANUAL_MAP_PIN_CONFIRMED", None, False, True),
        ("GEOCODED_SEARCH_CONFIRMED", None, False, True),
    ],
)
def test_dispatch_only_uses_reliable_site_pin(source, accuracy, consent, expected):
    from app.features.v4_investigation.field_dispatch import service_pin

    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (19.15, 77.32, source, accuracy, consent)
    pin = service_pin(conn, str(uuid4()))
    assert (pin is not None) == expected
    if pin:
        assert pin.url == "https://www.google.com/maps/search/?api=1&query=19.150000%2C77.320000"


def test_worker_selection_honors_radius_load_and_distance():
    from app.features.v4_investigation.field_dispatch import ServicePin, rank_workers
    from app.features.work_orders.schemas import ContractorDirectoryRecord

    def worker(lat, radius=None):
        return ContractorDirectoryRecord.model_construct(
            id=uuid4(),
            base_latitude=lat,
            base_longitude=77.32,
            service_radius_km=radius,
            max_concurrent_work_orders=2,
            service_categories=["C004"],
        )

    near, far, busy, full, outside = (
        worker(19.151),
        worker(19.16),
        worker(19.15),
        worker(19.1501),
        worker(19.9, 1.0),
    )
    pool = [busy, outside, full, far, near]
    assert rank_workers(pool, ServicePin(19.15, 77.32, None), {busy.id: 1, full.id: 2}) == [
        near,
        far,
        busy,
    ]
    assert outside not in rank_workers(pool, None, {})


def test_meta_missing_receipt_cannot_advance_dispatch():
    from app.features.whatsapp.schemas import OutboundWhatsAppRequest
    from app.features.whatsapp.transport import HttpxMetaCloudWhatsAppTransport

    settings = Settings(
        _env_file=None,
        whatsapp_provider="meta_cloud",
        hackfusion_strict_profile=False,
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        meta_whatsapp_access_token="test",
        meta_whatsapp_phone_number_id="123456789012345",
        meta_whatsapp_display_number="+12025550124",
        meta_whatsapp_app_secret="test",
        meta_whatsapp_verify_token="test",
    )
    with httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={}))
    ) as client:
        result = HttpxMetaCloudWhatsAppTransport(settings, http_client=client).send_message(
            OutboundWhatsAppRequest(
                to_e164="+12025550123",
                flow_kind="contractor_coordination",
                idempotency_key="test",
                body_text="test",
                within_24h_window=True,
            )
        )
    assert not result.ok and result.error_code == "META_RECEIPT_UNCONFIRMED"
