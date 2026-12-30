"""Comprehensive test suite for LokSuno n8n communication orchestration (TEST 1-15)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.features.communications.schemas import (
    CommunicationEventPayload,
    DeliveryStatusWebhookRequest,
    ElevenLabsCallOutcomeRequest,
    EscalationRequest,
    GrievanceSummaryInfo,
    RecipientInfo,
    RecordWorkerAckRequest,
    ScheduleInfo,
)
from app.features.communications.security import (
    CommunicationAuthError,
    is_within_contact_hours,
    issue_action_token,
    normalize_e164_phone,
    sign_n8n_webhook_payload,
    verify_action_token,
    verify_elevenlabs_signature,
    verify_internal_service_token,
    verify_twilio_signature,
)
from app.features.communications.service import CommunicationOrchestrationService
from app.features.notifications.service import (
    N8nNotificationTransport,
    NotificationTransportError,
)
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / "n8n" / "workflows"


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "app_env": "test",
        "communication_orchestrator_mode": "n8n",
        "n8n_webhook_url": "https://example.n8n.test/webhook/loksuno-events",
        "n8n_webhook_secret": "test-webhook-secret-123456",
        "communications_internal_token": "test-internal-token-123456",
        "communications_action_token_secret": "test-action-secret-1234567890",
        "twilio_auth_token": "test-twilio-auth-token",
        "elevenlabs_webhook_secret": "test-elevenlabs-webhook-secret",
        "worker_contact_tz": "Asia/Kolkata",
        "worker_contact_start_hour": 8,
        "worker_contact_end_hour": 20,
        "public_api_base_url": "https://api.loksuno.test",
    }
    base.update(overrides)
    return Settings(**base)


def _worker_event(
    *,
    event_id: str = "evt-assign-1",
    assignment_id: str = "ASN-001",
    whatsapp_opt_in: bool = True,
    phone: str = "9876543210",
) -> CommunicationEventPayload:
    return CommunicationEventPayload(
        event_id=event_id,
        event_type="worker.assignment.created",
        recipient_type="worker",
        correlation_id=f"corr-{event_id}",
        assignment_id=assignment_id,
        work_order_id="WO-001",
        recipient=RecipientInfo(
            id="WRK-001",
            name="Ramesh Contractor",
            email="worker@example.test",
            phone=phone,
            whatsapp_opt_in=whatsapp_opt_in,
        ),
        grievance=GrievanceSummaryInfo(
            id="GRV-001",
            tracking_ref="LS-2026-001",
            category="Road Damage",
            description="Pothole repair required",
            location="Nagpur Ward 12",
            map_url="https://maps.example.test/pin",
        ),
        schedule=ScheduleInfo(
            visit_at=datetime(2026, 12, 29, 4, 30, tzinfo=UTC),
            deadline_at=datetime(2026, 12, 29, 10, 30, tzinfo=UTC),
        ),
    )


def _citizen_event(
    event_id: str,
    event_type: str = "citizen.grievance.registered",
    status: str = "SUBMITTED",
) -> CommunicationEventPayload:
    return CommunicationEventPayload(
        event_id=event_id,
        event_type=event_type,
        recipient_type="citizen",
        correlation_id=f"corr-{event_id}",
        recipient=RecipientInfo(
            id="CTZ-001",
            name="Asha Citizen",
            email="citizen@example.test",
            language="hi",
            whatsapp_opt_in=False,
        ),
        grievance=GrievanceSummaryInfo(
            id="GRV-001",
            tracking_ref="LS-2026-001",
            category="Road Damage",
            status=status,
            location="Nagpur Ward 12",
        ),
    )


def _make_fake_n8n(captured: list[CommunicationEventPayload]) -> Any:
    class _FakeN8n:
        is_configured = True

        def dispatch_event(self, payload: CommunicationEventPayload) -> dict[str, Any]:
            captured.append(payload)
            return {"status": "accepted"}

    return _FakeN8n()


def _sign_twilio(auth_token: str, url: str, params: dict[str, str]) -> str:
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def _sign_elevenlabs(secret: str, raw_body: bytes, ts: int) -> str:
    digest = hmac.new(
        secret.encode("utf-8"), f"{ts}.".encode("ascii") + raw_body, hashlib.sha256
    ).hexdigest()
    return f"t={ts},v0={digest}"


# ---------------------------------------------------------------------------
# TEST 1 - TEST 15: End-to-end communication orchestration scenarios
# ---------------------------------------------------------------------------
def test_01_02_15_citizen_events_isolated_from_worker_assignments() -> None:
    captured: list[CommunicationEventPayload] = []
    svc = CommunicationOrchestrationService(_settings(), n8n_client=_make_fake_n8n(captured))

    # TEST 1: Citizen submits grievance
    ack1 = svc.emit_event(_citizen_event("evt-ctz-1", "citizen.grievance.registered"))
    assert ack1.dispatch_status == "DISPATCHED"
    assert ack1.duplicate is False

    # TEST 2: Grievance status changes
    ack2 = svc.emit_event(_citizen_event("evt-ctz-2", "citizen.decision", status="RESOLVED"))
    assert ack2.dispatch_status == "DISPATCHED"

    # TEST 15: Worker assignment occurs independently with no cross-delivery
    ack3 = svc.emit_event(_worker_event(event_id="evt-wrk-1", assignment_id="ASN-15"))
    assert ack3.dispatch_status == "DISPATCHED"
    assert ack3.acknowledgement_status == "PENDING"
    assert len(captured) == 3
    assert captured[0].recipient_type == "citizen" and captured[0].action_links == {}
    assert captured[1].recipient_type == "citizen" and captured[1].assignment_id is None
    assert captured[2].recipient_type == "worker"
    assert set(captured[2].action_links.keys()) == {"accept", "decline", "clarify"}


def test_citizen_voice_and_worker_event_hard_blocked() -> None:
    captured: list[CommunicationEventPayload] = []
    svc = CommunicationOrchestrationService(_settings(), n8n_client=_make_fake_n8n(captured))

    with pytest.raises(ValueError, match="Citizen recipients"):
        svc.emit_event(_citizen_event("evt-bad-1", "citizen.voice.call"))
    with pytest.raises(ValueError, match="Citizen recipients"):
        svc.emit_event(_citizen_event("evt-bad-2", "worker.assignment.created"))
    assert captured == []


def test_03_04_worker_email_accept_stops_escalation() -> None:
    captured: list[CommunicationEventPayload] = []
    svc = CommunicationOrchestrationService(_settings(), n8n_client=_make_fake_n8n(captured))

    # TEST 3: One assignment email dispatched, delivery != acceptance
    svc.emit_event(_worker_event(event_id="evt-w3", assignment_id="ASN-03"))
    deliv = svc.record_delivery_status(
        DeliveryStatusWebhookRequest(
            idempotency_key="mail-sent-03",
            assignment_id="ASN-03",
            channel="email",
            delivery_status="READ",
            acknowledgement_progress="EMAIL_SENT",
            provider_message_id="<msg-1@test>",
        )
    )
    assert deliv.recorded is True
    assert deliv.delivery_status == "READ"
    assert deliv.acknowledgement_status == "EMAIL_SENT"  # READ != ACCEPTED

    # TEST 4: Worker clicks signed email ACCEPT link -> stops WhatsApp & call
    accept_url = captured[0].action_links["accept"]
    token = accept_url.split("token=")[1]
    res = svc.handle_signed_worker_action(token)
    assert res.acknowledgement_status == "ACCEPTED"
    assert res.should_stop_escalation is True

    state = svc.get_worker_state("ASN-03", at_time=datetime(2026, 12, 29, 6, 0, tzinfo=UTC))
    assert state.should_stop_escalation is True
    assert state.can_send_whatsapp is False
    assert state.can_initiate_voice_call is False


def test_05_06_whatsapp_opt_in_and_accept_stops_voice_call() -> None:
    captured: list[CommunicationEventPayload] = []
    # Default must disable automated contractor calling.
    default_svc = CommunicationOrchestrationService(_settings(), n8n_client=_make_fake_n8n(captured))
    default_svc.emit_event(_worker_event(event_id="evt-w5-off", assignment_id="ASN-05-OFF", whatsapp_opt_in=True))
    assert (
        default_svc.get_worker_state(
            "ASN-05-OFF", at_time=datetime(2026, 12, 29, 6, 0, tzinfo=UTC)
        ).can_initiate_voice_call
        is False
    )
    svc = CommunicationOrchestrationService(
        _settings(automated_contractor_calling_enabled=True),
        n8n_client=_make_fake_n8n(captured),
    )

    # TEST 5: Worker with opt-in eligible for WhatsApp during Asia/Kolkata 11:30 AM (06:00 UTC)
    svc.emit_event(_worker_event(event_id="evt-w5", assignment_id="ASN-05", whatsapp_opt_in=True))
    ist_day = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)  # 11:30 IST
    st_yes = svc.get_worker_state("ASN-05", at_time=ist_day)
    assert st_yes.can_send_whatsapp is True
    assert st_yes.can_initiate_voice_call is True

    # Opt-out worker CANNOT receive WhatsApp
    svc.emit_event(
        _worker_event(
            event_id="evt-w5-no",
            assignment_id="ASN-05-NO",
            whatsapp_opt_in=False,
            phone="9876543211",
        )
    )
    st_no = svc.get_worker_state("ASN-05-NO", at_time=ist_day)
    assert st_no.can_send_whatsapp is False

    # TEST 6: Worker replies ACCEPT on WhatsApp -> stops phone call
    reply = svc.handle_inbound_whatsapp(
        from_phone="whatsapp:+919876543210",
        body="ACCEPT",
        message_sid="SM123",
    )
    assert reply is not None
    assert reply.acknowledgement_status == "ACCEPTED"
    assert reply.should_stop_escalation is True
    after = svc.get_worker_state("ASN-05", at_time=ist_day)
    assert after.can_initiate_voice_call is False


def test_07_08_voice_call_requires_explicit_confirmation() -> None:
    captured: list[CommunicationEventPayload] = []
    svc = CommunicationOrchestrationService(
        _settings(automated_contractor_calling_enabled=True),
        n8n_client=_make_fake_n8n(captured),
    )
    ist_day = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)

    svc.emit_event(_worker_event(event_id="evt-w7", assignment_id="ASN-07"))
    # Voicemail / unconfirmed accept MUST escalate rather than mark ACCEPTED
    unconfirmed = svc.handle_elevenlabs_outcome(
        ElevenLabsCallOutcomeRequest(
            assignment_id="ASN-07",
            conversation_id="conv-unconf",
            call_sid="CA001",
            result="ACCEPTED",
            explicit_confirmation=False,
            transcript_summary="Voicemail beep detected",
        )
    )
    assert unconfirmed.acknowledgement_status == "ESCALATED"
    assert unconfirmed.officer_alert_required is True
    assert unconfirmed.should_stop_escalation is False

    # TEST 7: Outside permitted hours (23:30 IST = 18:00 UTC), calling blocked
    assert (
        svc.get_worker_state(
            "ASN-07", at_time=datetime(2026, 12, 29, 18, 0, tzinfo=UTC)
        ).can_initiate_voice_call
        is False
    )
    # Inside permitted hours, calling allowed prior to CALL_INITIATED
    assert svc.get_worker_state("ASN-07", at_time=ist_day).can_initiate_voice_call is True

    # TEST 8: Explicit confirmation records ACCEPTED & stops reminders
    confirmed = svc.handle_elevenlabs_outcome(
        ElevenLabsCallOutcomeRequest(
            assignment_id="ASN-07",
            conversation_id="conv-conf",
            call_sid="CA002",
            result="ACCEPTED",
            explicit_confirmation=True,
            transcript_summary="Worker clearly stated I accept WO-001.",
        )
    )
    assert confirmed.acknowledgement_status == "ACCEPTED"
    assert confirmed.should_stop_escalation is True
    assert confirmed.officer_alert_required is False


def test_09_10_11_decline_clarify_and_unanswered_escalate() -> None:
    captured: list[CommunicationEventPayload] = []
    svc = CommunicationOrchestrationService(_settings(), n8n_client=_make_fake_n8n(captured))

    # TEST 9: Decline triggers officer alert & reassignment flag
    svc.emit_event(_worker_event(event_id="evt-w9", assignment_id="ASN-09"))
    d = svc.record_worker_acknowledgement(
        "ASN-09",
        RecordWorkerAckRequest(
            decision="DECLINED",
            channel="email",
            idempotency_key="dec-09",
            explicit_confirmation=True,
        ),
    )
    assert d.acknowledgement_status == "DECLINED"
    assert d.reassignment_required is True
    assert d.officer_alert_required is True
    assert d.should_stop_escalation is True

    # TEST 10: Clarification alerts officer and is NOT marked ACCEPTED
    svc.emit_event(_worker_event(event_id="evt-w10", assignment_id="ASN-10", phone="9876543222"))
    c = svc.handle_inbound_whatsapp(
        from_phone="+919876543222",
        body="CLARIFY need exact ward gate number",
        message_sid="SM-CLAR",
    )
    assert c is not None
    assert c.acknowledgement_status == "CLARIFICATION_REQUESTED"
    assert c.officer_alert_required is True
    assert c.should_stop_escalation is True

    # TEST 11: Unanswered call escalates (never ACCEPTED)
    svc.emit_event(_worker_event(event_id="evt-w11", assignment_id="ASN-11", phone="9876543233"))
    na = svc.handle_elevenlabs_outcome(
        ElevenLabsCallOutcomeRequest(
            assignment_id="ASN-11",
            conversation_id="conv-na",
            result="CALL_NOT_ANSWERED",
            explicit_confirmation=False,
        )
    )
    assert na.acknowledgement_status == "NO_RESPONSE"
    assert na.officer_alert_required is True
    esc = svc.escalate_unacknowledged(
        EscalationRequest(
            idempotency_key="esc-11",
            assignment_id="ASN-11",
            reason="Call unanswered after email and WhatsApp reminders",
            channel_failed="voice_call",
        )
    )
    assert esc.escalated is True
    assert esc.acknowledgement_status == "ESCALATED"


def test_12_13_duplicate_event_and_late_escalation_skipped() -> None:
    captured: list[CommunicationEventPayload] = []
    svc = CommunicationOrchestrationService(_settings(), n8n_client=_make_fake_n8n(captured))

    # TEST 12: Same event_id submitted twice -> single outbound dispatch
    first = svc.emit_event(_worker_event(event_id="evt-dup-12", assignment_id="ASN-12"))
    second = svc.emit_event(_worker_event(event_id="evt-dup-12", assignment_id="ASN-12"))
    assert first.duplicate is False
    assert second.duplicate is True
    assert len(captured) == 1

    # TEST 13: Worker accepts while escalation waiting -> escalation skipped, ACCEPTED kept
    svc.record_worker_acknowledgement(
        "ASN-12",
        RecordWorkerAckRequest(
            decision="ACCEPTED",
            channel="whatsapp",
            idempotency_key="wa-acc-12",
            explicit_confirmation=True,
        ),
    )
    late_esc = svc.escalate_unacknowledged(
        EscalationRequest(
            idempotency_key="esc-late-12",
            assignment_id="ASN-12",
            reason="Timeout fired after acceptance",
        )
    )
    assert late_esc.escalated is False
    assert late_esc.skipped_already_decided is True
    assert late_esc.acknowledgement_status == "ACCEPTED"

    # Subsequent conflicting DECLINE is ignored (first terminal decision wins)
    late_decline = svc.record_worker_acknowledgement(
        "ASN-12",
        RecordWorkerAckRequest(
            decision="DECLINED",
            channel="voice_call",
            idempotency_key="vc-dec-12",
            explicit_confirmation=True,
        ),
    )
    assert late_decline.duplicate_ignored is True
    assert late_decline.acknowledgement_status == "ACCEPTED"


def test_14_provider_failure_and_n8n_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    # TEST 14: n8n HTTP 503 leaves event PENDING for retry (never crashes caller)
    def _fail_post(*_args: Any, **_kwargs: Any) -> httpx.Response:
        return httpx.Response(503, json={"error": "temporary outage"})

    monkeypatch.setattr(httpx, "post", _fail_post)
    svc = CommunicationOrchestrationService(_settings())
    ack = svc.emit_event(_worker_event(event_id="evt-fail-14", assignment_id="ASN-14"))
    assert ack.dispatch_status == "PENDING"
    assert "TEMP_FAILURE" in (ack.detail or "")

    # N8nNotificationTransport propagates NotificationTransportError for outbox backoff
    transport = N8nNotificationTransport(_settings())
    with pytest.raises(NotificationTransportError, match="N8N_WEBHOOK_TEMP_FAILURE"):
        transport.send_email(
            recipient_email="citizen@example.test",
            subject="Update",
            body_text="Hello",
            body_html="<p>Hello</p>",
            idempotency_key="idem-14",
        )

    # Successful N8nNotificationTransport signs payload with X-LokSuno-Signature
    seen_headers: dict[str, str] = {}

    def _ok_post(_url: str, *, content: bytes, headers: dict[str, str], timeout: float) -> Any:
        seen_headers.update(headers)
        assert b"citizen.email.outbox" in content
        return httpx.Response(202, json={"status": "accepted"})

    monkeypatch.setattr(httpx, "post", _ok_post)
    transport.send_email(
        recipient_email="citizen@example.test",
        subject="Update",
        body_text="Hello",
        body_html="<p>Hello</p>",
        idempotency_key="idem-ok-14",
    )
    assert seen_headers["X-LokSuno-Signature"].startswith("t=")


# ---------------------------------------------------------------------------
# Security, crypto, phone normalization, contact hours, and HTTP endpoints
# ---------------------------------------------------------------------------
def test_crypto_signatures_phone_and_contact_hours() -> None:
    secret = "super-secret-signing-key-12345"
    tok = issue_action_token(
        secret=secret, assignment_id="ASN-9", worker_id="WRK-9", action="ACCEPT", now_epoch=1000
    )
    claims = verify_action_token(secret=secret, token=tok, now_epoch=1500)
    assert claims["aid"] == "ASN-9" and claims["act"] == "ACCEPT"
    with pytest.raises(CommunicationAuthError, match="expired"):
        verify_action_token(secret=secret, token=tok, now_epoch=1000 + 25 * 3600)
    with pytest.raises(CommunicationAuthError, match="signature"):
        verify_action_token(secret="wrong-secret-key-999999", token=tok, now_epoch=1500)

    verify_internal_service_token(expected="tok-abc", provided="Bearer tok-abc")
    with pytest.raises(CommunicationAuthError):
        verify_internal_service_token(expected="tok-abc", provided="Bearer nope")

    assert sign_n8n_webhook_payload(secret="s", raw_body=b"{}", timestamp="1").startswith("t=1,v1=")

    url = "https://api.test/hook"
    params = {"Body": "ACCEPT", "From": "whatsapp:+919876543210"}
    sig = _sign_twilio("auth-xyz", url, params)
    assert verify_twilio_signature(
        auth_token="auth-xyz", url=url, params=params, signature_header=sig
    )
    assert not verify_twilio_signature(
        auth_token="auth-xyz", url=url, params=params, signature_header="bad=="
    )

    body = b'{"assignment_id":"A1"}'
    el_sig = _sign_elevenlabs("el-sec", body, ts=5000)
    assert verify_elevenlabs_signature(
        webhook_secret="el-sec", raw_body=body, signature_header=el_sig, now_epoch=5100
    )
    assert not verify_elevenlabs_signature(
        webhook_secret="el-sec", raw_body=body, signature_header=el_sig, now_epoch=5500
    )
    assert not verify_elevenlabs_signature(
        webhook_secret="el-sec",
        raw_body=b'{"tampered":true}',
        signature_header=el_sig,
        now_epoch=5100,
    )

    assert normalize_e164_phone("9876543210") == "+919876543210"
    assert normalize_e164_phone("whatsapp:+91 98765-43210") == "+919876543210"
    assert normalize_e164_phone("919876543210") == "+919876543210"
    assert normalize_e164_phone("invalid-num") is None

    s = _settings()
    assert is_within_contact_hours(s, at_time=datetime(2026, 12, 29, 4, 0, tzinfo=UTC))  # 09:30 IST
    assert not is_within_contact_hours(
        s, at_time=datetime(2026, 12, 29, 17, 0, tzinfo=UTC)
    )  # 22:30 IST


def test_http_endpoints_enforce_auth_and_share_state_per_app() -> None:
    s = _settings(communication_orchestrator_mode="shadow", n8n_webhook_url=None)
    client = TestClient(create_app(settings=s))

    # Readiness exposes booleans only (never secrets)
    r = client.get("/api/v1/communications/readiness")
    assert r.status_code == 200
    data = r.json()
    assert data["internal_token_configured"] is True
    assert "test-internal-token" not in r.text

    # Internal endpoint rejects missing auth
    unauth = client.post(
        "/internal/communications/events", json=_worker_event().model_dump(mode="json")
    )
    assert unauth.status_code == 401

    # Emit event -> read state -> Twilio callback rejects bad signature -> accepts valid signature
    auth_hdr = {"Authorization": f"Bearer {s.communications_internal_token}"}
    ev = _worker_event(event_id="evt-http-1", assignment_id="ASN-HTTP", phone="9876501234")
    r_ev = client.post(
        "/internal/communications/events", json=ev.model_dump(mode="json"), headers=auth_hdr
    )
    assert r_ev.status_code == 200
    assert r_ev.json()["dispatch_status"] == "SHADOW_LOGGED"

    st_res = client.get("/internal/assignments/ASN-HTTP/communication-state", headers=auth_hdr)
    assert st_res.status_code == 200
    assert st_res.json()["worker_phone_e164"] == "+919876501234"

    bad_wa = client.post(
        "/api/v1/communications/webhooks/twilio/whatsapp",
        data={"From": "whatsapp:+919876501234", "Body": "ACCEPT", "MessageSid": "SM-H1"},
        headers={"X-Twilio-Signature": "invalid"},
    )
    assert bad_wa.status_code == 401

    form = {"From": "whatsapp:+919876501234", "Body": "ACCEPT", "MessageSid": "SM-H1"}
    sig = _sign_twilio(
        s.twilio_auth_token or "",
        "http://testserver/api/v1/communications/webhooks/twilio/whatsapp",
        form,
    )
    ok_wa = client.post(
        "/api/v1/communications/webhooks/twilio/whatsapp",
        data=form,
        headers={"X-Twilio-Signature": sig},
    )
    assert ok_wa.status_code == 200
    assert ok_wa.json()["result"]["acknowledgement_status"] == "ACCEPTED"


def test_workflow_json_backups_valid_inactive_and_secret_free() -> None:
    expected_files = [
        "01_central_notification_router.json",
        "02_citizen_email_notifications.json",
        "03_worker_assignment_email.json",
        "04_contractor_communication_orchestrator.json",
        "05_inbound_communication_handler.json",
        "06_communication_error_handler.json",
    ]
    forbidden_markers = ("eyJ", "sk-lf-", "lsv2_", "ak-bebb", "REPLACE_WITH_NEW_TOKEN")
    for fname in expected_files:
        path = WORKFLOWS_DIR / fname
        assert path.is_file(), f"Missing workflow backup: {path}"
        raw_text = path.read_text(encoding="utf-8")
        for marker in forbidden_markers:
            assert marker not in raw_text, f"Forbidden secret marker {marker!r} found in {fname}"
        data = json.loads(raw_text)
        assert data["name"].startswith("LokSuno - ")
        if fname != "06_communication_error_handler.json":
            assert data["active"] is False
        assert data["settings"]["timezone"] == "Asia/Kolkata"
        assert isinstance(data["nodes"], list) and len(data["nodes"]) >= 3
        assert isinstance(data["connections"], dict) and len(data["connections"]) >= 1

    # Phase 3: pull-based resolve-dispatch & post-call state gate invariants
    wf02 = json.loads((WORKFLOWS_DIR / "02_citizen_email_notifications.json").read_text("utf-8"))
    wf02_text = json.dumps(wf02)
    assert "/internal/communications/resolve-dispatch" in wf02_text
    assert any(n["name"] == "Is Allowed By Backend?" for n in wf02["nodes"])

    wf03 = json.loads((WORKFLOWS_DIR / "03_worker_assignment_email.json").read_text("utf-8"))
    wf03_text = json.dumps(wf03)
    assert "/internal/communications/resolve-dispatch" in wf03_text
    assert any(n["name"] == "Is Allowed By Backend?" for n in wf03["nodes"])

    wf04 = json.loads(
        (WORKFLOWS_DIR / "04_contractor_communication_orchestrator.json").read_text("utf-8")
    )
    wf04_names = {n["name"] for n in wf04["nodes"]}
    assert "Resolve WhatsApp Dispatch" in wf04_names
    assert "Resolve Voice Call Dispatch" in wf04_names
    assert "Check State After Call" in wf04_names
    post_call_targets = [
        e["node"] for e in wf04["connections"]["Wait Post-Call Window"]["main"][0]
    ]
    assert post_call_targets == ["Check State After Call"]

    wf05 = json.loads((WORKFLOWS_DIR / "05_inbound_communication_handler.json").read_text("utf-8"))
    assert "rawBody" in json.dumps(wf05)

    wf06 = json.loads((WORKFLOWS_DIR / "06_communication_error_handler.json").read_text("utf-8"))
    assert "[redacted-jwt]" in json.dumps(wf06)
    assert "[redacted-key]" in json.dumps(wf06)


def test_service_defaults_repo_safely_by_env() -> None:
    from app.features.communications.n8n_client import InMemoryCommunicationRepository
    from app.features.communications.postgres_repository import PostgresCommunicationRepository

    test_svc = CommunicationOrchestrationService(
        _settings(app_env="test", database_url="postgresql://postgres:postgres@127.0.0.1:54322/postgres")
    )
    assert isinstance(test_svc._repo, InMemoryCommunicationRepository)
    assert test_svc._resolver is None

    dev_svc = CommunicationOrchestrationService(
        _settings(
            app_env="development",
            database_url="postgresql://postgres:postgres@127.0.0.1:54322/postgres",
        )
    )
    assert isinstance(dev_svc._repo, PostgresCommunicationRepository)
    assert dev_svc._resolver is not None
