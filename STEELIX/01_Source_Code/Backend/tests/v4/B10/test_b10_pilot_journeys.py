"""B10 End-to-End Pilot Journeys (Playbook p. 28) chaining B02-B08 with signed C1-C7 contracts.

Synthetic VirtualClock & in-memory adapters strictly for isolated verification;
never claims live Postgres, live SMTP/WhatsApp, or deployed browser proof.
"""

from __future__ import annotations

import io
from datetime import timedelta

from PIL import Image

from app.features.v4_consultation import ConsultationCycleService
from app.features.v4_coverage import compute_coverage_snapshot
from app.features.v4_notices import MilestoneNoticeIntent, MilestoneNotificationService
from app.features.v4_proof import (
    InMemoryPrivateProofStorage,
    PrivateProofIntakeService,
    ProofPackageUploadRequest,
)
from app.features.v4_recurrence import QualifyingReportEvent, RecurrenceWatchService
from app.features.v4_review import IndependentReviewDeskService
from app.features.v4_rubrics import (
    ProofAssessmentRequest,
    ServiceEvidenceInput,
    VisionComparisonFinding,
    assess_service_and_visual_evidence,
)
from contracts.v4 import C3EvidenceRef, C5DecisionPacket, VirtualClock, compute_c5_packet_digest


def _make_png(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=color).save(buf, format="PNG")
    return buf.getvalue()


_PNG_SHARED_AFTER = _make_png((30, 120, 60))
_PNG_WRONG_ROAD = _make_png((180, 40, 40))


class _PilotVision:
    def __init__(self, same_scene: bool) -> None:
        self._same_scene = same_scene

    def compare_before_after(
        self,
        *,
        case_id: str,
        department_code: str,
        before_evidence_ids: list[str],
        after_evidence_ids: list[str],
        prompt_version: str,
    ) -> VisionComparisonFinding:
        return VisionComparisonFinding(
            status="completed",
            same_scene_and_landmarks=self._same_scene,
            lighting_usable=True,
            visible_repair=["asphalt surface patch flush with curb"],
            model_version="pilot-fake-vision-v1",
        )


def test_pilot_journey_roads_shared_repair_with_one_dispute() -> None:
    clock = VirtualClock()
    t0 = clock.now()
    proof_svc = PrivateProofIntakeService(InMemoryPrivateProofStorage(), clock=clock.now)
    notice_svc = MilestoneNotificationService(clock=clock.now)
    consult_svc = ConsultationCycleService(clock=clock.now)
    review_svc = IndependentReviewDeskService(clock=clock.now)
    watch_svc = RecurrenceWatchService(clock=clock.now)

    # Two matching cases share INC-ROADS-W01-01; third defect stays independent.
    proof_svc.register_package(
        package_id="pkg-r1",
        version=1,
        case_id="case-road-1",
        incident_id="INC-ROADS-W01-01",
        attempt_number=1,
        approved_shared_repair=True,
    )
    proof_svc.register_package(
        package_id="pkg-r2",
        version=1,
        case_id="case-road-2",
        incident_id="INC-ROADS-W01-01",
        attempt_number=1,
        approved_shared_repair=True,
    )
    proof_svc.register_package(
        package_id="pkg-r3-sep",
        version=1,
        case_id="case-road-3",
        incident_id="INC-ROADS-OTHER",
        attempt_number=1,
        approved_shared_repair=False,
    )

    # Wrong-road photo rejected by B03 (X27).
    bad_ev = proof_svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-r1",
            case_id="case-road-1",
            attempt_number=1,
            source_role="officer",
            filename="wrong.png",
            declared_mime_type="image/png",
        ),
        _PNG_WRONG_ROAD,
        actor_id="off-d001",
        authorized_case_ids={"case-road-1"},
    )
    bad_assess = assess_service_and_visual_evidence(
        ProofAssessmentRequest(
            package_id="pkg-r1",
            version=1,
            case_id="case-road-1",
            department_code="D001",
            after_evidence_refs=[
                C3EvidenceRef(
                    evidence_id=bad_ev.evidence_id,
                    role_scope="officer",
                    content_sha256=bad_ev.original_content_sha256,
                    captured_or_received_at=t0.isoformat(),
                )
            ],
        ),
        vision_provider=_PilotVision(same_scene=False),
    )
    assert bad_assess.packet.verdict == "contradictory"
    assert bad_assess.packet.authorized_for_consultation is False

    # Corrected shared repair proof allowed on both linked cases (X28), flagged on unrelated case.
    ev1 = proof_svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-r1",
            case_id="case-road-1",
            attempt_number=1,
            source_role="officer",
            filename="fixed.png",
            declared_mime_type="image/png",
        ),
        _PNG_SHARED_AFTER,
        actor_id="off-d001",
        authorized_case_ids={"case-road-1"},
    )
    ev2 = proof_svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-r2",
            case_id="case-road-2",
            attempt_number=1,
            source_role="officer",
            filename="fixed.png",
            declared_mime_type="image/png",
        ),
        _PNG_SHARED_AFTER,
        actor_id="off-d001",
        authorized_case_ids={"case-road-2"},
    )
    ev3 = proof_svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-r3-sep",
            case_id="case-road-3",
            attempt_number=1,
            source_role="officer",
            filename="fixed.png",
            declared_mime_type="image/png",
        ),
        _PNG_SHARED_AFTER,
        actor_id="off-d001",
        authorized_case_ids={"case-road-3"},
    )
    assert ev1.flagged_reuse is False
    assert ev2.flagged_reuse is False
    assert ev3.flagged_reuse is True

    # Open consultation: case-road-1 confirms, case-road-2 disputes (independent histories).
    sla_due = t0 + timedelta(days=5)
    cycle = consult_svc.open_cycle(
        case_id="INC-ROADS-W01-01",
        attempt_number=1,
        epoch=1,
        evidence_version=2,
        eligible_case_ids=["case-road-1", "case-road-2"],
        notice_verified_at=t0,
        proof_accessible_at=t0,
        official_sla_due_at=sla_due,
        acknowledgement_due_at=t0 + timedelta(hours=24),
        committed_completion_at=t0 + timedelta(days=4),
    )
    r1 = consult_svc.submit_reply(
        cycle_id=cycle.cycle_id,
        case_id="case-road-1",
        owner_user_id="cit-1",
        expected_case_owner_id="cit-1",
        epoch=1,
        outcome="confirm",
    )
    r2 = consult_svc.submit_reply(
        cycle_id=cycle.cycle_id,
        case_id="case-road-2",
        owner_user_id="cit-2",
        expected_case_owner_id="cit-2",
        epoch=1,
        outcome="unresolved",
        segment_hint="junction-south",
    )
    assert r1.immediate_work_required is False
    assert r2.immediate_work_required is True

    # Trilingual notice emitted for case-road-2 clearly separates unresolved case.
    ntc = notice_svc.dispatch_intent(
        MilestoneNoticeIntent(
            event_id="evt-roads-1",
            case_id="case-road-2",
            tracking_ref="LS-SIM-R02",
            cycle_id=cycle.cycle_id,
            milestone="consultation",
            recipient_key="cit-2",
            recipient_role="citizen_owner",
            channel="in_app",
            language="mr",
            partial_incident_recipient_unresolved=True,
        )
    )
    assert ntc.receipt_status == "delivered"

    # Disputed case routed to independent review (cannot close physical case alone).
    pkt_digest = compute_c5_packet_digest(
        packet_id="pkt-roads-2",
        version=1,
        case_id="case-road-2",
        epoch=1,
        rule_id="R04",
        blockers=["CITIZEN_DISSENT"],
    )
    entry = review_svc.enqueue_packet(
        C5DecisionPacket(
            packet_id="pkt-roads-2",
            version=1,
            case_id="case-road-2",
            epoch=1,
            rule_id="R04",
            blockers=["CITIZEN_DISSENT"],
            digest=pkt_digest,
            requires_independent_review=True,
        ),
        prior_owner_ids={"off-d001"},
        eligible_reviewer_ids={"ind-rev-d001"},
    )
    assert entry.can_close_physical_alone is False

    # Case 1 resolved -> read-only recurrence watch detects 10-day return without mutating status.
    watch = watch_svc.open_watch(
        case_id="case-road-1",
        prior_resolution_id="res-road-1",
        prior_epoch=1,
        department_code="D001",
        category_id="C001",
        asset_or_segment_id="SEG-W01-MKT",
    )
    rec = watch_svc.evaluate_report(
        watch.watch_id,
        QualifyingReportEvent(
            event_id="evt-ret-10d",
            case_id="case-road-new",
            department_code="D001",
            category_id="C001",
            asset_or_segment_id="SEG-W01-MKT",
            location_accuracy_m=10.0,
            occurred_at=t0 + timedelta(days=10),
        ),
    )
    assert rec.classification == "possible_recurrence"
    assert rec.prior_status_preserved is True


def test_pilot_journey_water_uneven_recovery_without_photos() -> None:
    clock = VirtualClock()
    t0 = clock.now()
    sla_due = t0 + timedelta(days=5)
    consult_svc = ConsultationCycleService(clock=clock.now)

    # Water continuity verified without mandatory photographs.
    water_assess = assess_service_and_visual_evidence(
        ProofAssessmentRequest(
            package_id="pkg-water-z1",
            version=1,
            case_id="water-1",
            department_code="D002",
            photo_required=False,
            service_evidence=ServiceEvidenceInput(
                supply_interval_logged=True,
                operational_continuity_verified=True,
            ),
        )
    )
    assert water_assess.packet.verdict == "sufficient"
    assert water_assess.operational_continuity_verified is True

    eligible = [f"water-{i}" for i in range(1, 6)]
    cycle = consult_svc.open_cycle(
        case_id="INC-WATER-Z1",
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=eligible,
        notice_verified_at=t0,
        proof_accessible_at=t0,
        official_sla_due_at=sla_due,
        acknowledgement_due_at=t0 + timedelta(hours=24),
        committed_completion_at=t0 + timedelta(days=3),
    )

    for idx in (1, 2, 3):
        consult_svc.submit_reply(
            cycle_id=cycle.cycle_id,
            case_id=f"water-{idx}",
            owner_user_id=f"cit-{idx}",
            expected_case_owner_id=f"cit-{idx}",
            epoch=1,
            outcome="confirm",
            segment_hint="branch-a",
        )
    consult_svc.submit_reply(
        cycle_id=cycle.cycle_id,
        case_id="water-4",
        owner_user_id="cit-4",
        expected_case_owner_id="cit-4",
        epoch=1,
        outcome="unresolved",
        segment_hint="branch-b",
    )

    # Advance virtual clock past 7 days: water-5 times out -> 4/5 coverage.
    clock.advance(days=8)
    participants = consult_svc.finalize_expired_cycle(cycle.cycle_id)
    cov = compute_coverage_snapshot(
        cycle_id=cycle.cycle_id,
        evidence_version=1,
        due_at=cycle.citizen_due_at,
        frozen_at=clock.now(),
        eligible_case_ids=eligible,
        contacted_case_ids=eligible,
        delivered_case_ids=eligible,
        raw_responses=participants,
    )
    assert cov.denominator_label == "4/5"
    assert cov.snapshot.timed_out_count == 1
    assert cov.snapshot.unresolved_segments == ["branch-b"]
    assert cov.silence_counted_as_agreement is False

    # Restore affected branch and open fresh linked round with NO silent SLA reset.
    fresh = consult_svc.replace_evidence_and_open_fresh_round(
        prior_cycle_id=cycle.cycle_id,
        new_evidence_version=2,
        new_notice_verified_at=clock.now(),
        new_proof_accessible_at=clock.now(),
    )
    assert fresh.official_sla_due_at == sla_due
    assert fresh.prior_cycle_id == cycle.cycle_id
