"""Offline regression tests for citizen Phone OTP (Twilio Verify) hardening.

All provider HTTP calls are mocked — zero real SMS/OTP requests or credits spent.
"""

from __future__ import annotations

import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.schemas.citizen import ConfirmContactVerificationPayload, RequestContactVerificationPayload
from app.services import contact_verification_service as svc


def _twilio_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "phone_otp_enabled": True,
        "phone_otp_send_enabled": True,
        "phone_otp_provider": "twilio_verify",
        "twilio_account_sid": "AC00000000000000000000000000000000",
        "twilio_auth_token": "test_auth_token_never_sent",
        "twilio_verify_service_sid": "VA00000000000000000000000000000000",
        "phone_otp_ttl_seconds": 600,
        "phone_otp_resend_cooldown_seconds": 60,
        "phone_otp_max_attempts": 3,
        "phone_otp_hourly_limit": 5,
        "phone_otp_per_number_hourly_limit": 3,
        "phone_otp_max_total_attempts": 3,
        "phone_otp_recipient_allowlist": "+919876543210,+919876543211",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _citizen(uid: str = "11111111-1111-1111-1111-111111111111") -> AuthenticatedCitizen:
    return AuthenticatedCitizen(
        user_id=uuid.UUID(uid),
        email="citizen@example.test",
    )


@dataclass
class _ChallengeRow:
    id: uuid.UUID
    user_id: uuid.UUID
    channel: str
    target_value_normalized: str
    status: str
    attempts: int
    max_attempts: int
    expires_at: datetime
    resend_available_at: datetime
    provider_name: str
    provider_ref: str | None
    created_at: datetime
    verified_at: datetime | None = None


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self._rows = rows or []

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _FakeOtpStore:
    """Thread-safe in-memory Postgres simulator mirroring app.citizen_contact_verifications."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.challenges: list[_ChallengeRow] = []
        self.profiles: dict[uuid.UUID, dict[str, Any]] = {}
        self.whatsapp_sync_calls = 0

    @contextmanager
    def transaction(self, _settings: Settings, actor_user_id: uuid.UUID | None = None):
        # Serialize transactions like Postgres advisory locks + row FOR UPDATE
        with self._lock:
            yield _FakeOtpConn(self)


class _FakeOtpConn:
    def __init__(self, store: _FakeOtpStore) -> None:
        self._store = store

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeResult:
        q = " ".join(sql.split())

        if q.startswith("SELECT pg_advisory_xact_lock"):
            return _FakeResult([(None,)])

        if "FROM app.user_profiles WHERE verified_phone_e164 =" in q:
            phone, uid = params
            for pid, prof in self._store.profiles.items():
                if prof.get("verified_phone_e164") == phone and pid != uid:
                    return _FakeResult([(pid,)])
            return _FakeResult([])

        if (
            "SELECT count(*) FROM app.citizen_contact_verifications "
            "WHERE channel = 'phone' AND COALESCE(provider_ref" in q
        ):
            cnt = sum(
                1
                for ch in self._store.challenges
                if ch.channel == "phone"
                and not (ch.provider_ref or "").startswith("DISPATCH_REJECTED")
            )
            return _FakeResult([(cnt,)])

        if (
            "SELECT count(*) FROM app.citizen_contact_verifications "
            "WHERE channel = 'phone' AND target_value_normalized =" in q
        ):
            phone, since = params
            cnt = sum(
                1
                for ch in self._store.challenges
                if ch.channel == "phone"
                and ch.target_value_normalized == phone
                and ch.created_at >= since
            )
            return _FakeResult([(cnt,)])

        if "SELECT count(*) FROM app.citizen_contact_verifications WHERE user_id =" in q:
            uid, since = params
            cnt = sum(
                1
                for ch in self._store.challenges
                if ch.channel == "phone" and ch.user_id == uid and ch.created_at >= since
            )
            return _FakeResult([(cnt,)])

        if "SELECT id, resend_available_at FROM app.citizen_contact_verifications" in q:
            uid, phone, now_utc = params
            matches = [
                ch
                for ch in self._store.challenges
                if ch.channel == "phone"
                and (ch.user_id == uid or ch.target_value_normalized == phone)
                and ch.status == "PENDING"
                and ch.resend_available_at > now_utc
            ]
            matches.sort(key=lambda c: c.resend_available_at, reverse=True)
            if not matches:
                return _FakeResult([])
            return _FakeResult([(matches[0].id, matches[0].resend_available_at)])

        if (
            "UPDATE app.citizen_contact_verifications "
            "SET status = 'CANCELLED', updated_at = now() WHERE user_id =" in q
        ):
            (uid,) = params
            for ch in self._store.challenges:
                if ch.user_id == uid and ch.channel == "phone" and ch.status == "PENDING":
                    ch.status = "CANCELLED"
            return _FakeResult()

        if q.startswith("INSERT INTO app.citizen_contact_verifications"):
            (
                ch_id,
                uid,
                phone,
                max_attempts,
                expires_at,
                resend_at,
                provider_name,
                provider_ref,
            ) = params
            self._store.challenges.append(
                _ChallengeRow(
                    id=ch_id,
                    user_id=uid,
                    channel="phone",
                    target_value_normalized=phone,
                    status="PENDING",
                    attempts=0,
                    max_attempts=max_attempts,
                    expires_at=expires_at,
                    resend_available_at=resend_at,
                    provider_name=provider_name,
                    provider_ref=provider_ref,
                    created_at=datetime.now(UTC),
                )
            )
            return _FakeResult()

        if "UPDATE app.citizen_contact_verifications SET status = %s, provider_ref = %s" in q:
            new_status, provider_ref, ch_id, expected_ref = params
            for ch in self._store.challenges:
                if ch.id == ch_id and ch.provider_ref == expected_ref:
                    ch.status = new_status
                    ch.provider_ref = provider_ref
            return _FakeResult()

        if "FROM app.citizen_contact_verifications WHERE id = %s AND user_id = %s FOR UPDATE" in q:
            ch_id, uid = params
            for ch in self._store.challenges:
                if ch.id == ch_id and ch.user_id == uid:
                    return _FakeResult(
                        [
                            (
                                ch.id,
                                ch.user_id,
                                ch.channel,
                                ch.target_value_normalized,
                                ch.provider_name,
                                ch.status,
                                ch.attempts,
                                ch.max_attempts,
                                ch.expires_at,
                                ch.resend_available_at,
                                ch.provider_ref,
                            )
                        ]
                    )
            return _FakeResult([])

        if "UPDATE app.citizen_contact_verifications SET status = 'EXPIRED'" in q:
            (ch_id,) = params
            for ch in self._store.challenges:
                if ch.id == ch_id:
                    ch.status = "EXPIRED"
            return _FakeResult()

        if "UPDATE app.citizen_contact_verifications SET status = 'LOCKED'" in q:
            (ch_id,) = params
            for ch in self._store.challenges:
                if ch.id == ch_id:
                    ch.status = "LOCKED"
            return _FakeResult()

        if "UPDATE app.citizen_contact_verifications SET attempts = %s, status = %s" in q:
            attempts, new_status, ch_id = params
            for ch in self._store.challenges:
                if ch.id == ch_id:
                    ch.attempts = attempts
                    ch.status = new_status
            return _FakeResult()

        if q.startswith("UPDATE app.user_profiles SET contact_phone ="):
            phone, verified_phone, uid = params
            prof = self._store.profiles.setdefault(uid, {})
            prof["contact_phone"] = phone
            prof["verified_phone_e164"] = verified_phone
            prof["phone_verified"] = True
            prof["phone_verified_at"] = datetime.now(UTC)
            return _FakeResult()

        if "UPDATE app.citizen_contact_verifications SET status = 'VERIFIED'" in q:
            (ch_id,) = params
            for ch in self._store.challenges:
                if ch.id == ch_id:
                    ch.status = "VERIFIED"
                    ch.verified_at = datetime.now(UTC)
            return _FakeResult()

        raise AssertionError(f"Unexpected SQL in test simulator: {q}")


class _FakeHttpResponse:
    def __init__(self, status_code: int, payload: dict[str, Any] | None = None) -> None:
        self.status_code = status_code
        self._payload = payload or {}

    def json(self) -> dict[str, Any]:
        return self._payload


def test_availability_fails_closed_for_missing_creds_send_disabled_and_zero_cap() -> None:
    disabled = svc.get_phone_otp_availability(_twilio_settings(phone_otp_send_enabled=False))
    assert disabled.available is False
    missing = svc.get_phone_otp_availability(_twilio_settings(twilio_verify_service_sid=None))
    assert missing.available is False
    assert "TWILIO_VERIFY_SERVICE_SID" in (missing.reason or "")
    zero_cap = svc.get_phone_otp_availability(_twilio_settings(phone_otp_max_total_attempts=0))
    assert zero_cap.available is False
    assert svc.get_phone_otp_availability(_twilio_settings()).available is True


def test_allowlist_blocks_unapproved_number_before_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _FakeOtpStore()
    monkeypatch.setattr(svc, "open_backend_service_transaction", store.transaction)
    called = 0

    def _boom(*args: Any, **kwargs: Any) -> Any:
        nonlocal called
        called += 1
        raise AssertionError("Twilio must not be called for non-allowlisted numbers")

    monkeypatch.setattr(httpx, "post", _boom)

    with pytest.raises(HTTPException) as exc:
        svc.request_contact_verification(
            _citizen(),
            RequestContactVerificationPayload(channel="phone", target_value="+919999999999"),
            _twilio_settings(),
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "OTP_RECIPIENT_NOT_ALLOWLISTED"  # type: ignore[index]
    assert called == 0
    assert len(store.challenges) == 0


def test_concurrent_requests_send_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _FakeOtpStore()
    monkeypatch.setattr(svc, "open_backend_service_transaction", store.transaction)
    send_count = 0
    send_lock = threading.Lock()

    def _mock_post(url: str, **kwargs: Any) -> _FakeHttpResponse:
        nonlocal send_count
        with send_lock:
            send_count += 1
        return _FakeHttpResponse(201, {"sid": "VE1234567890abcdef"})

    monkeypatch.setattr(httpx, "post", _mock_post)
    settings = _twilio_settings()
    citizen = _citizen()
    payload = RequestContactVerificationPayload(channel="phone", target_value="9876543210")
    results: list[Any] = []
    barrier = threading.Barrier(2)

    def _worker() -> None:
        barrier.wait()
        try:
            results.append(("ok", svc.request_contact_verification(citizen, payload, settings)))
        except HTTPException as exc:
            results.append(("err", exc.status_code, exc.detail["code"]))  # type: ignore[index]

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert send_count == 1
    assert sum(1 for r in results if r[0] == "ok") == 1
    errs = [r for r in results if r[0] == "err"]
    assert len(errs) == 1
    assert errs[0][1] == 429
    assert errs[0][2] == "OTP_RESEND_COOLDOWN"


def test_timeout_keeps_global_cap_reserved_while_4xx_rejection_releases_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _FakeOtpStore()
    monkeypatch.setattr(svc, "open_backend_service_transaction", store.transaction)
    settings = _twilio_settings(
        phone_otp_max_total_attempts=1,
        phone_otp_resend_cooldown_seconds=30,
    )
    citizen = _citizen()

    # 1) Confirmed 400 rejection releases global cap slot (provider_ref=DISPATCH_REJECTED:400)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeHttpResponse(400, {"code": 60200}))
    with pytest.raises(HTTPException) as exc1:
        svc.request_contact_verification(
            citizen,
            RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
            settings,
        )
    assert exc1.value.status_code == 502
    assert store.challenges[0].status == "CANCELLED"
    assert store.challenges[0].provider_ref == "DISPATCH_REJECTED:400"

    # 2) Timeout on next attempt is DISPATCH_UNCERTAIN and CONSUMES the 1-attempt global cap
    def _timeout(*a: Any, **kw: Any) -> Any:
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(httpx, "post", _timeout)
    with pytest.raises(HTTPException) as exc2:
        svc.request_contact_verification(
            citizen,
            RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
            settings,
        )
    assert exc2.value.status_code == 503
    assert store.challenges[1].status == "CANCELLED"
    assert store.challenges[1].provider_ref == "DISPATCH_UNCERTAIN"

    # 3) Next request (even different user & number) is blocked by persistent global cap!
    called_after_cap = 0

    def _never(*a: Any, **kw: Any) -> Any:
        nonlocal called_after_cap
        called_after_cap += 1
        return _FakeHttpResponse(201, {"sid": "VE_NEVER"})

    monkeypatch.setattr(httpx, "post", _never)
    with pytest.raises(HTTPException) as exc3:
        svc.request_contact_verification(
            _citizen("22222222-2222-2222-2222-222222222222"),
            RequestContactVerificationPayload(channel="phone", target_value="+919876543211"),
            settings,
        )
    assert exc3.value.status_code == 429
    assert exc3.value.detail["code"] == "OTP_GLOBAL_CAP_REACHED"  # type: ignore[index]
    assert called_after_cap == 0


def test_per_number_limit_blocks_across_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _FakeOtpStore()
    monkeypatch.setattr(svc, "open_backend_service_transaction", store.transaction)
    settings = _twilio_settings(
        phone_otp_max_total_attempts=10,
        phone_otp_per_number_hourly_limit=1,
    )
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeHttpResponse(201, {"sid": "VE1"}))

    svc.request_contact_verification(
        _citizen("11111111-1111-1111-1111-111111111111"),
        RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
        settings,
    )
    # Age cooldown so rate limit (not cooldown) triggers
    store.challenges[0].resend_available_at = datetime.now(UTC) - timedelta(seconds=5)

    with pytest.raises(HTTPException) as exc:
        svc.request_contact_verification(
            _citizen("22222222-2222-2222-2222-222222222222"),
            RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
            settings,
        )
    assert exc.value.status_code == 429
    assert exc.value.detail["code"] == "OTP_NUMBER_RATE_LIMIT"  # type: ignore[index]


def test_confirm_wrong_replay_expired_cross_account_and_approved_decoupled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _FakeOtpStore()
    alice = _citizen("11111111-1111-1111-1111-111111111111")
    bob = _citizen("22222222-2222-2222-2222-222222222222")
    store.profiles[alice.user_id] = {
        "email_verified": True,
        "whatsapp_opt_in": False,
        "whatsapp_verified": False,
        "phone_verified": False,
    }
    monkeypatch.setattr(svc, "open_backend_service_transaction", store.transaction)
    settings = _twilio_settings(phone_otp_max_attempts=3)

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeHttpResponse(201, {"sid": "VE_OK"}))
    ch = svc.request_contact_verification(
        alice,
        RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
        settings,
    )

    # Cross-account confirmation denied
    with pytest.raises(HTTPException) as cross_exc:
        svc.confirm_contact_verification(
            bob,
            ConfirmContactVerificationPayload(challenge_id=ch.challenge_id, code="123456"),
            settings,
        )
    assert cross_exc.value.status_code == 404

    # Provider returning status=approved WITHOUT valid=True must NOT verify!
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **kw: _FakeHttpResponse(200, {"status": "approved", "valid": False}),
    )
    with pytest.raises(HTTPException) as bad_valid_exc:
        svc.confirm_contact_verification(
            alice,
            ConfirmContactVerificationPayload(challenge_id=ch.challenge_id, code="111111"),
            settings,
        )
    assert bad_valid_exc.value.status_code == 422
    assert bad_valid_exc.value.detail["attempts_remaining"] == 2  # type: ignore[index]
    assert store.profiles[alice.user_id]["phone_verified"] is False

    # Approved with valid=True succeeds and keeps email & WhatsApp consent completely untouched
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **kw: _FakeHttpResponse(200, {"status": "approved", "valid": True}),
    )
    verified = svc.confirm_contact_verification(
        alice,
        ConfirmContactVerificationPayload(challenge_id=ch.challenge_id, code="654321"),
        settings,
    )
    assert verified.status == "VERIFIED"
    assert store.profiles[alice.user_id]["phone_verified"] is True
    assert store.profiles[alice.user_id]["verified_phone_e164"] == "+919876543210"
    assert store.profiles[alice.user_id]["email_verified"] is True
    assert store.profiles[alice.user_id]["whatsapp_opt_in"] is False
    assert store.profiles[alice.user_id]["whatsapp_verified"] is False

    # Replay denied
    with pytest.raises(HTTPException) as replay_exc:
        svc.confirm_contact_verification(
            alice,
            ConfirmContactVerificationPayload(challenge_id=ch.challenge_id, code="654321"),
            settings,
        )
    assert replay_exc.value.status_code == 409
    assert replay_exc.value.detail["code"] == "CHALLENGE_VERIFIED"  # type: ignore[index]


def test_confirm_rejects_expired_and_unconfirmed_reservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _FakeOtpStore()
    alice = _citizen()
    monkeypatch.setattr(svc, "open_backend_service_transaction", store.transaction)
    settings = _twilio_settings()

    # Unconfirmed RESERVING row must fail closed before calling Twilio
    reserving_id = uuid.uuid4()
    store.challenges.append(
        _ChallengeRow(
            id=reserving_id,
            user_id=alice.user_id,
            channel="phone",
            target_value_normalized="+919876543210",
            status="PENDING",
            attempts=0,
            max_attempts=3,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
            resend_available_at=datetime.now(UTC) + timedelta(seconds=60),
            provider_name="twilio_verify",
            provider_ref="RESERVING",
            created_at=datetime.now(UTC),
        )
    )
    with pytest.raises(HTTPException) as exc_res:
        svc.confirm_contact_verification(
            alice,
            ConfirmContactVerificationPayload(challenge_id=reserving_id, code="123456"),
            settings,
        )
    assert exc_res.value.status_code == 409
    assert exc_res.value.detail["code"] == "CHALLENGE_NOT_DISPATCHED"  # type: ignore[index]

    # Expired row marks EXPIRED and returns 410
    expired_id = uuid.uuid4()
    store.challenges.append(
        _ChallengeRow(
            id=expired_id,
            user_id=alice.user_id,
            channel="phone",
            target_value_normalized="+919876543210",
            status="PENDING",
            attempts=0,
            max_attempts=3,
            expires_at=datetime.now(UTC) - timedelta(seconds=10),
            resend_available_at=datetime.now(UTC) - timedelta(seconds=60),
            provider_name="twilio_verify",
            provider_ref="VE_EXPIRED",
            created_at=datetime.now(UTC) - timedelta(minutes=11),
        )
    )
    with pytest.raises(HTTPException) as exc_exp:
        svc.confirm_contact_verification(
            alice,
            ConfirmContactVerificationPayload(challenge_id=expired_id, code="123456"),
            settings,
        )
    assert exc_exp.value.status_code == 410
    assert exc_exp.value.detail["code"] == "OTP_EXPIRED"  # type: ignore[index]
    assert store.challenges[1].status == "EXPIRED"


def test_confirm_lockout_5xx_uncertain_and_cross_account_phone_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _FakeOtpStore()
    alice = _citizen("11111111-1111-1111-1111-111111111111")
    bob = _citizen("22222222-2222-2222-2222-222222222222")
    monkeypatch.setattr(svc, "open_backend_service_transaction", store.transaction)
    settings = _twilio_settings(phone_otp_max_attempts=3, phone_otp_max_total_attempts=2)

    # 1) 500 error from Twilio marks DISPATCH_UNCERTAIN:500 and consumes 1 of 2 global slots
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeHttpResponse(500, {}))
    with pytest.raises(HTTPException) as exc_500:
        svc.request_contact_verification(
            alice,
            RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
            settings,
        )
    assert exc_500.value.status_code == 502
    assert store.challenges[0].status == "CANCELLED"
    assert store.challenges[0].provider_ref == "DISPATCH_UNCERTAIN:500"

    # 2) Valid dispatch consumes slot 2 of 2
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeHttpResponse(201, {"sid": "VE_LOCK"}))
    ch = svc.request_contact_verification(
        alice,
        RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
        settings,
    )

    # 3) Three wrong codes lock the challenge; subsequent attempt returns 409 CHALLENGE_LOCKED
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **kw: _FakeHttpResponse(200, {"status": "pending", "valid": False}),
    )
    for expected_remaining in (2, 1, 0):
        with pytest.raises(HTTPException) as bad_exc:
            svc.confirm_contact_verification(
                alice,
                ConfirmContactVerificationPayload(challenge_id=ch.challenge_id, code="000000"),
                settings,
            )
        assert bad_exc.value.status_code == 422
        assert bad_exc.value.detail["attempts_remaining"] == expected_remaining  # type: ignore[index]

    assert store.challenges[1].status == "LOCKED"
    with pytest.raises(HTTPException) as locked_exc:
        svc.confirm_contact_verification(
            alice,
            ConfirmContactVerificationPayload(challenge_id=ch.challenge_id, code="123456"),
            settings,
        )
    assert locked_exc.value.status_code == 409
    assert locked_exc.value.detail["code"] == "CHALLENGE_LOCKED"  # type: ignore[index]

    # 4) Global cap (2/2) blocks even a second user (Bob) from sending
    with pytest.raises(HTTPException) as cap_exc:
        svc.request_contact_verification(
            bob,
            RequestContactVerificationPayload(channel="phone", target_value="+919876543211"),
            settings,
        )
    assert cap_exc.value.status_code == 429
    assert cap_exc.value.detail["code"] == "OTP_GLOBAL_CAP_REACHED"  # type: ignore[index]
    # 5) Cross-account phone conflict blocks confirmation before calling Twilio
    store.profiles[bob.user_id] = {"verified_phone_e164": "+919876543210", "phone_verified": True}
    ch_conflict = uuid.uuid4()
    store.challenges.append(
        _ChallengeRow(
            id=ch_conflict,
            user_id=alice.user_id,
            channel="phone",
            target_value_normalized="+919876543210",
            status="PENDING",
            attempts=0,
            max_attempts=3,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
            resend_available_at=datetime.now(UTC) + timedelta(seconds=60),
            provider_name="twilio_verify",
            provider_ref="VE_CONF",
            created_at=datetime.now(UTC),
        )
    )
    with pytest.raises(HTTPException) as conflict_exc:
        svc.confirm_contact_verification(
            alice,
            ConfirmContactVerificationPayload(challenge_id=ch_conflict, code="123456"),
            settings,
        )
    assert conflict_exc.value.status_code == 409
    assert conflict_exc.value.detail["code"] == "PHONE_ALREADY_VERIFIED_BY_ANOTHER_ACCOUNT"  # type: ignore[index]

