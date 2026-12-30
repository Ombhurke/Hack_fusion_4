"""A+B integration tests connecting Dev A policy/incident authority to Dev B execution.

Verifies real Dev A modules (`versioned_policy`, `v4_incidents.grouping_a3`) wired through
`work_orders.policy_incident_adapter` into Dev B dispatch gates, outbox worker, shared
work orders, safe group fanout, policy activation impact, clocks, frozen rosters, proof
gates, and 3-role escalation. Zero live provider calls, zero hosted DB writes.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from app.core.config import Settings
from app.features.contractor_automation.transports import queue_meta_whatsapp
from app.features.v4_incidents.grouping_a3 import (
    build_sanitized_incident_snapshot,
    evaluate_a3_incident_match,
)
from app.features.v4_incidents.schemas import IncidentReportCandidate
from app.features.v4_workspace.lifecycle_clocks_and_roster import (
    CaseClockSnapshot,
    CitizenCycleResponse,
    FrozenVerificationRoster,
)
from app.features.versioned_policy.activation import (
    PolicyVersionConflictError,
    build_activation_event,
    stage_policy_proposal,
)
from app.features.versioned_policy.contracts import IncidentSnapshot as DevAIncidentSnapshot
from app.features.versioned_policy.evaluator import (
    evaluate_effective_policy,
    load_policy_snapshot,
)
from app.features.whatsapp import repository as wa_repo
from app.features.whatsapp.transport import HttpxMetaCloudWhatsAppTransport
from app.features.work_orders.incident_execution import (
    EligibleFanoutMember,
    ExistingInterventionRef,
    PolicyReevaluationInput,
)
from app.features.work_orders.policy_incident_adapter import (
    adapt_dev_a_incident_decision,
    adapt_dev_a_policy_decision,
    evaluate_lifecycle_feedback_and_proof,
    evaluate_policy_activation_impact,
    plan_incident_execution_from_dev_a,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = REPO_ROOT / "HackFusion_Policy_Updates"


def test_ab_v1_v2_invalid_v3_rejected_and_v3_v4_transition_and_resolved_semantics() -> None:
    v1 = load_policy_snapshot("V1", repo_root=REPO_ROOT)
    v2 = load_policy_snapshot("V2", repo_root=REPO_ROOT, policy_updates_dir=POLICY_DIR)
    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT, policy_updates_dir=POLICY_DIR)

    # Invalid V3 candidate (empty directory) MUST be rejected atomically before activation.
    bad_v3_dir = POLICY_DIR / "_nonexistent_invalid_v3"
    with pytest.raises((FileNotFoundError, ValueError)):
        stage_policy_proposal(v2, bad_v3_dir, version_tag="V3")

    # Valid V1 -> V2 staging + optimistic version fence check.
    prop_v2 = stage_policy_proposal(v1, POLICY_DIR / "V2", version_tag="V2")
    with pytest.raises(PolicyVersionConflictError):
        build_activation_event(
            prop_v2,
            actual_active_snapshot_id="pol_WRONG_000000000000",
            approved_by_actor_id="admin-1",
        )
    evt_v2 = build_activation_event(
        prop_v2,
        actual_active_snapshot_id=v1.snapshot_id,
        approved_by_actor_id="admin-1",
    )
    assert evt_v2.policy_version == "V2"

    # Evaluate real C001 decision under V1, V2, V4 and adapt cleanly.
    d_v1 = evaluate_effective_policy(v1, category_id="C001", taluka_name="Nanded", submitted_date=date(2026, 12, 1))
    d_v4 = evaluate_effective_policy(v4, category_id="C001", taluka_name="Nanded", submitted_date=date(2026, 12, 1))
    assert d_v1.decision_status == "RESOLVED"
    assert d_v4.decision_status == "RESOLVED"

    dept_uuid = uuid.uuid4()
    b_v4 = adapt_dev_a_policy_decision(d_v4, department_uuid=dept_uuid)
    # Dev A "RESOLVED" means policy evaluation succeeded — mapped to AUTHORIZED, NEVER closure!
    assert b_v4.outcome == "AUTHORIZED"
    assert b_v4.policy_version == "V4"
    assert b_v4.policy_snapshot_id == v4.snapshot_id
    assert b_v4.effective_sla_days == int(d_v4.sla_days or 0)
    assert b_v4.mock_webhook_id == d_v4.mock_webhook_id

    # Invalid category maps strictly to DENIED; out-of-scope taluka to OUT_OF_SCOPE_REFERRAL.
    inv = adapt_dev_a_policy_decision(
        evaluate_effective_policy(v4, category_id="C999", taluka_name="Nanded"),
        department_uuid=dept_uuid,
    )
    assert inv.outcome == "DENIED"
    oos = adapt_dev_a_policy_decision(
        evaluate_effective_policy(v4, category_id="C001", taluka_name="MarsTaluka"),
        department_uuid=dept_uuid,
    )
    assert oos.outcome == "OUT_OF_SCOPE_REFERRAL"


def test_ab_queue_verifies_fresh_db_policy_pointer_and_server_lab_mock_webhook() -> None:
    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT, policy_updates_dir=POLICY_DIR)
    dev_a_dec = evaluate_effective_policy(v4, category_id="C001", taluka_name="Nanded", submitted_date=date(2026, 12, 1))
    assert dev_a_dec.mock_webhook_id

    # 1. Server-controlled lab mode uses Dev A's actual mock_webhook_id with zero real send.
    lab_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=True,
        whatsapp_enabled=False,
        whatsapp_send_enabled=False,
    )
    conn_mock = MagicMock()
    lab_out = queue_meta_whatsapp(
        conn_mock,
        lab_cfg,
        audience="CONTRACTOR",
        assignment_id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-ABLAB1",
        to_phone="+919665486040",
        body_text="Lab work order",
        idempotency_key="ab-lab-001",
        policy_version=dev_a_dec.policy_version,
        expected_case_version=1,
        expected_workflow_epoch=1,
        lab_mock_only=True,
        mock_webhook_id=dev_a_dec.mock_webhook_id,
    )
    assert lab_out.delivery_status == "SKIPPED_SANDBOX_POLICY"
    assert lab_out.provider_name == "lab_mock"
    assert lab_out.provider_message_sid == dev_a_dec.mock_webhook_id

    # 2. Live queue MUST reject stale policy_version when DB active pointer is V4 (no self-compare!).
    live_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=False,
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_provider="meta_cloud",
        meta_whatsapp_access_token="tok-test",
        meta_whatsapp_phone_number_id="123456",
        meta_whatsapp_display_number="+919665486040",
        meta_whatsapp_app_secret="test-secret",
    )
    dept, cit, cid, aid, gid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    def _conn_with_active_policy(active_row: tuple | None) -> MagicMock:
        c = MagicMock()
        del c.pgconn
        tx = MagicMock()
        tx.__enter__ = MagicMock(return_value=None)
        tx.__exit__ = MagicMock(return_value=False)
        c.transaction.return_value = tx
        c.execute.side_effect = [
            MagicMock(fetchone=MagicMock(return_value=("authenticated", ""))),  # prev role
            MagicMock(),  # set worker
            MagicMock(fetchone=MagicMock(return_value=(dept, 2, cit, cid, 1, "verified", 3, False, False, "+919665486040", ""))),
            MagicMock(fetchone=MagicMock(return_value=active_row)),  # app.policy_snapshots
            MagicMock(),  # restore role
        ]
        return c

    stale_out = queue_meta_whatsapp(
        _conn_with_active_policy(("V4", "b" * 64, "HackFusion_Policy_Updates/V4", 10, 50, 0, 0, True, None)),
        live_cfg,
        audience="CONTRACTOR",
        assignment_id=aid,
        grievance_id=gid,
        tracking_ref="LS-2026-STALE1",
        to_phone="+919665486040",
        body_text="Stale version",
        idempotency_key="ab-stale-pol",
        policy_version="V2",
        expected_case_version=2,
        expected_workflow_epoch=1,
        expected_order_version=3,
        approved_by_user_id=uuid.uuid4(),
    )
    assert stale_out.delivery_status == "FAILED"
    assert stale_out.error_code == "STALE_POLICY_VERSION"

    missing_out = queue_meta_whatsapp(
        _conn_with_active_policy(None),
        live_cfg,
        audience="CONTRACTOR",
        assignment_id=aid,
        grievance_id=gid,
        tracking_ref="LS-2026-MISS1",
        to_phone="+919665486040",
        body_text="Missing snapshot",
        idempotency_key="ab-missing-pol",
        policy_version="V4",
        expected_case_version=2,
        expected_workflow_epoch=1,
        expected_order_version=3,
        approved_by_user_id=uuid.uuid4(),
    )
    assert missing_out.delivery_status == "FAILED"
    assert missing_out.error_code == "ACTIVE_POLICY_SNAPSHOT_MISSING"


def test_ab_outbox_worker_blocks_lab_mode_and_missing_active_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    # Server-controlled lab mode guarantees zero outbound sends even if whatsapp_enabled=True.
    lab_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=True,
        whatsapp_enabled=True,
        whatsapp_send_enabled=False,
        whatsapp_provider="meta_cloud",
    )
    assert wa_repo.dispatch_queued_whatsapp_outbox(lab_cfg) == 0

    # Active DB policy missing -> outbox blocks row and releases budget reservation.
    live_cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=False,
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_provider="meta_cloud",
        meta_whatsapp_access_token="tok-test",
        meta_whatsapp_phone_number_id="123456",
        meta_whatsapp_display_number="+919665486040",
        meta_whatsapp_app_secret="test-secret",
    )
    blocked: dict[str, str] = {}
    posted = 0

    class _NoPolicyOutboxConn:
        def execute(self, sql: str, params: tuple = ()) -> MagicMock:
            q = " ".join(sql.split())
            rows: list[tuple] = []
            if "WHERE status = 'QUEUED'" in q:
                rows = [("d-1", "contractor_coordination", "k-1", "123", "+919665486040", "msg", "tpl", "en", "{}", "LS-1", 0, 0.0, None, "c1")]
            elif "FROM app.field_contacts" in q:
                rows = [(True, True, "opted_in", "both", "+919665486040", "dept-1")]
            elif "SELECT wd.grievance_id::text" in q:
                rows = [("g-1", "dept-1", 1, None, "wo-1", "ASSIGNED", "dept-1", 1, None, None)]
            elif "FROM app.policy_snapshots" in q:
                rows = []
            elif "SET status = 'BLOCKED'" in q:
                blocked[params[1]] = params[0]
            return MagicMock(fetchall=MagicMock(return_value=rows), fetchone=MagicMock(return_value=rows[0] if rows else None))

    @contextmanager
    def _open(*_a: object, **_k: object):
        yield _NoPolicyOutboxConn()

    def _graph(_req: httpx.Request) -> httpx.Response:
        nonlocal posted
        posted += 1
        return httpx.Response(200, json={"messages": [{"id": "wamid.nope"}]})

    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", _open)
    transport = HttpxMetaCloudWhatsAppTransport(
        live_cfg, http_client=httpx.Client(transport=httpx.MockTransport(_graph))
    )
    assert wa_repo.dispatch_queued_whatsapp_outbox(live_cfg, transport=transport) == 0  # type: ignore[arg-type]
    assert posted == 0
    assert blocked == {"d-1": "ACTIVE_POLICY_SNAPSHOT_MISSING"}


def test_ab_incident_enum_adapter_shared_order_fanout_and_separate_guards() -> None:
    assert adapt_dev_a_incident_decision("CONFIRMED_SHARED") == "CONFIRMED_SHARED_DEFECT"
    assert adapt_dev_a_incident_decision("REVIEW_AMBIGUOUS") == "AMBIGUOUS_REVIEW"
    assert adapt_dev_a_incident_decision("DEPENDENCY") == "DEPENDENCY_LINK"
    assert adapt_dev_a_incident_decision("SEPARATE") == "SEPARATE"
    with pytest.raises(ValueError):
        adapt_dev_a_incident_decision("UNKNOWN_ENUM")

    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT, policy_updates_dir=POLICY_DIR)
    pol = evaluate_effective_policy(v4, category_id="C001", taluka_name="Nanded", submitted_date=date(2026, 12, 1))
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)

    eff_dept = str(pol.responsible_department_id or "D001")
    c1 = IncidentReportCandidate(
        case_id="LS-2026-INC1",
        tracking_ref="LS-2026-INC1",
        department_code=eff_dept,
        category_id="C001",
        title="Deep pothole near bus stand",
        description="Large pothole damaging buses",
        locality="Bus Stand Nanded",
        lat=19.160,
        lon=77.310,
        gps_accuracy_meters=10.0,
        asset_id="ROAD-SEG-42",
        occurred_at=now,
        case_due_at=now + timedelta(days=5),
    )
    c2 = IncidentReportCandidate(
        case_id="LS-2026-INC2",
        tracking_ref="LS-2026-INC2",
        department_code=eff_dept,
        category_id="C001",
        title="बस स्थानक जवळ खड्डा",
        description="मोठा खड्डा रस्ता खराब",
        locality="बस स्थानक",
        lat=19.1601,
        lon=77.3101,
        gps_accuracy_meters=12.0,
        asset_id="ROAD-SEG-42",
        occurred_at=now + timedelta(hours=2),
        case_due_at=now + timedelta(days=5),
    )
    m = evaluate_a3_incident_match(c1, c2)
    assert m.decision == "CONFIRMED_SHARED"

    a_snap = build_sanitized_incident_snapshot(
        incident_id="INC-AB-001",
        decision=m.decision,
        category_id="C001",
        department_id=eff_dept,
        taluka_name="Nanded",
        members=[c1, c2],
        policy_version="V4",
        reason_codes=m.signals,
    )
    root_wo = uuid.uuid4()
    u1, u2, u3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    res = plan_incident_execution_from_dev_a(
        grievance_id=uuid.uuid4(),
        case_ref="LS-2026-INC2",
        case_version=1,
        workflow_epoch=1,
        department_uuid=uuid.uuid4(),
        dev_a_policy=pol,
        dev_a_incident=a_snap,
        existing_root_order=ExistingInterventionRef(root_wo, "ACTIVE_REPAIR", eff_dept, "C001", "V4", 1),
        incident_state="ACTIVE_WORK",
        incident_event_id="iev-ab-1",
        sanitized_status_text="Inspection crew scheduled.",
        members=[
            EligibleFanoutMember("LS-2026-INC1", u1, "email", True, True, False),
            EligibleFanoutMember("LS-2026-INC1", u1, "email", True, True, False),  # dup
            EligibleFanoutMember("LS-2026-INC2", u2, "whatsapp", False, True, False),  # opted out
            EligibleFanoutMember("LS-2026-INC3", u3, "in_app", True, True, True),  # late joiner
        ],
    )
    assert res.a3_join_action == "REUSE_SINGLE_INTERVENTION"
    assert res.intervention_plan.action == "JOIN_EXISTING_ORDER"
    assert res.intervention_plan.reuse_work_order_id == root_wo
    assert res.intervention_plan.duplicate_dispatch_prevented is True
    assert len(res.fanout_entries) == 2
    assert res.envelope.event_type == "IncidentInterventionPlanned"

    # Ambiguous and dependency matches MUST stay separate with zero shared-order reuse or fanout!
    for non_shared in ("REVIEW_AMBIGUOUS", "DEPENDENCY", "SEPARATE"):
        snap_sep = DevAIncidentSnapshot(
            incident_id=f"INC-{non_shared}",
            decision=non_shared,  # type: ignore[arg-type]
            category_id="C001",
            department_id="D001",
            taluka_name="Nanded",
            member_case_refs=("LS-2026-INC1",),
            member_count=1,
            policy_version="V4",
            updated_at=now,
        )
        sep_res = plan_incident_execution_from_dev_a(
            grievance_id=uuid.uuid4(),
            case_ref="LS-2026-X",
            case_version=1,
            workflow_epoch=1,
            department_uuid=uuid.uuid4(),
            dev_a_policy=pol,
            dev_a_incident=snap_sep,
            existing_root_order=ExistingInterventionRef(root_wo, "ACTIVE_REPAIR", "D001", "C001", "V4", 1),
            incident_state="ACTIVE_WORK",
            incident_event_id="iev-sep",
            sanitized_status_text="Do not fan out.",
            members=[EligibleFanoutMember("LS-2026-INC1", u1, "email", True, True, False)],
        )
        assert sep_res.a3_join_action == "KEEP_SEPARATE"
        assert sep_res.intervention_plan.action == "SEPARATE_ORDER_REQUIRED"
        assert sep_res.fanout_entries == ()


def test_ab_policy_impact_clocks_disputed_feedback_and_sensitive_proof_gate() -> None:
    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT, policy_updates_dir=POLICY_DIR)
    pol = evaluate_effective_policy(v4, category_id="C001", taluka_name="Nanded", submitted_date=date(2026, 12, 1))
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    submitted = now - timedelta(days=3)

    results, split_audit = evaluate_policy_activation_impact(
        cases=[
            PolicyReevaluationInput("LS-OPEN", "IN_PROGRESS", 2, "V2", submitted, submitted + timedelta(days=5), True, ("unsent-1",), ("rcpt-1",)),
            PolicyReevaluationInput("LS-CLOSED", "CLOSED", 4, "V2", submitted, submitted + timedelta(days=5), True),
        ],
        new_dev_a_policy=pol,
        department_uuid=uuid.uuid4(),
        expected_policy_version="V2",
        member_departments_before={"LS-A": "D001", "LS-B": "D001"},
        member_departments_after={"LS-A": "D001", "LS-B": "D002"},
    )
    assert results[0].applied is True
    assert results[0].cancelled_unsent_ids == ("unsent-1",)
    assert results[0].preserved_receipt_ids == ("rcpt-1",)
    assert results[0].reconciliation_required is True
    assert results[1].applied is False and results[1].reason_code == "COMPLETED_CASE_IMMUTABLE"
    assert split_audit == {"retained_case_refs": ["LS-A"], "rerouted_for_split_audit": ["LS-B"]}

    # Disputed / late feedback + physical repair MUST require officer review even if policy says RESOLVED!
    v1_id, v2_id = uuid.uuid4(), uuid.uuid4()
    alerts, roster_eval, proof = evaluate_lifecycle_feedback_and_proof(
        dev_a_policy=pol,
        department_uuid=uuid.uuid4(),
        clock=CaseClockSnapshot(
            case_ref="LS-OPEN",
            workflow_epoch=2,
            case_version=3,
            policy_version="V4",
            original_submitted_at=submitted,
            official_sla_due_at=now - timedelta(hours=1),
            assigned_officer_available=False,
            admin_reviewer_available=False,
        ),
        roster=FrozenVerificationRoster("cyc-1", frozenset({v1_id, v2_id}), now - timedelta(minutes=10), is_protected_or_physical=True),
        responses=[
            CitizenCycleResponse(v1_id, "cyc-1", "whatsapp", "NO", now - timedelta(hours=1)),
            CitizenCycleResponse(v2_id, "cyc-1", "email", "YES", now),  # late
        ],
        transport_accepted=True,
        claimed_completion=True,
        file_valid=True,
        evidence_relevant=True,
        evidence_adequate=True,
        independently_verified=True,
        evidence_is_stale_or_edited=False,
        is_physical_repair=True,
        now=now,
    )
    assert any(a.tier == "TIER_2_ADMIN_REVIEWER" and a.trigger == "SLA_BREACH" and a.unstaffed_review_queue for a in alerts)
    assert roster_eval.recommendation == "DISAGREEMENT_REVIEW"
    assert len(roster_eval.late_responses) == 1
    assert proof.can_auto_close_routine_digital is False
    assert proof.reason_code == "PROTECTED_OR_PHYSICAL_MANDATORY_HUMAN_REVIEW"
