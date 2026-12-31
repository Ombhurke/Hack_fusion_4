"""Ticket A09 verification tests: G10, G11, X24, X29, policy profiles & recurrence."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

import pytest

from app.core.config import Settings
from app.features.reassignment import RosterOfficerCandidate
from app.services.feedback_dispute_service import (
    ContestO3TransitionAdapter,
    PendingO3TransitionAdapter,
    get_dispute_transition_port,
)
from app.services.v4_dispute_reopen import (
    DisputeCaseSnapshot,
    DisputeOwnershipError,
    DisputeSubmissionCommand,
    V4DisputeAndReopenService,
)
from contracts.v4.c6_recurrence_and_reopen import C6RecurrenceOrDisputeEvent
from contracts.v4.common import PILOT_FREEZE_INSTANT, VirtualClock

_T0 = PILOT_FREEZE_INSTANT
_ORIG_CREATED = _T0 - timedelta(days=14)


def _base_case(**overrides: object) -> DisputeCaseSnapshot:
    defaults: dict[str, object] = {
        "case_id": "case-a09-001",
        "citizen_owner_id": "cit-owner-1",
        "department_id": "dept-water",
        "area_id": "ward-4",
        "status": "RESOLVED",
        "current_epoch": 1,
        "current_resolution_id": "res-v1-001",
        "original_created_at": _ORIG_CREATED,
        "owner_id": "off-1",
        "prior_owner_ids": [],
        "attempt_count": 2,
        "confirmed_dispute_count": 0,
        "max_repair_loops": 1,
        "active_timer_ids": ["timer-b05-1"],
        "active_approval_ids": ["apr-c5-1"],
        "active_work_order_ids": ["wo-old-1"],
    }
    defaults.update(overrides)
    return DisputeCaseSnapshot(**defaults)  # type: ignore[arg-type]


def test_g10_replay_identical_and_stale_dispute_exactly_one_reopen() -> None:
    clock = VirtualClock(_T0)
    svc = V4DisputeAndReopenService(clock=clock)
    roster = [
        RosterOfficerCandidate(
            officer_id="off-1",
            department_id="dept-water",
            area_id="ward-4",
            open_workload=3,
        ),
        RosterOfficerCandidate(
            officer_id="off-2",
            department_id="dept-water",
            area_id="ward-4",
            open_workload=1,
        ),
    ]
    svc.register_case(_base_case(), roster=roster)

    cmd1 = DisputeSubmissionCommand(
        dispute_id="disp-101",
        idempotency_key="idem-disp-101",
        actor_citizen_id="cit-owner-1",
        case_id="case-a09-001",
        claimed_resolution_id="res-v1-001",
        claimed_epoch=1,
        policy_profile="contest",
        reason="Leak restarted two days after repair.",
        evidence_ids=["ev-photo-1"],
    )
    res1 = svc.submit_or_replay_dispute(cmd1)
    assert res1.reopen_applied is True
    assert res1.action_taken == "REOPENED"
    assert res1.prior_epoch == 1
    assert res1.new_epoch == 2
    assert res1.fresh_consultation_possible is True
    assert res1.preserved_created_at == _ORIG_CREATED
    assert res1.preserved_attempt_count == 2
    assert res1.cancelled_timer_ids == ["timer-b05-1"]
    assert res1.cancelled_approval_ids == ["apr-c5-1"]
    assert res1.cancelled_work_order_ids == ["wo-old-1"]
    assert res1.continuation_event_id == "cont_reopen_case-a09-001_e2"
    assert res1.reassignment_selection is not None
    assert res1.reassignment_selection.selected_owner_id == "off-2"
    assert res1.reassignment_selection.prior_owner_excluded is True
    assert res1.c6_event is not None
    assert res1.c6_event.outcome == "REOPENED_NEW_EPOCH"
    assert res1.c6_event.no_fanout_reopening is True

    # Replay second identical dispute -> exact original receipt, no epoch bump
    res2 = svc.submit_or_replay_dispute(cmd1)
    assert res2.replayed_from_original is True
    assert res2.receipt_id == res1.receipt_id
    assert res2.new_epoch == 2
    assert svc.get_case("case-a09-001").current_epoch == 2

    # Replay with new key against stale epoch 1 -> REJECTED_STALE_OR_DUPLICATE
    stale_res = svc.submit_or_replay_dispute(
        cmd1.model_copy(
            update={"dispute_id": "disp-102-stale", "idempotency_key": "idem-disp-102-stale"}
        )
    )
    assert stale_res.reopen_applied is False
    assert stale_res.action_taken == "REJECTED_STALE_OR_DUPLICATE"
    assert svc.get_case("case-a09-001").current_epoch == 2


def test_g11_x29_expired_conflict_single_prior_and_unstaffed_queue() -> None:
    clock = VirtualClock(_T0)

    # 1. Expired target + conflicted alternative -> single eligible prior officer retained (X29)
    svc = V4DisputeAndReopenService(clock=clock)
    svc.register_case(
        _base_case(case_id="case-x29", owner_id="off-prior"),
        roster=[
            RosterOfficerCandidate(
                officer_id="off-expired",
                department_id="dept-water",
                area_id="ward-4",
                expired=True,
            ),
            RosterOfficerCandidate(
                officer_id="off-conflict",
                department_id="dept-water",
                area_id="ward-4",
                conflicted=True,
                conflict_reason="PRIOR_REVIEW_CONFLICT",
            ),
            RosterOfficerCandidate(
                officer_id="off-prior",
                department_id="dept-water",
                area_id="ward-4",
                conflicted=False,
            ),
        ],
    )
    x29_res = svc.submit_or_replay_dispute(
        DisputeSubmissionCommand(
            dispute_id="disp-x29",
            idempotency_key="idem-x29",
            actor_citizen_id="cit-owner-1",
            case_id="case-x29",
            claimed_resolution_id="res-v1-001",
            claimed_epoch=1,
            reason="Verified failed repair with only one active officer.",
        )
    )
    assert x29_res.reassignment_selection is not None
    assert x29_res.reassignment_selection.retained_prior_owner is True
    assert x29_res.reassignment_selection.selected_owner_id == "off-prior"
    assert x29_res.reassignment_selection.excluded_reasons["off-expired"] == "EXPIRED_TARGET"
    assert (
        x29_res.reassignment_selection.excluded_reasons["off-conflict"] == "PRIOR_REVIEW_CONFLICT"
    )

    # 2. Prior officer ALSO conflicted and no alternatives -> named supervisor queue escalation
    svc.register_case(
        _base_case(case_id="case-unstaffed", owner_id="off-bad-prior"),
        roster=[
            RosterOfficerCandidate(
                officer_id="off-bad-prior",
                department_id="dept-water",
                area_id="ward-4",
                conflicted=True,
            ),
            RosterOfficerCandidate(
                officer_id="off-other-ward",
                department_id="dept-water",
                area_id="ward-99",
            ),
        ],
    )
    esc_res = svc.submit_or_replay_dispute(
        DisputeSubmissionCommand(
            dispute_id="disp-unstaffed",
            idempotency_key="idem-unstaffed",
            actor_citizen_id="cit-owner-1",
            case_id="case-unstaffed",
            claimed_resolution_id="res-v1-001",
            claimed_epoch=1,
            reason="Prior officer conflicted; no local alternative available.",
        )
    )
    assert esc_res.action_taken == "ESCALATED_UNSTAFFED_QUEUE"
    assert esc_res.reassignment_selection is not None
    assert esc_res.reassignment_selection.selected_owner_id is None
    assert esc_res.reassignment_selection.escalated_supervisor_queue == (
        "supervisor-queue:dept-water:ward-4"
    )
    assert esc_res.c6_event is not None
    assert esc_res.c6_event.outcome == "ESCALATED_UNSTAFFED_QUEUE"


def test_x24_repeat_failure_municipality_profile_pre_resolution_and_missing_attachment() -> None:
    clock = VirtualClock(_T0)
    svc = V4DisputeAndReopenService(clock=clock)

    # Ownership guard
    svc.register_case(_base_case(case_id="case-auth"))
    with pytest.raises(DisputeOwnershipError):
        svc.submit_or_replay_dispute(
            DisputeSubmissionCommand(
                dispute_id="disp-unauth",
                idempotency_key="idem-unauth",
                actor_citizen_id="cit-stranger",
                case_id="case-auth",
                claimed_resolution_id="res-v1-001",
                claimed_epoch=1,
                reason="Unauthorized user dispute.",
            )
        )

    # Pre-resolution denial routes to reassessment
    svc.register_case(_base_case(case_id="case-pre-res", status="IN_PROGRESS"))
    pre_res = svc.submit_or_replay_dispute(
        DisputeSubmissionCommand(
            dispute_id="disp-pre",
            idempotency_key="idem-pre",
            actor_citizen_id="cit-owner-1",
            case_id="case-pre-res",
            claimed_resolution_id="res-v1-001",
            claimed_epoch=1,
            reason="Claimed work never started.",
        )
    )
    assert pre_res.action_taken == "ROUTED_TO_REASSESSMENT"
    assert pre_res.reopen_applied is False

    # Missing required attachment requests correction without changing epoch
    svc.register_case(_base_case(case_id="case-corr"))
    corr_res = svc.submit_or_replay_dispute(
        DisputeSubmissionCommand(
            dispute_id="disp-corr",
            idempotency_key="idem-corr",
            actor_citizen_id="cit-owner-1",
            case_id="case-corr",
            claimed_resolution_id="res-v1-001",
            claimed_epoch=1,
            reason="Attachment missing.",
            requires_evidence_attachment=True,
            evidence_ids=[],
        )
    )
    assert corr_res.action_taken == "CORRECTION_REQUESTED"
    assert corr_res.new_epoch == 1

    # Municipality profile routes dispute to supervisor review without direct reopen
    svc.register_case(_base_case(case_id="case-muni"))
    muni_res = svc.submit_or_replay_dispute(
        DisputeSubmissionCommand(
            dispute_id="disp-muni",
            idempotency_key="idem-muni",
            actor_citizen_id="cit-owner-1",
            case_id="case-muni",
            claimed_resolution_id="res-v1-001",
            claimed_epoch=1,
            policy_profile="municipality",
            reason="Municipal policy preserves supervisor gate.",
        )
    )
    assert muni_res.action_taken == "ROUTED_TO_SUPERVISOR_REVIEW"
    assert muni_res.reopen_applied is False
    assert muni_res.requires_independent_review is True

    # X24 repeated confirmed failure under contest profile escalates to independent review
    svc.register_case(
        _base_case(
            case_id="case-x24",
            current_epoch=2,
            current_resolution_id="res-v2-002",
            confirmed_dispute_count=1,
            max_repair_loops=1,
        )
    )
    x24_res = svc.submit_or_replay_dispute(
        DisputeSubmissionCommand(
            dispute_id="disp-x24",
            idempotency_key="idem-x24",
            actor_citizen_id="cit-owner-1",
            case_id="case-x24",
            claimed_resolution_id="res-v2-002",
            claimed_epoch=2,
            policy_profile="contest",
            reason="Repair failed a second time after reopen.",
        )
    )
    assert x24_res.action_taken == "ROUTED_TO_SUPERVISOR_REVIEW"
    assert x24_res.requires_independent_review is True
    assert x24_res.new_epoch == 2


def test_recurrence_link_preserves_siblings_without_fanout() -> None:
    clock = VirtualClock(_T0)
    svc = V4DisputeAndReopenService(clock=clock)
    svc.register_case(_base_case(case_id="case-rec-target"))
    svc.register_case(_base_case(case_id="case-rec-sibling", owner_id="off-sib"))

    cand = C6RecurrenceOrDisputeEvent(
        dispute_or_recurrence_id="rec-cand-01",
        kind="recurrence_candidate",
        case_id="case-rec-target",
        prior_resolution_id="res-v1-001",
        prior_epoch=1,
        current_epoch=1,
        outcome="ROUTED_TO_SUPERVISOR_REVIEW",
        recorded_at=_T0,
    )
    link_res = svc.link_recurrence_without_fanout(
        candidate=cand, sibling_case_ids=["case-rec-sibling"]
    )
    assert link_res["recurrence_links"] == ["rec-cand-01"]
    assert svc.get_case("case-rec-sibling").status == "RESOLVED"
    assert svc.get_case("case-rec-sibling").current_epoch == 1
    assert svc.get_case("case-rec-sibling").owner_id == "off-sib"


def test_policy_adapter_selection_and_no_supervisor_impersonation() -> None:
    assert isinstance(
        get_dispute_transition_port(Settings(dispute_policy_profile="municipality")),
        PendingO3TransitionAdapter,
    )
    contest_port = get_dispute_transition_port(Settings(dispute_policy_profile="contest"))
    assert isinstance(contest_port, ContestO3TransitionAdapter)
    assert contest_port.integration_status == "CONNECTED"

    # Verify ContestO3TransitionAdapter transitions RESOLVED -> REOPENED with actor_kind="system"
    # and actor_role="officer" (never spoofing supervisor).
    captured: list[dict[str, object]] = []

    class _DummyConn:
        def execute(self, _sql: str, _params: object) -> object:
            class _R:
                def fetchone(self) -> tuple[str]:
                    return ("RESOLVED",)

            return _R()

    @contextmanager
    def _noop_ctx():
        yield

    with patch("app.features.status_transitions.service.apply_status_transition_in_tx") as mock_o3:
        mock_o3.return_value = type(
            "_Resp", (), {"status_history_id": uuid.UUID("00000000-0000-4000-8000-000000001234")}
        )()
        res = contest_port.request_reopen_from_dispute(
            _DummyConn(),  # type: ignore[arg-type]
            grievance_id=uuid.uuid4(),
            dispute_id=uuid.uuid4(),
            actor_user_id=uuid.uuid4(),
            dispute_reason="Leak returned",
        )
        captured.append(dict(mock_o3.call_args.kwargs))

    assert res.transition_applied is True
    assert captured[0]["actor_role"] == "officer"
    assert captured[0]["actor_kind"] == "system"
