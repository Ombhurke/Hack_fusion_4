"""Unit tests for Meta WhatsApp Cloud API transport & readiness checks."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from psycopg import errors

from app.core.config import Settings
from app.features.contractor_automation.service import _send_whatsapp
from app.features.contractor_automation.transports import (
    DeliveryOutcome,
    inspect_channel_readiness,
    queue_meta_whatsapp,
    validate_meta_webhook_signature,
)
from app.features.whatsapp import repository as wa_repo
from app.features.whatsapp.transport import HttpxMetaCloudWhatsAppTransport


def _meta_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "whatsapp_provider": "meta",
        "hackfusion_strict_profile": False,
        "whatsapp_enabled": True,
        "whatsapp_send_enabled": True,
        "meta_whatsapp_access_token": "EAA_TEST_TOKEN_DO_NOT_USE",
        "meta_whatsapp_phone_number_id": "123456789012345",
        "meta_whatsapp_display_number": "+919876543210",
        "meta_whatsapp_app_secret": "test-app-secret",
        "twilio_provider_enabled": False,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[arg-type]


def test_readiness_reports_meta_cloud_api_configured_without_twilio() -> None:
    resp = inspect_channel_readiness(_meta_settings())
    assert resp.whatsapp.configured is True
    assert resp.whatsapp.mode == "meta_cloud_api"
    assert "Meta WhatsApp Cloud API ready" in resp.whatsapp.reason


def test_readiness_reports_missing_meta_flags_honestly() -> None:
    resp = inspect_channel_readiness(_meta_settings(whatsapp_send_enabled=False))
    assert resp.whatsapp.configured is False
    assert resp.whatsapp.mode == "meta_cloud_api"
    assert "WHATSAPP_SEND_ENABLED=false" in resp.whatsapp.reason
    assert "TWILIO" not in resp.whatsapp.reason


class _QueueConn:
    """Records statements; answers the role, case and reservation queries."""

    def __init__(self, *, fail_on: str | None = None) -> None:
        self.fail_on = fail_on
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.rolled_back = False

    @contextmanager
    def transaction(self) -> Iterator[None]:
        try:
            yield
        except Exception:
            self.rolled_back = True
            raise

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> MagicMock:
        self.calls.append((sql, params))
        if self.fail_on and self.fail_on in sql:
            raise errors.InsufficientPrivilege("denied")
        row: tuple[object, ...] | None = None
        if "current_setting('role')" in sql:
            row = ("authenticated", "")
        elif "contractor_contact_id" in sql:
            row = (
                DEPT_ID,
                7,
                CITIZEN_ID,
                CONTACT_ID,
                3,
                "verified",
                1,
                True,
                True,
                "+919876543210",
                "+919876543210",
            )
        elif "FROM app.policy_snapshots" in sql:
            row = ("v1", "a" * 64, "HackFusion_Policy_Updates/V1", 10, 50, 0, 0, True, None)
        elif "RETURNING id::text" in sql:
            row = (str(uuid.uuid4()),)
        elif "SUM(" in sql.upper() or "COUNT(" in sql.upper():
            row = (0,) * 12
        return MagicMock(fetchone=MagicMock(return_value=row))

    def params_for(self, fragment: str) -> tuple[object, ...]:
        return next(p for sql, p in self.calls if fragment in sql)

    def roles(self) -> list[object]:
        return [p[0] for sql, p in self.calls if "set_config('role'" in sql]


DEPT_ID, CITIZEN_ID, CONTACT_ID = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
ASSIGNMENT_ID, GRIEVANCE_ID, OFFICER_ID = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def _queue(conn: _QueueConn, settings: Settings, **overrides: object) -> DeliveryOutcome:
    fields: dict[str, object] = {
        "audience": "CONTRACTOR",
        "assignment_id": ASSIGNMENT_ID,
        "grievance_id": GRIEVANCE_ID,
        "tracking_ref": "LS-TEST-1",
        "to_phone": "9876543210",
        "body_text": "Work order",
        "idempotency_key": "assign:1:contractor:whatsapp",
        "policy_version": "v1",
        "expected_case_version": 7,
        "expected_workflow_epoch": 3,
        "expected_order_version": 1,
        "approved_by_user_id": OFFICER_ID,
    }
    fields.update(overrides)
    return queue_meta_whatsapp(conn, settings, **fields)  # type: ignore[arg-type]


def test_queue_fails_closed_when_send_disabled() -> None:
    conn = _QueueConn()
    outcome = _queue(conn, _meta_settings(whatsapp_send_enabled=False))
    assert outcome.delivery_status == "PROVIDER_NOT_CONFIGURED"
    assert conn.calls == []


def test_queue_rejects_invalid_phone_without_touching_database() -> None:
    conn = _QueueConn()
    assert _queue(conn, _meta_settings(), to_phone="123").error_code == "INVALID_PHONE"
    assert conn.calls == []


def test_contractor_message_is_queued_with_contact_for_consent_recheck() -> None:
    conn = _QueueConn()
    outcome = _queue(conn, _meta_settings())
    assert outcome.delivery_status == "QUEUED"  # nothing has been sent yet
    params = conn.params_for("INSERT INTO app.whatsapp_dispatches")
    assert params[0] == "assign:1:contractor:whatsapp"
    assert "contractor_coordination" in params
    assert "+919876543210" in params
    assert str(CONTACT_ID) in params
    assert str(CITIZEN_ID) not in params
    assert params[5] == 3  # live case epoch, otherwise the outbox blocks it as stale
    assert conn.roles() == ["loksuno_service_worker", "authenticated"]


def test_template_is_stored_only_when_variables_are_given() -> None:
    settings = _meta_settings(meta_whatsapp_template_contractor_name="work_order_tpl")
    with_tpl, without_tpl = _QueueConn(), _QueueConn()
    _queue(with_tpl, settings, template_variables={"1": "LS-TEST-1", "2": "a", "3": "Photos"})
    _queue(without_tpl, settings)  # e.g. a rework request
    insert = "INSERT INTO app.whatsapp_dispatches"
    assert "work_order_tpl" in with_tpl.params_for(insert)
    assert '{"1": "LS-TEST-1", "2": "a", "3": "Photos"}' in with_tpl.params_for(insert)
    assert "work_order_tpl" not in without_tpl.params_for(insert)


def test_citizen_message_is_queued_with_user_for_consent_recheck() -> None:
    conn = _QueueConn()
    assert _queue(conn, _meta_settings(), audience="CITIZEN").delivery_status == "QUEUED"
    params = conn.params_for("INSERT INTO app.whatsapp_dispatches")
    assert "milestone_notification" in params
    assert str(CITIZEN_ID) in params
    assert str(CONTACT_ID) not in params


def test_recipient_outside_allowlist_is_blocked_and_role_restored() -> None:
    conn = _QueueConn()
    outcome = _queue(conn, _meta_settings(whatsapp_recipient_allowlist="+919000000001"))
    assert outcome.delivery_status == "SKIPPED_SANDBOX_POLICY"
    assert outcome.error_code == "RECIPIENT_NOT_ALLOWLISTED"
    assert conn.roles()[-1] == "authenticated"


def test_queue_error_is_reported_and_rolls_back_only_the_savepoint() -> None:
    conn = _QueueConn(fail_on="INSERT INTO app.whatsapp_dispatches")
    outcome = _queue(conn, _meta_settings())
    assert outcome.delivery_status == "FAILED"
    assert outcome.error_code == "WHATSAPP_QUEUE_ERROR"
    assert conn.rolled_back is True


def test_service_routes_by_provider() -> None:
    dispatcher = MagicMock()
    conn = _QueueConn()
    fields = {
        "audience": "CONTRACTOR",
        "assignment_id": ASSIGNMENT_ID,
        "grievance_id": GRIEVANCE_ID,
        "tracking_ref": "LS-TEST-1",
        "idempotency_key": "k",
        "policy_version": "v1",
        "expected_case_version": 7,
        "expected_workflow_epoch": 3,
        "expected_order_version": 1,
        "approved_by_user_id": OFFICER_ID,
    }
    args = {"to_phone": "9876543210", "body_text": "Hi", **fields}
    assert _send_whatsapp(conn, _meta_settings(), dispatcher, **args).delivery_status == "QUEUED"
    dispatcher.send_whatsapp.assert_not_called()
    _send_whatsapp(conn, _meta_settings(whatsapp_provider="twilio"), dispatcher, **args)
    dispatcher.send_whatsapp.assert_called_once_with(to_phone="9876543210", body_text="Hi")


def test_outbox_outside_24h_sends_only_contractor_templates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phone = "+919876543210"
    variables = json.dumps({"1": "LS-TEST-1", "2": "wo-1", "3": "Completion\n photos"})
    queued = [
        (name, flow, name, "123", phone, "msg", tpl, "en", variables, "LS-TEST-1", 0, 0.0, user, c)
        for name, flow, tpl, user, c in (
            ("contractor-template", "contractor_coordination", "work_order_tpl", None, "c1"),
            ("contractor-plain", "contractor_coordination", None, None, "c1"),
            ("citizen-template", "milestone_notification", "status_tpl", "u1", None),
        )
    ]
    blocked: dict[str, str] = {}
    posted: list[dict[str, Any]] = []

    class _OutboxConn:
        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> MagicMock:
            q = " ".join(sql.split())
            rows: list[tuple[Any, ...]] = []
            if "WHERE status = 'QUEUED'" in q:
                rows = queued
            elif "FROM app.field_contacts" in q:
                rows = [(True, True, "opted_in", "both", phone, "d1")]
            elif "FROM app.citizen_notification_preferences" in q:
                rows = [(True, True, True, True, phone)]
            elif "SELECT wd.grievance_id::text" in q:
                rows = [("g1", "d1", 1, None, "wo-1", "ASSIGNED", "d1", 1, None, None)]
            elif "FROM app.policy_snapshots" in q:
                rows = [("V1", "a" * 64, "HackFusion_Policy_Updates/V1", 10, 50, 0, 0, True, None)]
            elif "SET status = 'BLOCKED'" in q:
                blocked[params[1]] = params[0]
            return MagicMock(
                fetchall=MagicMock(return_value=rows),
                fetchone=MagicMock(return_value=rows[0] if rows else None),
            )

    @contextmanager
    def _open(*_a: object, **_k: object) -> Iterator[_OutboxConn]:
        yield _OutboxConn()

    def _graph(request: httpx.Request) -> httpx.Response:
        posted.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", _open)
    settings = _meta_settings(meta_whatsapp_verify_token="verify")
    transport = HttpxMetaCloudWhatsAppTransport(
        settings, http_client=httpx.Client(transport=httpx.MockTransport(_graph))
    )
    wa_repo.dispatch_queued_whatsapp_outbox(settings, transport=transport)  # type: ignore[arg-type]

    assert blocked == {
        "contractor-plain": "OUTSIDE_24H_WINDOW_NO_TEMPLATES",
        "citizen-template": "OUTSIDE_24H_WINDOW_NO_TEMPLATES",
    }
    assert len(posted) == 1
    assert posted[0]["type"] == "template"
    assert posted[0]["template"]["name"] == "work_order_tpl"
    sent = [p["text"] for p in posted[0]["template"]["components"][0]["parameters"]]
    assert sent == ["LS-TEST-1", "wo-1", "Completion photos"]


def test_validate_meta_webhook_signature() -> None:
    settings = _meta_settings()
    body = b'{"object":"whatsapp_business_account"}'
    good = "sha256=" + hmac.new(b"test-app-secret", body, hashlib.sha256).hexdigest()
    assert validate_meta_webhook_signature(settings, raw_body=body, signature_header=good) is True
    assert validate_meta_webhook_signature(settings, raw_body=body, signature_header="sha256=bad") is False


def test_meta_provider_alias_matches_shared_whatsapp_setting() -> None:
    assert _meta_settings(whatsapp_provider="meta").whatsapp_provider == "meta_cloud"
    resp = inspect_channel_readiness(_meta_settings(whatsapp_provider="meta_cloud"))
    assert resp.whatsapp.mode == "meta_cloud_api"
