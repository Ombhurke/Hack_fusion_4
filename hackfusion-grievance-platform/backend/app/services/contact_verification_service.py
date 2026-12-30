"""Citizen contact verification service (fail-closed, real provider adapters, zero fake OTPs).

Supported providers:
- unavailable (default): always returns HTTP 503 OTP_PROVIDER_UNAVAILABLE.
- twilio_verify: Twilio Verify v2 REST API (requires account SID, auth token, Verify service SID,
                 phone_otp_enabled=True, and phone_otp_send_enabled=True).
- supabase_auth: Supabase Auth SMS OTP endpoints (/auth/v1/otp & /auth/v1/verify; requires
                 supabase_url, supabase_publishable_key, phone_otp_enabled=True, and
                 phone_otp_send_enabled=True).

Never fabricates OTPs, never uses a universal code, and never spends credits unless
explicitly enabled and approved via runtime configuration.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import psycopg.errors
from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.schemas.citizen import (
    ConfirmContactVerificationPayload,
    ContactVerificationAvailabilityResponse,
    ContactVerificationChallengeResponse,
    RequestContactVerificationPayload,
    normalize_contact_phone,
)

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_OTP_CODE_RE = re.compile(r"^[0-9]{4,10}$")
_PROVIDER_TIMEOUT_SECONDS = 10.0
_REF_RESERVING = "RESERVING"
_REF_DISPATCH_UNCERTAIN = "DISPATCH_UNCERTAIN"
_REF_DISPATCH_REJECTED_PREFIX = "DISPATCH_REJECTED"
_REF_PROVIDER_ACCEPTED = "PROVIDER_ACCEPTED"


class _OtpDispatchError(Exception):
    """Internal dispatch outcome preserving whether the provider definitely rejected."""

    def __init__(
        self,
        *,
        http_status: int,
        code: str,
        message: str,
        definitely_not_sent: bool,
        provider_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.definitely_not_sent = definitely_not_sent
        self.provider_status = provider_status


def _parse_otp_allowlist(raw: str) -> set[str]:
    allowed: set[str] = set()
    for part in (raw or "").split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            normalized = normalize_contact_phone(cleaned)
        except ValueError:
            continue
        if not normalized:
            continue
        if not normalized.startswith("+"):
            if len(normalized) == 10 and normalized[0] in "6789":
                normalized = f"+91{normalized}"
            else:
                normalized = f"+{normalized}"
        allowed.add(normalized)
    return allowed


def _acquire_otp_locks(
    conn: object,
    *,
    user_id: uuid.UUID,
    normalized_phone: str,
) -> None:
    """Acquire deterministic transaction-scoped advisory locks (deadlock-free)."""
    lock_keys = sorted(
        {
            "loksuno:phone_otp:global",
            f"loksuno:phone_otp:user:{user_id}",
            f"loksuno:phone_otp:phone:{normalized_phone}",
        }
    )
    for key in lock_keys:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0));", (key,))  # type: ignore[attr-defined]


def _is_dispatch_rejected_ref(provider_ref: str | None) -> bool:
    return bool(provider_ref) and str(provider_ref).startswith(_REF_DISPATCH_REJECTED_PREFIX)


def _is_unconfirmed_dispatch_ref(provider_ref: str | None) -> bool:
    if not provider_ref:
        return True
    ref = str(provider_ref)
    return ref in {_REF_RESERVING, _REF_DISPATCH_UNCERTAIN} or _is_dispatch_rejected_ref(ref)


def normalize_email_address(value: str) -> str:
    cleaned = value.strip().lower()
    if not _EMAIL_RE.match(cleaned) or len(cleaned) > 180:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please provide a valid email address.",
        )
    return cleaned


def normalize_e164_phone(raw_phone: str) -> str:
    cleaned_raw = re.sub(r"[\s\-\(\)\.]+", "", (raw_phone or "").strip())
    # Accept common Indian domestic formats: 0XXXXXXXXXX (11 digits) and 91XXXXXXXXXX (12 digits).
    if re.fullmatch(r"0[6-9][0-9]{9}", cleaned_raw):
        cleaned_raw = f"+91{cleaned_raw[1:]}"
    elif re.fullmatch(r"91[6-9][0-9]{9}", cleaned_raw):
        cleaned_raw = f"+{cleaned_raw}"
    elif re.fullmatch(r"[6-9][0-9]{9}", cleaned_raw):
        cleaned_raw = f"+91{cleaned_raw}"
    try:
        normalized = normalize_contact_phone(cleaned_raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please enter a valid mobile number with country code (e.g. +919876543210).",
        )
    if not normalized.startswith("+"):
        if len(normalized) == 10 and normalized[0] in "6789":
            return f"+91{normalized}"
        return f"+{normalized}"
    return normalized


def _sanitize_twilio_dispatch_error(resp: httpx.Response) -> tuple[str, str]:
    """Extract a safe, user-actionable message from a Twilio Verify error response."""
    code: int | None = None
    try:
        body = resp.json()
        if isinstance(body, dict) and isinstance(body.get("code"), int):
            code = body["code"]
    except ValueError:
        code = None

    if code == 21608:
        return (
            "OTP_TRIAL_UNVERIFIED_NUMBER",
            "This Twilio trial account can only send SMS to Verified Caller IDs. Verify this number in Twilio Console first.",
        )
    if code == 21211 or code == 60200:
        return (
            "OTP_INVALID_PHONE_NUMBER",
            "SMS provider rejected this mobile number format. Check the country code and digits.",
        )
    if code == 60203:
        return (
            "OTP_PROVIDER_MAX_ATTEMPTS",
            "Maximum SMS send attempts reached for this number at the provider. Please wait before trying again.",
        )
    if code == 60410:
        return (
            "OTP_PROVIDER_BLOCKED",
            "SMS delivery to this number is temporarily blocked by carrier/provider protection.",
        )
    if code == 20003:
        return (
            "OTP_PROVIDER_AUTH_FAILED",
            "SMS provider credentials were rejected. Contact the platform administrator.",
        )
    suffix = f" (provider code {code})" if code is not None else ""
    return (
        "OTP_DISPATCH_FAILED",
        f"SMS verification service rejected the OTP request{suffix}. Please verify your mobile number and try again.",
    )


def mask_contact_value(channel: str, normalized: str) -> str:
    if channel == "email":
        local, _, domain = normalized.partition("@")
        prefix = local[:2] if len(local) > 2 else local[:1]
        return f"{prefix}***@{domain}"
    tail = normalized[-4:] if len(normalized) >= 4 else normalized
    return f"***{tail}"


def get_phone_otp_availability(settings: Settings) -> ContactVerificationAvailabilityResponse:
    """Return honest runtime availability for citizen mobile OTP verification."""
    provider = settings.phone_otp_provider
    if not settings.phone_otp_enabled or provider == "unavailable":
        return ContactVerificationAvailabilityResponse(
            channel="phone",
            available=False,
            provider=provider,
            reason=(
                "Mobile SMS OTP verification is not enabled in this environment. "
                "Your mobile number remains unverified until real OTP verification is configured."
            ),
            assistance_path="/help",
        )

    if provider == "twilio_verify":
        missing = [
            name
            for name, val in (
                ("TWILIO_ACCOUNT_SID", settings.twilio_account_sid),
                ("TWILIO_AUTH_TOKEN", settings.twilio_auth_token),
                ("TWILIO_VERIFY_SERVICE_SID", settings.twilio_verify_service_sid),
            )
            if not (val and val.strip())
        ]
        if missing:
            return ContactVerificationAvailabilityResponse(
                channel="phone",
                available=False,
                provider=provider,
                reason=(
                    f"Twilio Verify provider is missing required configuration: "
                    f"{', '.join(missing)}."
                ),
                assistance_path="/help",
            )
    elif provider == "supabase_auth":
        missing = [
            name
            for name, val in (
                ("SUPABASE_URL", settings.supabase_url),
                ("SUPABASE_PUBLISHABLE_KEY", settings.supabase_publishable_key),
            )
            if not (val and val.strip())
        ]
        if missing:
            return ContactVerificationAvailabilityResponse(
                channel="phone",
                available=False,
                provider=provider,
                reason=(
                    f"Supabase Auth SMS provider is missing required configuration: "
                    f"{', '.join(missing)}."
                ),
                assistance_path="/help",
            )

    if not settings.phone_otp_send_enabled:
        return ContactVerificationAvailabilityResponse(
            channel="phone",
            available=False,
            provider=provider,
            reason=(
                f"OTP provider '{provider}' is configured, but live SMS sending is disabled "
                "(PHONE_OTP_SEND_ENABLED=false) to prevent unintended charges."
            ),
            assistance_path="/help",
        )

    if settings.phone_otp_max_total_attempts is not None and int(
        settings.phone_otp_max_total_attempts
    ) <= 0:
        return ContactVerificationAvailabilityResponse(
            channel="phone",
            available=False,
            provider=provider,
            reason=(
                "Mobile SMS OTP sending is paused because the persistent outbound OTP cap "
                "(PHONE_OTP_MAX_TOTAL_ATTEMPTS) is set to 0."
            ),
            assistance_path="/help",
        )

    return ContactVerificationAvailabilityResponse(
        channel="phone",
        available=True,
        provider=provider,
        reason=None,
        assistance_path="/help",
    )


def get_email_verification_availability(
    settings: Settings,
) -> ContactVerificationAvailabilityResponse:
    """Return honest runtime availability for citizen email verification."""
    available = bool(settings.supabase_url)
    return ContactVerificationAvailabilityResponse(
        channel="email",
        available=available,
        provider="supabase_auth" if available else "unavailable",
        reason=(
            None
            if available
            else "Email verification service is not configured in this environment."
        ),
        assistance_path="/help",
    )


def _dispatch_provider_otp(
    *,
    normalized_phone: str,
    settings: Settings,
) -> str:
    """Send a real OTP via the configured provider. Returns non-empty provider ref.

    Raises _OtpDispatchError preserving whether the provider definitely rejected
    (4xx -> slot may be released) versus uncertain (timeout/5xx/bad JSON -> keep cap reserved).
    """
    provider = settings.phone_otp_provider
    if provider == "twilio_verify":
        sid = (settings.twilio_account_sid or "").strip()
        token = (settings.twilio_auth_token or "").strip()
        service_sid = (settings.twilio_verify_service_sid or "").strip()
        url = f"https://verify.twilio.com/v2/Services/{service_sid}/Verifications"
        try:
            resp = httpx.post(
                url,
                auth=(sid, token),
                data={"To": normalized_phone, "Channel": "sms"},
                timeout=_PROVIDER_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            raise _OtpDispatchError(
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="OTP_PROVIDER_UNREACHABLE",
                message="Could not reach the SMS verification service. Please try again later.",
                definitely_not_sent=False,
            ) from exc
        if resp.status_code not in {200, 201}:
            definitely_not_sent = 400 <= resp.status_code < 500
            err_code, err_msg = _sanitize_twilio_dispatch_error(resp)
            logger.warning(
                "Twilio Verify dispatch failed http=%s code=%s",
                resp.status_code,
                err_code,
            )
            raise _OtpDispatchError(
                http_status=status.HTTP_502_BAD_GATEWAY,
                code=err_code,
                message=err_msg,
                definitely_not_sent=definitely_not_sent,
                provider_status=resp.status_code,
            )
        try:
            body = resp.json()
        except ValueError as exc:
            raise _OtpDispatchError(
                http_status=status.HTTP_502_BAD_GATEWAY,
                code="OTP_PROVIDER_INVALID_RESPONSE",
                message="SMS verification service returned an unexpected response.",
                definitely_not_sent=False,
                provider_status=resp.status_code,
            ) from exc
        provider_ref = str(body.get("sid") or "").strip()
        return provider_ref or _REF_PROVIDER_ACCEPTED

    if provider == "supabase_auth":
        base_url = (settings.supabase_url or "").rstrip("/")
        pub_key = (settings.supabase_publishable_key or "").strip()
        try:
            resp = httpx.post(
                f"{base_url}/auth/v1/otp",
                headers={"apikey": pub_key, "Content-Type": "application/json"},
                json={"phone": normalized_phone, "create_user": False},
                timeout=_PROVIDER_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            raise _OtpDispatchError(
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="OTP_PROVIDER_UNREACHABLE",
                message="Could not reach Supabase Auth SMS service. Please try again later.",
                definitely_not_sent=False,
            ) from exc
        if resp.status_code not in {200, 201}:
            definitely_not_sent = 400 <= resp.status_code < 500
            raise _OtpDispatchError(
                http_status=status.HTTP_502_BAD_GATEWAY,
                code="OTP_DISPATCH_FAILED",
                message=(
                    "Supabase Auth SMS OTP dispatch is unavailable or rejected the request."
                ),
                definitely_not_sent=definitely_not_sent,
                provider_status=resp.status_code,
            )
        return "supabase_auth_sms"

    raise _OtpDispatchError(
        http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
        code="OTP_PROVIDER_UNAVAILABLE",
        message="No live SMS OTP provider is active.",
        definitely_not_sent=True,
    )


def _check_provider_otp(
    *,
    normalized_phone: str,
    code: str,
    provider_name: str,
    settings: Settings,
) -> bool:
    """Verify OTP strictly against the configured real provider. Returns True iff approved."""
    if provider_name == "twilio_verify":
        sid = (settings.twilio_account_sid or "").strip()
        token = (settings.twilio_auth_token or "").strip()
        service_sid = (settings.twilio_verify_service_sid or "").strip()
        url = f"https://verify.twilio.com/v2/Services/{service_sid}/VerificationCheck"
        try:
            resp = httpx.post(
                url,
                auth=(sid, token),
                data={"To": normalized_phone, "Code": code.strip()},
                timeout=_PROVIDER_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "OTP_PROVIDER_UNREACHABLE",
                    "message": "Could not reach the SMS verification service to check the code.",
                },
            ) from exc
        if resp.status_code == 404:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail={
                    "code": "OTP_EXPIRED",
                    "message": "This verification code expired or was cancelled at the SMS provider. Please request a new code.",
                },
            )
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "OTP_CHECK_FAILED",
                    "message": "SMS verification service failed to check the code.",
                },
            )
        try:
            body = resp.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "OTP_CHECK_FAILED",
                    "message": "SMS verification service returned an unexpected response.",
                },
            ) from exc
        tw_status = str(body.get("status") or "").lower()
        if tw_status in {"expired", "canceled"}:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail={
                    "code": "OTP_EXPIRED",
                    "message": "This verification code has expired. Please request a new code.",
                },
            )
        if tw_status == "max_attempts_reached":
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "OTP_ATTEMPTS_EXCEEDED",
                    "message": "Maximum verification attempts reached. Please request a new code.",
                },
            )
        return tw_status == "approved" and body.get("valid") is True

    if provider_name == "supabase_auth":
        base_url = (settings.supabase_url or "").rstrip("/")
        pub_key = (settings.supabase_publishable_key or "").strip()
        try:
            resp = httpx.post(
                f"{base_url}/auth/v1/verify",
                headers={"apikey": pub_key, "Content-Type": "application/json"},
                json={"phone": normalized_phone, "token": code.strip(), "type": "sms"},
                timeout=_PROVIDER_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "OTP_PROVIDER_UNREACHABLE",
                    "message": "Could not reach Supabase Auth SMS service to check the code.",
                },
            ) from exc
        return resp.status_code == 200

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "code": "OTP_PROVIDER_UNAVAILABLE",
            "message": "No live SMS OTP provider is active for this challenge.",
        },
    )


def _finalize_dispatch_reservation(
    *,
    settings: Settings,
    actor_user_id: uuid.UUID,
    challenge_id: uuid.UUID,
    new_status: str,
    provider_ref: str,
) -> None:
    with open_backend_service_transaction(settings, actor_user_id=actor_user_id) as conn:
        conn.execute(
            """
            UPDATE app.citizen_contact_verifications
            SET status = %s, provider_ref = %s, updated_at = now()
            WHERE id = %s AND provider_ref = %s;
            """,
            (new_status, provider_ref, challenge_id, _REF_RESERVING),
        )


def request_contact_verification(
    citizen: AuthenticatedCitizen,
    payload: RequestContactVerificationPayload,
    settings: Settings,
) -> ContactVerificationChallengeResponse:
    """Validate target contact, atomically reserve attempt budget, then dispatch real OTP."""
    if payload.channel == "email":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "USE_AUTH_EMAIL_CONFIRMATION",
                "message": (
                    "Email changes are verified directly via a confirmation link sent by "
                    "Supabase Auth. Use the email update button in Account & verified contact."
                ),
            },
        )

    availability = get_phone_otp_availability(settings)
    if not availability.available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "OTP_PROVIDER_UNAVAILABLE",
                "message": availability.reason,
                "provider": availability.provider,
                "assistance_path": availability.assistance_path,
            },
        )

    normalized_phone = normalize_e164_phone(payload.target_value)
    allowlist = _parse_otp_allowlist(settings.phone_otp_recipient_allowlist)
    if allowlist and normalized_phone not in allowlist:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "OTP_RECIPIENT_NOT_ALLOWLISTED",
                "message": (
                    "This mobile number is not permitted for SMS OTP testing in this environment."
                ),
            },
        )

    now_utc = datetime.now(UTC)
    cooldown_td = timedelta(seconds=max(30, int(settings.phone_otp_resend_cooldown_seconds)))
    ttl_td = timedelta(seconds=max(60, int(settings.phone_otp_ttl_seconds)))
    max_attempts = max(3, min(10, int(settings.phone_otp_max_attempts)))
    hourly_limit = max(1, min(20, int(settings.phone_otp_hourly_limit)))
    per_number_hourly_limit = max(1, min(20, int(settings.phone_otp_per_number_hourly_limit)))
    global_cap = (
        int(settings.phone_otp_max_total_attempts)
        if settings.phone_otp_max_total_attempts is not None
        else None
    )

    challenge_id = uuid.uuid4()
    expires_at = now_utc + ttl_td
    resend_at = now_utc + cooldown_td

    # Phase 1: Atomically lock, verify limits/cooldown/global cap, and commit the reservation
    # BEFORE any paid external HTTP request is issued.
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        try:
            _acquire_otp_locks(
                conn,
                user_id=citizen.user_id,
                normalized_phone=normalized_phone,
            )

            own_verified = conn.execute(
                """
                SELECT phone_verified, verified_phone_e164
                FROM app.user_profiles
                WHERE id = %s;
                """,
                (citizen.user_id,),
            ).fetchone()
            if (
                own_verified is not None
                and bool(own_verified[0])
                and str(own_verified[1] or "") == normalized_phone
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "PHONE_ALREADY_VERIFIED",
                        "message": "This mobile number is already verified on your account.",
                    },
                )

            conflict = conn.execute(
                """
                SELECT id FROM app.user_profiles
                WHERE verified_phone_e164 = %s AND id <> %s;
                """,
                (normalized_phone, citizen.user_id),
            ).fetchone()
            if conflict is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "PHONE_ALREADY_VERIFIED_BY_ANOTHER_ACCOUNT",
                        "message": (
                            "This mobile number is already verified on another LokSuno account."
                        ),
                    },
                )

            if global_cap is not None:
                global_count_row = conn.execute(
                    """
                    SELECT count(*) FROM app.citizen_contact_verifications
                    WHERE channel = 'phone'
                      AND COALESCE(provider_ref, '') NOT LIKE 'DISPATCH_REJECTED%%';
                    """
                ).fetchone()
                if int(global_count_row[0] if global_count_row else 0) >= global_cap:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "code": "OTP_GLOBAL_CAP_REACHED",
                            "message": (
                                "The configured outbound SMS OTP test cap has been reached. "
                                "No additional OTP was sent."
                            ),
                        },
                    )

            phone_count_row = conn.execute(
                """
                SELECT count(*) FROM app.citizen_contact_verifications
                WHERE channel = 'phone'
                  AND target_value_normalized = %s
                  AND created_at >= %s
                  AND COALESCE(provider_ref, '') NOT LIKE 'DISPATCH_REJECTED%%';
                """,
                (normalized_phone, now_utc - timedelta(hours=1)),
            ).fetchone()
            if int(phone_count_row[0] if phone_count_row else 0) >= per_number_hourly_limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "OTP_NUMBER_RATE_LIMIT",
                        "message": (
                            "Too many verification requests for this mobile number this hour. "
                            "Please wait and try again."
                        ),
                    },
                )

            recent_count_row = conn.execute(
                """
                SELECT count(*) FROM app.citizen_contact_verifications
                WHERE user_id = %s
                  AND channel = 'phone'
                  AND created_at >= %s;
                """,
                (citizen.user_id, now_utc - timedelta(hours=1)),
            ).fetchone()
            if int(recent_count_row[0] if recent_count_row else 0) >= hourly_limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "OTP_HOURLY_RATE_LIMIT",
                        "message": (
                            "Too many verification requests this hour. Please wait and try again."
                        ),
                    },
                )

            active_row = conn.execute(
                """
                SELECT id, resend_available_at
                FROM app.citizen_contact_verifications
                WHERE channel = 'phone'
                  AND (user_id = %s OR target_value_normalized = %s)
                  AND status = 'PENDING'
                  AND resend_available_at > %s
                ORDER BY resend_available_at DESC
                LIMIT 1;
                """,
                (citizen.user_id, normalized_phone, now_utc),
            ).fetchone()
            if active_row is not None and active_row[1] and active_row[1] > now_utc:
                wait_seconds = max(1, int((active_row[1] - now_utc).total_seconds()) + 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "OTP_RESEND_COOLDOWN",
                        "message": f"Please wait {wait_seconds}s before requesting another code.",
                        "retry_after_seconds": wait_seconds,
                    },
                )

            # Cancel prior PENDING rows for this user, keeping provider_ref for cap accounting.
            conn.execute(
                """
                UPDATE app.citizen_contact_verifications
                SET status = 'CANCELLED', updated_at = now()
                WHERE user_id = %s AND channel = 'phone' AND status = 'PENDING';
                """,
                (citizen.user_id,),
            )

            conn.execute(
                """
                INSERT INTO app.citizen_contact_verifications (
                    id, user_id, channel, target_value_normalized, challenge_hash,
                    status, attempts, max_attempts, expires_at, resend_available_at,
                    provider_name, provider_ref
                ) VALUES (%s, %s, 'phone', %s, NULL, 'PENDING', 0, %s, %s, %s, %s, %s);
                """,
                (
                    challenge_id,
                    citizen.user_id,
                    normalized_phone,
                    max_attempts,
                    expires_at,
                    resend_at,
                    availability.provider,
                    _REF_RESERVING,
                ),
            )
        except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "VERIFICATION_SCHEMA_UNAVAILABLE",
                    "message": "Contact verification database schema has not been applied yet.",
                    "assistance_path": "/help",
                },
            ) from exc

    # Phase 2: Perform external provider dispatch outside the database lock/transaction.
    try:
        provider_ref = _dispatch_provider_otp(
            normalized_phone=normalized_phone,
            settings=settings,
        )
    except _OtpDispatchError as exc:
        if exc.definitely_not_sent:
            final_ref = (
                f"{_REF_DISPATCH_REJECTED_PREFIX}:{exc.provider_status}"
                if exc.provider_status is not None
                else _REF_DISPATCH_REJECTED_PREFIX
            )
        else:
            final_ref = (
                f"{_REF_DISPATCH_UNCERTAIN}:{exc.provider_status}"
                if exc.provider_status is not None
                else _REF_DISPATCH_UNCERTAIN
            )
        try:
            _finalize_dispatch_reservation(
                settings=settings,
                actor_user_id=citizen.user_id,
                challenge_id=challenge_id,
                new_status="CANCELLED",
                provider_ref=final_ref,
            )
        except Exception:
            logger.warning(
                "Could not finalize failed OTP reservation challenge_id=%s ref=%s",
                challenge_id,
                final_ref,
            )
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "code": exc.code,
                "message": exc.message,
                **(
                    {"assistance_path": "/help"}
                    if exc.code == "OTP_PROVIDER_UNAVAILABLE"
                    else {}
                ),
            },
        ) from exc
    except Exception as exc:
        try:
            _finalize_dispatch_reservation(
                settings=settings,
                actor_user_id=citizen.user_id,
                challenge_id=challenge_id,
                new_status="CANCELLED",
                provider_ref=_REF_DISPATCH_UNCERTAIN,
            )
        except Exception:
            logger.warning(
                "Could not finalize uncertain OTP reservation challenge_id=%s",
                challenge_id,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "OTP_PROVIDER_UNREACHABLE",
                "message": "Could not confirm SMS OTP dispatch. Please try again later.",
            },
        ) from exc

    # Phase 3: Record confirmed provider verification SID while keeping status PENDING.
    _finalize_dispatch_reservation(
        settings=settings,
        actor_user_id=citizen.user_id,
        challenge_id=challenge_id,
        new_status="PENDING",
        provider_ref=provider_ref,
    )

    return ContactVerificationChallengeResponse(
        challenge_id=challenge_id,
        channel="phone",
        target_masked=mask_contact_value("phone", normalized_phone),
        status="PENDING",
        expires_at=expires_at,
        resend_available_at=resend_at,
        attempts_remaining=max_attempts,
        message="Verification code sent via SMS. Enter the code received on your phone.",
    )


def confirm_contact_verification(
    citizen: AuthenticatedCitizen,
    payload: ConfirmContactVerificationPayload,
    settings: Settings,
) -> ContactVerificationChallengeResponse:
    """Confirm an active phone OTP challenge strictly via the configured real provider.

    Email verification and WhatsApp preferences/consent remain intentionally decoupled.
    """
    cleaned_code = re.sub(r"\s+", "", (payload.code or "").strip())
    if not _OTP_CODE_RE.match(cleaned_code):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "OTP_INVALID_FORMAT",
                "message": "Verification code must be 4 to 10 digits.",
            },
        )

    now_utc = datetime.now(UTC)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        try:
            row = conn.execute(
                """
                SELECT id, user_id, channel, target_value_normalized, provider_name,
                       status, attempts, max_attempts, expires_at, resend_available_at,
                       provider_ref
                FROM app.citizen_contact_verifications
                WHERE id = %s AND user_id = %s
                FOR UPDATE;
                """,
                (payload.challenge_id, citizen.user_id),
            ).fetchone()
        except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "VERIFICATION_SCHEMA_UNAVAILABLE",
                    "message": "Contact verification database schema has not been applied yet.",
                },
            ) from exc

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "code": "CHALLENGE_NOT_FOUND",
                    "message": "Verification challenge not found.",
                },
            )

        (
            ch_id,
            _uid,
            channel,
            target_norm,
            provider_name,
            ch_status,
            attempts,
            max_attempts,
            expires_at,
            resend_at,
            provider_ref,
        ) = row

        if channel != "phone":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": "UNSUPPORTED_CHANNEL",
                    "message": "Only phone OTP challenges can be confirmed with a code.",
                },
            )

        if ch_status != "PENDING":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": f"CHALLENGE_{ch_status}",
                    "message": f"This verification challenge is already {ch_status.lower()}.",
                },
            )

        if _is_unconfirmed_dispatch_ref(provider_ref):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "CHALLENGE_NOT_DISPATCHED",
                    "message": "This verification challenge was not confirmed as dispatched.",
                },
            )

        if expires_at <= now_utc:
            conn.execute(
                """
                UPDATE app.citizen_contact_verifications
                SET status = 'EXPIRED', updated_at = now()
                WHERE id = %s;
                """,
                (ch_id,),
            )
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail={
                    "code": "OTP_EXPIRED",
                    "message": "This verification code has expired. Please request a new code.",
                },
            )

        if int(attempts) >= int(max_attempts):
            conn.execute(
                """
                UPDATE app.citizen_contact_verifications
                SET status = 'LOCKED', updated_at = now()
                WHERE id = %s;
                """,
                (ch_id,),
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "OTP_ATTEMPTS_EXCEEDED",
                    "message": "Maximum attempts reached. Please request a new verification code.",
                },
            )

        conflict = conn.execute(
            """
            SELECT id FROM app.user_profiles
            WHERE verified_phone_e164 = %s AND id <> %s;
            """,
            (target_norm, citizen.user_id),
        ).fetchone()
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "PHONE_ALREADY_VERIFIED_BY_ANOTHER_ACCOUNT",
                    "message": "This mobile number is already verified on another account.",
                },
            )

        try:
            approved = _check_provider_otp(
                normalized_phone=str(target_norm),
                code=cleaned_code,
                provider_name=str(provider_name or settings.phone_otp_provider),
                settings=settings,
            )
        except HTTPException as exc:
            det = exc.detail if isinstance(exc.detail, dict) else {}
            if det.get("code") == "OTP_EXPIRED":
                conn.execute(
                    "UPDATE app.citizen_contact_verifications SET status = 'EXPIRED', updated_at = now() WHERE id = %s;",
                    (ch_id,),
                )
            elif det.get("code") == "OTP_ATTEMPTS_EXCEEDED":
                conn.execute(
                    "UPDATE app.citizen_contact_verifications SET status = 'LOCKED', updated_at = now() WHERE id = %s;",
                    (ch_id,),
                )
            raise
        if not approved:
            next_attempts = int(attempts) + 1
            next_status = "LOCKED" if next_attempts >= int(max_attempts) else "PENDING"
            conn.execute(
                """
                UPDATE app.citizen_contact_verifications
                SET attempts = %s, status = %s, updated_at = now()
                WHERE id = %s;
                """,
                (next_attempts, next_status, ch_id),
            )
            remaining = max(0, int(max_attempts) - next_attempts)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "OTP_INVALID",
                    "message": (
                        "Incorrect verification code."
                        if remaining > 0
                        else "Maximum attempts reached. Request a new code."
                    ),
                    "attempts_remaining": remaining,
                },
            )

        try:
            conn.execute(
                """
                UPDATE app.user_profiles
                SET contact_phone = %s,
                    verified_phone_e164 = %s,
                    phone_verified = true,
                    phone_verified_at = now(),
                    updated_at = now()
                WHERE id = %s;
                """,
                (target_norm, target_norm, citizen.user_id),
            )
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "PHONE_ALREADY_VERIFIED_BY_ANOTHER_ACCOUNT",
                    "message": "This mobile number is already verified on another account.",
                },
            ) from exc

        conn.execute(
            """
            UPDATE app.citizen_contact_verifications
            SET status = 'VERIFIED', verified_at = now(), updated_at = now()
            WHERE id = %s;
            """,
            (ch_id,),
        )

        # Intentionally decoupled: SMS OTP verification updates ONLY app.user_profiles phone
        # verification fields. It NEVER modifies email verification status or WhatsApp
        # phone/opt-in/consent preferences.

    return ContactVerificationChallengeResponse(
        challenge_id=ch_id,
        channel=channel,
        target_masked=mask_contact_value(channel, str(target_norm)),
        status="VERIFIED",
        expires_at=expires_at,
        resend_available_at=resend_at,
        attempts_remaining=max(0, int(max_attempts) - int(attempts)),
        message="Mobile number verified successfully.",
    )
