"""Safety & verification helpers for contractor camera proof, voice fallback & citizen receipts.

Design invariants:
- Pure, deterministic, offline-testable helpers reused by Group 3 / V4 workflows.
- Haversine GPS proximity flags mismatches for officer review (never auto-approves).
- Signed action tokens are HMAC-SHA256, short-lived, scope-bound, and timing-safe.
- IST calling hours gate paid outbound voice fallbacks (`09:00–20:00 IST`).
- Citizen receipt strictly separates explicit `YES / NO` resolution confirmation from
  optional `1–5` star rating; silence or rating alone NEVER closes a grievance.
"""

from __future__ import annotations

import base64
import hmac
import json
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")
_EARTH_RADIUS_M = 6_371_000.0
DEFAULT_GPS_RADIUS_METERS = 150.0


def build_google_maps_url(lat: float | None, lon: float | None) -> str | None:
    """Return a Google Maps pin URL for non-sensitive valid WGS-84 coordinates."""
    if lat is None or lon is None:
        return None
    try:
        flat, flon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= flat <= 90.0 and -180.0 <= flon <= 180.0):
        return None
    return f"https://www.google.com/maps?q={flat:.6f},{flon:.6f}"


@dataclass(frozen=True)
class GpsProximityResult:
    status: Literal["WITHIN_RADIUS", "OUTSIDE_RADIUS", "GPS_MISSING", "CASE_LOCATION_MISSING"]
    distance_meters: float | None
    radius_meters: float
    flag_for_review: bool


def haversine_distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS-84 coordinates in meters."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return round(_EARTH_RADIUS_M * c, 1)


def evaluate_gps_proximity(
    *,
    photo_lat: float | None,
    photo_lon: float | None,
    case_lat: float | None,
    case_lon: float | None,
    max_radius_meters: float = DEFAULT_GPS_RADIUS_METERS,
) -> GpsProximityResult:
    """Compare proof photo GPS against canonical grievance location; flag mismatches."""
    if photo_lat is None or photo_lon is None:
        return GpsProximityResult("GPS_MISSING", None, max_radius_meters, True)
    if case_lat is None or case_lon is None:
        return GpsProximityResult("CASE_LOCATION_MISSING", None, max_radius_meters, True)
    dist = haversine_distance_meters(float(photo_lat), float(photo_lon), float(case_lat), float(case_lon))
    if dist <= max_radius_meters:
        return GpsProximityResult("WITHIN_RADIUS", dist, max_radius_meters, False)
    return GpsProximityResult("OUTSIDE_RADIUS", dist, max_radius_meters, True)


@dataclass(frozen=True)
class BeforeAfterProximityResult:
    status: Literal["MATCHED", "OUTSIDE_RANGE", "GPS_MISSING"]
    distance_meters: float | None
    radius_meters: float


def evaluate_before_after_proximity(
    *,
    before_lat: float | None,
    before_lon: float | None,
    after_lat: float | None,
    after_lon: float | None,
    max_radius_meters: float = DEFAULT_GPS_RADIUS_METERS,
) -> BeforeAfterProximityResult:
    """Compare where the BEFORE and the AFTER photo were taken. Advisory only."""
    if before_lat is None or before_lon is None or after_lat is None or after_lon is None:
        return BeforeAfterProximityResult("GPS_MISSING", None, max_radius_meters)
    dist = haversine_distance_meters(
        float(before_lat), float(before_lon), float(after_lat), float(after_lon)
    )
    status: Literal["MATCHED", "OUTSIDE_RANGE"] = (
        "MATCHED" if dist <= max_radius_meters else "OUTSIDE_RANGE"
    )
    return BeforeAfterProximityResult(status, dist, max_radius_meters)


def is_within_ist_calling_hours(
    now_utc: datetime | None = None,
    *,
    start_hour: int = 9,
    end_hour: int = 20,
) -> bool:
    """Return True only during permitted daytime IST calling hours (default 09:00–20:00 IST)."""
    dt = now_utc or datetime.now(UTC)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    local = dt.astimezone(_IST)
    return start_hour <= local.hour < end_hour


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def build_signed_action_token(
    *,
    secret: str,
    purpose: Literal["contractor_upload", "citizen_receipt"],
    target_id: str,
    epoch: int = 1,
    ttl_seconds: int = 86_400 * 3,
    now_ts: int | None = None,
) -> str:
    """Issue a short-lived HMAC-SHA256 signed action token scoped to purpose, target & epoch."""
    if not secret or len(secret) < 16:
        raise ValueError("Signing secret must be at least 16 characters.")
    exp = int(time.time() if now_ts is None else now_ts) + max(60, int(ttl_seconds))
    payload = {"p": purpose, "t": str(target_id), "e": int(epoch), "x": exp}
    body = _b64u_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64u_encode(hmac.digest(secret.encode("utf-8"), body.encode("ascii"), "sha256"))
    return f"{body}.{sig}"


def verify_signed_action_token(
    *,
    secret: str,
    token: str,
    expected_purpose: Literal["contractor_upload", "citizen_receipt"],
    expected_target_id: str,
    expected_epoch: int | None = None,
    now_ts: int | None = None,
) -> tuple[bool, str]:
    """Verify signature, expiry, purpose, target ID and epoch using constant-time compare."""
    if not secret or not token or "." not in token:
        return False, "INVALID_TOKEN_FORMAT"
    body, _, sig = token.strip().partition(".")
    if not body or not sig:
        return False, "INVALID_TOKEN_FORMAT"
    expected_sig = _b64u_encode(hmac.digest(secret.encode("utf-8"), body.encode("ascii"), "sha256"))
    if not hmac.compare_digest(expected_sig.encode("ascii"), sig.encode("ascii")):
        return False, "INVALID_SIGNATURE"
    try:
        payload = json.loads(_b64u_decode(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False, "CORRUPTED_TOKEN"
    if not isinstance(payload, dict):
        return False, "CORRUPTED_TOKEN"
    if payload.get("p") != expected_purpose:
        return False, "TOKEN_PURPOSE_MISMATCH"
    if str(payload.get("t") or "") != str(expected_target_id):
        return False, "TOKEN_TARGET_MISMATCH"
    if expected_epoch is not None and int(payload.get("e") or 0) != int(expected_epoch):
        return False, "TOKEN_STALE_EPOCH"
    now = int(time.time() if now_ts is None else now_ts)
    if int(payload.get("x") or 0) < now:
        return False, "TOKEN_EXPIRED"
    return True, "OK"


@dataclass(frozen=True)
class CitizenReceiptFeedbackDecision:
    accepted: bool
    resolution_confirmed: bool | None
    rating: int | None
    can_close_case: bool
    trigger_escalation: bool
    next_action: Literal[
        "ELIGIBLE_TO_CLOSE",
        "OFFICER_REVIEW_REQUIRED",
        "ESCALATE_DISPUTE",
        "RECORDED_RATING_ONLY",
    ]
    reason_code: str


def evaluate_citizen_receipt_submission(
    *,
    is_resolved: Literal["yes", "no", "unsure", "none"],
    rating: int | None,
    requires_officer_final: bool = True,
    sensitive_or_protected: bool = False,
) -> CitizenReceiptFeedbackDecision:
    """Strictly separate explicit YES/NO resolution confirmation from 1–5 star rating.

    - Silence (`none`) or a star rating alone NEVER closes a grievance.
    - `no` triggers supervisor/senior V4 escalation without resetting case age.
    - `yes` enables closure ONLY when policy allows (never bypassing officer review on
      protected or physical-repair cases).
    """
    clean_rating = rating if (rating is not None and 1 <= int(rating) <= 5) else None
    ans = (is_resolved or "none").strip().lower()

    if ans == "none":
        return CitizenReceiptFeedbackDecision(
            accepted=True,
            resolution_confirmed=None,
            rating=clean_rating,
            can_close_case=False,
            trigger_escalation=False,
            next_action="RECORDED_RATING_ONLY" if clean_rating is not None else "OFFICER_REVIEW_REQUIRED",
            reason_code="RATING_DOES_NOT_CLOSE_CASE",
        )
    if ans == "no":
        return CitizenReceiptFeedbackDecision(
            accepted=True,
            resolution_confirmed=False,
            rating=clean_rating,
            can_close_case=False,
            trigger_escalation=True,
            next_action="ESCALATE_DISPUTE",
            reason_code="CITIZEN_REPORTED_NOT_RESOLVED",
        )
    if ans == "unsure":
        return CitizenReceiptFeedbackDecision(
            accepted=True,
            resolution_confirmed=None,
            rating=clean_rating,
            can_close_case=False,
            trigger_escalation=False,
            next_action="OFFICER_REVIEW_REQUIRED",
            reason_code="CITIZEN_UNSURE_NEEDS_REVIEW",
        )
    if sensitive_or_protected or requires_officer_final:
        return CitizenReceiptFeedbackDecision(
            accepted=True,
            resolution_confirmed=True,
            rating=clean_rating,
            can_close_case=False,
            trigger_escalation=False,
            next_action="OFFICER_REVIEW_REQUIRED",
            reason_code="CITIZEN_CONFIRMED_AWAITING_OFFICER_FINAL",
        )
    return CitizenReceiptFeedbackDecision(
        accepted=True,
        resolution_confirmed=True,
        rating=clean_rating,
        can_close_case=True,
        trigger_escalation=False,
        next_action="ELIGIBLE_TO_CLOSE",
        reason_code="CITIZEN_CONFIRMED_RESOLVED",
    )


def select_next_eligible_contractor_id(
    conn: Any,
    *,
    department_id: str,
    jurisdiction_id: str | None,
    exclude_contact_ids: list[str] | tuple[str, ...] = (),
) -> dict[str, Any] | None:
    """Pick the next verified, available contractor in scope from canonical `app.field_contacts`."""
    excl = [str(x) for x in exclude_contact_ids if x]
    row = conn.execute(
        """
        SELECT fc.id::text, fc.full_name, fc.email, fc.whatsapp_phone,
               (SELECT count(*)::int FROM app.field_work_tasks fwt
                WHERE fwt.contact_id = fc.id
                  AND fwt.workflow_state NOT IN ('COMPLETED','CANCELLED')) AS open_tasks
        FROM app.field_contacts fc
        WHERE fc.department_id = %s::uuid
          AND fc.is_active = true
          AND fc.verification_status = 'VERIFIED'
          AND fc.availability_status = 'AVAILABLE'
          AND (%s::uuid IS NULL OR fc.jurisdiction_id = %s::uuid OR fc.jurisdiction_id IS NULL)
          AND NOT (fc.id::text = ANY(%s::text[]))
          AND (
              SELECT count(*)::int FROM app.field_work_tasks fwt
              WHERE fwt.contact_id = fc.id
                AND fwt.workflow_state NOT IN ('COMPLETED','CANCELLED')
          ) < fc.max_concurrent_work_orders
        ORDER BY open_tasks ASC, fc.id ASC
        LIMIT 1
        """,
        (str(department_id), jurisdiction_id, jurisdiction_id, excl),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": str(row[0]),
        "full_name": str(row[1] or ""),
        "email": row[2],
        "whatsapp_phone": row[3],
        "open_tasks": int(row[4] or 0),
    }
