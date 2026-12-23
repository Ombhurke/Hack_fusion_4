"""Combined cross-developer integration tests verifying real D1 <-> D2 <-> D3 wiring."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from app.core.auth import AuthenticatedCitizen
from app.features.ai_case.d2_handoff_scenarios import build_sanitized_d1_demo_inputs
from app.features.department_ai.approval_service import AiApprovalService
from app.features.department_ai.continuation_service import get_continuation_service
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    ApprovalDecisionRequest,
)
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    evaluate_proactive_triggers,
)
from app.features.department_ai.work_execution_service import (
    build_work_execution_system_prompt,
)


def _make_approval(*, status: str, expected_version: int = 1) -> AiActionApprovalRecord:
    now = datetime.now(UTC)
    gid = uuid4()
    return AiActionApprovalRecord(
        id=uuid4(),
        grievance_id=gid,
        tracking_ref="LS-2026-COMB",
        department_id=uuid4(),
        department_name="Water Supply Department",
        work_item_id=None,
        requesting_employee_name="Water AI",
        tool_name="status.propose",
        action_type="PROPOSE_STATUS_TRANSITION",
        target_id=str(gid),
        action_payload={"target_status": "IN_PROGRESS"},
        action_digest="a" * 64,
        rationale="Move to investigation after valve inspection.",
        expected_case_version=expected_version,
        status=status,  # type: ignore[arg-type]
        expires_at=now,
        execution_idempotency_key=f"appr:{uuid4().hex[:8]}",
        created_at=now,
        updated_at=now,
    )


def test_approval_accept_and_reject_emit_domain_continuation_events() -> None:
    cont = get_continuation_service()
    actor = AuthenticatedCitizen(user_id=uuid4(), email="sup@example.com")

    class _FakeRepo:
        def __init__(self, target_status: str, executed: bool) -> None:
            self._approval = _make_approval(status=target_status)
            self._executed = executed

        def decide_and_execute_approval(self, *_a: object, **_kw: object):
            return self._approval, self._executed, None

        def list_execution_events(self, *_a: object, **_kw: object):
            return []

    svc_accept = AiApprovalService(repo=_FakeRepo("EXECUTED", True))  # type: ignore[arg-type]
    res_acc = svc_accept.decide_approval(
        actor,
        uuid4(),
        ApprovalDecisionRequest(decision="approve", decision_note="Verified field report."),
    )
    rec_acc = cont.get_record(f"approval:{res_acc.approval.id}:accepted")
    assert rec_acc is not None
    # An executed approval with no linked investigation is not a completed run.
    assert rec_acc.status == "waiting_for_intervention"
    assert rec_acc.decision.should_continue is True

    svc_reject = AiApprovalService(repo=_FakeRepo("REJECTED", False))  # type: ignore[arg-type]
    res_rej = svc_reject.decide_approval(
        actor,
        uuid4(),
        ApprovalDecisionRequest(decision="reject", decision_note="Needs more evidence."),
    )
    rec_rej = cont.get_record(f"approval:{res_rej.approval.id}:rejected")
    assert rec_rej is not None
    assert rec_rej.decision.wait_state == "waiting_for_officer"


def test_d2_scrubbed_scenarios_flow_into_d1_proactive_triggers() -> None:
    cases = build_sanitized_d1_demo_inputs()
    assert len(cases) >= 3
    sensitive_case = next(c for c in cases if c["is_sensitive"])
    trig = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id=sensitive_case["scenario_id"],
            grievance_version=1,
            department_id="UNASSIGNED",
            category_id=sensitive_case["expected_category_id"],
            status="TRIAGED",
            assigned_officer_id=None,
            is_sensitive=True,
            identity_hiding=True,
            remaining_hours=6.0,
            sla_total_hours=24.0,
        )
    )
    assert trig.risk_level == "CRITICAL"
    assert trig.requires_ai_investigation is True


def test_d1_prompt_enforces_d3_sensitive_and_no_auto_reject_invariants() -> None:
    prompt = build_work_execution_system_prompt(
        employee_name="Water AI",
        department_code="D002",
        instructions="Follow department SOP.",
        permitted_tools=[],
        is_sensitive=True,
        identity_hiding=True,
        auto_resolution_allowed=False,
    )
    assert "cannot be auto-closed" in prompt
    assert "cannot be rejected" in prompt
    assert "RESTRICTED CASE" in prompt
    assert SimpleNamespace(ok=True).ok is True


def test_unexecuted_domain_continuation_is_queued_not_falsely_completed() -> None:
    from app.features.department_ai.continuation_service import record_domain_continuation

    ev_id = f"queued-check:{uuid4().hex[:8]}"
    decision, should_exec, lifecycle = record_domain_continuation(
        event_id=ev_id,
        grievance_id=str(uuid4()),
        trigger="grievance_version_change",
        previous_version=4,
        current_version=5,
        execution_completed=False,
        enqueue_fn=lambda **_kw: "job-synth-1",
    )
    assert decision.should_continue is True
    assert should_exec is True
    assert lifecycle == "queued_for_reassessment"
