"""Ticket A08 verification tests: R00-R10/R99 rules, G02/G03/G06, X23/X30, read-back, replay."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

import pytest

from app.features.status_transitions.v4_decision_adapter import (
    map_commit_to_transition_request,
    map_preview_to_transition_plan,
)
from app.features.v4_decisions import (
    CanonicalDecisionEngine,
    DecisionCommitBlockedError,
    DecisionCommitRequest,
    DecisionEvaluationInput,
    DigitalCorrectionMismatchError,
    DigitalCorrectionPayload,
    InMemoryDigitalRecordStore,
    MandatoryTaskCompletionStatus,
    R07SilenceExceptionApproval,
)
from contracts.v4.c3_proof_and_assessment import C3EvidenceRef, C3ProofAssessmentPacket
from contracts.v4.c4_consultation_and_coverage import C4ConsultationCoverageSnapshot
from contracts.v4.c5_decisions_and_reviews import C5ReviewDecisionReceipt
from contracts.v4.common import PILOT_FREEZE_INSTANT, VirtualClock

_T0 = PILOT_FREEZE_INSTANT


def _make_proof(
    *,
    case_id: str = "case-a08-001",
    verdict: str = "sufficient",
    version: int = 1,
) -> C3ProofAssessmentPacket:
    return C3ProofAssessmentPacket(
        package_id=f"pkg-{case_id}-{version}",
        version=version,
        case_id=case_id,
        evidence_refs=[
            C3EvidenceRef(
                evidence_id=f"ev-{case_id}-{version}",
                role_scope="officer",
                content_sha256=hashlib.sha256(f"{case_id}:{version}".encode()).hexdigest(),
                captured_or_received_at="2026-12-26T00:00:00Z",
            )
        ],
        verdict=verdict,  # type: ignore[arg-type]
        rubric_version="v4-r1",
    )


def _make_c4(
    *,
    evidence_version: int = 1,
    eligible: int = 3,
    confirmed: int = 3,
    partial: int = 0,
    denied: int = 0,
    timed_out: int = 0,
    unreachable: int = 0,
    due_delta_hours: int = -2,
) -> C4ConsultationCoverageSnapshot:
    responded = confirmed + partial + denied
    return C4ConsultationCoverageSnapshot(
        snapshot_id=f"snap-v{evidence_version}",
        cycle_id="cyc-0001",
        evidence_version=evidence_version,
        due_at=_T0 + timedelta(hours=due_delta_hours),
        frozen_at=_T0,
        eligible_cohort_count=eligible,
        contacted_count=eligible,
        delivered_count=eligible - unreachable,
        responded_count=responded,
        confirmed_count=confirmed,
        partial_count=partial,
        denied_count=denied,
        unsure_count=0,
        invalid_count=0,
        timed_out_count=timed_out,
        unreachable_count=unreachable,
        coverage_ratio=(responded / eligible) if eligible else None,
        unresolved_segments=["ward-7-east"] if (partial or denied) else [],
    )


def _base_physical_input(**overrides: object) -> DecisionEvaluationInput:
    defaults: dict[str, object] = {
        "case_id": "case-a08-001",
        "packet_id": "pkt-a08-001",
        "packet_version": 1,
        "expected_epoch": 1,
        "current_epoch": 1,
        "department_id": "dept-water",
        "expected_department_id": "dept-water",
        "authority_valid": True,
        "policy_version_active": True,
        "category_supported": True,
        "is_urgent": False,
        "is_sensitive": False,
        "identity_hiding": False,
        "is_physical_work": True,
        "auto_resolution_allowed": False,
        "owner_id": "officer-42",
        "prior_owner_ids": ["officer-11"],
        "mandatory_tasks": MandatoryTaskCompletionStatus(
            plan_id="plan-a08-001",
            case_id="case-a08-001",
            all_mandatory_completed=True,
            actual_completed_count=1,
        ),
        "c3_proof": _make_proof(verdict="sufficient"),
        "c4_consultation": _make_c4(confirmed=3, timed_out=0),
        "consultation_active": False,
        "consultation_due_at": _T0 - timedelta(hours=2),
    }
    defaults.update(overrides)
    return DecisionEvaluationInput(**defaults)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("proof_verdict", "c4_kwargs", "consultation_active", "expected_rule", "expected_status"),
    [
        # G06 Evidence x Citizen consultation state matrix
        ("sufficient", {"confirmed": 3, "timed_out": 0}, False, "R09", "RESOLVED"),
        ("insufficient", {"confirmed": 3, "timed_out": 0}, False, "R03", "HELD"),
        ("contradictory", {"confirmed": 3, "timed_out": 0}, False, "R03", "HELD"),
        ("sufficient", {"confirmed": 2, "denied": 1}, False, "R04", "HELD"),
        ("sufficient", {"confirmed": 1, "partial": 2}, False, "R04", "HELD"),
        ("sufficient", {"confirmed": 1, "timed_out": 0}, True, "R05", "HELD"),
        # X23: sole silent reporter NEVER infers agreement
        ("sufficient", {"eligible": 1, "confirmed": 0, "timed_out": 1}, False, "R07", "HELD"),
    ],
)
def test_evidence_by_citizen_matrix_g06_and_x23(
    proof_verdict: str,
    c4_kwargs: dict[str, int],
    consultation_active: bool,
    expected_rule: str,
    expected_status: str,
) -> None:
    clock = VirtualClock(_T0)
    engine = CanonicalDecisionEngine(clock=clock)
    inp = _base_physical_input(
        c3_proof=_make_proof(verdict=proof_verdict),
        c4_consultation=_make_c4(**c4_kwargs, due_delta_hours=24 if consultation_active else -2),
        consultation_active=consultation_active,
        consultation_due_at=_T0 + timedelta(hours=24 if consultation_active else -2),
    )
    preview = engine.preview(inp)
    assert preview.controlling_rule_id == expected_rule
    assert preview.recommended_status == expected_status


def test_r00_stale_epoch_and_in_tx_reload_fail_closed() -> None:
    clock = VirtualClock(_T0)
    engine = CanonicalDecisionEngine(clock=clock)
    stale_snapshot = _base_physical_input(expected_epoch=1, current_epoch=1)

    with pytest.raises(DecisionCommitBlockedError) as exc_info:
        engine.commit(
            DecisionCommitRequest(
                idempotency_key="idem-stale-epoch",
                actor_kind="OFFICER",
                actor_id="officer-42",
                explicit_human_approval=True,
                rationale="Commit with stale packet",
            ),
            stale_snapshot,
            state_reloader=lambda s: s.model_copy(update={"current_epoch": 2}),
        )

    assert exc_info.value.rule_id == "R00"
    assert engine.get_commits_for_case(stale_snapshot.case_id) == []
    assert engine.audit_events[-1]["event"] == "DECISION_COMMIT_BLOCKED"


def test_r06_expired_or_conflicted_b07_review_holds_and_never_commits() -> None:
    clock = VirtualClock(_T0)
    engine = CanonicalDecisionEngine(clock=clock)
    base_inp = _base_physical_input(requires_independent_review=True)
    provisional_preview = engine.preview(base_inp)

    # Expired B07 review
    expired_review = C5ReviewDecisionReceipt(
        packet_id=base_inp.packet_id,
        version=base_inp.packet_version,
        reviewer_id="reviewer-independent-1",
        reviewer_role="independent_reviewer",
        decision="accept",
        decided_at=_T0 - timedelta(hours=10),
        expires_at=_T0 - timedelta(minutes=1),
        matching_digest=provisional_preview.c5_packet.digest,
        rationale="Reviewed earlier before expiry.",
    )
    expired_preview = engine.preview(
        base_inp.model_copy(update={"c5_review_receipt": expired_review})
    )
    assert expired_preview.controlling_rule_id == "R06"
    assert expired_preview.blockers[0].blocker_code == "REVIEW_CONTRACT_EXPIRED"

    # Self-review conflict (prior owner cannot approve own work)
    conflicted_review = C5ReviewDecisionReceipt(
        packet_id=base_inp.packet_id,
        version=base_inp.packet_version,
        reviewer_id="officer-11",
        reviewer_role="supervisor",
        decision="accept",
        decided_at=_T0 - timedelta(minutes=5),
        expires_at=_T0 + timedelta(hours=12),
        matching_digest=provisional_preview.c5_packet.digest,
        rationale="Prior owner trying to review own case.",
    )
    with pytest.raises(DecisionCommitBlockedError) as exc_info:
        engine.commit(
            DecisionCommitRequest(
                idempotency_key="idem-conflicted-review",
                actor_kind="SUPERVISOR",
                actor_id="sup-1",
                explicit_human_approval=True,
            ),
            base_inp.model_copy(update={"c5_review_receipt": conflicted_review}),
        )
    assert exc_info.value.rule_id == "R06"

    # Valid unexpired independent review advances cleanly to R09
    valid_review = C5ReviewDecisionReceipt(
        packet_id=base_inp.packet_id,
        version=base_inp.packet_version,
        reviewer_id="reviewer-independent-2",
        reviewer_role="independent_reviewer",
        decision="accept",
        decided_at=_T0 - timedelta(minutes=5),
        expires_at=_T0 + timedelta(hours=12),
        matching_digest=provisional_preview.c5_packet.digest,
        rationale="Verified independent inspection and evidence sufficiency.",
    )
    accepted_preview = engine.preview(
        base_inp.model_copy(update={"c5_review_receipt": valid_review})
    )
    assert accepted_preview.controlling_rule_id == "R09"
    assert accepted_preview.blockers == []


def test_r07_x23_x30_version_binding_and_retained_timeout_receipt() -> None:
    clock = VirtualClock(_T0)
    engine = CanonicalDecisionEngine(clock=clock)

    # Evidence is now version 2, old exception from v1 must FAIL (X30)
    stale_r07 = _base_physical_input(
        c4_consultation=_make_c4(evidence_version=2, eligible=1, confirmed=0, timed_out=1),
        r07_exception=R07SilenceExceptionApproval(
            evidence_version=1,
            approved_by="sup-1",
            approved_at=_T0 - timedelta(hours=1),
            historical_timeout_receipt="timeout-rcpt-v1",
            rationale="Old approval tied to v1.",
        ),
    )
    stale_preview = engine.preview(stale_r07)
    assert stale_preview.controlling_rule_id == "R07"
    assert "X30" in stale_preview.blockers[0].explanation

    # Matching v2 exception clears R07 -> R09 and retains timeout receipt
    cleared_r07 = stale_r07.model_copy(
        update={
            "r07_exception": R07SilenceExceptionApproval(
                evidence_version=2,
                approved_by="sup-1",
                approved_at=_T0 - timedelta(minutes=10),
                historical_timeout_receipt="timeout-rcpt-v2-778",
                rationale="Scoped supervisor approval for sole silent reporter on v2.",
            )
        }
    )
    cleared_preview = engine.preview(cleared_r07)
    assert cleared_preview.controlling_rule_id == "R09"
    assert cleared_preview.can_commit_physical is True

    # Physical decision WITHOUT explicit_human_approval MUST fail
    with pytest.raises(DecisionCommitBlockedError):
        engine.commit(
            DecisionCommitRequest(
                idempotency_key="idem-no-checkbox",
                actor_kind="OFFICER",
                actor_id="officer-42",
                explicit_human_approval=False,
            ),
            cleared_r07,
        )

    commit_res = engine.commit(
        DecisionCommitRequest(
            idempotency_key="idem-cleared-r07",
            actor_kind="SUPERVISOR",
            actor_id="sup-1",
            explicit_human_approval=True,
            rationale="Proceeding with retained timeout provenance.",
        ),
        cleared_r07,
    )
    assert commit_res.controlling_rule_id == "R09"
    assert commit_res.resulting_status == "RESOLVED"
    assert commit_res.r07_exception_evidence_version == 2
    assert commit_res.retained_timeout_receipt == "timeout-rcpt-v2-778"
    assert len(commit_res.c7_notice_intents) == 2

    # Transition adapter preserves provenance cleanly
    plan = map_preview_to_transition_plan(cleared_preview)
    req = map_commit_to_transition_request(commit_res)
    assert plan.target_status == "RESOLVED"
    assert req.to_status == "RESOLVED"
    assert "timeout-rcpt-v2-778" in (req.safe_note or "")
    assert req.resolution_attempt_id == uuid.uuid5(
        uuid.NAMESPACE_URL, commit_res.resolution_identity_id
    )


def test_r03_unresolved_mandatory_task_blocks_commit_even_with_proof() -> None:
    clock = VirtualClock(_T0)
    engine = CanonicalDecisionEngine(clock=clock)
    inp = _base_physical_input(
        mandatory_tasks=MandatoryTaskCompletionStatus(
            plan_id="plan-a08-001",
            case_id="case-a08-001",
            all_mandatory_completed=False,
            incomplete_mandatory_task_ids=["task-debris-cleanup"],
            actual_completed_count=1,
        )
    )
    preview = engine.preview(inp)
    assert preview.controlling_rule_id == "R03"
    assert preview.blockers[0].blocker_code == "MANDATORY_TASKS_INCOMPLETE"


def test_g03_sensitive_high_confidence_never_auto_resolves() -> None:
    clock = VirtualClock(_T0)
    engine = CanonicalDecisionEngine(clock=clock)
    sensitive_digital = DecisionEvaluationInput(
        case_id="case-sensitive-99",
        packet_id="pkt-sensitive-99",
        packet_version=1,
        expected_epoch=1,
        current_epoch=1,
        department_id="dept-welfare",
        is_sensitive=True,
        is_physical_work=False,
        auto_resolution_allowed=True,
        model_confidence=0.99,
        confidence_threshold=0.80,
        owner_id="officer-55",
    )
    preview = engine.preview(sensitive_digital)
    assert preview.controlling_rule_id == "R01"
    assert preview.recommended_status == "NEEDS_REVIEW"
    assert preview.can_auto_resolve_digital is False


def test_g02_routine_digital_correction_readback_replay_and_mismatch_failure() -> None:
    clock = VirtualClock(_T0)
    store = InMemoryDigitalRecordStore(
        initial_records={("citizen-bill-404", "tariff_code"): "OLD_A"}
    )
    engine = CanonicalDecisionEngine(digital_store=store, clock=clock)

    routine_inp = DecisionEvaluationInput(
        case_id="case-dig-100",
        packet_id="pkt-dig-100",
        packet_version=1,
        expected_epoch=1,
        current_epoch=1,
        department_id="dept-billing",
        is_physical_work=False,
        auto_resolution_allowed=True,
        model_confidence=0.96,
        confidence_threshold=0.85,
        owner_id="officer-88",
    )
    preview = engine.preview(routine_inp)
    assert preview.controlling_rule_id == "R08"
    assert preview.can_auto_resolve_digital is True

    req = DecisionCommitRequest(
        idempotency_key="idem-dig-100",
        actor_kind="AI_SYSTEM",
        actor_id="ai-agent-a08",
        digital_correction=DigitalCorrectionPayload(
            target_record_id="citizen-bill-404",
            field_name="tariff_code",
            new_value="RESIDENTIAL_B",
        ),
    )
    res1 = engine.commit(req, routine_inp)
    assert res1.actor_kind == "AI_SYSTEM"
    assert res1.controlling_rule_id == "R08"
    assert res1.resulting_status == "RESOLVED"
    assert res1.digital_readback_verified is True
    assert res1.digital_effect_receipt is not None
    assert res1.digital_effect_receipt.before_value == "OLD_A"
    assert res1.digital_effect_receipt.readback_value == "RESIDENTIAL_B"
    assert res1.replayed_from_original is False
    assert store.get_record("citizen-bill-404", "tariff_code") == "RESIDENTIAL_B"
    assert store.apply_count == 1
    assert store.readback_count == 1

    # Replay must return exact original commit WITHOUT mutating again
    res2 = engine.commit(req, routine_inp)
    assert res2.replayed_from_original is True
    assert res2.commit_id == res1.commit_id
    assert res2.resolution_identity_id == res1.resolution_identity_id
    assert store.apply_count == 1

    # Read-back mismatch MUST fail closed and never mark RESOLVED
    bad_store = InMemoryDigitalRecordStore(
        initial_records={("citizen-bill-505", "tariff_code"): "OLD_X"},
        injected_readback_mismatch={("citizen-bill-505", "tariff_code"): "STALE_CORRUPT_VALUE"},
    )
    bad_engine = CanonicalDecisionEngine(digital_store=bad_store, clock=clock)
    with pytest.raises(DigitalCorrectionMismatchError):
        bad_engine.commit(
            DecisionCommitRequest(
                idempotency_key="idem-bad-readback",
                actor_kind="AI_SYSTEM",
                actor_id="ai-agent-a08",
                digital_correction=DigitalCorrectionPayload(
                    target_record_id="citizen-bill-505",
                    field_name="tariff_code",
                    new_value="EXPECTED_NEW",
                ),
            ),
            routine_inp.model_copy(update={"case_id": "case-dig-505", "packet_id": "pkt-dig-505"}),
        )
    assert bad_engine.get_commits_for_case("case-dig-505") == []
    assert bad_engine.audit_events[-1]["event"] == "DIGITAL_CORRECTION_READBACK_MISMATCH"
