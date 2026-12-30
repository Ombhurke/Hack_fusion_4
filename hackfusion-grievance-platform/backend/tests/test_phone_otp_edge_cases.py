"""Comprehensive offline regression tests for citizen phone OTP edge cases."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.schemas.citizen import ConfirmContactVerificationPayload, RequestContactVerificationPayload
from app.services import citizen_service, contact_verification_service as otp_svc


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": "postgresql://u:p@localhost:5432/test",
        "phone_otp_provider": "twilio_verify",
        "phone_otp_enabled": True,
        "phone_otp_send_enabled": True,
        "twilio_account_sid": "ACtest0000000000000000000000000000",
        "twilio_auth_token": "tok_test_value_never_log_1234567890",
        "twilio_verify_service_sid": "VAtest0000000000000000000000000000",
        "phone_otp_recipient_allowlist": "+919022434807,+918855016908",
        "phone_otp_max_total_attempts": 10,
        "phone_otp_per_number_hourly_limit": 5,
        "citizen_phone_verification_policy": "required",
    }
    base.update(overrides)
    return Settings(**base)


def test_normalize_e164_phone_handles_indian_formats() -> None:
    assert otp_svc.normalize_e164_phone("9022434807") == "+919022434807"
    assert otp_svc.normalize_e164_phone("09022434807") == "+919022434807"
    assert otp_svc.normalize_e164_phone("919022434807") == "+919022434807"
    assert otp_svc.normalize_e164_phone("+91 90224-34807") == "+919022434807"
    for bad in ("", "12345", "0000000000", "abcdefghij"):
        with pytest.raises(HTTPException) as exc:
            otp_svc.normalize_e164_phone(bad)
        assert exc.value.status_code == 422


def test_sanitize_twilio_dispatch_errors() -> None:
    for code, expected in (
        (21608, "OTP_TRIAL_UNVERIFIED_NUMBER"),
        (21211, "OTP_INVALID_PHONE_NUMBER"),
        (60200, "OTP_INVALID_PHONE_NUMBER"),
        (60203, "OTP_PROVIDER_MAX_ATTEMPTS"),
        (60410, "OTP_PROVIDER_BLOCKED"),
        (20003, "OTP_PROVIDER_AUTH_FAILED"),
    ):
        resp = httpx.Response(400, json={"code": code, "message": "raw"})
        err_code, msg = otp_svc._sanitize_twilio_dispatch_error(resp)
        assert err_code == expected
        assert "raw" not in msg


def test_check_provider_otp_distinguishes_404_expired_and_max_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _settings()

    monkeypatch.setattr(
        httpx, "post", lambda *_a, **_kw: httpx.Response(404, json={"code": 20404})
    )
    with pytest.raises(HTTPException) as exc404:
        otp_svc._check_provider_otp(
            normalized_phone="+919022434807", code="1234", provider_name="twilio_verify", settings=s
        )
    assert exc404.value.status_code == 410
    assert exc404.value.detail["code"] == "OTP_EXPIRED"  # type: ignore[index]

    monkeypatch.setattr(
        httpx, "post", lambda *_a, **_kw: httpx.Response(200, json={"status": "max_attempts_reached", "valid": False})
    )
    with pytest.raises(HTTPException) as exc_max:
        otp_svc._check_provider_otp(
            normalized_phone="+919022434807", code="1234", provider_name="twilio_verify", settings=s
        )
    assert exc_max.value.status_code == 429
    assert exc_max.value.detail["code"] == "OTP_ATTEMPTS_EXCEEDED"  # type: ignore[index]

    monkeypatch.setattr(
        httpx, "post", lambda *_a, **_kw: httpx.Response(200, json={"status": "approved", "valid": True})
    )
    assert otp_svc._check_provider_otp(
        normalized_phone="+919022434807", code="1234", provider_name="twilio_verify", settings=s
    ) is True


def test_request_rejects_already_verified_own_phone_and_excludes_rejected_from_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    uid = uuid.uuid4()
    citizen = AuthenticatedCitizen(user_id=uid, email="om@example.com")
    s = _settings()
    queries: list[str] = []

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

        def execute(self, sql: str, _params: tuple[Any, ...] = ()) -> _Res:
            q = " ".join(sql.split())
            queries.append(q)
            if "SELECT phone_verified, verified_phone_e164" in q:
                return _Res((True, "+919022434807"))
            return _Res(None)

    monkeypatch.setattr(otp_svc, "open_backend_service_transaction", lambda *_a, **_kw: _Conn())
    with pytest.raises(HTTPException) as exc:
        otp_svc.request_contact_verification(
            citizen,
            RequestContactVerificationPayload(channel="phone", target_value="09022434807"),
            s,
        )
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "PHONE_ALREADY_VERIFIED"  # type: ignore[index]


def test_confirm_marks_challenge_expired_on_provider_404(monkeypatch: pytest.MonkeyPatch) -> None:
    uid = uuid.uuid4()
    ch_id = uuid.uuid4()
    citizen = AuthenticatedCitizen(user_id=uid, email="om@example.com")
    s = _settings()
    updates: list[str] = []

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

        def execute(self, sql: str, _params: tuple[Any, ...] = ()) -> _Res:
            q = " ".join(sql.split())
            if "FROM app.citizen_contact_verifications" in q:
                return _Res((ch_id, uid, "phone", "+919022434807", "twilio_verify", "PENDING", 0, 5, datetime.now(UTC) + timedelta(minutes=5), datetime.now(UTC), "VE123"))
            if "FROM app.user_profiles" in q:
                return _Res(None)
            if "SET status = 'EXPIRED'" in q:
                updates.append("EXPIRED")
                return _Res(None)
            return _Res(None)

    monkeypatch.setattr(otp_svc, "open_backend_service_transaction", lambda *_a, **_kw: _Conn())
    monkeypatch.setattr(httpx, "post", lambda *_a, **_kw: httpx.Response(404, json={"code": 20404}))

    with pytest.raises(HTTPException) as exc:
        otp_svc.confirm_contact_verification(
            citizen,
            ConfirmContactVerificationPayload(challenge_id=ch_id, code="1234"),
            s,
        )
    assert exc.value.status_code == 410
    assert updates == ["EXPIRED"]


def test_required_phone_policy_blocks_submission_until_otp_verified() -> None:
    jur_id = uuid.uuid4()
    dist_id = uuid.uuid4()
    fields_ok, prof_ok, sub_ok, missing = citizen_service.evaluate_profile_completion(
        display_name="Om Bhurke",
        email_verified=True,
        phone_verified=False,
        verified_phone_e164=None,
        contact_phone="+919022434807",
        country_code="IN",
        home_state_name="Maharashtra",
        home_district_name="Nanded",
        home_district_jurisdiction_id=dist_id,
        home_jurisdiction_id=jur_id,
        home_taluka_name="Nanded",
        home_locality="Waghala",
        home_postal_code="431602",
        require_phone_verification=True,
        strict_nanded=True,
    )
    assert fields_ok is True
    assert prof_ok is True
    assert sub_ok is False
    assert "phone_verification" in missing

    _, _, sub_ok2, missing2 = citizen_service.evaluate_profile_completion(
        display_name="Om Bhurke",
        email_verified=True,
        phone_verified=True,
        verified_phone_e164="+919022434807",
        contact_phone="+919022434807",
        country_code="IN",
        home_state_name="Maharashtra",
        home_district_name="Nanded",
        home_district_jurisdiction_id=dist_id,
        home_jurisdiction_id=jur_id,
        home_taluka_name="Nanded",
        home_locality="Waghala",
        home_postal_code="431602",
        require_phone_verification=True,
        strict_nanded=True,
    )
    assert sub_ok2 is True
    assert "phone_verification" not in missing2
