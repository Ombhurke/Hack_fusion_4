"""Unit tests for location-scoped nearby grievances & anti-fake-vote support scoring."""

from __future__ import annotations

from app.features.nearby_support.schemas import SupportCounts
from app.features.nearby_support.service import (
    classify_trust_tier,
    compute_composite_target,
    format_distance_band,
    haversine_meters,
)


def test_haversine_and_distance_bands_are_privacy_safe() -> None:
    d = haversine_meters(19.1383, 77.3210, 19.1410, 77.3210)
    assert 250 <= d <= 350
    assert format_distance_band(150, "gps") == "Within 250 m"
    assert format_distance_band(320, "gps") == "~300–500 m away"
    assert format_distance_band(1450, "gps") == "~1.4 km away"
    assert format_distance_band(None, "locality") == "Same locality"


def test_classify_trust_tier_enforces_proximity_and_evidence_weight() -> None:
    t1, w1 = classify_trust_tier(
        distance_meters=200, radius_meters=2500, locality_matches=True, has_photo_evidence=True
    )
    assert (t1, w1) == ("photo_verified_report", 1.0)

    t2, w2 = classify_trust_tier(
        distance_meters=900, radius_meters=2500, locality_matches=False
    )
    assert (t2, w2) == ("nearby_gps", 0.6)

    t3, w3 = classify_trust_tier(
        distance_meters=None, radius_meters=2500, locality_matches=True
    )
    assert (t3, w3) == ("nearby_locality", 0.4)

    t4, w4 = classify_trust_tier(
        distance_meters=9000, radius_meters=2500, locality_matches=False
    )
    assert (t4, w4) == ("unverified", 0.1)


def test_unverified_votes_cannot_escalate_priority_or_sla() -> None:
    counts = SupportCounts(
        total_supporters=50,
        photo_verified_count=0,
        nearby_count=0,
        unverified_count=50,
        weighted_score=5.0,
        suspicious_surge_flag=False,
    )
    prio, base_h, rec_h, _ = compute_composite_target(
        base_priority="LOW", base_sla_days=4, supports=counts
    )
    assert prio == "LOW"
    assert rec_h == base_h


def test_suspicious_surge_pauses_automatic_sla_acceleration() -> None:
    counts = SupportCounts(
        total_supporters=12,
        photo_verified_count=3,
        nearby_count=4,
        unverified_count=5,
        weighted_score=5.9,
        suspicious_surge_flag=True,
    )
    prio, base_h, rec_h, reason = compute_composite_target(
        base_priority="MEDIUM", base_sla_days=2, supports=counts
    )
    assert prio == "MEDIUM"
    assert rec_h == base_h
    assert "surge" in reason.lower()


def test_verified_community_impact_recommends_faster_target_hours() -> None:
    counts = SupportCounts(
        total_supporters=7,
        photo_verified_count=3,
        nearby_count=4,
        unverified_count=0,
        weighted_score=5.4,
        suspicious_surge_flag=False,
    )
    prio, base_h, rec_h, _ = compute_composite_target(
        base_priority="MEDIUM", base_sla_days=2, supports=counts
    )
    assert prio == "CRITICAL"
    assert rec_h < base_h
    assert rec_h >= 4
