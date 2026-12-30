"""Phase 4 offline acceptance harness (4A/4B/4C/4D): real entrypoints, incident execution,
policy re-evaluation, separated clocks, frozen roster, proof gates, 3-role escalation,
and 100 lightweight isolated queue fixture jobs (zero live calls/messages/hosted writes).
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.features.contractor_automation import service as g3_service
from app.features.contractor_automation.transports import queue_meta_whatsapp
from app.features.v4_workspace.lifecycle_clocks_and_roster import (
    CaseClockSnapshot,
    CitizenCycleResponse,
    FrozenVerificationRoster,
    ProofGateInput,
    build_sanitized_event_envelope,
    evaluate_clock_alerts,
    evaluate_incident_verification_cycle,
    evaluate_proof_gate,
)
from app.features.voice_bridge.store import _load_planner_module
from app.features.work_orders.incident_execution import (
    EligibleFanoutMember,
    ExistingInterventionRef,
    PolicyReevaluationInput,
    bind_or_reuse_shared_intervention,
    plan_safe_group_fanout,
    reevaluate_open_case_for_policy,
)
from app.features.work_orders.schemas import AssignWorkOrderContractorRequest
from app.features.work_orders.unified_binding import (
    EffectivePolicyDecision,
    IncidentSnapshot,
)


def _policy(
    version: str,
    sla_days: int,
    *,
    evidence_mode: str = "before_after",
    sensitive: bool = False,
    auto_ok: bool = False,
) -> EffectivePolicyDecision:
    return EffectivePolicyDecision(
        policy_snapshot_id=f"snap-{version}",
        policy_version=version,
        category_id="C001",
        department_id=uuid.uuid4(),
        department_code="D001",
        taluka_code="Nanded",
        effective_sla_days=sla_days,
        evidence_mode=evidence_mode,
        is_sensitive=sensitive,
        identity_hiding=False,
        auto_resolution_allowed=auto_ok,
        requires_human_review=not auto_ok,
        outcome="AUTHORIZED",
    )


# ---- 4A: Production entrypoints, lab mock, waiver policy & durable voice worker ----


def test_4a_queue_meta_whatsapp_enforces_lab_mock_receipt_without_send() -> None:
    lab_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=True,
        whatsapp_enabled=False,
        whatsapp_send_enabled=False,
    )
    conn = MagicMock()
    out = queue_meta_whatsapp(
        conn,
        lab_cfg,
        audience="CONTRACTOR",
        assignment_id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-MOCK1",
        to_phone="+919665486040",
        body_text="Work order test",
        idempotency_key="cmd-mock-001",
        policy_version="v1",
        expected_case_version=2,
        expected_workflow_epoch=1,
        lab_mock_only=True,
        mock_webhook_id="mock_wh_99",
    )
    assert out.delivery_status == "SKIPPED_SANDBOX_POLICY"
    assert out.provider_name == "lab_mock"
    assert out.provider_message_sid == "mock_wh_99"
    assert out.error_code == "AUTHORIZED_LAB_MOCK"
    # Must persist an honest lab-mode receipt row (never passed off as live delivery).
    assert any("app.contractor_communication_logs" in str(c.args[0]) for c in conn.execute.call_args_list)

    # Caller CANNOT self-select lab_mock_only when server forbids it (strict off or live send on).
    non_lab_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=False,
        whatsapp_enabled=False,
        whatsapp_send_enabled=False,
    )
    forbid_strict = queue_meta_whatsapp(
        conn,
        non_lab_cfg,
        audience="CONTRACTOR",
        assignment_id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-MOCK-DENY1",
        to_phone="+919665486040",
        body_text="Blocked",
        idempotency_key="cmd-mock-deny-1",
        policy_version="v1",
        expected_case_version=1,
        expected_workflow_epoch=1,
        lab_mock_only=True,
        mock_webhook_id="mock_wh_deny1",
    )
    assert forbid_strict.delivery_status == "FAILED"
    assert forbid_strict.error_code == "LAB_MOCK_MODE_FORBIDDEN"

    live_send_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=False,
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
    )
    forbid_live = queue_meta_whatsapp(
        conn,
        live_send_cfg,
        audience="CONTRACTOR",
        assignment_id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-MOCK-DENY2",
        to_phone="+919665486040",
        body_text="Blocked",
        idempotency_key="cmd-mock-deny-2",
        policy_version="v1",
        expected_case_version=1,
        expected_workflow_epoch=1,
        lab_mock_only=True,
        mock_webhook_id="mock_wh_deny2",
    )
    assert forbid_live.delivery_status == "FAILED"
    assert forbid_live.error_code == "LAB_MOCK_MODE_FORBIDDEN"

    # Missing or "unresolved" policy_version rejected (never defaulted).
    no_pol = queue_meta_whatsapp(
        conn,
        lab_cfg,
        audience="CONTRACTOR",
        assignment_id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-MOCK-NOPOL",
        to_phone="+919665486040",
        body_text="Blocked",
        idempotency_key="cmd-mock-nopol",
        policy_version="unresolved",
        expected_case_version=1,
        expected_workflow_epoch=1,
        lab_mock_only=True,
        mock_webhook_id="mock_wh_nopol",
    )
    assert no_pol.delivery_status == "FAILED"
    assert no_pol.error_code == "MISSING_POLICY_VERSION"

    # Missing expected_case_version / workflow_epoch rejected (never defaulted to 1).
    no_ver = queue_meta_whatsapp(
        conn,
        lab_cfg,
        audience="CONTRACTOR",
        assignment_id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-MOCK-NOVER",
        to_phone="+919665486040",
        body_text="Blocked",
        idempotency_key="cmd-mock-nover",
        policy_version="v1",
        lab_mock_only=True,
        mock_webhook_id="mock_wh_nover",
    )
    assert no_ver.delivery_status == "FAILED"
    assert no_ver.error_code == "MISSING_EXPECTED_VERSION_BINDING"

    # Missing assignment_id on lab mock contractor origin fails closed.
    bad = queue_meta_whatsapp(
        conn,
        lab_cfg,
        audience="CONTRACTOR",
        assignment_id=None,
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-MOCK2",
        to_phone="+919665486040",
        body_text="Bad",
        idempotency_key="cmd-mock-002",
        policy_version="v1",
        expected_case_version=1,
        expected_workflow_epoch=1,
        lab_mock_only=True,
        mock_webhook_id="mock_wh_100",
    )
    assert bad.delivery_status == "FAILED"
    assert bad.error_code == "MISSING_ASSIGNMENT_ID"


def test_4a_live_queue_rejects_destination_phone_mismatch_and_unresolved_policy() -> None:
    live_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=False,
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_provider="meta_cloud",
        meta_whatsapp_access_token="tok-test",
        meta_whatsapp_phone_number_id="123456",
        meta_whatsapp_display_number="+919665486040",
        meta_whatsapp_app_secret="test-app-secret",
    )
    gid = uuid.uuid4()
    aid = uuid.uuid4()
    cid = uuid.uuid4()
    dept = uuid.uuid4()
    cit = uuid.uuid4()

    def _make_conn(fc_phone: str) -> MagicMock:
        c = MagicMock()
        tx = MagicMock()
        tx.__enter__ = MagicMock(return_value=None)
        tx.__exit__ = MagicMock(return_value=False)
        c.transaction.return_value = tx
        c.execute.side_effect = [
            MagicMock(fetchone=MagicMock(return_value=("authenticated", ""))),  # previous role
            MagicMock(),  # set_role worker
            MagicMock(
                fetchone=MagicMock(
                    return_value=(dept, 2, cit, cid, 1, "verified", 3, False, False, fc_phone, "")
                )
            ),
            MagicMock(),  # restore role
        ]
        return c

    # Mismatched destination number vs authorized DB contact MUST fail closed.
    mismatch = queue_meta_whatsapp(
        _make_conn("+919665486040"),
        live_cfg,
        audience="CONTRACTOR",
        assignment_id=aid,
        grievance_id=gid,
        tracking_ref="LS-2026-DEST1",
        to_phone="+919999999999",
        body_text="Wrong destination",
        idempotency_key="cmd-dest-mismatch",
        policy_version="v2",
        expected_case_version=2,
        expected_workflow_epoch=1,
        expected_order_version=3,
        approved_by_user_id=uuid.uuid4(),
    )
    assert mismatch.delivery_status == "FAILED"
    assert mismatch.error_code == "DESTINATION_PHONE_MISMATCH"

    # Matching destination but "unresolved" policy_version MUST fail closed.
    unresolved = queue_meta_whatsapp(
        _make_conn("+919665486040"),
        live_cfg,
        audience="CONTRACTOR",
        assignment_id=aid,
        grievance_id=gid,
        tracking_ref="LS-2026-POL1",
        to_phone="+919665486040",
        body_text="Unresolved policy",
        idempotency_key="cmd-pol-unresolved",
        policy_version="unresolved",
        expected_case_version=2,
        expected_workflow_epoch=1,
        expected_order_version=3,
        approved_by_user_id=uuid.uuid4(),
    )
    assert unresolved.delivery_status == "FAILED"
    assert unresolved.error_code == "MISSING_POLICY_VERSION"


def test_4a_waiver_request_requires_explicit_policy_flag_and_reason() -> None:
    req = AssignWorkOrderContractorRequest(
        contractor_contact_id=uuid.uuid4(),
        visit_date=datetime.now(UTC).date(),
        visit_window_start=datetime.strptime("10:00", "%H:%M").time(),
        visit_window_end=datetime.strptime("12:00", "%H:%M").time(),
        resolution_deadline=datetime.now(UTC) + timedelta(days=2),
        await_confirmation=False,
    )
    assert req.waiver_policy_authorized is False
    assert req.waiver_reason is None


@patch("app.features.contractor_automation.safety_helpers.is_within_ist_calling_hours", new=lambda: True)
def test_4a_voice_worker_loads_outbox_and_db_snapshot_and_is_registered(
    tmp_path: Path,
) -> None:
    from app.jobs.workflow_worker import SUPPORTED_BACKGROUND_JOB_TYPES

    assert "contractor_voice_fallback_intent" in SUPPORTED_BACKGROUND_JOB_TYPES

    cfg = Settings(_env_file=None, voice_integration_enabled=True, voice_live_calls_enabled=False)  # type: ignore[call-arg]
    aid = uuid.uuid4()
    gid = uuid.uuid4()
    outbox_payload = {
        "assignment_id": str(aid),
        "grievance_id": str(gid),
        "case_ref": "LS-2026-VJOB1",
        "case_version": 2,
        "workflow_epoch": 1,
        "order_version": 3,
        "policy_version": "v2",
        "objective_type": "contractor_confirmation",
    }

    def _run_with_row(db_row: tuple | None, *, ob_payload: dict | None = outbox_payload) -> dict:
        fake_conn = MagicMock()
        fake_conn.execute.side_effect = [
            MagicMock(fetchone=MagicMock(return_value=(ob_payload,) if ob_payload is not None else None)),
            MagicMock(fetchone=MagicMock(return_value=db_row)),
        ]

        @contextmanager
        def _tx(_settings=None, **_kw):
            yield fake_conn

        with patch("app.features.contractor_automation.service.open_backend_service_transaction", _tx):
            return g3_service.process_contractor_voice_fallback_job(
                cfg,
                idempotency_key="voice_fallback:test:1",
            )

    # Missing outbox payload (e.g. incomplete job) fails closed.
    miss = _run_with_row(None, ob_payload=None)
    assert miss["outcome"] == "MISSING_DURABLE_OUTBOX_INTENT" and miss["called"] is False

    # Unknown transport outcome NEVER redials.
    unk = _run_with_row(("LS-2026-VJOB1", 2, 1, 3, "PENDING_CONFIRMATION", "UNKNOWN_PENDING_RECONCILE", "+919665486040", "opted_in"))
    assert unk["outcome"] == "blocked_unknown_reconcile" and unk["called"] is False

    # Already-replaced / non-pending assignment rejected cleanly.
    done = _run_with_row(("LS-2026-VJOB1", 2, 1, 3, "REASSIGNED", "", "+919665486040", "opted_in"))
    assert done["outcome"] == "ASSIGNMENT_NO_LONGER_PENDING" and done["called"] is False

    # Stale order version rejected against fresh DB snapshot!
    stale = _run_with_row(("LS-2026-VJOB1", 2, 1, 4, "PENDING_CONFIRMATION", "", "+919665486040", "opted_in"))
    assert stale["outcome"] == "STALE_ORDER_VERSION" and stale["called"] is False

    # Missing dedicated voice consent blocks call honestly (contractor phone != voice consent!).
    nocons = _run_with_row(("LS-2026-VJOB1", 2, 1, 3, "PENDING_CONFIRMATION", "", "+919665486040", "opted_in"))
    assert nocons["outcome"] in {"RECIPIENT_NOT_VERIFIED", "CONSENT_REQUIRED"} and nocons["called"] is False

    # Missing or "unresolved" policy_version in outbox payload fails closed.
    bad_pol_payload = {**outbox_payload, "policy_version": "unresolved"}
    bad_pol = _run_with_row(
        ("LS-2026-VJOB1", 2, 1, 3, "PENDING_CONFIRMATION", "", "+919665486040", "opted_in"),
        ob_payload=bad_pol_payload,
    )
    assert bad_pol["outcome"] == "MISSING_POLICY_VERSION" and bad_pol["called"] is False

    none_pol_payload = {**outbox_payload, "policy_version": None}
    none_pol = _run_with_row(
        ("LS-2026-VJOB1", 2, 1, 3, "PENDING_CONFIRMATION", "", "+919665486040", "opted_in"),
        ob_payload=none_pol_payload,
    )
    assert none_pol["outcome"] == "MISSING_POLICY_VERSION" and none_pol["called"] is False


# ---- 4B: Shared incident execution, safe fanout & C001 V1->V2->V3->V4 policy evolution ----


def test_4b_shared_incident_single_order_fanout_and_policy_timeline() -> None:
    root_wo = uuid.uuid4()
    gid_1, gid_2 = uuid.uuid4(), uuid.uuid4()
    pol_v1 = _policy("v1", 5, evidence_mode="photo")
    pol_v2 = _policy("v2", 4, evidence_mode="before_after")
    pol_v3 = _policy("v3", 2, evidence_mode="paired_photo_and_document")
    pol_v4 = _policy("v4", 3, evidence_mode="officer_note", sensitive=True, auto_ok=True)

    confirmed_inc = IncidentSnapshot(
        incident_id="INC-C001-1",
        incident_version=2,
        root_case_ref="LS-2026-M1",
        department_code="D001",
        category_id="C001",
        match_decision="CONFIRMED_SHARED_DEFECT",
        member_case_refs=("LS-2026-M1", "LS-2026-M2"),
    )
    active_ref = ExistingInterventionRef(
        work_order_id=root_wo,
        status="ACTIVE_REPAIR",
        department_code="D001",
        category_id="C001",
        policy_version="v1",
        order_version=1,
    )
    # Compatible member joins active intervention — zero duplicate order!
    joined = bind_or_reuse_shared_intervention(
        grievance_id=gid_2,
        case_department_code="D001",
        case_category_id="C001",
        policy=pol_v1,
        incident=confirmed_inc,
        existing_root_order=active_ref,
    )
    assert joined.action == "JOIN_EXISTING_ORDER"
    assert joined.reuse_work_order_id == root_wo
    assert joined.duplicate_dispatch_prevented is True

    # Under review new member invalidates prior approval.
    rev_plan = bind_or_reuse_shared_intervention(
        grievance_id=gid_2,
        case_department_code="D001",
        case_category_id="C001",
        policy=pol_v1,
        incident=confirmed_inc,
        existing_root_order=ExistingInterventionRef(root_wo, "UNDER_REVIEW", "D001", "C001", "v1", 1),
    )
    assert rev_plan.action == "REFRESH_AND_INVALIDATE_APPROVAL"
    assert rev_plan.invalidate_prior_approval is True

    # Post-closure report is a recurrence (never inherits CLOSED).
    rec_plan = bind_or_reuse_shared_intervention(
        grievance_id=gid_1,
        case_department_code="D001",
        case_category_id="C001",
        policy=pol_v1,
        incident=confirmed_inc,
        existing_root_order=ExistingInterventionRef(root_wo, "CLOSED", "D001", "C001", "v1", 2),
    )
    assert rec_plan.action == "CREATE_RECURRENCE_ORDER"

    # Safe fanout deduplicates, skips opted-out WA & closed case, snapshots late joiner.
    u1, u2, u3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    members = [
        EligibleFanoutMember("LS-2026-M1", u1, "email", True, True, False),
        EligibleFanoutMember("LS-2026-M1", u1, "email", True, True, False),  # dup
        EligibleFanoutMember("LS-2026-M2", u2, "whatsapp", False, True, False),  # opted out
        EligibleFanoutMember("LS-2026-M3", u3, "in_app", True, True, True),  # late joiner
    ]
    entries = plan_safe_group_fanout(
        incident=confirmed_inc,
        incident_event_id="iev-1",
        sanitized_status_text="Inspection crew scheduled.",
        members=members,
    )
    assert len(entries) == 2
    assert {e.delivery_mode for e in entries} == {"event_update", "current_state_snapshot"}

    # C001 V1 (5d) -> V2 (4d) -> V3 (2d) -> V4 (3d, sensitive forces human review even if auto_ok=True!)
    submitted = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    r2 = reevaluate_open_case_for_policy(
        PolicyReevaluationInput(
            case_ref="LS-2026-M1",
            case_status="IN_PROGRESS",
            case_version=1,
            current_policy_version="v1",
            original_submitted_at=submitted,
            prior_sla_due_at=submitted + timedelta(days=5),
            is_physical_repair=True,
            unsent_proposal_ids=("prop-old-1",),
            in_flight_or_sent_receipt_ids=("rcpt-sent-1",),
        ),
        pol_v2,
        expected_policy_version="v1",
    )
    assert r2.applied is True
    assert r2.recomputed_sla_due_at == submitted + timedelta(days=4)
    assert r2.cancelled_unsent_ids == ("prop-old-1",)
    assert r2.preserved_receipt_ids == ("rcpt-sent-1",)
    assert r2.effective_evidence_mode == "before_after"

    r3 = reevaluate_open_case_for_policy(
        PolicyReevaluationInput("LS-2026-M1", "IN_PROGRESS", 2, "v2", submitted, r2.recomputed_sla_due_at, True),
        pol_v3,
        expected_policy_version="v2",
    )
    assert r3.recomputed_sla_due_at == submitted + timedelta(days=2)

    r4 = reevaluate_open_case_for_policy(
        PolicyReevaluationInput("LS-2026-M1", "IN_PROGRESS", 3, "v3", submitted, r3.recomputed_sla_due_at, False),
        pol_v4,
        expected_policy_version="v3",
    )
    assert r4.recomputed_sla_due_at == submitted + timedelta(days=3)
    assert r4.effective_evidence_mode == "officer_note"
    assert r4.auto_resolution_allowed is False
    assert r4.requires_human_review is True


# ---- 4C: Separated clocks, 3-role escalation, frozen roster, proof gates & event envelope ----


def test_4c_clocks_roster_proof_gates_and_sanitized_envelope() -> None:
    now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    clock = CaseClockSnapshot(
        case_ref="LS-2026-CLK1",
        workflow_epoch=1,
        case_version=2,
        policy_version="v2",
        original_submitted_at=now - timedelta(hours=30),
        official_sla_due_at=now + timedelta(hours=6),  # within 12h SLA risk lead
        contractor_ack_due_at=now - timedelta(hours=1),  # missed ack
        repair_eta_at=now - timedelta(minutes=15),  # missed ETA
        assigned_officer_available=False,  # unstaffed!
    )
    escs = evaluate_clock_alerts(clock, now=now)
    triggers = {e.trigger for e in escs}
    assert triggers == {"SLA_RISK", "CONTRACTOR_ACK_TIMEOUT", "MISSED_ETA"}
    assert all(e.tier in {"TIER_1_ASSIGNED_OFFICER", "TIER_2_ADMIN_REVIEWER"} for e in escs)
    assert all(e.unstaffed_review_queue is True and e.alert_admin is True for e in escs)
    # Re-evaluating with existing keys emits zero duplicates.
    assert evaluate_clock_alerts(clock, now=now, existing_keys={e.idempotency_key for e in escs}) == []

    # Frozen verification roster across channels.
    v1, v2, outsider = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    due = now + timedelta(hours=2)
    roster = FrozenVerificationRoster("cyc-4c", frozenset({v1, v2}), due, is_protected_or_physical=False)
    responses = [
        CitizenCycleResponse(v1, "cyc-4c", "whatsapp", "NO", now - timedelta(minutes=30)),
        CitizenCycleResponse(v1, "cyc-4c", "portal", "YES", now - timedelta(minutes=10)),  # latest wins
        CitizenCycleResponse(v2, "cyc-4c", "browser_voice", "YES", now - timedelta(minutes=5)),
        CitizenCycleResponse(outsider, "cyc-4c", "email", "NO", now - timedelta(minutes=1)),  # ignored
        CitizenCycleResponse(v1, "cyc-4c", "email", "NO", due + timedelta(minutes=5)),  # late
    ]
    res_all_yes = evaluate_incident_verification_cycle(roster, responses)
    assert res_all_yes.recommendation == "ALL_YES_RECOMMEND_REVIEW"
    assert len(res_all_yes.late_responses) == 1
    assert len(res_all_yes.ignored_responses) == 1
    assert res_all_yes.auto_closure_allowed is False

    # Any NO/UNSURE forces DISAGREEMENT_REVIEW; new material report invalidates pending rec.
    res_no = evaluate_incident_verification_cycle(
        roster, [CitizenCycleResponse(v1, "cyc-4c", "whatsapp", "YES", now), CitizenCycleResponse(v2, "cyc-4c", "email", "UNSURE", now)]
    )
    assert res_no.recommendation == "DISAGREEMENT_REVIEW"
    assert evaluate_incident_verification_cycle(roster, responses, new_material_report_joined=True).recommendation == "INVALIDATED_NEW_REPORT"

    # Proof gate: routine digital passes ONLY when every gate holds; physical/irrelevant never auto-close.
    assert (
        evaluate_proof_gate(
            ProofGateInput(True, True, True, True, True, True, False, False, False, True, "ALL_YES_RECOMMEND_REVIEW")
        ).can_auto_close_routine_digital
        is True
    )
    assert (
        evaluate_proof_gate(
            ProofGateInput(True, True, True, False, True, True, False, False, False, True, "ALL_YES_RECOMMEND_REVIEW")
        ).reason_code
        == "EVIDENCE_INSUFFICIENT_OR_IRRELEVANT"
    )
    assert (
        evaluate_proof_gate(
            ProofGateInput(True, True, True, True, True, True, False, False, True, True, "ALL_YES_RECOMMEND_REVIEW")
        ).reason_code
        == "PROTECTED_OR_PHYSICAL_MANDATORY_HUMAN_REVIEW"
    )

    env = build_sanitized_event_envelope(
        event_id="ev-4c-1",
        event_type="EscalationTriggered",
        aggregate_id="LS-2026-CLK1",
        case_ref="LS-2026-CLK1",
        incident_id="INC-C001-1",
        case_version=2,
        workflow_epoch=1,
        policy_version="v2",
        department_id="D001",
        correlation_id="corr-1",
        idempotency_key="idem-1",
        source="lifecycle_clocks_and_roster",
        actor_scope="system",
        sanitized_outcome="SLA_RISK",
    )
    assert env.schema_version == "1.0" and env.attachment_refs == ()


# ---- 4D: 100 lightweight isolated queue fixture jobs + restart recovery ----


def test_4d_100_isolated_queue_fixtures_and_restart_recovery(tmp_path: Path) -> None:
    db_file = tmp_path / "queue100.sqlite3"
    planner_mod = _load_planner_module()
    store1 = planner_mod.CallPlannerStore(db_file)
    created_ids: set[str] = set()
    for i in range(100):
        sig = planner_mod.CaseSignal(
            case_ref=f"LS-2026-Q{i:04d}",
            case_version=1,
            event_kind="contractor_confirmation",
            authorized_phone="+919665486040",
            phone_verified=False,
            consent_active=False,
        )
        out = store1.plan_and_enqueue(sig)
        created_ids.add(str(out["intent_id"]))
    assert len(created_ids) == 100

    # Reopen store simulating worker restart — zero duplicates created!
    store2 = planner_mod.CallPlannerStore(db_file)
    dup = store2.plan_and_enqueue(
        planner_mod.CaseSignal(
            case_ref="LS-2026-Q0000",
            case_version=1,
            event_kind="contractor_confirmation",
            authorized_phone="+919665486040",
            phone_verified=False,
            consent_active=False,
        )
    )
    assert dup["status"] == "suppressed"
