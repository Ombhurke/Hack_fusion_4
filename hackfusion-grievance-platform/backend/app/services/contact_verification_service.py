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

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PROVIDER_TIMEOUT_SECONDS = 10.0


def normalize_email_address(value: str) -> str:
    cleaned = value.strip().lower()
    if not _EMAIL_RE.match(cleaned) or len(cleaned) > 180:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please provide a valid email address.",
        )
    return cleaned


def normalize_e164_phone(raw_phone: str) -> str:
    try:
        normalized = normalize_contact_phone(raw_phone)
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
) -> str | None:
    """Send a real OTP via the configured provider. Returns provider verification ref."""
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
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "OTP_PROVIDER_UNREACHABLE",
                    "message": "Could not reach the SMS verification service. Please try again.",
                },
            ) from exc
        if resp.status_code not in {200, 201}:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "OTP_DISPATCH_FAILED",
                    "message": (
                        "SMS verification service rejected the OTP request. "
                        "Please verify your mobile number and try again."
                    ),
                },
            )
        body = resp.json()
        return str(body.get("sid") or "") or None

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
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "OTP_PROVIDER_UNREACHABLE",
                    "message": "Could not reach Supabase Auth SMS service. Please try again.",
                },
            ) from exc
        if resp.status_code not in {200, 201}:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "OTP_DISPATCH_FAILED",
                    "message": (
                        "Supabase Auth SMS OTP dispatch is unavailable or rejected the request."
                    ),
                },
            )
        return "supabase_auth_sms"

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "code": "OTP_PROVIDER_UNAVAILABLE",
            "message": "No live SMS OTP provider is active.",
            "assistance_path": "/help",
        },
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
            return False
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "OTP_CHECK_FAILED",
                    "message": "SMS verification service failed to check the code.",
                },
            )
        body = resp.json()
        return body.get("status") == "approved" and bool(body.get("valid", True))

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


def request_contact_verification(
    citizen: AuthenticatedCitizen,
    payload: RequestContactVerificationPayload,
    settings: Settings,
) -> ContactVerificationChallengeResponse:
    """Validate target contact, enforce rate limits/cooldown, and dispatch real OTP."""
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
    now_utc = datetime.now(UTC)
    cooldown_td = timedelta(seconds=max(30, int(settings.phone_otp_resend_cooldown_seconds)))
    ttl_td = timedelta(seconds=max(60, int(settings.phone_otp_ttl_seconds)))
    max_attempts = max(3, min(10, int(settings.phone_otp_max_attempts)))
    hourly_limit = max(1, min(20, int(settings.phone_otp_hourly_limit)))

    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        try:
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
                WHERE user_id = %s AND channel = 'phone' AND status = 'PENDING'
                ORDER BY created_at DESC
                LIMIT 1;
                """,
                (citizen.user_id,),
            ).fetchone()
            if active_row is not None and active_row[1] and active_row[1] > now_utc:
                wait_seconds = int((active_row[1] - now_utc).total_seconds()) + 1
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail={
                        "code": "OTP_RESEND_COOLDOWN",
                        "message": f"Please wait {wait_seconds}s before requesting another code.",
                        "retry_after_seconds": wait_seconds,
                    },
                )

            provider_ref = _dispatch_provider_otp(
                normalized_phone=normalized_phone,
                settings=settings,
            )

            conn.execute(
                """
                UPDATE app.citizen_contact_verifications
                SET status = 'CANCELLED', updated_at = now()
                WHERE user_id = %s AND channel = 'phone' AND status = 'PENDING';
                """,
                (citizen.user_id,),
            )

            challenge_id = uuid.uuid4()
            expires_at = now_utc + ttl_td
            resend_at = now_utc + cooldown_td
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
                    provider_ref,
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
    """Confirm an active phone OTP challenge strictly via the configured real provider."""
    now_utc = datetime.now(UTC)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        try:
            row = conn.execute(
                """
                SELECT id, user_id, channel, target_value_normalized, provider_name,
                       status, attempts, max_attempts, expires_at, resend_available_at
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
                detail="Verification challenge not found.",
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
        ) = row

        if ch_status != "PENDING":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": f"CHALLENGE_{ch_status}",
                    "message": f"This verification challenge is already {ch_status.lower()}.",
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

        approved = _check_provider_otp(
            normalized_phone=str(target_norm),
            code=payload.code,
            provider_name=str(provider_name or settings.phone_otp_provider),
            settings=settings,
        )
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

        # Propagate server-verified OTP phone ownership to WhatsApp preferences
        # (never self-certified by client; savepoint-isolated if WhatsApp table absent).
        try:
            from app.features.whatsapp.repository import sync_verified_phone_from_otp

            with conn.transaction():
                sync_verified_phone_from_otp(
                    conn,
                    user_id=str(citizen.user_id),
                    verified_phone_e164=str(target_norm),
                )
        except Exception:
            pass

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
