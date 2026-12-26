"""B05 tests covering G07, X21 (exact cutoff race), and X22 (day-5 replacement, no SLA reset)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.features.v4_consultation import ConsultationCycleService
from contracts.v4 import ContractRejectionError, VirtualClock


def test_x21_exact_cutoff_race_late_reply_and_immediate_denial() -> None:
    clock = VirtualClock()
    svc = ConsultationCycleService(clock=clock.now)
    t0 = clock.now()
    sla_due = t0 + timedelta(days=5)
    cycle = svc.open_cycle(
        case_id="case-w1",
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=["case-w1"],
        notice_verified_at=t0,
        proof_accessible_at=t0,
        official_sla_due_at=sla_due,
        acknowledgement_due_at=t0 + timedelta(hours=24),
        committed_completion_at=t0 + timedelta(days=4),
    )

    # Exact deadline instant counts as on-time.
    on_time = svc.submit_reply(
        cycle_id=cycle.cycle_id,
        case_id="case-w1",
        owner_user_id="cit-1",
        expected_case_owner_id="cit-1",
        epoch=1,
        outcome="unresolved",
        server_received_at=cycle.citizen_due_at,
    )
    assert on_time.reply.is_late is False
    assert on_time.reply.is_effective is True
    assert on_time.immediate_work_required is True

    # 1 second past cutoff is preserved as late & triggers re-evaluation without erasing history.
    late = svc.submit_reply(
        cycle_id=cycle.cycle_id,
        case_id="case-w1",
        owner_user_id="cit-1",
        expected_case_owner_id="cit-1",
        epoch=1,
        outcome="confirm",
        server_received_at=cycle.citizen_due_at + timedelta(seconds=1),
    )
    assert late.reply.is_late is True
    assert late.reply.is_effective is False
    assert late.triggers_stale_packet_recheck is True
    assert len(svc.get_reply_history(cycle.cycle_id)) == 2

    # Finalizing expiry preserves the effective on-time denial (never overwrites with timed_out).
    clock.advance(days=8)
    final = svc.finalize_expired_cycle(cycle.cycle_id)
    assert final[0].outcome == "unresolved"


def test_x22_day_five_replacement_creates_fresh_round_without_silent_sla_reset() -> None:
    clock = VirtualClock()
    svc = ConsultationCycleService(clock=clock.now)
    t0 = clock.now()
    sla_due = t0 + timedelta(days=6)
    c1 = svc.open_cycle(
        case_id="case-r1",
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=["case-r1", "case-r2"],
        notice_verified_at=t0,
        proof_accessible_at=t0,
        official_sla_due_at=sla_due,
        acknowledgement_due_at=t0 + timedelta(hours=24),
        committed_completion_at=t0 + timedelta(days=4),
    )

    clock.advance(days=5)
    c2 = svc.replace_evidence_and_open_fresh_round(
        prior_cycle_id=c1.cycle_id,
        new_evidence_version=2,
        new_notice_verified_at=clock.now(),
        new_proof_accessible_at=clock.now(),
    )
    assert c2.prior_cycle_id == c1.cycle_id
    assert c2.official_sla_due_at == sla_due  # Official SLA NOT reset!
    assert c2.citizen_due_at == clock.now() + timedelta(days=7)
    assert svc.get_cycle(c1.cycle_id).status == "REPLACED"

    # Replies targeting the replaced cycle must be rejected cleanly.
    with pytest.raises(ContractRejectionError) as exc:
        svc.submit_reply(
            cycle_id=c1.cycle_id,
            case_id="case-r1",
            owner_user_id="cit-1",
            expected_case_owner_id="cit-1",
            epoch=1,
            outcome="confirm",
        )
    assert exc.value.code == "STALE_REVISION"
