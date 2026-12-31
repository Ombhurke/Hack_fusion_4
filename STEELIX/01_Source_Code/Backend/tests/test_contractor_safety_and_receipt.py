"""Focused offline tests for contractor GPS check, IST calling hours, signed tokens & citizen receipt."""

from __future__ import annotations

from datetime import UTC, datetime

from app.features.contractor_automation.safety_helpers import (
    build_signed_action_token,
    evaluate_citizen_receipt_submission,
    evaluate_gps_proximity,
    haversine_distance_meters,
    is_within_ist_calling_hours,
    verify_signed_action_token,
)


def test_haversine_and_gps_proximity_flags() -> None:
    # ~111m apart (0.001 deg latitude)
    d = haversine_distance_meters(19.1530, 77.3100, 19.1540, 77.3100)
    assert 100 < d < 125

    ok = evaluate_gps_proximity(photo_lat=19.1530, photo_lon=77.3100, case_lat=19.1540, case_lon=77.3100)
    assert ok.status == "WITHIN_RADIUS" and ok.flag_for_review is False

    far = evaluate_gps_proximity(photo_lat=19.2000, photo_lon=77.3100, case_lat=19.1540, case_lon=77.3100)
    assert far.status == "OUTSIDE_RADIUS" and far.flag_for_review is True
    assert far.distance_meters is not None and far.distance_meters > 4000

    missing = evaluate_gps_proximity(photo_lat=None, photo_lon=None, case_lat=19.1540, case_lon=77.3100)
    assert missing.status == "GPS_MISSING" and missing.flag_for_review is True


def test_ist_calling_hours_gate() -> None:
    # 04:00 UTC = 09:30 IST (allowed)
    assert is_within_ist_calling_hours(datetime(2026, 12, 30, 4, 0, tzinfo=UTC)) is True
    # 02:00 UTC = 07:30 IST (blocked)
    assert is_within_ist_calling_hours(datetime(2026, 12, 30, 2, 0, tzinfo=UTC)) is False
    # 15:30 UTC = 21:00 IST (blocked)
    assert is_within_ist_calling_hours(datetime(2026, 12, 30, 15, 30, tzinfo=UTC)) is False


def test_signed_action_token_scopes_and_expiry() -> None:
    secret = "test_signing_secret_1234567890"
    tok = build_signed_action_token(
        secret=secret,
        purpose="citizen_receipt",
        target_id="LS-2026-2048C605",
        epoch=2,
        ttl_seconds=300,
        now_ts=1_700_000_000,
    )
    assert verify_signed_action_token(
        secret=secret, token=tok, expected_purpose="citizen_receipt",
        expected_target_id="LS-2026-2048C605", expected_epoch=2, now_ts=1_700_000_100,
    ) == (True, "OK")
    assert verify_signed_action_token(
        secret=secret, token=tok, expected_purpose="contractor_upload",
        expected_target_id="LS-2026-2048C605", expected_epoch=2, now_ts=1_700_000_100,
    ) == (False, "TOKEN_PURPOSE_MISMATCH")
    assert verify_signed_action_token(
        secret=secret, token=tok, expected_purpose="citizen_receipt",
        expected_target_id="LS-2026-OTHER", expected_epoch=2, now_ts=1_700_000_100,
    ) == (False, "TOKEN_TARGET_MISMATCH")
    assert verify_signed_action_token(
        secret=secret, token=tok, expected_purpose="citizen_receipt",
        expected_target_id="LS-2026-2048C605", expected_epoch=3, now_ts=1_700_000_100,
    ) == (False, "TOKEN_STALE_EPOCH")
    assert verify_signed_action_token(
        secret=secret, token=tok, expected_purpose="citizen_receipt",
        expected_target_id="LS-2026-2048C605", expected_epoch=2, now_ts=1_700_000_500,
    ) == (False, "TOKEN_EXPIRED")


def test_citizen_receipt_separates_rating_from_resolution() -> None:
    # 5-star rating alone NEVER closes a grievance!
    r_only = evaluate_citizen_receipt_submission(is_resolved="none", rating=5, requires_officer_final=False)
    assert r_only.can_close_case is False and r_only.next_action == "RECORDED_RATING_ONLY"

    # NO triggers supervisor escalation without closing
    dispute = evaluate_citizen_receipt_submission(is_resolved="no", rating=1, requires_officer_final=False)
    assert dispute.can_close_case is False and dispute.trigger_escalation is True and dispute.next_action == "ESCALATE_DISPUTE"

    # YES on protected/officer-final case stays awaiting officer final
    prot = evaluate_citizen_receipt_submission(is_resolved="yes", rating=5, requires_officer_final=True, sensitive_or_protected=True)
    assert prot.can_close_case is False and prot.resolution_confirmed is True and prot.next_action == "OFFICER_REVIEW_REQUIRED"

    # YES on routine case eligible to close
    ok = evaluate_citizen_receipt_submission(is_resolved="yes", rating=4, requires_officer_final=False)
    assert ok.can_close_case is True and ok.rating == 4 and ok.next_action == "ELIGIBLE_TO_CLOSE"
