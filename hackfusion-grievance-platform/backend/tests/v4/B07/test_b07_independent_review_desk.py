"""B07 tests covering G09 and X24 (conflicts, missing reviewer, stale, repeat denials)."""

from __future__ import annotations

import pytest

from app.features.v4_review import IndependentReviewDeskService
from contracts.v4 import (
    C5DecisionPacket,
    ContractRejectionError,
    VirtualClock,
    compute_c5_packet_digest,
)


def _packet(pid: str, *, version: int = 1, blockers: list[str] | None = None) -> C5DecisionPacket:
    b = blockers or ["R04_DISSENT"]
    digest = compute_c5_packet_digest(
        packet_id=pid,
        version=version,
        case_id="case-rev-1",
        epoch=1,
        rule_id="R06",
        blockers=b,
    )
    return C5DecisionPacket(
        packet_id=pid,
        version=version,
        case_id="case-rev-1",
        epoch=1,
        rule_id="R06",
        blockers=b,
        allowed_actions=["accept", "request_correction", "require_site_inspection", "escalate"],
        digest=digest,
        requires_independent_review=True,
    )


def test_g09_conflict_unauthorized_stale_and_no_reviewer_hold() -> None:
    clock = VirtualClock()
    svc = IndependentReviewDeskService(clock=clock.now)
    pkt = _packet("pkt-1")

    # No non-conflicted reviewer -> HOLD_NO_REVIEWER + due supervisor action
    held = svc.enqueue_packet(
        pkt, prior_owner_ids={"off-1"}, eligible_reviewer_ids={"off-1"}
    )
    assert held.status == "HOLD_NO_REVIEWER"
    assert held.due_supervisor_action is True
    assert held.can_close_physical_alone is False

    # Re-enqueue with independent reviewer
    svc.enqueue_packet(
        pkt, prior_owner_ids={"off-1"}, eligible_reviewer_ids={"off-1", "ind-rev-1"}
    )
    with pytest.raises(ContractRejectionError) as exc_conf:
        svc.submit_decision(
            packet_id="pkt-1",
            reviewer_id="off-1",
            reviewer_role="supervisor",
            decision="accept",
            rationale="Attempted self-approval.",
            matching_digest=pkt.digest,
            packet_version=1,
        )
    assert exc_conf.value.code == "POLICY_RESTRICTED"

    with pytest.raises(ContractRejectionError) as exc_digest:
        svc.submit_decision(
            packet_id="pkt-1",
            reviewer_id="ind-rev-1",
            reviewer_role="independent_reviewer",
            decision="accept",
            rationale="Stale digest test.",
            matching_digest="0" * 64,
            packet_version=1,
        )
    assert exc_digest.value.code == "DIGEST_MISMATCH"

    receipt = svc.submit_decision(
        packet_id="pkt-1",
        reviewer_id="ind-rev-1",
        reviewer_role="independent_reviewer",
        decision="require_site_inspection",
        rationale="Side-by-side comparison requires site check.",
        matching_digest=pkt.digest,
        packet_version=1,
    )
    assert receipt.matching_digest == pkt.digest
    # Material change invalidates prior review
    stale = svc.mark_stale_on_material_change("pkt-1")
    assert stale.status == "STALE"
    assert stale.latest_receipt is None


def test_x24_second_failed_repair_routes_to_formal_adjudication() -> None:
    svc = IndependentReviewDeskService()
    pkt = _packet("pkt-repeat", blockers=["REPEAT_FAILURE"])
    entry = svc.enqueue_packet(
        pkt,
        prior_owner_ids={"off-1"},
        eligible_reviewer_ids={"adj-1"},
        prior_failed_repairs=2,
    )
    assert entry.status == "FORMAL_ADJUDICATION"
    assert entry.formal_adjudication_required is True
    assert entry.due_supervisor_action is True
