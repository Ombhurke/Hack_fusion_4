"""Phase 3 focused offline tests: ownership binding, waiver semantics, lock-free planner sweep,
explicit dispatch origin, pre-dispatch fences, and lab mock receipts (zero live calls/DB writes).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.features.contractor_automation import service as g3_service
from app.features.voice_bridge.store import _load_planner_module
from app.features.work_orders.unified_binding import (
    CaseWorkOrderBinding,
    CommunicationCommand,
    EffectivePolicyDecision,
    IncidentSnapshot,
    build_lab_mock_receipt,
    evaluate_pre_dispatch_fences,
    resolve_intervention_scope_key,
)


def _base_command(**overrides: Any) -> CommunicationCommand:
    gid = overrides.pop("grievance_id", uuid.uuid4())
    aid = overrides.pop("contractor_assignment_id", uuid.uuid4())
    base: dict[str, Any] = {
        "command_id": "cmd-idem-001",
        "case_ref": "LS-2026-PH3001",
        "grievance_id": gid,
        "origin_kind": "contractor_assignment",
        "channel": "whatsapp",
        "purpose": "work_order_dispatch",
        "recipient_scope": "contractor",
        "recipient_ref": "contact-001",
        "case_version": 2,
        "workflow_epoch": 1,
        "policy_version": "v2",
        "order_version": 3,
        "contractor_assignment_id": aid,
        "consent_confirmed": True,
        "approved_by_user_id": uuid.uuid4(),
        "requires_officer_approval": True,
    }
    base.update(overrides)
    return CommunicationCommand(**base)


def test_intervention_scope_key_preserves_single_order_for_confirmed_incident() -> None:
    gid_a = uuid.uuid4()
    gid_b = uuid.uuid4()
    confirmed = IncidentSnapshot(
        incident_id="INC-2026-POTHOLE-1",
        incident_version=1,
        root_case_ref="LS-2026-A",
        department_code="D001",
        category_id="C001",
        match_decision="CONFIRMED_SHARED_DEFECT",
        member_case_refs=("LS-2026-A", "LS-2026-B"),
    )
    assert resolve_intervention_scope_key(grievance_id=gid_a, incident=confirmed) == "incident:INC-2026-POTHOLE-1"
    assert resolve_intervention_scope_key(grievance_id=gid_b, incident=confirmed) == "incident:INC-2026-POTHOLE-1"

    ambiguous = IncidentSnapshot(
        incident_id="INC-2026-AMB-1",
        incident_version=1,
        root_case_ref="LS-2026-A",
        department_code="D001",
        category_id="C001",
        match_decision="AMBIGUOUS_REVIEW",
    )
    assert resolve_intervention_scope_key(grievance_id=gid_a, incident=ambiguous) == f"case:{gid_a}"
    assert resolve_intervention_scope_key(grievance_id=gid_b, incident=ambiguous) == f"case:{gid_b}"


def test_effective_policy_preserves_official_evidence_modes() -> None:
    for mode in ("before_after", "officer_note", "photo", "paired_photo_and_document"):
        pol = EffectivePolicyDecision(
            policy_snapshot_id=f"snap-{mode}",
            policy_version="v3",
            category_id="C001",
            department_id=uuid.uuid4(),
            department_code="D001",
            taluka_code="Nanded",
            effective_sla_days=3,
            evidence_mode=mode,
            is_sensitive=False,
            identity_hiding=False,
            auto_resolution_allowed=False,
            requires_human_review=True,
            outcome="AUTHORIZED",
        )
        assert pol.evidence_mode == mode


def test_pre_dispatch_fences_enforce_versions_origin_consent_approval_and_lab_mock() -> None:
    cmd = _base_command()
    ok = evaluate_pre_dispatch_fences(
        cmd,
        current_case_version=2,
        current_workflow_epoch=1,
        current_policy_version="v2",
        current_order_version=3,
        recipient_verified=True,
    )
    assert ok.allowed is True and ok.reason_code == "AUTHORIZED"

    assert (
        evaluate_pre_dispatch_fences(
            cmd,
            current_case_version=3,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=True,
        ).reason_code
        == "STALE_CASE_VERSION"
    )
    assert (
        evaluate_pre_dispatch_fences(
            cmd,
            current_case_version=2,
            current_workflow_epoch=2,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=True,
        ).reason_code
        == "STALE_WORKFLOW_EPOCH"
    )
    assert (
        evaluate_pre_dispatch_fences(
            cmd,
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v3",
            current_order_version=3,
            recipient_verified=True,
        ).reason_code
        == "STALE_POLICY_VERSION"
    )
    assert (
        evaluate_pre_dispatch_fences(
            cmd,
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=4,
            recipient_verified=True,
        ).reason_code
        == "STALE_ORDER_VERSION"
    )
    assert (
        evaluate_pre_dispatch_fences(
            _base_command(origin_kind="unverified_legacy"),
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=True,
        ).reason_code
        == "AMBIGUOUS_DISPATCH_ORIGIN"
    )
    gid = uuid.uuid4()
    assert (
        evaluate_pre_dispatch_fences(
            _base_command(grievance_id=gid, contractor_assignment_id=gid),
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=True,
        ).reason_code
        == "INVALID_ASSIGNMENT_EQUALS_GRIEVANCE"
    )
    assert (
        evaluate_pre_dispatch_fences(
            _base_command(consent_confirmed=False),
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=True,
        ).reason_code
        == "CONSENT_REQUIRED"
    )
    assert (
        evaluate_pre_dispatch_fences(
            _base_command(approved_by_user_id=None),
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=True,
        ).reason_code
        == "APPROVAL_REQUIRED"
    )

    # Lab mock policy refuses real channels and emits synthetic mock receipt only.
    assert (
        evaluate_pre_dispatch_fences(
            _base_command(lab_mock_only=True, channel="whatsapp", mock_webhook_id="mock_01"),
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=False,
        ).reason_code
        == "LAB_MOCK_ONLY_POLICY"
    )
    mock_cmd = _base_command(lab_mock_only=True, channel="mock", mock_webhook_id="mock_wh_42")
    assert (
        evaluate_pre_dispatch_fences(
            mock_cmd,
            current_case_version=2,
            current_workflow_epoch=1,
            current_policy_version="v2",
            current_order_version=3,
            recipient_verified=False,
        ).reason_code
        == "AUTHORIZED_LAB_MOCK"
    )
    rcpt = build_lab_mock_receipt(mock_cmd)
    assert rcpt.delivery_status == "MOCK_DELIVERED"
    assert rcpt.proof_verified is False
    assert rcpt.contractor_accepted is False


def test_sweep_confirmation_never_calls_twilio_under_db_lock_and_uses_planner(
    tmp_path: Path,
) -> None:
    aid = uuid.uuid4()
    gid = uuid.uuid4()
    off_id = uuid.uuid4()
    lock_active = {"held": False}
    planner_called_while_locked: list[bool] = []

    planner_mod = _load_planner_module()
    planner = planner_mod.CallPlannerStore(tmp_path / "calls.sqlite3")
    real_enqueue = planner.plan_and_enqueue

    def _spy_enqueue(signal: Any, **kw: Any) -> dict[str, Any]:
        planner_called_while_locked.append(lock_active["held"])
        return real_enqueue(signal, **kw)

    planner.plan_and_enqueue = _spy_enqueue  # type: ignore[method-assign]

    fake_conn = MagicMock()
    results = [
        MagicMock(fetchall=MagicMock(return_value=[(aid, gid, "LS-2026-SWEEP1", off_id, "+919665486040", 0, 2, None)])),
        MagicMock(),  # policy snapshot savepoint
        MagicMock(fetchone=MagicMock(return_value=("V4",))),
        MagicMock(),  # release savepoint
        MagicMock(
            fetchone=MagicMock(
                return_value=(
                    uuid.uuid4(),
                    aid,
                    gid,
                    "CONTRACTOR",
                    "PHONE_CALL",
                    "PHONE_FALLBACK",
                    "+919****6040",
                    "Subj",
                    "Body",
                    "QUEUED",
                    "voice_planner",
                    None,
                    "QUEUED_FOR_PLANNER",
                    "Deferred",
                    1,
                    datetime.now(UTC),
                )
            )
        ),
        MagicMock(),  # INSERT INTO app.outbox_events
        MagicMock(),  # INSERT INTO app.workflow_jobs
        MagicMock(),  # UPDATE app.contractor_assignments
    ]
    fake_conn.execute.side_effect = results

    @contextmanager
    def _locked_tx(_settings: Any = None, **_kw: Any) -> Iterator[Any]:
        lock_active["held"] = True
        try:
            yield fake_conn
        finally:
            lock_active["held"] = False

    cfg = Settings(_env_file=None, voice_integration_enabled=True, voice_live_calls_enabled=False)  # type: ignore[call-arg]
    with (
        patch("app.features.contractor_automation.service.open_backend_service_transaction", _locked_tx),
        patch("app.features.contractor_automation.transports._build_twilio_client") as twilio_mock,
    ):
        res = g3_service.sweep_confirmation_timeouts_and_calls(cfg, planner_store=planner)

    # Zero direct Twilio calls; durable outbox + job persisted atomically inside tx;
    # zero in-memory post-commit handoff (worker claims from app.workflow_jobs!).
    twilio_mock.assert_not_called()
    assert lock_active["held"] is False
    assert planner_called_while_locked == []
    assert any("INSERT INTO app.outbox_events" in str(c.args[0]) for c in fake_conn.execute.call_args_list)
    assert any("INSERT INTO app.workflow_jobs" in str(c.args[0]) for c in fake_conn.execute.call_args_list)
    assert res.scanned_count == 1
    assert res.calls_attempted == 0
    assert res.calls_unconfigured == 1
    assert res.calls_sent == 0

    # Duplicate sweep invocation is idempotent using distinct contractor_confirmation event_kind.
    res2_sig = planner_mod.CaseSignal(
        case_ref="LS-2026-SWEEP1",
        case_version=1,
        event_kind="contractor_confirmation",
        authorized_phone="+919665486040",
        phone_verified=False,
        consent_active=False,
    )
    first_enq = real_enqueue(res2_sig)
    assert first_enq["status"] == "suppressed"
    dup = real_enqueue(res2_sig)
    assert dup["status"] == "suppressed"
    assert dup["duplicate"] is True


def test_case_work_order_binding_preserves_explicit_origin() -> None:
    binding = CaseWorkOrderBinding(
        grievance_id=uuid.uuid4(),
        case_ref="LS-2026-BND1",
        v4_thread_id=uuid.uuid4(),
        v4_task_id="task-1",
        work_order_id=uuid.uuid4(),
        contractor_assignment_id=uuid.uuid4(),
        case_version=1,
        workflow_epoch=1,
        order_version=1,
        policy_version="v1",
        origin_kind="contractor_assignment",
        idempotency_key="bind-1",
    )
    assert binding.contractor_assignment_id != binding.grievance_id
    assert binding.origin_kind == "contractor_assignment"
