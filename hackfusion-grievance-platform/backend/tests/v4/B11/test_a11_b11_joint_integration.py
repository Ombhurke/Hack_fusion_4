"""A11 + B11 Joint Integration Verification: Live App Router Wiring & Full C1-C7 Cross-Lane Flow."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.reassignment import RosterOfficerCandidate
from app.features.v4_consultation.service import ConsultationCycleService
from app.features.v4_coverage.service import compute_coverage_snapshot
from app.features.v4_decisions import (
    CanonicalDecisionEngine,
    DecisionCommitRequest,
    DecisionEvaluationInput,
)
from app.features.v4_notices.service import MilestoneNoticeIntent, MilestoneNotificationService
from app.features.v4_recurrence.service import QualifyingReportEvent, RecurrenceWatchService
from app.features.v4_review.service import IndependentReviewDeskService
from app.features.v4_rubrics import (
    ProofAssessmentRequest,
    ServiceEvidenceInput,
    assess_service_and_visual_evidence,
)
from app.features.v4_task_plan import MandatoryTaskCompletionStatus
from app.features.v4_telemetry import (
    StubLangSmithTraceExporter,
    TraceCorrelationChain,
    UnifiedExecutionTraceRecord,
    V4TraceExportAndTelemetryService,
)
from app.main import create_app
from app.services.v4_dispute_reopen import (
    DisputeCaseSnapshot,
    DisputeSubmissionCommand,
    V4DisputeAndReopenService,
)
from contracts.v4 import (
    PILOT_FREEZE_INSTANT,
    C3EvidenceRef,
    C4ParticipantResponse,
    VirtualClock,
)

_T0 = PILOT_FREEZE_INSTANT


def test_main_app_mounts_all_v4_b_routers_and_fails_closed_without_auth_or_db() -> None:
    app = create_app(Settings(database_url=None))
    client = TestClient(app)

    protected_gets = [
        "/api/v1/v4/workspace/officer/cases/case-1",
        "/api/v1/v4/proof/cases/case-1/packages",
        "/api/v1/v4/notices/cases/case-1/receipts",
        "/api/v1/v4/consultation/cases/case-1/cycles",
        "/api/v1/v4/coverage/cycles/cyc-1/snapshots",
        "/api/v1/v4/review/queue",
        "/api/v1/v4/recurrence/cases/case-1/watches",
        "/api/v1/v4/studio/D001/revisions",
    ]
    for path in protected_gets:
        assert client.get(path).status_code == 401, f"Expected 401 on unauthenticated {path}"

    # Public presets endpoint does not fabricate revisions and succeeds cleanly
    presets_resp = client.get("/api/v1/v4/studio/presets")
    assert presets_resp.status_code == 200
    assert set(presets_resp.json()["presets"].keys()) == {"D001", "D002", "D003", "D005"}

    # Authenticated caller with database_url=None fails closed cleanly with HTTP 503
    dummy_user = AuthenticatedCitizen(
        user_id=uuid.UUID("00000000-0000-4000-8000-000000000777"),
        email="ops@example.invalid",
    )
    app.dependency_overrides[get_current_citizen] = lambda: dummy_user
    for path in protected_gets:
        assert client.get(path).status_code == 503, f"Expected 503 without DB on {path}"


def test_a11_b11_end_to_end_cross_lane_c1_to_c7_contract_pipeline() -> None:
    """Exercise A08+B03+B04+B05+B06+B07 -> B08 -> A09 -> A10 on shared contracts cleanly."""
    clock = VirtualClock(_T0)
    case_id = "case-joint-001"
    sibling_id = "case-joint-sib"

    # 1. B03 rubric assessment produces C3ProofAssessmentPacket for D002 Water
    c3_res = assess_service_and_visual_evidence(
        ProofAssessmentRequest(
            package_id="pkg-joint-001",
            version=1,
            case_id=case_id,
            department_code="D002",
            photo_required=False,
            after_evidence_refs=[
                C3EvidenceRef(
                    evidence_id="ev-water-log-1",
                    role_scope="officer",
                    content_sha256=hashlib.sha256(b"water-supply-log").hexdigest(),
                    captured_or_received_at=_T0.isoformat(),
                )
            ],
            service_evidence=ServiceEvidenceInput(
                supply_interval_logged=True,
                operational_continuity_verified=True,
            ),
        )
    )
    c3_proof = c3_res.packet
    assert c3_proof.verdict == "sufficient"

    # 2. B05 7-day round + B06 frozen coverage snapshot produce C4ConsultationCoverageSnapshot
    b05 = ConsultationCycleService(clock=clock.now)
    cycle = b05.open_cycle(
        case_id=case_id,
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=[case_id],
        notice_verified_at=_T0,
        proof_accessible_at=_T0,
        official_sla_due_at=_T0 + timedelta(days=10),
        acknowledgement_due_at=_T0 + timedelta(days=1),
        committed_completion_at=_T0 + timedelta(days=3),
    )
    clock.advance(hours=12)
    reply_outcome = b05.submit_reply(
        cycle_id=cycle.cycle_id,
        case_id=case_id,
        owner_user_id="cit-joint-1",
        expected_case_owner_id="cit-joint-1",
        epoch=1,
        outcome="confirm",
    )
    assert reply_outcome.reply.is_effective is True

    cov = compute_coverage_snapshot(
        cycle_id=cycle.cycle_id,
        evidence_version=1,
        due_at=cycle.citizen_due_at,
        frozen_at=clock.now(),
        eligible_case_ids=[case_id],
        contacted_case_ids=[case_id],
        delivered_case_ids=[case_id],
        raw_responses=[
            C4ParticipantResponse(
                case_id=case_id,
                cycle_id=cycle.cycle_id,
                epoch=1,
                outcome="confirm",
                responded_at=clock.now(),
            )
        ],
    )
    assert cov.snapshot.confirmed_count == 1

    # 3. A08 preview issues C5DecisionPacket -> B07 Independent Review issues receipt -> A08 commit
    decision_engine = CanonicalDecisionEngine(clock=clock)
    base_inp = DecisionEvaluationInput(
        case_id=case_id,
        packet_id="pkt-joint-001",
        packet_version=1,
        expected_epoch=1,
        current_epoch=1,
        department_id="D002",
        expected_department_id="D002",
        owner_id="off-1",
        prior_owner_ids=["off-1"],
        is_physical_work=True,
        mandatory_tasks=MandatoryTaskCompletionStatus(
            plan_id="plan-joint-1",
            case_id=case_id,
            all_mandatory_completed=True,
            actual_completed_count=1,
        ),
        c3_proof=c3_proof,
        c4_consultation=cov.snapshot,
        consultation_active=False,
        consultation_due_at=_T0 - timedelta(hours=1),
        requires_independent_review=True,
    )
    preview = decision_engine.preview(base_inp)
    assert preview.controlling_rule_id == "R06"

    b07 = IndependentReviewDeskService(clock=clock.now)
    b07.enqueue_packet(
        preview.c5_packet,
        prior_owner_ids={"off-1"},
        eligible_reviewer_ids={"rev-ind-1"},
    )
    c5_receipt = b07.submit_decision(
        packet_id=preview.c5_packet.packet_id,
        packet_version=preview.c5_packet.version,
        reviewer_id="rev-ind-1",
        reviewer_role="independent_reviewer",
        decision="accept",
        matching_digest=preview.c5_packet.digest,
        rationale="Independent water log review confirmed.",
    )
    commit_res = decision_engine.commit(
        DecisionCommitRequest(
            idempotency_key="idem-joint-commit-1",
            actor_kind="OFFICER",
            actor_id="off-1",
            explicit_human_approval=True,
            rationale="Committing joint verified water repair.",
        ),
        base_inp.model_copy(update={"c5_review_receipt": c5_receipt}),
    )
    assert commit_res.resulting_status == "RESOLVED"
    assert commit_res.controlling_rule_id == "R09"

    # 4. B04 records milestone notice receipt cleanly without mutating transition
    b04 = MilestoneNotificationService(clock=clock.now)
    c7_notice = b04.dispatch_intent(
        MilestoneNoticeIntent(
            event_id=f"ev:{commit_res.commit_id}",
            case_id=case_id,
            tracking_ref="LS-2026-JOINT1",
            milestone="decision",
            recipient_key="cit-joint-1",
            recipient_role="citizen_owner",
            channel="in_app",
            language="en",
            outcome_label="RESOLVED",
        )
    )
    assert c7_notice.receipt_status == "delivered"
    assert c7_notice.delivered_at is not None

    # 5. B08 watches segment & emits C6 candidate -> A09 links candidate & reopens once on dispute
    b08 = RecurrenceWatchService(clock=clock.now)
    watch = b08.open_watch(
        case_id=case_id,
        prior_resolution_id=commit_res.resolution_identity_id,
        prior_epoch=1,
        department_code="D002",
        category_id="PIPE_LEAK",
        asset_or_segment_id="seg-ward4-pipe-a",
        window_days=30,
    )
    clock.advance(days=5)
    match = b08.evaluate_report(
        watch.watch_id,
        QualifyingReportEvent(
            event_id="ev-recurrence-5d",
            case_id="case-followup-9",
            department_code="D002",
            category_id="PIPE_LEAK",
            asset_or_segment_id="seg-ward4-pipe-a",
            location_accuracy_m=15.0,
            occurred_at=clock.now(),
        ),
    )
    assert match.classification == "possible_recurrence"
    assert match.candidate_event is not None

    a09 = V4DisputeAndReopenService(clock=clock)
    a09.register_case(
        DisputeCaseSnapshot(
            case_id=case_id,
            citizen_owner_id="cit-joint-1",
            department_id="D002",
            area_id="ward-4",
            status="RESOLVED",
            current_epoch=1,
            current_resolution_id=commit_res.resolution_identity_id,
            original_created_at=_T0 - timedelta(days=3),
            owner_id="off-1",
        ),
        roster=[
            RosterOfficerCandidate(officer_id="off-1", department_id="D002", area_id="ward-4"),
            RosterOfficerCandidate(officer_id="off-2", department_id="D002", area_id="ward-4"),
        ],
    )
    a09.register_case(
        DisputeCaseSnapshot(
            case_id=sibling_id,
            citizen_owner_id="cit-sib-2",
            department_id="D002",
            area_id="ward-4",
            status="RESOLVED",
            current_epoch=1,
            current_resolution_id="res-sib-1",
            original_created_at=_T0 - timedelta(days=2),
            owner_id="off-sib",
        )
    )
    link = a09.link_recurrence_without_fanout(
        candidate=match.candidate_event, sibling_case_ids=[sibling_id]
    )
    assert match.candidate_event.dispute_or_recurrence_id in link["recurrence_links"]
    assert a09.get_case(sibling_id).status == "RESOLVED"

    reopen = a09.submit_or_replay_dispute(
        DisputeSubmissionCommand(
            dispute_id="disp-joint-1",
            idempotency_key="idem-disp-joint-1",
            actor_citizen_id="cit-joint-1",
            case_id=case_id,
            claimed_resolution_id=commit_res.resolution_identity_id,
            claimed_epoch=1,
            policy_profile="contest",
            reason="Water pressure dropped again after day 5.",
        )
    )
    assert reopen.reopen_applied is True
    assert reopen.new_epoch == 2
    assert reopen.reassignment_selection is not None
    assert reopen.reassignment_selection.selected_owner_id == "off-2"
    assert a09.get_case(sibling_id).current_epoch == 1

    # 6. A10 telemetry exports redacted synthetic C7 trace cleanly
    stub_exporter = StubLangSmithTraceExporter()
    a10 = V4TraceExportAndTelemetryService(exporter=stub_exporter, clock=clock)
    a10.register_unified_trace(
        UnifiedExecutionTraceRecord(
            correlation=TraceCorrelationChain(
                case_id=case_id,
                incident_id=None,
                epoch=reopen.new_epoch,
                workflow_id="wf_joint_pilot",
                run_id="run-joint-1",
                event_ids=[c7_notice.action_id],
                action_ids=[commit_res.commit_id],
            ),
            is_synthetic=True,
            approved_for_external_export=True,
            decision_rule_id="R09",
            executed_tools=["assess_c3", "commit_decision", "reopen_contest"],
            private_summary_redacted="Joint A+B synthetic case resolved and reopened on contest.",
            recorded_at=clock.now(),
        )
    )
    exp = a10.export_external_trace(case_id)
    assert exp.exported is True
    assert exp.contest_proof_status == "VERIFIED"
