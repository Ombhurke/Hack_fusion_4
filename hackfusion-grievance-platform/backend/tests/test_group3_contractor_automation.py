"""Automated tests for Group 3 Contractor Assignment & Multi-Channel Automation."""

from __future__ import annotations

import hashlib
import io
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image
from PIL.TiffImagePlugin import IFDRational
from twilio.request_validator import RequestValidator

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.contractor_automation.transports import (
    MANDATORY_VOICE_FALLBACK_SCRIPT,
    MultiChannelDispatcher,
    extract_gps_from_image_bytes,
    inspect_channel_readiness,
)
from app.main import create_app


class _FakeCursor:
    def __init__(
        self, responses: list[object], executed: list[tuple[str, object]] | None = None
    ) -> None:
        self._responses = responses
        self._current: object = None
        self._executed = executed if executed is not None else []

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, params: object = None) -> None:
        self._executed.append((sql, params))
        if self._responses:
            nxt = self._responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            self._current = nxt
        else:
            self._current = []

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._current if isinstance(self._current, list) else []

    def fetchone(self) -> tuple[object, ...] | None:
        return self._current if isinstance(self._current, tuple) else None


class _FakeConnection:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.executed: list[tuple[str, object]] = []

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self._responses, self.executed)

    def execute(self, sql: str, params: object = None) -> _FakeCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


def _test_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "app_env": "test",
        "supabase_url": "https://example.supabase.co",
        "supabase_project_ref": "example",
        "twilio_provider_enabled": True,
        "twilio_sandbox_mode": True,
        "twilio_account_sid": "AC" + "0" * 32,
        "twilio_auth_token": "test_auth_token_123456",
        "twilio_whatsapp_from": "whatsapp:+14155238886",
        "twilio_pilot_recipient": "whatsapp:+919665486040",
        "twilio_voice_from": None,
        "email_delivery_mode": "disabled",
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def _client(actor_id: uuid.UUID, settings: Settings | None = None) -> TestClient:
    cfg = settings or _test_settings()
    app = create_app(cfg)
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=actor_id,
        email="officer@nanded.gov.in",
    )
    app.dependency_overrides[
        __import__("app.core.config", fromlist=["get_settings"]).get_settings
    ] = lambda: cfg
    return TestClient(app)


def _jpeg_with_gps(lat: float = 19.1663, lon: float = 77.3104) -> bytes:
    img = Image.new("RGB", (32, 32), color=(20, 110, 140))
    exif = Image.Exif()
    lat_deg = int(abs(lat))
    lat_min = int((abs(lat) % 1) * 60)
    lon_deg = int(abs(lon))
    lon_min = int((abs(lon) % 1) * 60)
    gps_ifd = {
        1: "N" if lat >= 0 else "S",
        2: (IFDRational(lat_deg), IFDRational(lat_min), IFDRational(0)),
        3: "E" if lon >= 0 else "W",
        4: (IFDRational(lon_deg), IFDRational(lon_min), IFDRational(0)),
    }
    exif[0x8825] = gps_ifd
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def test_group3_transports_readiness_email_whatsapp_and_voice() -> None:
    """Verify honest readiness, real SMTP/Twilio calls, and missing credential reporting."""
    cfg_unconf = _test_settings()
    readiness = inspect_channel_readiness(cfg_unconf)
    assert readiness.whatsapp.configured is True
    assert readiness.email.configured is False
    assert readiness.voice_call.configured is False

    disp = MultiChannelDispatcher(cfg_unconf)
    assert (
        disp.send_email(
            to_email="c@test.in",
            subject="Test",
            body_text="Body",
            idempotency_key="e1",
        ).delivery_status
        == "PROVIDER_NOT_CONFIGURED"
    )
    assert disp.place_voice_fallback_call(to_phone="+919665486040").delivery_status == (
        "PROVIDER_NOT_CONFIGURED"
    )

    # Sandbox allowlist block when phone differs from pilot recipient
    sandbox_blk = disp.send_whatsapp(to_phone="+919800000000", body_text="Hello")
    assert sandbox_blk.delivery_status == "SKIPPED_SANDBOX_POLICY"

    # Real configured Email + WhatsApp + Voice calls invoke SDKs cleanly
    cfg_full = _test_settings(
        smtp_host="smtp.example.org",
        smtp_from_email="noreply@loksuno.gov.in",
        email_delivery_mode="live",
        twilio_voice_from="+15005550006",
    )
    disp_full = MultiChannelDispatcher(cfg_full)
    fake_client = MagicMock()
    fake_client.messages.create.return_value = MagicMock(sid="SM123")
    fake_client.calls.create.return_value = MagicMock(sid="CA456")

    with (
        patch(
            "app.features.contractor_automation.transports.SmtpNotificationTransport.send_email"
        ) as smtp_mock,
        patch(
            "app.features.contractor_automation.transports._build_twilio_client",
            return_value=fake_client,
        ),
    ):
        e_res = disp_full.send_email(
            to_email="contractor@nanded.in",
            subject="Assigned",
            body_text="Details",
            idempotency_key="e2",
        )
        w_res = disp_full.send_whatsapp(to_phone="+919665486040", body_text="Assigned WA")
        v_res = disp_full.place_voice_fallback_call(to_phone="+919665486040")

    assert smtp_mock.call_count == 1
    assert e_res.delivery_status == "SENT"
    assert w_res.delivery_status == "SENT"
    assert w_res.provider_message_sid == "SM123"
    assert v_res.delivery_status == "SENT"
    assert v_res.provider_message_sid == "CA456"
    call_twiml = fake_client.calls.create.call_args.kwargs["twiml"]
    assert MANDATORY_VOICE_FALLBACK_SCRIPT in call_twiml


def test_group3_duplicate_assignment_prevented_and_citizen_milestone_order() -> None:
    """Duplicate active assignment returns 409; creation sends scheduled update not confirmation."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    con_id = uuid.uuid4()
    aid = uuid.uuid4()
    sched_id = uuid.uuid4()
    citizen_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # Duplicate active assignment -> 409
    @contextmanager
    def _dup_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    gid,
                    "LS-2026-C1",
                    "Burst pipe",
                    "Summary",
                    "Ward 4",
                    dept_id,
                    "Water Supply",
                    None,
                    "ASSIGNED",
                    citizen_id,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                (aid, "PENDING_CONFIRMATION"),
            ]
        )

    with patch("app.features.contractor_automation.service.open_rls_transaction", _dup_rls):
        res_dup = client.post(
            "/api/v1/officer/contractor-assignments",
            json={
                "grievance_ref_or_id": "LS-2026-C1",
                "contractor_contact_id": str(con_id),
                "work_instructions": "Replace 4-inch valve and test pressure",
                "visit_date": (now + timedelta(days=1)).date().isoformat(),
                "visit_window_start": "10:00:00",
                "visit_window_end": "13:00:00",
                "confirmation_deadline": (now + timedelta(hours=4)).isoformat(),
                "resolution_deadline": (now + timedelta(hours=48)).isoformat(),
            },
        )
    assert res_dup.status_code == 409

    # Valid creation -> 201, CITIZEN_SCHEDULED emitted (NOT CITIZEN_CONTRACTOR_CONFIRMED)
    recorded_logs: list[str] = []

    @contextmanager
    def _ok_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    gid,
                    "LS-2026-C2",
                    "Sewer block",
                    "Overflow",
                    "Main Market",
                    dept_id,
                    "Sanitation",
                    None,
                    "ASSIGNED",
                    citizen_id,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D003", "Sanitation", None, None, True)],
                None,  # active_dup
                (con_id, "Nanded Unit", "Team A", "con@nanded.in", "+919665486040", True),
                (sched_id,),  # schedule insert
                (),  # schedule history insert
                (aid,),  # assignment insert
                None,  # no confirmed service pin
                None,  # SELECT 1 idempotency check in _dispatch_citizen_stage_notifications
                (uuid.uuid4(),),  # append_audit_event
                [
                    (
                        aid,
                        gid,
                        "LS-2026-C2",
                        "Sewer block",
                        "Overflow",
                        "Main Market",
                        dept_id,
                        "Sanitation",
                        con_id,
                        "Nanded Unit",
                        "Team A",
                        "con@nanded.in",
                        "+919665486040",
                        sched_id,
                        "PENDING_CONFIRMATION",
                        "Clear block",
                        (now + timedelta(days=1)).date(),
                        time(10, 0),
                        time(13, 0),
                        now + timedelta(hours=48),
                        now + timedelta(hours=4),
                        None,
                        None,
                        None,
                        None,
                        None,
                        0,
                        2,
                        None,
                        None,
                        now,
                        now,
                    )
                ],
                [],  # comms hydration
                [],  # evidence hydration
            ]
        )

    def _spy_log(conn, **kwargs):  # type: ignore[no-untyped-def]
        recorded_logs.append(f"{kwargs['audience']}:{kwargs['channel']}:{kwargs['event_stage']}")
        return MagicMock()

    with (
        patch("app.features.contractor_automation.service.open_rls_transaction", _ok_rls),
        patch("app.features.contractor_automation.service._record_comm_log", side_effect=_spy_log),
        patch(
            "app.features.contractor_automation.service._lookup_citizen_contacts",
            return_value=("cit@example.in", None),
        ),
        patch(
            "app.features.contractor_automation.service.MultiChannelDispatcher.send_whatsapp"
        ) as wa_m,
    ):
        wa_m.return_value = MagicMock(
            delivery_status="SENT",
            provider_name="twilio_whatsapp",
            provider_message_sid="SM999",
            error_code=None,
            error_detail=None,
        )
        res_ok = client.post(
            "/api/v1/officer/contractor-assignments",
            json={
                "grievance_ref_or_id": "LS-2026-C2",
                "contractor_contact_id": str(con_id),
                "work_instructions": "Clear blocked drain chamber and verify flow",
                "visit_date": (now + timedelta(days=1)).date().isoformat(),
                "visit_window_start": "10:00:00",
                "visit_window_end": "13:00:00",
                "confirmation_deadline": (now + timedelta(hours=4)).isoformat(),
                "resolution_deadline": (now + timedelta(hours=48)).isoformat(),
            },
        )
    assert res_ok.status_code == 201
    assert "CONTRACTOR:EMAIL:ASSIGNMENT_DISPATCH" in recorded_logs
    assert "CONTRACTOR:WHATSAPP:ASSIGNMENT_DISPATCH" in recorded_logs
    assert "CITIZEN:EMAIL:CITIZEN_SCHEDULED" in recorded_logs
    assert "CITIZEN:EMAIL:CITIZEN_CONTRACTOR_CONFIRMED" not in recorded_logs
    assert res_ok.json()["confirmation_link_preview"].startswith(
        "http://127.0.0.1:5173/contractor/respond"
    )


def test_group3_contractor_portal_accept_reject_and_webhook_signature() -> None:
    """Contractor token accept sends confirmation update; bad token/webhook rejected with 403."""
    aid = uuid.uuid4()
    gid = uuid.uuid4()
    dept_id = uuid.uuid4()
    con_id = uuid.uuid4()
    citizen_id = uuid.uuid4()
    officer_id = uuid.uuid4()
    sched_id = uuid.uuid4()
    now = datetime.now(UTC)
    raw_tok = "contractor_secret_token_123"
    tok_hash = hashlib.sha256(raw_tok.encode("utf-8")).hexdigest()
    cfg = _test_settings(
        twilio_webhook_inbound_url="https://demo.trycloudflare.com/api/v1/webhooks/twilio/whatsapp/inbound"
    )
    client = _client(officer_id, cfg)

    # Wrong token -> 403
    @contextmanager
    def _bad_tok(_settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection([(tok_hash,)])

    with patch(
        "app.features.contractor_automation.service.open_backend_service_transaction", _bad_tok
    ):
        res_bad = client.post(
            f"/api/v1/contractor-portal/assignments/{aid}/respond",
            json={"decision": "ACCEPT", "token": "wrong_token_value_000"},
        )
    assert res_bad.status_code == 403

    # Valid token ACCEPT -> 200 & emits CITIZEN_CONTRACTOR_CONFIRMED
    stages_sent: list[str] = []

    @contextmanager
    def _ok_accept(_settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (tok_hash,),
                (
                    aid,
                    gid,
                    "LS-2026-C2",
                    citizen_id,
                    dept_id,
                    "Sanitation",
                    "ASSIGNED",
                    "PENDING_CONFIRMATION",
                    (now + timedelta(days=1)).date(),
                    time(10, 0),
                    time(13, 0),
                    now + timedelta(hours=48),
                    officer_id,
                    sched_id,
                    "Nanded Unit",
                ),
                (),  # update assignment
                (),  # append_system_audit_event
                [
                    (
                        aid,
                        gid,
                        "LS-2026-C2",
                        "Sewer",
                        "Desc",
                        "Nanded",
                        dept_id,
                        "Sanitation",
                        con_id,
                        "Nanded Unit",
                        "Team A",
                        "a@b.in",
                        "+919665486040",
                        sched_id,
                        "ACCEPTED",
                        "Clear drain",
                        (now + timedelta(days=1)).date(),
                        time(10, 0),
                        time(13, 0),
                        now + timedelta(hours=48),
                        now + timedelta(hours=4),
                        "Confirmed",
                        now,
                        None,
                        None,
                        None,
                        0,
                        2,
                        None,
                        None,
                        now,
                        now,
                    )
                ],
                [],
                [],
            ]
        )

    with (
        patch(
            "app.features.contractor_automation.service.open_backend_service_transaction",
            _ok_accept,
        ),
        patch(
            "app.features.contractor_automation.service._dispatch_citizen_stage_notifications",
            side_effect=lambda **kw: stages_sent.append(kw["event_stage"]),
        ),
    ):
        res_acc = client.post(
            f"/api/v1/contractor-portal/assignments/{aid}/respond",
            json={"decision": "ACCEPT", "note": "Team dispatched tomorrow 10am", "token": raw_tok},
        )
    assert res_acc.status_code == 200
    assert res_acc.json()["assignment_status"] == "ACCEPTED"
    assert stages_sent == ["CITIZEN_CONTRACTOR_CONFIRMED"]

    # Webhook signature check (invalid -> 403, valid HMAC -> 200)
    form_data = {"From": "whatsapp:+919665486040", "Body": "ACCEPT", "MessageSid": "SM_W1"}
    res_bad_sig = client.post(
        "/api/v1/webhooks/twilio/whatsapp/inbound",
        data=form_data,
        headers={"X-Twilio-Signature": "invalid"},
    )
    assert res_bad_sig.status_code == 403

    valid_sig = RequestValidator(cfg.twilio_auth_token or "").compute_signature(
        cfg.twilio_webhook_inbound_url or "", form_data
    )
    with patch(
        "app.features.contractor_automation.service.handle_inbound_whatsapp_reply",
        return_value={"processed": True},
    ) as wh_mock:
        res_ok_sig = client.post(
            "/api/v1/webhooks/twilio/whatsapp/inbound",
            data=form_data,
            headers={"X-Twilio-Signature": valid_sig},
        )
    assert res_ok_sig.status_code == 200
    assert wh_mock.call_count == 1


def test_group3_timeout_sweep_calls_once_and_expires_after_limit() -> None:
    """Timeout sweep invokes phone fallback up to max_attempts with cooldown, then expires."""
    from app.features.contractor_automation.service import sweep_confirmation_timeouts_and_calls

    aid = uuid.uuid4()
    gid = uuid.uuid4()
    off_id = uuid.uuid4()
    cfg = _test_settings()

    @contextmanager
    def _sweep_conn(_settings: Settings | None = None, **_kw: object) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(aid, gid, "LS-2026-T1", off_id, "+919665486040", 1, 2, None)],
                (
                    uuid.uuid4(),
                    aid,
                    gid,
                    "CONTRACTOR",
                    "PHONE_CALL",
                    "PHONE_FALLBACK",
                    "+919****6040",
                    "Subj",
                    "Body",
                    "PROVIDER_NOT_CONFIGURED",
                    "twilio_voice",
                    None,
                    "TWILIO_VOICE_FROM_MISSING",
                    "Missing",
                    2,
                    datetime.now(UTC),
                ),
                (),  # update phone_fallback_attempts -> 2
                (),  # update EXPIRED
                (),  # SAVEPOINT d3_op_notif_sp
                (uuid.uuid4(),),  # INSERT INTO app.notifications ... RETURNING id
                (),  # RELEASE SAVEPOINT d3_op_notif_sp
                (),  # append_system_audit_event
            ]
        )

    with patch(
        "app.features.contractor_automation.service.open_backend_service_transaction",
        _sweep_conn,
    ):
        res = sweep_confirmation_timeouts_and_calls(cfg)

    assert res.scanned_count == 1
    # Queued/suppressed planner intents never increment actual calls_attempted or calls_sent.
    assert res.calls_attempted == 0
    assert res.calls_sent == 0
    assert res.calls_unconfigured == 1
    assert res.expired_count == 1


def test_group3_exif_gps_upload_and_officer_verification_gate() -> None:
    """Completion upload records EXIF GPS & pending review; reject/approve enforces role."""
    jpeg_bytes = _jpeg_with_gps(19.1663, 77.3104)
    lat, lon, src = extract_gps_from_image_bytes(jpeg_bytes)
    assert src == "exif"
    assert lat is not None and abs(lat - 19.1663) < 0.05
    assert lon is not None and abs(lon - 77.3104) < 0.05

    officer_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    aid = uuid.uuid4()
    gid = uuid.uuid4()
    ev_id = uuid.uuid4()
    citizen_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(officer_id)

    # Unauthorized citizen role blocked from verifying evidence -> 403
    @contextmanager
    def _unauth_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    ev_id,
                    aid,
                    gid,
                    "LS-2026-E1",
                    dept_id,
                    None,
                    "RESOLUTION_PENDING_REVIEW",
                    citizen_id,
                    "Sanitation",
                    "proof.jpg",
                    lat,
                    lon,
                    "exif",
                    None,
                    "c@d.in",
                    "+919665486040",
                ),
                [],  # no staff_assignments
            ]
        )

    with patch("app.features.contractor_automation.service.open_rls_transaction", _unauth_rls):
        res_403 = client.post(
            f"/api/v1/officer/contractor-evidence/{ev_id}/verify",
            json={"decision": "APPROVE"},
        )
    assert res_403.status_code == 403

    # REJECT without reason -> 422
    assert (
        client.post(
            f"/api/v1/officer/contractor-evidence/{ev_id}/verify",
            json={"decision": "REJECT", "reason": "no"},
        ).status_code
        == 422
    )

    # APPROVE moves grievance -> RESOLVED & dispatches CITIZEN_COMPLETED
    approved_stages: list[str] = []

    @contextmanager
    def _approve_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    ev_id,
                    aid,
                    gid,
                    "LS-2026-E1",
                    dept_id,
                    None,
                    "RESOLUTION_PENDING_REVIEW",
                    citizen_id,
                    "Sanitation",
                    "proof.jpg",
                    lat,
                    lon,
                    "exif",
                    None,
                    "c@d.in",
                    "+919665486040",
                ),
                [(uuid.uuid4(), "officer", dept_id, "D003", "Sanitation", None, None, True)],
                (
                    ev_id,
                    aid,
                    gid,
                    "proof.jpg",
                    "image/jpeg",
                    len(jpeg_bytes),
                    "abc123",
                    lat,
                    lon,
                    "exif",
                    "Done",
                    "APPROVED",
                    "Verified",
                    now,
                    now,
                ),
                (),  # update grievances RESOLVED
                (),  # insert grievance_status_history
                (uuid.uuid4(),),  # append_audit_event
            ]
        )

    with (
        patch("app.features.contractor_automation.service.open_rls_transaction", _approve_rls),
        patch(
            "app.features.contractor_automation.service._dispatch_citizen_stage_notifications",
            side_effect=lambda **kw: approved_stages.append(kw["event_stage"]),
        ),
    ):
        res_app = client.post(
            f"/api/v1/officer/contractor-evidence/{ev_id}/verify",
            json={"decision": "APPROVE", "reason": "Photo confirms repaired chamber"},
        )
    assert res_app.status_code == 200
    assert res_app.json()["verification_status"] == "APPROVED"
    assert approved_stages == ["CITIZEN_COMPLETED"]


def test_group3_forwarded_milestone_notification() -> None:
    """Forwarding a grievance triggers non-fatal CITIZEN_FORWARDED milestone notification."""
    from app.features.contractor_automation.service import (
        notify_citizen_grievance_forwarded_best_effort,
    )

    gid = uuid.uuid4()
    cit_id = uuid.uuid4()
    cfg = _test_settings(database_url="postgresql://user:pass@localhost:5432/postgres")
    stages: list[str] = []

    @contextmanager
    def _fwd_notif_conn(
        _settings: Settings | None = None, **_kw: object
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection([(cit_id,)])

    with (
        patch(
            "app.features.contractor_automation.service.open_backend_service_transaction",
            _fwd_notif_conn,
        ),
        patch(
            "app.features.contractor_automation.service._dispatch_citizen_stage_notifications",
            side_effect=lambda **kw: stages.append(kw["event_stage"]),
        ),
    ):
        ok = notify_citizen_grievance_forwarded_best_effort(
            grievance_id=gid,
            tracking_ref="LS-2026-FWD1",
            department_name="Water Supply Department",
            settings=cfg,
        )
    assert ok is True
    assert stages == ["CITIZEN_FORWARDED"]


def test_group3_regression_tx_open_hydration_system_audit_and_migration() -> None:
    """Verify open-TX hydration, 8-arg system audit RPC, and migration privilege grant."""
    from pathlib import Path

    from app.features.contractor_automation.schemas import (
        ContractorRespondRequest,
        CreateContractorAssignmentRequest,
        ReassignContractorRequest,
    )
    from app.features.contractor_automation.service import (
        create_contractor_assignment,
        reassign_contractor,
        respond_with_token_or_staff,
        sweep_confirmation_timeouts_and_calls,
    )

    class _StrictClosingConnection(_FakeConnection):
        def __init__(self, responses: list[object]) -> None:
            super().__init__(responses)
            self.closed = False

        def execute(self, sql: str, params: object = None) -> _FakeCursor:
            if self.closed:
                raise RuntimeError("the connection is closed")
            return super().execute(sql, params)

    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    con_id = uuid.uuid4()
    con2_id = uuid.uuid4()
    aid = uuid.uuid4()
    aid2 = uuid.uuid4()
    sched_id = uuid.uuid4()
    sched2_id = uuid.uuid4()
    citizen_id = uuid.uuid4()
    now = datetime.now(UTC)
    cfg = _test_settings(twilio_provider_enabled=False, email_delivery_mode="disabled")
    actor = AuthenticatedCitizen(user_id=actor_id, email="officer@nanded.gov.in")

    def _comm_row(a_uid: uuid.UUID, channel: str) -> tuple[object, ...]:
        return (
            uuid.uuid4(),
            a_uid,
            gid,
            "CONTRACTOR",
            channel,
            "ASSIGNMENT_DISPATCH",
            "ma***@nanded.in",
            "Subj",
            "Body",
            "PROVIDER_NOT_CONFIGURED",
            "smtp",
            None,
            "NOT_CONFIGURED",
            "Unconfigured",
            0,
            now,
        )

    def _hydrated_row(a_uid: uuid.UUID, c_uid: uuid.UUID, s_uid: uuid.UUID) -> tuple[object, ...]:
        return (
            a_uid,
            gid,
            "LS-2026-REG1",
            "Broken main",
            "Leak",
            "Ward 2",
            dept_id,
            "Water Supply",
            c_uid,
            "Unit One",
            "Team A",
            "unit@nanded.in",
            "+919665486040",
            s_uid,
            "PENDING_CONFIRMATION",
            "Repair valve",
            (now + timedelta(days=1)).date(),
            time(10, 0),
            time(12, 0),
            now + timedelta(hours=48),
            now + timedelta(hours=12),
            None,
            None,
            None,
            None,
            None,
            0,
            2,
            None,
            None,
            now,
            now,
        )

    create_conn = _StrictClosingConnection(
        [
            (
                gid,
                "LS-2026-REG1",
                "Broken main",
                "Leak",
                "Ward 2",
                dept_id,
                "Water Supply",
                None,
                "ASSIGNED",
                citizen_id,
            ),
            [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
            None,
            (con_id, "Unit One", "Team A", "unit@nanded.in", "+919665486040", True),
            (sched_id,),
            (),
            (aid,),
            None,  # no confirmed service pin
            _comm_row(aid, "EMAIL"),
            _comm_row(aid, "WHATSAPP"),
            _comm_row(aid, "EMAIL"),
            (uuid.uuid4(),),  # append_audit_event
            [_hydrated_row(aid, con_id, sched_id)],
            [],
            [],
        ]
    )

    @contextmanager
    def _strict_create_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_StrictClosingConnection]:
        try:
            yield create_conn
        finally:
            create_conn.closed = True

    with (
        patch(
            "app.features.contractor_automation.service.open_rls_transaction",
            _strict_create_rls,
        ),
        patch(
            "app.features.contractor_automation.service._lookup_citizen_contacts",
            return_value=(None, None),
        ),
    ):
        created = create_contractor_assignment(
            actor,
            CreateContractorAssignmentRequest(
                grievance_ref_or_id="LS-2026-REG1",
                contractor_contact_id=con_id,
                visit_date=(now + timedelta(days=1)).date(),
                visit_window_start=time(10, 0),
                visit_window_end=time(12, 0),
                work_instructions="Repair valve",
                confirmation_deadline=now + timedelta(hours=12),
                resolution_deadline=now + timedelta(hours=48),
            ),
            cfg,
        )
    assert created.id == aid

    reassign_conn = _StrictClosingConnection(
        [
            (
                aid,
                gid,
                "LS-2026-REG1",
                "Broken main",
                "Ward 2",
                dept_id,
                "Water Supply",
                None,
                citizen_id,
                con_id,
                sched_id,
                "PENDING_CONFIRMATION",
                "Repair valve",
                (now + timedelta(days=1)).date(),
                time(10, 0),
                time(12, 0),
                now + timedelta(hours=48),
                now + timedelta(hours=12),
            ),
            [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
            (con2_id, "Unit Two", "unit2@nanded.in", "+919665486041", True),
            (),
            (sched2_id,),
            (),
            (aid2,),
            None,  # no confirmed service pin
            _comm_row(aid2, "EMAIL"),
            _comm_row(aid2, "WHATSAPP"),
            _comm_row(aid2, "EMAIL"),
            (uuid.uuid4(),),
            [_hydrated_row(aid2, con2_id, sched2_id)],
            [],
            [],
        ]
    )

    @contextmanager
    def _strict_reassign_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_StrictClosingConnection]:
        try:
            yield reassign_conn
        finally:
            reassign_conn.closed = True

    with (
        patch(
            "app.features.contractor_automation.service.open_rls_transaction",
            _strict_reassign_rls,
        ),
        patch(
            "app.features.contractor_automation.service._lookup_citizen_contacts",
            return_value=(None, None),
        ),
    ):
        reassigned = reassign_contractor(
            actor,
            aid,
            ReassignContractorRequest(
                new_contractor_contact_id=con2_id,
                reason="Reallocate team",
            ),
            cfg,
        )
    assert reassigned.id == aid2

    # Verify append_system_audit_event calls pass actor_kind='system' and outcome='SUCCEEDED'
    raw_tok = "tok-reg-1"
    tok_hash = hashlib.sha256(raw_tok.encode("utf-8")).hexdigest()
    respond_conn = _FakeConnection(
        [
            (tok_hash,),
            (
                aid,
                gid,
                "LS-2026-REG1",
                citizen_id,
                dept_id,
                "Water Supply",
                "ASSIGNED",
                "PENDING_CONFIRMATION",
                (now + timedelta(days=1)).date(),
                time(10, 0),
                time(12, 0),
                now + timedelta(hours=48),
                actor_id,
                sched_id,
                "Unit One",
            ),
            (),
            _comm_row(aid, "EMAIL"),  # citizen milestone comm log
            (),  # append_system_audit_event
            [_hydrated_row(aid, con_id, sched_id)],
            [],
            [],
        ]
    )

    @contextmanager
    def _respond_tx(_settings: Settings | None = None, **_kw: object) -> Iterator[_FakeConnection]:
        yield respond_conn

    with (
        patch(
            "app.features.contractor_automation.service.open_backend_service_transaction",
            _respond_tx,
        ),
        patch(
            "app.features.contractor_automation.service._lookup_citizen_contacts",
            return_value=(None, None),
        ),
    ):
        respond_with_token_or_staff(
            assignment_id=aid,
            payload=ContractorRespondRequest(decision="ACCEPT", note="OK", token=raw_tok),
            settings=cfg,
        )

    audit_calls = [
        (sql, params) for sql, params in respond_conn.executed if "append_system_audit_event" in sql
    ]
    assert len(audit_calls) == 1
    assert "'system'" in audit_calls[0][0]
    assert audit_calls[0][1][5] == "SUCCEEDED"

    # Also verify sweep_confirmation_timeouts_and_calls passes 'system' and 'SUCCEEDED'
    sweep_conn = _FakeConnection(
        [
            [(aid, gid, "LS-2026-REG1", actor_id, "+919665486040", 1, 2, None)],
            _comm_row(aid, "PHONE_CALL"),
            (),
            (),
            (),
            (uuid.uuid4(),),
            (),
            (),
        ]
    )

    @contextmanager
    def _sweep_tx(_settings: Settings | None = None, **_kw: object) -> Iterator[_FakeConnection]:
        yield sweep_conn

    with patch(
        "app.features.contractor_automation.service.open_backend_service_transaction",
        _sweep_tx,
    ):
        sweep_confirmation_timeouts_and_calls(cfg)

    sweep_audit_sql = [sql for sql, _ in sweep_conn.executed if "append_system_audit_event" in sql]
    assert len(sweep_audit_sql) == 1
    assert "'system'" in sweep_audit_sql[0]
    assert "'SUCCEEDED'" in sweep_audit_sql[0]

    # Verify least-privilege column UPDATE grant migration is present
    mig_path = (
        Path(__file__).resolve().parents[2]
        / "supabase"
        / "migrations"
        / "20261229000100_fix_contractor_communication_logs_update_grant.sql"
    )
    assert mig_path.is_file()
    mig_sql = mig_path.read_text(encoding="utf-8")
    grant_stmt = (
        "GRANT UPDATE (retry_count) ON TABLE app.contractor_communication_logs "
        "TO authenticated;"
    )
    assert grant_stmt in mig_sql
