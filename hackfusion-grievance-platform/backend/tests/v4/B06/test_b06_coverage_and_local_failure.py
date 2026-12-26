"""B06 tests covering G08 and X25 (4/5 water, 90/10 localized branch, all-silent/unsure/empty)."""

from __future__ import annotations

from datetime import timedelta

from app.features.v4_coverage import compute_coverage_snapshot
from contracts.v4 import C4ParticipantResponse, VirtualClock


def test_water_three_confirmed_one_denial_one_timeout_reports_4_of_5() -> None:
    clock = VirtualClock()
    now = clock.now()
    eligible = [f"water-{i}" for i in range(1, 6)]
    res = compute_coverage_snapshot(
        cycle_id="cyc-w",
        evidence_version=1,
        due_at=now + timedelta(days=7),
        frozen_at=now + timedelta(days=8),
        eligible_case_ids=eligible,
        contacted_case_ids=eligible,
        delivered_case_ids=eligible,
        raw_responses=[
            C4ParticipantResponse(
                case_id="water-1", cycle_id="cyc-w", epoch=1, outcome="confirm"
            ),
            C4ParticipantResponse(
                case_id="water-2", cycle_id="cyc-w", epoch=1, outcome="confirm"
            ),
            C4ParticipantResponse(
                case_id="water-3", cycle_id="cyc-w", epoch=1, outcome="confirm"
            ),
            C4ParticipantResponse(
                case_id="water-4",
                cycle_id="cyc-w",
                epoch=1,
                outcome="unresolved",
                segment_hint="branch-b",
            ),
            C4ParticipantResponse(
                case_id="water-5", cycle_id="cyc-w", epoch=1, outcome="timed_out"
            ),
        ],
    )
    assert res.denominator_label == "4/5"
    assert res.snapshot.coverage_ratio == 0.8
    assert res.snapshot.denied_count == 1
    assert res.snapshot.timed_out_count == 1
    assert res.snapshot.unresolved_segments == ["branch-b"]
    assert res.requires_targeted_review is True
    assert res.silence_counted_as_agreement is False
    assert res.snapshot.read_only_counters is True


def test_x25_90_positive_and_10_negative_on_one_branch_never_overrides_dissent() -> None:
    clock = VirtualClock()
    now = clock.now()
    eligible = [f"pos-{i:02d}" for i in range(90)] + [f"neg-{i:02d}" for i in range(10)]
    responses = [
        C4ParticipantResponse(
            case_id=f"pos-{i:02d}",
            cycle_id="cyc-9010",
            epoch=1,
            outcome="confirm",
            segment_hint="main",
        )
        for i in range(90)
    ] + [
        C4ParticipantResponse(
            case_id=f"neg-{i:02d}",
            cycle_id="cyc-9010",
            epoch=1,
            outcome="unresolved",
            segment_hint="branch-east",
        )
        for i in range(10)
    ]
    res = compute_coverage_snapshot(
        cycle_id="cyc-9010",
        evidence_version=1,
        due_at=now + timedelta(days=7),
        frozen_at=now + timedelta(days=8),
        eligible_case_ids=eligible,
        contacted_case_ids=eligible,
        delivered_case_ids=eligible,
        raw_responses=responses,
    )
    assert res.denominator_label == "100/100"
    assert res.dissent_retained is True
    assert res.snapshot.unresolved_segments == ["branch-east"]
    assert any("branch-east" in p for p in res.localized_followup_proposals)


def test_all_silent_all_unsure_empty_cohort_and_missing_location_review() -> None:
    clock = VirtualClock()
    now = clock.now()
    empty = compute_coverage_snapshot(
        cycle_id="cyc-empty",
        evidence_version=1,
        due_at=now,
        frozen_at=now,
        eligible_case_ids=[],
        contacted_case_ids=[],
        delivered_case_ids=[],
        raw_responses=[],
    )
    assert empty.snapshot.coverage_ratio is None
    assert "unavailable" in empty.denominator_label

    silent = compute_coverage_snapshot(
        cycle_id="cyc-sil",
        evidence_version=1,
        due_at=now,
        frozen_at=now,
        eligible_case_ids=["case-1"],
        contacted_case_ids=["case-1"],
        delivered_case_ids=["case-1"],
        raw_responses=[
            C4ParticipantResponse(
                case_id="case-1", cycle_id="cyc-sil", epoch=1, outcome="timed_out"
            )
        ],
    )
    assert silent.snapshot.confirmed_count == 0
    assert silent.snapshot.coverage_ratio == 0.0
    assert silent.silence_counted_as_agreement is False

    no_loc = compute_coverage_snapshot(
        cycle_id="cyc-noloc",
        evidence_version=1,
        due_at=now,
        frozen_at=now,
        eligible_case_ids=["c-nl"],
        contacted_case_ids=["c-nl"],
        delivered_case_ids=["c-nl"],
        raw_responses=[
            C4ParticipantResponse(
                case_id="c-nl", cycle_id="cyc-noloc", epoch=1, outcome="unresolved"
            )
        ],
        cases_missing_reliable_location={"c-nl"},
    )
    assert no_loc.no_location_review_required is True
