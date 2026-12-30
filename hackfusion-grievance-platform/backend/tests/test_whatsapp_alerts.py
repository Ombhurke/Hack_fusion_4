"""Targeted offline tests for WhatsApp submission alerts & contractor email mirror."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.core.config import Settings
from app.features.whatsapp import alerts as wa_alerts
from app.features.whatsapp.schemas import TwilioSendResult


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": "postgresql://u:p@localhost:5432/test",
        "app_env": "development",
        "hackfusion_strict_profile": True,
        "whatsapp_enabled": True,
        "whatsapp_send_enabled": True,
        "whatsapp_provider": "meta_cloud",
        "meta_whatsapp_access_token": "TEST_TOKEN",
        "meta_whatsapp_phone_number_id": "1376908328839984",
        "meta_whatsapp_app_secret": "app-secret",
        "meta_whatsapp_verify_token": "verify-token",
        "whatsapp_allow_allowlisted_in_strict_profile": True,
        "whatsapp_recipient_allowlist": "+919022434807,+918855016908",
        "whatsapp_submission_alert_number": "+918855016908",
        "whatsapp_contractor_email_mirror_number": "+919022434807",
    }
    base.update(overrides)
    return Settings(**base)


class _FakeTransport:
    def __init__(self, *, ok: bool = True, fail: bool = False) -> None:
        self.ok = ok
        self.fail = fail
        self.sent: list[Any] = []

    def send_message(self, req: Any) -> TwilioSendResult:
        if self.fail:
            raise RuntimeError("boom")
        self.sent.append(req)
        return TwilioSendResult(
            ok=self.ok,
            provider="meta_cloud",
            provider_message_sid="wamid.TEST" if self.ok else None,
            delivery_status="SENT" if self.ok else "FAILED",
            error_code=None if self.ok else "MOCK_FAIL",
        )


def _patch_db(monkeypatch: Any, *, already_sent: bool = False, window_open: bool = True, protected: bool = False) -> list[str]:
    audits: list[str] = []

    class _Res:
        def __init__(self, row: tuple[Any, ...] | None) -> None:
            self._row = row

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._row

    class _Conn:
        def __enter__(self) -> _Conn:
            return self

        def __exit__(self, *_: Any) -> bool:
            return False

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _Res:
            q = " ".join(sql.split())
            if "FROM app.audit_events" in q:
                return _Res((1,) if already_sent else None)
            if "FROM app.grievances g" in q:
                return _Res((protected, False, False, False))
            if "append_system_audit_event" in q:
                audits.append(str(params[1]))
                return _Res(("evt-1", True))
            raise AssertionError(f"Unexpected SQL: {q}")

    monkeypatch.setattr(wa_alerts, "open_backend_service_transaction", lambda _s: _Conn())
    monkeypatch.setattr(wa_alerts, "_is_within_24h_service_window", lambda *_a, **_kw: window_open)
    monkeypatch.setattr(wa_alerts, "is_channel_blocked", lambda *_a, **_kw: (False, None))
    return audits


def test_submission_alert_sends_and_respects_gates(monkeypatch: Any) -> None:
    audits = _patch_db(monkeypatch)
    tx = _FakeTransport()
    now = datetime.now(UTC)

    res = wa_alerts.send_grievance_submitted_whatsapp_alert(
        _settings(),
        grievance_id=uuid4(),
        tracking_ref="LS-2026-TEST0001",
        title="Broken water pipeline near gate",
        category_id="C004",
        category_name="Water Supply",
        department_name="Water Supply Department",
        priority="MEDIUM",
        taluka_name="Nanded",
        locality="Waghala",
        sla_due_at=now,
        created_at=now,
        transport=tx,
    )
    assert res["sent"] is True
    assert tx.sent[0].to_e164 == "+918855016908"
    assert "LS-2026-TEST0001" in tx.sent[0].body_text
    assert "Broken water pipeline near gate" in tx.sent[0].body_text
    assert audits == ["WHATSAPP_SUBMISSION_ALERT_SENT"]

    # Non-allowlisted blocked
    tx2 = _FakeTransport()
    blocked = wa_alerts.send_grievance_submitted_whatsapp_alert(
        _settings(whatsapp_submission_alert_number="+919999999999"),
        grievance_id=uuid4(),
        tracking_ref="LS-2026-TEST0002",
        title="X",
        category_id="C004",
        category_name="Water",
        department_name="Water",
        priority="MEDIUM",
        taluka_name="Nanded",
        locality="Waghala",
        sla_due_at=now,
        created_at=now,
        transport=tx2,
    )
    assert blocked == {"sent": False, "reason": "RECIPIENT_NOT_ALLOWLISTED"}
    assert not tx2.sent


def test_submission_alert_redacts_sensitive_and_skips_closed_window(monkeypatch: Any) -> None:
    _patch_db(monkeypatch, protected=True)
    tx = _FakeTransport()
    now = datetime.now(UTC)
    res = wa_alerts.send_grievance_submitted_whatsapp_alert(
        _settings(),
        grievance_id=uuid4(),
        tracking_ref="LS-2026-SENS0001",
        title="Secret harassment complaint",
        category_id="C005",
        category_name="Sensitive",
        department_name="Dept",
        priority="HIGH",
        taluka_name="Nanded",
        locality="Exact House 42",
        sla_due_at=now,
        created_at=now,
        is_sensitive=True,
        transport=tx,
    )
    assert res["sent"] is True
    assert "Secret harassment" not in tx.sent[0].body_text
    assert "Exact House 42" not in tx.sent[0].body_text
    assert "Restricted" in tx.sent[0].body_text

    _patch_db(monkeypatch, window_open=False)
    res2 = wa_alerts.send_grievance_submitted_whatsapp_alert(
        _settings(),
        grievance_id=uuid4(),
        tracking_ref="LS-2026-CLOSED01",
        title="X",
        category_id="C004",
        category_name="Water",
        department_name="Water",
        priority="MEDIUM",
        taluka_name="Nanded",
        locality="Waghala",
        sla_due_at=now,
        created_at=now,
        transport=tx,
    )
    assert res2 == {"sent": False, "reason": "OUTSIDE_24H_WINDOW"}


def test_contractor_email_mirror_sends_dedups_and_isolates_errors(monkeypatch: Any) -> None:
    audits = _patch_db(monkeypatch)
    tx = _FakeTransport()
    out_id = uuid4()
    gid = uuid4()

    res = wa_alerts.mirror_contractor_email_to_whatsapp(
        _settings(),
        outbound_id=out_id,
        grievance_id=gid,
        recipient_email="ombhurke101@gmail.com",
        subject="[LS-2026-2048C605] Field Inspection Request",
        body_text="Please inspect water valve in Waghala.",
        provider_message_id="1a2c5c6c3c805e2b",
        transport=tx,
    )
    assert res["sent"] is True
    assert tx.sent[0].to_e164 == "+919022434807"
    assert "[LS-2026-2048C605]" in tx.sent[0].body_text
    assert "ombhurke101@gmail.com" in tx.sent[0].body_text
    assert "1a2c5c6c3c805e2b" in tx.sent[0].body_text
    assert audits == ["WHATSAPP_CONTRACTOR_MIRROR_SENT"]

    # Already sent dedup blocks duplicate send
    _patch_db(monkeypatch, already_sent=True)
    tx_dup = _FakeTransport()
    dup = wa_alerts.mirror_contractor_email_to_whatsapp(
        _settings(),
        outbound_id=out_id,
        grievance_id=gid,
        recipient_email="ombhurke101@gmail.com",
        subject="[LS-2026-2048C605]",
        body_text="dup",
        transport=tx_dup,
    )
    assert dup == {"sent": False, "reason": "ALREADY_SENT"}
    assert not tx_dup.sent

    # Transport error never raises
    _patch_db(monkeypatch)
    err = wa_alerts.mirror_contractor_email_to_whatsapp(
        _settings(),
        outbound_id=uuid4(),
        grievance_id=gid,
        recipient_email="ombhurke101@gmail.com",
        subject="subj",
        body_text="body",
        transport=_FakeTransport(fail=True),
    )
    assert err == {"sent": False, "reason": "TRANSPORT_ERROR:RuntimeError"}
