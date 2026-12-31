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


ActionTokenPurpose = Literal[
    "contractor_upload",
    "contractor_portal",
    "citizen_receipt",
    "citizen_track",
    "followup",
]

_INVISIBLE_TOKEN_CHARS = "\u200b\u200c\u200d\ufeff\u00a0"
_TRAILING_LINK_PUNCT = ".,;)|]>\"'"


def sanitize_action_token(raw_token: str | None) -> str:
    """Trim whitespace, invisible unicode chars, and trailing linkifier punctuation."""
    if not raw_token:
        return ""
    cleaned = str(raw_token).strip()
    for ch in _INVISIBLE_TOKEN_CHARS:
        cleaned = cleaned.replace(ch, "")
    cleaned = cleaned.strip().rstrip(_TRAILING_LINK_PUNCT)
    return cleaned


@dataclass(frozen=True)
class BeforeAfterProximityResult:
    status: Literal[
        "MATCHED",
        "OUTSIDE_RANGE",
        "MISSING_BEFORE_PHOTO",
        "MISSING_AFTER_PHOTO",
        "MISSING_BEFORE_GPS",
        "MISSING_AFTER_GPS",
        "MISSING_BOTH_GPS",
    ]
    distance_meters: float | None
    max_radius_meters: float
    flag_for_review: bool
    before_evidence_id: str | None
    before_filename: str | None
    before_latitude: float | None
    before_longitude: float | None
    before_source: str | None
    after_evidence_id: str | None
    after_filename: str | None
    after_latitude: float | None
    after_longitude: float | None
    after_source: str | None
    summary: str


def evaluate_before_after_proximity(
    *,
    before_lat: float | None,
    before_lon: float | None,
    before_source: str | None = None,
    before_evidence_id: str | None = None,
    before_filename: str | None = None,
    after_lat: float | None,
    after_lon: float | None,
    after_source: str | None = None,
    after_evidence_id: str | None = None,
    after_filename: str | None = None,
    has_before_photo: bool = True,
    has_after_photo: bool = True,
    max_radius_meters: float = DEFAULT_GPS_RADIUS_METERS,
) -> BeforeAfterProximityResult:
    """Compare BEFORE and AFTER photo coordinates to verify both came from the same range."""
    radius = float(max_radius_meters)
    b_ok = before_lat is not None and before_lon is not None
    a_ok = after_lat is not None and after_lon is not None

    if not has_before_photo:
        status_val: Any = "MISSING_BEFORE_PHOTO"
        summary = "Upload a BEFORE photograph to measure distance against the AFTER photograph."
        return BeforeAfterProximityResult(
            status=status_val,
            distance_meters=None,
            max_radius_meters=radius,
            flag_for_review=True,
            before_evidence_id=None,
            before_filename=None,
            before_latitude=None,
            before_longitude=None,
            before_source=None,
            after_evidence_id=after_evidence_id,
            after_filename=after_filename,
            after_latitude=after_lat,
            after_longitude=after_lon,
            after_source=after_source,
            summary=summary,
        )
    if not has_after_photo:
        status_val = "MISSING_AFTER_PHOTO"
        summary = "Upload an AFTER photograph to measure distance from the BEFORE photograph."
        return BeforeAfterProximityResult(
            status=status_val,
            distance_meters=None,
            max_radius_meters=radius,
            flag_for_review=True,
            before_evidence_id=before_evidence_id,
            before_filename=before_filename,
            before_latitude=before_lat,
            before_longitude=before_lon,
            before_source=before_source,
            after_evidence_id=None,
            after_filename=None,
            after_latitude=None,
            after_longitude=None,
            after_source=None,
            summary=summary,
        )
    if not b_ok and not a_ok:
        return BeforeAfterProximityResult(
            status="MISSING_BOTH_GPS",
            distance_meters=None,
            max_radius_meters=radius,
            flag_for_review=True,
            before_evidence_id=before_evidence_id,
            before_filename=before_filename,
            before_latitude=None,
            before_longitude=None,
            before_source=before_source,
            after_evidence_id=after_evidence_id,
            after_filename=after_filename,
            after_latitude=None,
            after_longitude=None,
            after_source=after_source,
            summary="Both BEFORE and AFTER photographs are missing GPS coordinates.",
        )
    if not b_ok:
        return BeforeAfterProximityResult(
            status="MISSING_BEFORE_GPS",
            distance_meters=None,
            max_radius_meters=radius,
            flag_for_review=True,
            before_evidence_id=before_evidence_id,
            before_filename=before_filename,
            before_latitude=None,
            before_longitude=None,
            before_source=before_source,
            after_evidence_id=after_evidence_id,
            after_filename=after_filename,
            after_latitude=after_lat,
            after_longitude=after_lon,
            after_source=after_source,
            summary="BEFORE photograph is missing GPS coordinates; distance cannot be verified.",
        )
    if not a_ok:
        return BeforeAfterProximityResult(
            status="MISSING_AFTER_GPS",
            distance_meters=None,
            max_radius_meters=radius,
            flag_for_review=True,
            before_evidence_id=before_evidence_id,
            before_filename=before_filename,
            before_latitude=before_lat,
            before_longitude=before_lon,
            before_source=before_source,
            after_evidence_id=after_evidence_id,
            after_filename=after_filename,
            after_latitude=None,
            after_longitude=None,
            after_source=after_source,
            summary="AFTER photograph is missing GPS coordinates; distance cannot be verified.",
        )

    assert before_lat is not None and before_lon is not None
    assert after_lat is not None and after_lon is not None
    dist = haversine_distance_meters(
        float(before_lat),
        float(before_lon),
        float(after_lat),
        float(after_lon),
    )
    matched = dist <= radius
    summary = (
        f"BEFORE and AFTER photos were taken {dist:.1f} m apart (within {radius:.0f} m range)."
        if matched
        else f"BEFORE and AFTER photos were taken {dist:.1f} m apart (exceeds {radius:.0f} m range)."
    )
    return BeforeAfterProximityResult(
        status="MATCHED" if matched else "OUTSIDE_RANGE",
        distance_meters=dist,
        max_radius_meters=radius,
        flag_for_review=not matched,
        before_evidence_id=before_evidence_id,
        before_filename=before_filename,
        before_latitude=round(float(before_lat), 6),
        before_longitude=round(float(before_lon), 6),
        before_source=before_source,
        after_evidence_id=after_evidence_id,
        after_filename=after_filename,
        after_latitude=round(float(after_lat), 6),
        after_longitude=round(float(after_lon), 6),
        after_source=after_source,
        summary=summary,
    )


def select_latest_before_after_comparison(
    evidence_items: list[Any],
    *,
    max_radius_meters: float = DEFAULT_GPS_RADIUS_METERS,
) -> BeforeAfterProximityResult | None:
    """Build pairwise comparison from latest non-rejected BEFORE and AFTER evidence items."""
    if not evidence_items:
        return None
    active = [
        ev
        for ev in evidence_items
        if str(getattr(ev, "verification_status", "") or "").upper() != "REJECTED"
    ]
    if not active:
        return None
    # Sort newest first if submitted_at is present.
    active_sorted = sorted(
        active,
        key=lambda ev: getattr(ev, "submitted_at", None) or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )
    latest_before = next(
        (ev for ev in active_sorted if str(getattr(ev, "evidence_role", "AFTER")).upper() == "BEFORE"),
        None,
    )
    latest_after = next(
        (ev for ev in active_sorted if str(getattr(ev, "evidence_role", "AFTER")).upper() == "AFTER"),
        None,
    )
    return evaluate_before_after_proximity(
        before_lat=getattr(latest_before, "gps_latitude", None) if latest_before else None,
        before_lon=getattr(latest_before, "gps_longitude", None) if latest_before else None,
        before_source=getattr(latest_before, "gps_source", None) if latest_before else None,
        before_evidence_id=str(getattr(latest_before, "id", "")) if latest_before else None,
        before_filename=getattr(latest_before, "original_filename", None) if latest_before else None,
        after_lat=getattr(latest_after, "gps_latitude", None) if latest_after else None,
        after_lon=getattr(latest_after, "gps_longitude", None) if latest_after else None,
        after_source=getattr(latest_after, "gps_source", None) if latest_after else None,
        after_evidence_id=str(getattr(latest_after, "id", "")) if latest_after else None,
        after_filename=getattr(latest_after, "original_filename", None) if latest_after else None,
        has_before_photo=latest_before is not None,
        has_after_photo=latest_after is not None,
        max_radius_meters=max_radius_meters,
    )


def build_signed_action_token(
    *,
    secret: str,
    purpose: ActionTokenPurpose,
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
    expected_purpose: ActionTokenPurpose,
    expected_target_id: str,
    expected_epoch: int | None = None,
    now_ts: int | None = None,
) -> tuple[bool, str]:
    """Verify signature, expiry, purpose, target ID and epoch using constant-time compare."""
    cleaned_token = sanitize_action_token(token)
    if not secret or not cleaned_token or "." not in cleaned_token:
        return False, "INVALID_TOKEN_FORMAT"
    body, _, sig = cleaned_token.partition(".")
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
    token_target = str(payload.get("t") or "")
    expected_target = str(expected_target_id)
    if expected_purpose in {"contractor_portal", "contractor_upload"}:
        target_matches = token_target.lower() == expected_target.lower()
    else:
        target_matches = token_target == expected_target
    if not target_matches:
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
