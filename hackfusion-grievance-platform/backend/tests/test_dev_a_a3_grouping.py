"""Dev A / A3 tests: bilingual incident grouping, dependencies, lifecycle, and redaction."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.features.v4_incidents import IncidentReportCandidate
from app.features.v4_incidents.grouping_a3 import (
    build_sanitized_incident_snapshot,
    compute_gps_confidence,
    decide_incident_join_action,
    evaluate_a3_incident_match,
    evaluate_policy_change_on_group,
    normalize_landmark_and_text,
)

BASE_TIME = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)


def _cand(
    case_id: str,
    *,
    dept: str = "D021",
    cat: str = "C001",
    title: str = "Deep pothole near bus stand",
    desc: str = "Road pothole blocking vehicles",
    locality: str = "Station Road, Nanded",
    asset_id: str | None = None,
    segment_key: str | None = None,
    lat: float | None = 19.16,
    lon: float | None = 77.31,
    accuracy: float | None = 12.0,
    hours_offset: float = 0.0,
    sensitive: bool = False,
    identity_hiding: bool = False,
) -> IncidentReportCandidate:
    return IncidentReportCandidate(
        case_id=case_id,
        tracking_ref=f"LS-2026-{case_id}",
        department_code=dept,
        category_id=cat,
        locality=locality,
        asset_id=asset_id,
        segment_key=segment_key,
        title=title,
        description=desc,
        lat=lat,
        lon=lon,
        gps_accuracy_meters=accuracy,
        occurred_at=BASE_TIME + timedelta(hours=hours_offset),
        case_due_at=BASE_TIME + timedelta(days=3),
        is_sensitive=sensitive,
        identity_hiding=identity_hiding,
    )


def test_bilingual_marathi_and_english_same_segment_is_confirmed_shared() -> None:
    en = _cand(
        "CASE01",
        title="Deep pothole near Civil Hospital",
        desc="Road damaged near bus stand",
        segment_key="SEG-STATION-01",
    )
    mr = _cand(
        "CASE02",
        title="रुग्णालय जवळ रस्त्यावर खड्डा",
        desc="बस स्थानक जवळ रस्ता खराब",
        segment_key="SEG-STATION-01",
        hours_offset=6.0,
    )
    assert "pothole" in normalize_landmark_and_text(mr.title)
    # Regression: Devanagari filler "पास" must NOT corrupt "बायपास" (bypass)
    assert "बायपास" in normalize_landmark_and_text("बायपास रोडवर खड्डा")
    assert "pothole" in normalize_landmark_and_text("बायपास रोडवर खड्डा")
    res = evaluate_a3_incident_match(en, mr)
    assert res.decision == "CONFIRMED_SHARED"
    assert res.bilingual_similarity > 0.0


def test_adjacent_different_potholes_and_competing_causes_stay_separate() -> None:
    p1 = _cand("CASE03", asset_id="POT-101", lat=19.1600, lon=77.3100)
    p2 = _cand("CASE04", asset_id="POT-102", lat=19.1601, lon=77.3101)
    assert evaluate_a3_incident_match(p1, p2).decision == "SEPARATE"

    leak = _cand(
        "CASE05",
        dept="D022",
        cat="C003",
        title="Water pipeline burst",
        desc="Heavy water leak on street",
        segment_key="PIPE-01",
    )
    pressure = _cand(
        "CASE06",
        dept="D022",
        cat="C003",
        title="Low water pressure",
        desc="Morning supply timing issue",
        segment_key="PIPE-01",
    )
    assert evaluate_a3_incident_match(leak, pressure).decision == "SEPARATE"


def test_vague_landmark_requires_review_and_cross_category_creates_dependency() -> None:
    a = _cand("CASE07", locality="Near Market", lat=19.1600, lon=77.3100, accuracy=120.0)
    b = _cand("CASE08", locality="Market", lat=19.1602, lon=77.3101, accuracy=15.0)
    assert compute_gps_confidence(120.0) == "LOW"
    res_amb = evaluate_a3_incident_match(a, b)
    assert res_amb.decision == "REVIEW_AMBIGUOUS"
    assert res_amb.gps_confidence_min == "LOW"

    sanitation = _cand(
        "CASE09", dept="D003", cat="C006", title="Garbage dumped", lat=19.1600, lon=77.3100
    )
    drainage = _cand(
        "CASE10", dept="D023", cat="C008", title="Blocked drain", lat=19.1602, lon=77.3101
    )
    res_dep = evaluate_a3_incident_match(sanitation, drainage)
    assert res_dep.decision == "DEPENDENCY"


def test_lifecycle_join_rules_policy_split_and_sensitive_redaction() -> None:
    assert (
        decide_incident_join_action(
            incident_state="INVESTIGATION",
            match_decision="CONFIRMED_SHARED",
        )
        == "ADD_TO_CONTEXT_AND_REFRESH"
    )
    assert (
        decide_incident_join_action(
            incident_state="ACTIVE_WORK",
            match_decision="CONFIRMED_SHARED",
        )
        == "REUSE_SINGLE_INTERVENTION"
    )
    assert (
        decide_incident_join_action(
            incident_state="ACTIVE_WORK",
            match_decision="CONFIRMED_SHARED",
            has_contradictory_evidence=True,
        )
        == "REASSESS_BEFORE_REUSE"
    )
    assert (
        decide_incident_join_action(
            incident_state="VERIFIED",
            match_decision="CONFIRMED_SHARED",
        )
        == "OPEN_RECURRENCE_OR_NEW_CASE"
    )
    assert (
        decide_incident_join_action(
            incident_state="ACTIVE_WORK",
            match_decision="REVIEW_AMBIGUOUS",
        )
        == "KEEP_SEPARATE"
    )

    split = evaluate_policy_change_on_group(
        member_departments_before={"LS-1": "D001", "LS-2": "D001"},
        member_departments_after={"LS-1": "D021", "LS-2": "D001"},
    )
    assert split["rerouted_for_split_audit"] == ["LS-1"]
    assert split["retained_case_refs"] == ["LS-2"]

    prot = _cand("CASE11", sensitive=True)
    pub = _cand("CASE12", sensitive=False)
    snap = build_sanitized_incident_snapshot(
        incident_id="inc_prot_1",
        decision="CONFIRMED_SHARED",
        category_id="C005",
        department_id="D002",
        taluka_name="Nanded",
        members=[prot, pub],
        policy_version="V4",
    )
    assert snap.is_sensitive_redacted is True
    assert snap.member_case_refs == ()
    assert snap.member_count == 2
