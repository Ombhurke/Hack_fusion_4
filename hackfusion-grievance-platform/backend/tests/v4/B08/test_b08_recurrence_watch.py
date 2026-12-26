"""B08 tests covering G15 (recurrence, adjacent defect, denied GPS, expiry, replay)."""

from __future__ import annotations

from datetime import timedelta

from app.features.v4_recurrence import QualifyingReportEvent, RecurrenceWatchService
from contracts.v4 import VirtualClock


def test_g15_recurrence_adjacent_denied_gps_expiry_and_dedupe() -> None:
    clock = VirtualClock()
    svc = RecurrenceWatchService(clock=clock.now)
    watch = svc.open_watch(
        case_id="case-road-old",
        prior_resolution_id="res-001",
        prior_epoch=1,
        department_code="D001",
        category_id="C001",
        asset_or_segment_id="SEG-W01-MKT",
        window_days=30,
    )
    assert watch.mutates_prior_case_status is False

    # Same segment 10 days later -> one candidate, no fan-out, no fault inference
    t10 = clock.now() + timedelta(days=10)
    ev = QualifyingReportEvent(
        event_id="evt-new-10d",
        case_id="case-road-new",
        department_code="D001",
        category_id="C001",
        asset_or_segment_id="SEG-W01-MKT",
        location_accuracy_m=15.0,
        occurred_at=t10,
    )
    m1 = svc.evaluate_report(watch.watch_id, ev)
    m2 = svc.evaluate_report(watch.watch_id, ev)
    assert m1.classification == "possible_recurrence"
    assert m1.candidate_event is not None
    assert m1.candidate_event.no_fanout_reopening is True
    assert m1.infers_contractor_fault is False
    assert m1.prior_status_preserved is True
    assert m2.candidate_event == m1.candidate_event

    # Nearby unrelated segment -> adjacent defect
    adj = svc.evaluate_report(
        watch.watch_id,
        QualifyingReportEvent(
            event_id="evt-adj",
            case_id="case-adj",
            department_code="D001",
            category_id="C001",
            asset_or_segment_id="SEG-W01-BUS-NORTH",
            location_accuracy_m=12.0,
            occurred_at=t10,
        ),
    )
    assert adj.classification == "adjacent_defect"
    assert adj.candidate_event is None

    # Denied GPS / missing location -> manual review, never dismissed
    no_gps = svc.evaluate_report(
        watch.watch_id,
        QualifyingReportEvent(
            event_id="evt-nogps",
            case_id="case-nogps",
            department_code="D001",
            category_id="C001",
            asset_or_segment_id=None,
            occurred_at=t10,
        ),
    )
    assert no_gps.classification == "location_unavailable_manual_review"

    # Expired watch ignores matching report while continuing to accept ordinary grievances
    exp = svc.evaluate_report(
        watch.watch_id,
        QualifyingReportEvent(
            event_id="evt-exp",
            case_id="case-exp",
            department_code="D001",
            category_id="C001",
            asset_or_segment_id="SEG-W01-MKT",
            occurred_at=clock.now() + timedelta(days=35),
        ),
    )
    assert exp.classification == "expired_watch_ignored"
    assert exp.accepts_ordinary_grievance is True
