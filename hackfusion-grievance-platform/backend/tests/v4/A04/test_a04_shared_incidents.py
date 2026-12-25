"""Comprehensive A04 verification suite (Shared incident coordination — Page 12)."""

from __future__ import annotations

import concurrent.futures
import uuid
from datetime import timedelta

import pytest

from app.features.department_ai.knowledge_and_incident_schemas import ServerIncidentCandidate
from app.features.department_ai.v4_incident_adapter import coordinate_server_candidates
from app.features.v4_incidents import (
    AggregateMutationBlockedError,
    CrossDepartmentVisibilityError,
    IncidentReportCandidate,
    SharedIncidentCoordinator,
    evaluate_candidate_match,
)
from contracts.v4 import (
    PILOT_FREEZE_INSTANT,
    C4ConsultationCoverageSnapshot,
    C4ParticipantResponse,
    VirtualClock,
)


def test_race_two_matching_reports_creates_one_repair_request_with_independent_cases() -> None:
    """Racing two matching reports under incident lock yields 1 task and 2 independent cases."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    coord = SharedIncidentCoordinator(clock=clock)

    base_t = clock.now()
    r1 = IncidentReportCandidate(
        case_id="case-race-a",
        tracking_ref="LS-2026-RACEA",
        department_code="RDS",
        category_id="RDS_POTHOLE",
        jurisdiction_code="NNW-A",
        locality="Shivaji Road",
        asset_id="POTHOLE-SR-101",
        segment_key="SEG-SHIVAJI-01",
        service_topology_key="CORRIDOR-EAST",
        work_code="HOTMIX_PATCH",
        owner_id="officer-rds-1",
        title="Deep pothole near bus stop",
        description="Deep dangerous pothole outside Shivaji Road bus stop.",
        lat=19.1610,
        lon=77.3110,
        occurred_at=base_t,
        case_due_at=base_t + timedelta(days=5),
    )
    r2 = r1.model_copy(
        update={
            "case_id": "case-race-b",
            "tracking_ref": "LS-2026-RACEB",
            "occurred_at": base_t + timedelta(hours=2),
            "case_due_at": base_t + timedelta(days=6),
            "description": "Same pothole damaging bikes at Shivaji Road stop.",
        }
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(coord.coordinate_report, r1)
        f2 = pool.submit(coord.coordinate_report, r2)
        res1 = f1.result()
        res2 = f2.result()

    assert res1.incident_id == res2.incident_id
    final_inc = coord.get_incident(res1.incident_id)
    assert final_inc is not None
    assert final_inc.scope_revision == 2
    assert len(final_inc.tasks) == 1
    assert len(final_inc.linked_cases) == 2

    due_dates = {lc.case_id: lc.case_due_at for lc in final_inc.linked_cases}
    proof_scopes = {lc.case_id: lc.proof_access_scope for lc in final_inc.linked_cases}
    assert due_dates["case-race-a"] != due_dates["case-race-b"]
    assert proof_scopes["case-race-a"] != proof_scopes["case-race-b"]


def test_nearby_distinct_pothole_and_unrelated_water_failure_stay_separate() -> None:
    """High visual/text similarity & proximity cannot merge distinct potholes or water faults."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    now = clock.now()

    pothole_a = IncidentReportCandidate(
        case_id="case-pothole-a",
        tracking_ref="LS-2026-PHA",
        department_code="RDS",
        category_id="RDS_POTHOLE",
        locality="Station Road",
        asset_id="POTHOLE-A",
        segment_key="SEG-NORTH",
        title="Large pothole in middle of lane",
        description="Deep tarmac break causing traffic jam.",
        lat=19.1600,
        lon=77.3100,
        occurred_at=now,
        case_due_at=now + timedelta(days=5),
    )
    nearby_distinct_pothole = pothole_a.model_copy(
        update={
            "case_id": "case-pothole-b",
            "tracking_ref": "LS-2026-PHB",
            "asset_id": "POTHOLE-B",
            "segment_key": "SEG-SOUTH",
            "lat": 19.1602,
            "lon": 77.3102,
            "image_similarity": 0.96,
        }
    )
    water_failure = pothole_a.model_copy(
        update={
            "case_id": "case-water-1",
            "tracking_ref": "LS-2026-WTR1",
            "department_code": "WTR",
            "category_id": "WTR_PIPE_LEAK",
            "title": "Water pipeline leaking on Station Road",
            "description": "Clean water pipe leaking near kerb.",
            "image_similarity": 0.92,
        }
    )

    expl_distinct = evaluate_candidate_match(pothole_a, nearby_distinct_pothole)
    assert expl_distinct.classification == "NEAR_MATCH_SEPARATE"
    assert expl_distinct.requires_review is False

    expl_water = evaluate_candidate_match(pothole_a, water_failure)
    assert expl_water.classification == "UNRELATED"

    # Ambiguous near match (shared topology, missing asset/segment) requires supervisor review
    ambig_b = pothole_a.model_copy(
        update={
            "case_id": "case-ambig-b",
            "tracking_ref": "LS-2026-AMBB",
            "asset_id": None,
            "segment_key": None,
            "service_topology_key": "FEEDER-ROAD-9",
            "lat": 19.1604,
            "lon": 77.3103,
        }
    )
    ambig_a = pothole_a.model_copy(
        update={"asset_id": None, "segment_key": None, "service_topology_key": "FEEDER-ROAD-9"}
    )
    expl_ambig = evaluate_candidate_match(ambig_a, ambig_b)
    assert expl_ambig.classification == "AMBIGUOUS_REVIEW_REQUIRED"
    assert expl_ambig.requires_review is True


def test_unlink_during_consultation_localized_dissent_and_aggregate_close_blocked() -> None:
    """Unlink mid-consultation, ingest B06 localized dissent, and block bulk close/reopen."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    coord = SharedIncidentCoordinator(clock=clock)
    now = clock.now()

    inc = None
    for idx, cid in enumerate(("case-u1", "case-u2", "case-u3")):
        inc = coord.coordinate_report(
            IncidentReportCandidate(
                case_id=cid,
                tracking_ref=f"LS-2026-U{idx}",
                department_code="WTR",
                category_id="WTR_OUTAGE",
                locality="Vazirabad",
                segment_key="BRANCH-MAIN-01",
                service_topology_key="ESR-VAZIRABAD",
                title="Water supply low across zone",
                description="Tap flow stopped on Vazirabad main.",
                lat=19.170 + (idx * 0.0001),
                lon=77.320,
                occurred_at=now,
                case_due_at=now + timedelta(days=7),
            )
        )
    assert inc is not None

    coord.set_consultation_active(inc.incident_id, active=True)
    parent_after, standalone = coord.unlink_case(
        inc.incident_id,
        case_id="case-u3",
        reason="separate_household_valve",
    )
    assert parent_after.scope_revision > inc.scope_revision
    assert standalone.incident_id != inc.incident_id
    assert "active consultation" in (
        next(lc for lc in parent_after.linked_cases if lc.case_id == "case-u3").link_reason
    )

    # Record B06 failure segment & localized dissent from case-u2 via C4 snapshot
    c4_snap = C4ConsultationCoverageSnapshot(
        snapshot_id="c4-snap-1",
        cycle_id="cycle-wtr-1",
        evidence_version=1,
        due_at=now + timedelta(days=7),
        frozen_at=now + timedelta(days=7),
        eligible_cohort_count=2,
        contacted_count=2,
        delivered_count=2,
        responded_count=2,
        confirmed_count=1,
        partial_count=1,
        denied_count=0,
        unsure_count=0,
        invalid_count=0,
        timed_out_count=0,
        unreachable_count=0,
        coverage_ratio=1.0,
        latest_responses=[
            C4ParticipantResponse(
                case_id="case-u1", cycle_id="cycle-wtr-1", epoch=1, outcome="confirm"
            ),
            C4ParticipantResponse(
                case_id="case-u2",
                cycle_id="cycle-wtr-1",
                epoch=1,
                outcome="partial",
                segment_hint="BRANCH-TAIL-END",
            ),
        ],
        unresolved_segments=["BRANCH-TAIL-END"],
    )
    updated = coord.record_b06_failure_segments(
        inc.incident_id,
        failed_segments=["BRANCH-TAIL-END"],
        coverage_snapshot=c4_snap,
    )
    assert updated.projection_state == "PARTIAL"
    assert updated.localized_dissent_count == 1
    assert "BRANCH-TAIL-END" in updated.failed_segments

    # No aggregate event may close or reopen individual cases
    with pytest.raises(AggregateMutationBlockedError):
        coord.attempt_aggregate_case_status_mutation(inc.incident_id, target_status="CLOSED")


def test_cross_department_visibility_privacy_suppression_and_legacy_adapter() -> None:
    """Enforce cross-department task metadata rules, small-group suppression & adapter bridge."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    coord = SharedIncidentCoordinator(clock=clock, min_public_cohort_size=3)
    now = clock.now()

    inc = coord.coordinate_report(
        IncidentReportCandidate(
            case_id="case-xdept-1",
            tracking_ref="LS-2026-XD1",
            department_code="RDS",
            category_id="RDS_EXCAVATION",
            locality="Degloor Road",
            asset_id="CULVERT-09",
            title="Road collapse near water chamber",
            description="Excavated pit affecting both road surface and drain.",
            lat=19.155,
            lon=77.305,
            occurred_at=now,
            case_due_at=now + timedelta(days=4),
        )
    )
    internal_task = inc.tasks[0]
    coord.add_departmental_task(
        inc.incident_id,
        department_code="WTR",
        owning_officer_id="officer-wtr-8",
        work_code="CHAMBER_SHORING",
        affected_segment="CHAMBER-WEST",
        shared_metadata={"coordination_note": "Traffic diversion agreed"},
        supervisor_approved_metadata=True,
    )

    # WTR officer cannot see RDS's unapproved task; RDS sees approved WTR metadata only.
    wtr_tasks = coord.get_department_scoped_tasks(inc.incident_id, viewer_department_code="WTR")
    assert len(wtr_tasks) == 1
    assert wtr_tasks[0].department_code == "WTR"
    with pytest.raises(CrossDepartmentVisibilityError):
        coord.assert_cross_department_task_access(
            inc.incident_id,
            task_id=internal_task.task_id,
            viewer_department_code="WTR",
        )

    rds_view = coord.get_department_scoped_tasks(inc.incident_id, viewer_department_code="RDS")
    assert len(rds_view) == 2
    assert rds_view[1].owning_officer_id == "[SUPERVISOR_COORDINATED]"

    # Public/citizen map suppresses groups smaller than min_public_cohort_size (here 1 < 3)
    pub_proj = coord.project_map_and_list(viewer_role="citizen")
    assert len(pub_proj.map_features) == 0
    assert pub_proj.suppressed_groups_count == 1
    staff_proj = coord.project_map_and_list(viewer_role="officer", viewer_department_code="RDS")
    assert len(staff_proj.map_features) == 1
    assert staff_proj.map_features[0].coordinates_visible is True

    # Verify legacy ServerIncidentCandidate adapter bridges cleanly
    server_cands = [
        ServerIncidentCandidate(
            grievance_id=uuid.uuid4(),
            tracking_ref=f"LS-2026-LEG{i}",
            citizen_user_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            category_id="SAN_DRAIN",
            status="SUBMITTED",
            priority="MEDIUM",
            title="Blocked stormwater culvert",
            description="Stormwater blocked at culvert.",
            created_at=now,
        )
        for i in range(2)
    ]
    bridged = coordinate_server_candidates(
        server_cands,
        department_code="SAN",
        asset_id="CULVERT-SAN-1",
    )
    assert len(bridged) == 1
    assert len(bridged[0].linked_cases) == 2
