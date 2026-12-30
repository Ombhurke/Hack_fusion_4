"""Hardened inbound WhatsApp phone-ownership verification challenge service.

Uses ONE consistent, deadlock-free transaction & advisory-lock strategy across
challenge issuance, phone change/clear, revocation, and webhook consumption:
  Lock order (everywhere):
    1. Per-user lock(s) sorted ascending: `loksuno:wa-verify-user:<user_id>`
    2. Per-phone lock: `loksuno:wa-verify-phone:<e164>`

Security invariants:
  - Challenge codes (`LS-WA-XXXXXXXXXX`) are stored strictly as per-row salted
    SHA-256 digests — NEVER plaintext in DB rows, webhook payloads, logs, or traces.
  - `redact_verification_codes()` strips any code before webhook event persistence.
  - Consumption requires the challenge's exact E.164 to STILL equal the account's
    current `app.citizen_notification_preferences.whatsapp_e164`, and updates
    `whatsapp_verified = true` via guarded `UPDATE ... WHERE user_id = ... AND whatsapp_e164 = ...`
    (NEVER overwrites a newly changed phone and NEVER touches `whatsapp_opt_in`).
  - Changing or clearing `whatsapp_e164` atomically resets `whatsapp_verified = false`,
    resets `whatsapp_opt_in = false` (consent never carries to another number), and
    revokes any pending challenges in the SAME transaction.
  - Shared-number pending challenges resolve ONLY by unique per-user salted hash match;
    multiple matches fail closed and typos on shared numbers never lock out other accounts.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from app.features.whatsapp.schemas import normalize_e164

CHALLENGE_TTL_SECONDS = 600  # 10 minutes
CHALLENGE_COOLDOWN_SECONDS = 60
CHALLENGE_MAX_PER_HOUR = 5
MAX_FAILED_ATTEMPTS = 5

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_PREFIX = "LS-WA-"
_CODE_RE = re.compile(r"\bLS-WA-([A-HJ-NP-Z2-9]{8,12})\b", re.IGNORECASE)
_REDACTED_CODE = "[REDACTED_VERIFICATION_CODE]"


def _as_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    return datetime.now(UTC)


def lock_user_then_phone(conn: Any, *, user_ids: list[str], phone_e164: str | None = None) -> None:
    """Acquire verification advisory locks in strict deadlock-free order (sorted users -> phone)."""
    for uid in sorted({str(u) for u in user_ids if u}):
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('loksuno:wa-verify-user:' || %s))", (uid,))
    if phone_e164:
        norm = normalize_e164(phone_e164) or str(phone_e164).strip()
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('loksuno:wa-verify-phone:' || %s))", (norm,))


def challenge_table_exists(conn: Any) -> bool:
    """Check honestly whether migration 20261228001200 has been applied."""
    row = conn.execute("SELECT to_regclass('app.whatsapp_verification_challenges')").fetchone()
    return bool(row and row[0])


def generate_challenge_code() -> str:
    """Generate a high-entropy, easy-to-send verification code (`LS-WA-XXXXXXXXXX`)."""
    suffix = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
    return f"{_CODE_PREFIX}{suffix}"


def extract_verification_code(body_text: str | None) -> str | None:
    """Extract canonical `LS-WA-...` challenge token from an inbound WhatsApp message."""
    if not body_text:
        return None
    match = _CODE_RE.search(body_text.strip())
    if not match:
        return None
    return f"{_CODE_PREFIX}{match.group(1).upper()}"


def redact_verification_codes(body_text: str | None) -> str:
    """Scrub plaintext verification codes before persisting webhook payloads or logs."""
    if not body_text:
        return ""
    return _CODE_RE.sub(_REDACTED_CODE, body_text)


def hash_verification_challenge(
    *,
    user_id: str,
    whatsapp_e164: str,
    salt: str,
    code: str,
) -> str:
    """Compute domain-separated salted SHA-256 hash binding user, phone, salt, and code."""
    material = f"loksuno:wa-verify:v1:{user_id}:{whatsapp_e164}:{salt}:{code.strip().upper()}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def revoke_pending_challenges_for_user_in_tx(conn: Any, *, user_id: str) -> int:
    """Revoke any open verification challenges for `user_id` (caller holds user lock)."""
    rows = conn.execute(
        """
        UPDATE app.whatsapp_verification_challenges
        SET status = 'REVOKED'
        WHERE user_id = %s::uuid
          AND status = 'PENDING'
        RETURNING id::text
        """,
        (str(user_id),),
    ).fetchall()
    return len(rows)


def update_preferences_with_revocation_in_tx(
    conn: Any,
    *,
    user_id: str,
    whatsapp_e164: str | None,
    whatsapp_opt_in: bool,
    preferred_language: str,
    milestone_events_enabled: bool,
    verification_requests_enabled: bool,
) -> tuple[Any, bool]:
    """Atomically update preferences, reset verification+consent on phone change, and revoke challenges.

    Returns `(returning_row, phone_changed)`. NEVER swallows revocation errors — if the
    challenge table exists and revocation fails, the entire transaction rolls back.
    """
    normalized = normalize_e164(whatsapp_e164) if whatsapp_e164 else None
    lock_user_then_phone(conn, user_ids=[str(user_id)], phone_e164=normalized)

    prior = conn.execute(
        """
        SELECT whatsapp_e164
        FROM app.citizen_notification_preferences
        WHERE user_id = %s::uuid
        FOR UPDATE
        """,
        (str(user_id),),
    ).fetchone()
    prior_e164 = str(prior[0]) if (prior and prior[0]) else None
    phone_changed = prior_e164 != normalized

    # Never carry opt-in consent from an old number onto a new or cleared number.
    effective_opt_in = False if phone_changed else bool(whatsapp_opt_in)

    row = conn.execute(
        """
        INSERT INTO app.citizen_notification_preferences (
            user_id, whatsapp_e164, whatsapp_verified, whatsapp_opt_in,
            whatsapp_opted_out_at, preferred_language,
            milestone_events_enabled, verification_requests_enabled, updated_at
        )
        VALUES (
            %s::uuid, %s, false, %s,
            CASE WHEN %s = false THEN now() ELSE NULL END,
            %s, %s, %s, now()
        )
        ON CONFLICT (user_id) DO UPDATE SET
            whatsapp_e164 = EXCLUDED.whatsapp_e164,
            whatsapp_verified = CASE
                WHEN app.citizen_notification_preferences.whatsapp_e164 IS DISTINCT FROM EXCLUDED.whatsapp_e164
                THEN false
                ELSE app.citizen_notification_preferences.whatsapp_verified
            END,
            whatsapp_opt_in = CASE
                WHEN app.citizen_notification_preferences.whatsapp_e164 IS DISTINCT FROM EXCLUDED.whatsapp_e164
                THEN false
                ELSE EXCLUDED.whatsapp_opt_in
            END,
            whatsapp_opted_out_at = CASE
                WHEN app.citizen_notification_preferences.whatsapp_e164 IS DISTINCT FROM EXCLUDED.whatsapp_e164
                     OR EXCLUDED.whatsapp_opt_in = false
                THEN now()
                ELSE NULL
            END,
            preferred_language = EXCLUDED.preferred_language,
            milestone_events_enabled = EXCLUDED.milestone_events_enabled,
            verification_requests_enabled = EXCLUDED.verification_requests_enabled,
            updated_at = now()
        RETURNING whatsapp_e164, whatsapp_verified, whatsapp_opt_in,
                  whatsapp_opted_out_at, preferred_language,
                  milestone_events_enabled, verification_requests_enabled
        """,
        (
            str(user_id),
            normalized,
            effective_opt_in,
            effective_opt_in,
            preferred_language,
            milestone_events_enabled,
            verification_requests_enabled,
        ),
    ).fetchone()

    if phone_changed and challenge_table_exists(conn):
        revoke_pending_challenges_for_user_in_tx(conn, user_id=str(user_id))

    return (row, phone_changed)


def get_phone_verification_status_in_tx(
    conn: Any,
    *,
    user_id: str,
    business_display_number: str | None = None,
) -> dict[str, Any]:
    """Return honest verification status & availability (`verified|pending|expired|unverified|unavailable`)."""
    display_num = normalize_e164(business_display_number) if business_display_number else None
    pref = conn.execute(
        """
        SELECT whatsapp_e164, whatsapp_verified
        FROM app.citizen_notification_preferences
        WHERE user_id = %s::uuid
        LIMIT 1
        """,
        (str(user_id),),
    ).fetchone()
    pref_e164 = str(pref[0]) if (pref and pref[0]) else None
    pref_verified = bool(pref[1]) if pref else False

    has_table = challenge_table_exists(conn)
    if not has_table:
        return {
            "status": "verified" if (pref_verified and pref_e164) else "unavailable",
            "verification_available": False,
            "unavailable_reason": "WhatsApp verification requires migration 20261228001200 to be applied.",
            "whatsapp_e164": pref_e164,
            "expires_at": None,
            "verified_at": None,
            "business_number": display_num,
        }

    now_utc = datetime.now(UTC)
    conn.execute(
        """
        UPDATE app.whatsapp_verification_challenges
        SET status = 'EXPIRED'
        WHERE user_id = %s::uuid
          AND status = 'PENDING'
          AND expires_at <= %s
        """,
        (str(user_id), now_utc),
    )

    ch = conn.execute(
        """
        SELECT whatsapp_e164, status, expires_at, consumed_at
        FROM app.whatsapp_verification_challenges
        WHERE user_id = %s::uuid
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (str(user_id),),
    ).fetchone()

    available = bool(has_table and display_num)
    unavailable_reason = (
        None
        if available
        else "WhatsApp business display number (META_WHATSAPP_DISPLAY_NUMBER) is not configured yet."
    )

    if pref_verified and pref_e164:
        return {
            "status": "verified",
            "verification_available": available,
            "unavailable_reason": unavailable_reason,
            "whatsapp_e164": pref_e164,
            "expires_at": None,
            "verified_at": ch[3] if (ch and ch[1] == "CONSUMED" and ch[0] == pref_e164) else None,
            "business_number": display_num,
        }
    if not available:
        return {
            "status": "unavailable",
            "verification_available": False,
            "unavailable_reason": unavailable_reason,
            "whatsapp_e164": pref_e164,
            "expires_at": None,
            "verified_at": None,
            "business_number": None,
        }
    if ch is not None:
        ch_e164, ch_status, ch_exp, _ch_cons = str(ch[0]), str(ch[1]), _as_utc(ch[2]), ch[3]
        if ch_status == "PENDING" and ch_exp > now_utc and (pref_e164 is not None and ch_e164 == pref_e164):
            return {
                "status": "pending",
                "verification_available": True,
                "unavailable_reason": None,
                "whatsapp_e164": ch_e164,
                "expires_at": ch_exp,
                "verified_at": None,
                "business_number": display_num,
            }
        if ch_status == "EXPIRED" and (pref_e164 is not None and ch_e164 == pref_e164):
            return {
                "status": "expired",
                "verification_available": True,
                "unavailable_reason": None,
                "whatsapp_e164": ch_e164,
                "expires_at": ch_exp,
                "verified_at": None,
                "business_number": display_num,
            }
    return {
        "status": "unverified",
        "verification_available": True,
        "unavailable_reason": None,
        "whatsapp_e164": pref_e164,
        "expires_at": None,
        "verified_at": None,
        "business_number": display_num,
    }


def create_phone_verification_challenge_in_tx(
    conn: Any,
    *,
    user_id: str,
    whatsapp_e164: str,
    business_display_number: str | None = None,
) -> dict[str, Any]:
    """Create a rate-limited, short-lived, single-use challenge bound to user + exact E.164."""
    normalized = normalize_e164(whatsapp_e164)
    if normalized is None:
        raise ValueError("Phone number must be valid E.164 format (e.g. +919876543210).")

    display_num = normalize_e164(business_display_number) if business_display_number else None
    if not display_num:
        raise RuntimeError("BUSINESS_NUMBER_UNCONFIGURED")
    if not challenge_table_exists(conn):
        raise RuntimeError("MIGRATION_PENDING")

    now_utc = datetime.now(UTC)
    lock_user_then_phone(conn, user_ids=[str(user_id)], phone_e164=normalized)

    pref = conn.execute(
        """
        SELECT whatsapp_e164, whatsapp_verified
        FROM app.citizen_notification_preferences
        WHERE user_id = %s::uuid
        FOR UPDATE
        """,
        (str(user_id),),
    ).fetchone()
    if pref and pref[0] == normalized and bool(pref[1]):
        return {
            "status": "verified",
            "verification_available": True,
            "unavailable_reason": None,
            "whatsapp_e164": normalized,
            "verification_code": None,
            "expires_at": None,
            "business_number": display_num,
            "already_verified": True,
        }

    rl_row = conn.execute(
        """
        SELECT
            MAX(created_at),
            COUNT(*) FILTER (WHERE created_at >= %s)
        FROM app.whatsapp_verification_challenges
        WHERE user_id = %s::uuid
        """,
        (now_utc - timedelta(hours=1), str(user_id)),
    ).fetchone()
    last_created = _as_utc(rl_row[0]) if (rl_row and rl_row[0] is not None) else None
    recent_count = int(rl_row[1] or 0) if rl_row else 0

    if last_created is not None:
        elapsed = (now_utc - last_created).total_seconds()
        if elapsed < CHALLENGE_COOLDOWN_SECONDS:
            retry_after = max(1, int(CHALLENGE_COOLDOWN_SECONDS - elapsed))
            raise RuntimeError(f"RATE_LIMITED:{retry_after}")
    if recent_count >= CHALLENGE_MAX_PER_HOUR:
        raise RuntimeError("HOURLY_LIMIT_REACHED")

    conn.execute(
        """
        UPDATE app.whatsapp_verification_challenges
        SET status = CASE WHEN expires_at <= %s THEN 'EXPIRED' ELSE 'REVOKED' END
        WHERE user_id = %s::uuid
          AND status = 'PENDING'
        """,
        (now_utc, str(user_id)),
    )

    code = generate_challenge_code()
    salt = secrets.token_hex(16)
    digest = hash_verification_challenge(
        user_id=str(user_id),
        whatsapp_e164=normalized,
        salt=salt,
        code=code,
    )
    expires_at = now_utc + timedelta(seconds=CHALLENGE_TTL_SECONDS)

    conn.execute(
        """
        INSERT INTO app.whatsapp_verification_challenges (
            user_id, whatsapp_e164, challenge_salt, challenge_hash, status, expires_at
        ) VALUES (
            %s::uuid, %s, %s, %s, 'PENDING', %s
        )
        """,
        (str(user_id), normalized, salt, digest, expires_at),
    )

    # Update phone preference cleanly; reset BOTH verified and opt-in if phone changed.
    conn.execute(
        """
        INSERT INTO app.citizen_notification_preferences (
            user_id, whatsapp_e164, whatsapp_verified, whatsapp_opt_in,
            whatsapp_opted_out_at, updated_at
        ) VALUES (
            %s::uuid, %s, false, false, now(), now()
        )
        ON CONFLICT (user_id) DO UPDATE SET
            whatsapp_e164 = EXCLUDED.whatsapp_e164,
            whatsapp_verified = CASE
                WHEN app.citizen_notification_preferences.whatsapp_e164 IS DISTINCT FROM EXCLUDED.whatsapp_e164
                THEN false
                ELSE app.citizen_notification_preferences.whatsapp_verified
            END,
            whatsapp_opt_in = CASE
                WHEN app.citizen_notification_preferences.whatsapp_e164 IS DISTINCT FROM EXCLUDED.whatsapp_e164
                THEN false
                ELSE app.citizen_notification_preferences.whatsapp_opt_in
            END,
            whatsapp_opted_out_at = CASE
                WHEN app.citizen_notification_preferences.whatsapp_e164 IS DISTINCT FROM EXCLUDED.whatsapp_e164
                THEN now()
                ELSE app.citizen_notification_preferences.whatsapp_opted_out_at
            END,
            updated_at = now()
        """,
        (str(user_id), normalized),
    )

    return {
        "status": "pending",
        "verification_available": True,
        "unavailable_reason": None,
        "whatsapp_e164": normalized,
        "verification_code": code,
        "expires_at": expires_at,
        "business_number": display_num,
        "already_verified": False,
    }


def consume_phone_verification_challenge_in_tx(
    conn: Any,
    *,
    sender_e164: str,
    body_text: str | None,
    message_sid: str,
) -> dict[str, Any] | None:
    """Atomically verify & consume a challenge ONLY from the exact matching signed sender.

    Enforces:
      - Deadlock-free sorted user locks -> phone lock.
      - Exact match against BOTH `challenge.whatsapp_e164` AND current
        `app.citizen_notification_preferences.whatsapp_e164` (never overwrites a changed phone).
      - Never modifies `whatsapp_opt_in`.
      - Shared-number safety: fails closed if >1 hash matches; never locks out another user's
        challenge on a typo when multiple pending challenges share one sender number.
      - Returns `None` if body has no `LS-WA-...` code.
    """
    code = extract_verification_code(body_text)
    if code is None:
        return None

    normalized_sender = normalize_e164(sender_e164)
    if normalized_sender is None:
        return {"matched": False, "outcome": "verification_challenge_invalid_or_expired"}

    now_utc = datetime.now(UTC)

    # 1. Discover candidate user_ids for this sender so we can lock users BEFORE phone.
    cand_rows = conn.execute(
        """
        SELECT DISTINCT user_id::text
        FROM app.whatsapp_verification_challenges
        WHERE whatsapp_e164 = %s
          AND status = 'PENDING'
          AND expires_at > %s
        ORDER BY 1 ASC
        LIMIT 10
        """,
        (normalized_sender, now_utc),
    ).fetchall()
    cand_uids = [str(r[0]) for r in cand_rows]

    # Acquire locks in canonical order: sorted user IDs -> phone.
    lock_user_then_phone(conn, user_ids=cand_uids, phone_e164=normalized_sender)

    # 2. Re-read strictly under locks, requiring current preference phone to STILL match!
    rows = conn.execute(
        """
        SELECT c.id::text, c.user_id::text, c.whatsapp_e164, c.challenge_salt,
               c.challenge_hash, c.failed_attempts
        FROM app.whatsapp_verification_challenges c
        JOIN app.citizen_notification_preferences p
          ON p.user_id = c.user_id
        WHERE c.whatsapp_e164 = %s
          AND c.status = 'PENDING'
          AND c.expires_at > %s
          AND p.whatsapp_e164 = c.whatsapp_e164
        ORDER BY c.created_at DESC
        FOR UPDATE OF c, p
        """,
        (normalized_sender, now_utc),
    ).fetchall()

    matched_rows: list[tuple[str, str, str]] = []
    for row_id, row_uid, row_e164, row_salt, row_hash, _fails in rows:
        expected = hash_verification_challenge(
            user_id=str(row_uid),
            whatsapp_e164=str(row_e164),
            salt=str(row_salt),
            code=code,
        )
        if hmac.compare_digest(expected, str(row_hash)):
            matched_rows.append((str(row_id), str(row_uid), str(row_e164)))

    if len(matched_rows) > 1:
        # Fail closed on ambiguous match across shared-number challenges.
        return {"matched": False, "outcome": "verification_challenge_ambiguous"}

    if len(matched_rows) == 0:
        # On a shared number (multiple active pending challenges), do NOT increment
        # failed_attempts on another account's legitimate challenge.
        if len(rows) == 1:
            row_id, _row_uid, _row_e164, _salt, _hash, fails = rows[0]
            next_fails = int(fails or 0) + 1
            next_status = "REVOKED" if next_fails >= MAX_FAILED_ATTEMPTS else "PENDING"
            conn.execute(
                """
                UPDATE app.whatsapp_verification_challenges
                SET failed_attempts = %s,
                    status = %s
                WHERE id = %s::uuid
                  AND status = 'PENDING'
                """,
                (next_fails, next_status, str(row_id)),
            )
        return {"matched": False, "outcome": "verification_challenge_invalid_or_expired"}

    target_ch_id, target_uid, target_e164 = matched_rows[0]

    # 3. Guarded preference update FIRST: NEVER overwrite a newly changed phone or carry consent.
    conn.execute("SELECT set_config('loksuno.trusted_otp_sync', '1', true)")
    upd_pref = conn.execute(
        """
        UPDATE app.citizen_notification_preferences
        SET whatsapp_verified = true,
            updated_at = now()
        WHERE user_id = %s::uuid
          AND whatsapp_e164 = %s
        RETURNING user_id::text
        """,
        (target_uid, target_e164),
    ).fetchone()
    if upd_pref is None:
        return {"matched": False, "outcome": "verification_challenge_invalid_or_expired"}

    # 4. Atomic single-use challenge consumption (bound to unique consumed_by_message_sid).
    consumed = conn.execute(
        """
        UPDATE app.whatsapp_verification_challenges
        SET status = 'CONSUMED',
            consumed_at = %s,
            consumed_by_message_sid = %s
        WHERE id = %s::uuid
          AND status = 'PENDING'
          AND expires_at > %s
          AND whatsapp_e164 = %s
        RETURNING user_id::text, whatsapp_e164
        """,
        (now_utc, message_sid, target_ch_id, now_utc, normalized_sender),
    ).fetchone()
    if consumed is None:
        raise RuntimeError("VERIFICATION_CONSUMPTION_RACE_CONFLICT")

    return {
        "matched": True,
        "outcome": "phone_verified",
        "user_id": target_uid,
        "whatsapp_e164": target_e164,
    }
