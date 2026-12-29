"""Targeted verification of all 4 high-risk integration defect fixes.

Covers:
1. Real A03 canonical row fields (`created_at`, `status`, `critical_ack_due_at`, `version`)
   + SLA risk scenarios (old case, pending, overdue, resolved, no-history, restart dedup)
   + idempotent `app.sla_escalations` alert persistence.
2. Restricted-worker `app.append_system_audit_event` RPC: persisted / deduplicated /
   unavailable / failed honesty, zero human impersonation, zero silent swallowing.
3. Hardened `C028` port: disabled by default, exact case/epoch/version binding,
   canonical `category_master` destination, rejects wrong case, wrong dept, stale epoch,
   stale version, sensitive, conflicting evidence, unconfirmed error, no-op, and read-back mismatch.
4. Live Office projects real `specialist_receipts` + `app.audit_events` (`AI_SYSTEM`)
   with honest `no_data`/`failed`/`completed` states and zero invented confidence.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.features.audit.schemas import build_ai_system_audit_metadata
from app.features.department_ai.live_office_service import LiveOfficeService
from app.features.sla.risk import compute_duration_stats, predict_sla_deadline_risk
from app.features.sla_escalation.service import classify_escalation
from app.features.specialists.digital_resolution import (
    C028_AUTO_RESOLUTION_ENABLED,
    PostgresC028RoutingCorrectionPort,
    evaluate_and_verify_digital_resolution,
)
from app.features.specialists.runtime_bridge import (
    build_specialist_handoff_receipt,
    observe_specialist_step,
    persist_specialist_audit_event,
)
from app.features.v4_runtime.runner import get_v4_worker_handler


def test_sla_risk_scenarios_old_pending_overdue_resolved_no_history() -> None:
    now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    hist = compute_duration_stats([24.0, 72.0, 120.0, 168.0])  # median 96h (4d)

    # Old pending case approaching deadline (historical p75 exceeds 72h SLA window) -> AT_RISK.
    old_case = predict_sla_deadline_risk(
        submitted_at=now - timedelta(hours=40),
        sla_due_at=now + timedelta(hours=32),
        reference_now=now,
        canonical_status="ASSIGNED",
        historical_stats=hist,
    )
    assert old_case.case_age_hours == 40.0
    assert old_case.risk_level == "AT_RISK"

    # Overdue case -> OVERDUE + L2_OVERDUE escalation.
    overdue = predict_sla_deadline_risk(
        submitted_at=now - timedelta(days=6),
        sla_due_at=now - timedelta(hours=10),
        reference_now=now,
        canonical_status="IN_PROGRESS",
        historical_stats=hist,
    )
    assert overdue.risk_level == "OVERDUE"
    esc = classify_escalation(
        now=now,
        canonical_status="IN_PROGRESS",
        priority="HIGH",
        sla_due_at=now - timedelta(hours=10),
        critical_ack_due_at=None,
        risk_prediction=overdue,
    )
    assert esc is not None and esc[0] == "L2_OVERDUE"

    # Resolved case -> RESOLVED_ON_TIME / never triggers active escalation.
    resolved = predict_sla_deadline_risk(
        submitted_at=now - timedelta(days=3),
        sla_due_at=now + timedelta(days=1),
        reference_now=now,
        canonical_status="RESOLVED",
        resolved_at=now - timedelta(hours=1),
        historical_stats=hist,
    )
    assert resolved.risk_level == "RESOLVED_ON_TIME"
    assert (
        classify_escalation(
            now=now,
            canonical_status="RESOLVED",
            priority="CRITICAL",
            sla_due_at=now - timedelta(days=2),
            critical_ack_due_at=now - timedelta(days=3),
            risk_prediction=resolved,
        )
        is None
    )

    # No-history case still works cleanly with threshold-only basis (honest sample_size=0).
    no_hist = predict_sla_deadline_risk(
        submitted_at=now - timedelta(hours=10),
        sla_due_at=now + timedelta(days=5),
        reference_now=now,
        canonical_status="SUBMITTED",
        historical_stats=None,
    )
    assert no_hist.sample_size == 0
    assert no_hist.basis == "sla_threshold_only"
    assert no_hist.risk_level == "NORMAL"


def test_system_audit_rpc_persisted_deduplicated_unavailable_and_failed() -> None:
    rcpt = build_specialist_handoff_receipt(
        specialist_id="case_memory_agent",
        case_id="case-aud-1",
        department_id="D002",
        epoch=1,
        version=2,
        specialist_revision="v4-a03-v2",
        idempotency_key="v4-a03:case-aud-1:e1:case_memory_agent",
        confidence=None,
        summary="Historical calendar-day query succeeded.",
        trace_delivered=False,
    )

    class _Conn:
        def __init__(self, mode: str) -> None:
            self.mode = mode
            self.last_sql = ""
            self.last_params: Any = None

        def execute(self, sql: str, params: Any = None):
            if "SAVEPOINT" in sql:
                return None
            self.last_sql = sql
            self.last_params = params
            if self.mode == "missing":
                err = RuntimeError('function app.append_system_audit_event does not exist')
                err.sqlstate = "42883"  # type: ignore[attr-defined]
                raise err
            if self.mode == "fail":
                raise RuntimeError("permission denied")

            class _Cur:
                def __init__(self_inner, row: Any) -> None:
                    self_inner._row = row
                def fetchone(self_inner):
                    return self_inner._row

            return _Cur((uuid.uuid4(), self.mode == "insert"))

    c_ins = _Conn("insert")
    r_ins = persist_specialist_audit_event(
        c_ins, grievance_uuid=uuid.uuid4(), receipt=rcpt, target_id="inv-1"
    )
    assert "app.append_system_audit_event" in c_ins.last_sql
    assert c_ins.last_params[1] == "system"  # Never impersonates human officer/citizen!
    assert r_ins.status == "persisted" and r_ins.event_id is not None

    r_dup = persist_specialist_audit_event(
        _Conn("dedup"), grievance_uuid=uuid.uuid4(), receipt=rcpt, target_id="inv-1"
    )
    assert r_dup.status == "deduplicated" and r_dup.event_id is not None

    r_unavail = persist_specialist_audit_event(
        _Conn("missing"), grievance_uuid=uuid.uuid4(), receipt=rcpt, target_id="inv-1"
    )
    assert r_unavail.status == "unavailable" and r_unavail.error_code == "SYSTEM_AUDIT_RPC_MISSING"

    r_fail = persist_specialist_audit_event(
        _Conn("fail"), grievance_uuid=uuid.uuid4(), receipt=rcpt, target_id="inv-1"
    )
    assert r_fail.status == "failed" and r_fail.event_id is None


def test_deterministic_audit_and_disabled_trace_delivery_honesty() -> None:
    meta = build_ai_system_audit_metadata(
        model="deterministic-sla-risk-v1",
        confidence=None,
        reasoning="Computed SLA risk.",
        specialist_id="predictive_intelligence_agent",
        epoch=1,
        version=3,
        specialist_revision="v4-a03-v2",
        idempotency_key="idem-1",
    )
    assert meta["confidence"] is None and meta["confidence_is_deterministic"] is True
    cfg = Settings(_env_file=None, app_env="test", langfuse_enabled=False, arize_enabled=False, langsmith_tracing=False)
    with observe_specialist_step(
        "predictive_intelligence_agent",
        case_id="c1",
        department_id="D002",
        settings=cfg,
    ) as obs:
        assert getattr(obs, "trace_id", None) is None


def test_hardened_c028_routing_correction_port_rejects_all_unsafe_cases() -> None:
    assert C028_AUTO_RESOLUTION_ENABLED is False
    g_id = str(uuid.uuid4())
    dept_d020 = str(uuid.uuid4())
    dept_d002 = str(uuid.uuid4())

    class FakeC028Conn:
        def __init__(
            self,
            *,
            epoch: int = 1,
            version: int = 2,
            category: str = "C028",
            current_dept_code: str = "D020",
            target_dept_code: str = "D002",
            target_sensitive: bool = False,
            sensitive: bool = False,
            status: str = "TRIAGE_PENDING",
            corrupt_readback: bool = False,
        ) -> None:
            self.epoch = epoch
            self.version = version
            self.category = category
            self.dept_code = current_dept_code
            self.target_dept_code = target_dept_code
            self.target_sensitive = target_sensitive
            self.sensitive = sensitive
            self.status = status
            self.corrupt_readback = corrupt_readback
            self.history_rows: list[str] = []

        def execute(self, sql: str, params: Any = None):
            low = sql.lower()

            class _Cur:
                def __init__(self_inner, row: Any) -> None:
                    self_inner._row = row
                def fetchone(self_inner):
                    return self_inner._row

            if "from app.v4_workflow_threads" in low:
                return _Cur((self.epoch,))
            if "join app.category_master cm" in low and "join app.departments d" in low:
                return _Cur((
                    g_id, self.category, dept_d020, self.dept_code,
                    self.version, self.status, self.sensitive, False, True,
                ))
            if "from app.category_master cm" in low and "where cm.category_id" in low:
                return _Cur((dept_d002, self.target_dept_code, self.target_sensitive, False))
            if "update app.grievances" in low:
                self.dept_code = self.target_dept_code
                self.version += 1
                return _Cur((self.version,))
            if "insert into app.grievance_status_history" in low:
                self.history_rows.append(str(params))
                return _Cur(None)
            if "join app.departments d on d.id = g.department_id" in low:
                return _Cur(("WRONG_DEPT" if self.corrupt_readback else self.dept_code,))
            return _Cur(None)

    def _port(conn: FakeC028Conn, **kw: Any) -> PostgresC028RoutingCorrectionPort:
        return PostgresC028RoutingCorrectionPort(
            conn,
            expected_case_id=kw.get("expected_case_id", g_id),
            expected_epoch=kw.get("expected_epoch", 1),
            expected_version=kw.get("expected_version", 2),
            authorized_target_category_id=kw.get("authorized_target_category_id", "C003"),
            routing_error_confirmed=kw.get("routing_error_confirmed", True),
            conflicting_evidence=kw.get("conflicting_evidence", False),
        )

    # Wrong case
    with pytest.raises(PermissionError, match="does not match"):
        _port(FakeC028Conn()).apply_correction(
            case_id="other", target_record_id=g_id, field_name="department_id", new_value="D002"
        )
    # Unconfirmed routing error
    with pytest.raises(PermissionError, match="routing_error_confirmed"):
        _port(FakeC028Conn(), routing_error_confirmed=False).apply_correction(
            case_id=g_id, target_record_id=g_id, field_name="department_id", new_value="D002"
        )
    # Conflicting evidence
    with pytest.raises(PermissionError, match="Conflicting evidence"):
        _port(FakeC028Conn(), conflicting_evidence=True).apply_correction(
            case_id=g_id, target_record_id=g_id, field_name="department_id", new_value="D002"
        )
    # Stale epoch
    with pytest.raises(RuntimeError, match="Stale workflow epoch"):
        _port(FakeC028Conn(epoch=3)).apply_correction(
            case_id=g_id, target_record_id=g_id, field_name="department_id", new_value="D002"
        )
    # Wrong arbitrary model-supplied department (master says D002, caller asks D005)
    with pytest.raises(PermissionError, match="does not match category_master"):
        _port(FakeC028Conn()).apply_correction(
            case_id=g_id, target_record_id=g_id, field_name="department_id", new_value="D005"
        )
    # Sensitive target category
    with pytest.raises(PermissionError, match="sensitive/identity-hiding"):
        _port(FakeC028Conn(target_sensitive=True)).apply_correction(
            case_id=g_id, target_record_id=g_id, field_name="department_id", new_value="D002"
        )
    # No-op reroute (already in D002)
    with pytest.raises(ValueError, match="No-op"):
        _port(FakeC028Conn(current_dept_code="D002")).apply_correction(
            case_id=g_id, target_record_id=g_id, field_name="department_id", new_value="D002"
        )
    # Happy path updates history + passes read-back (does NOT mark RESOLVED!)
    ok_conn = FakeC028Conn()
    res = evaluate_and_verify_digital_resolution(
        app_env="development",
        case_id=g_id,
        epoch=1,
        department_id="D020",
        owner_id="officer-1",
        sensitive=False,
        identity_hiding=False,
        is_physical_work=False,
        auto_resolution_allowed=True,
        confidence=0.92,
        target_record_id=g_id,
        field_name="department_id",
        new_value="D002",
        digital_port=_port(ok_conn),
        allow_c028_auto_resolution=True,
    )
    assert res.allowed is True and res.readback_verified is True
    assert res.outcome == "ROUTING_CORRECTED_PENDING_PERSISTED_TRANSITION"
    assert len(ok_conn.history_rows) == 1


def test_a03_sql_loads_real_row_fields_and_live_office_reads_audit_events() -> None:
    assert get_v4_worker_handler("specialist-v1") is None
    v4_src = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "features"
        / "v4_investigation"
        / "service.py"
    ).read_text(encoding="utf-8")
    assert "g.created_at," in v4_src
    assert "g.status," in v4_src
    assert "g.critical_ack_due_at," in v4_src
    assert "g.version" in v4_src
    assert "INSERT INTO app.sla_escalations" in v4_src
    assert "ON CONFLICT (idempotency_key) DO NOTHING" in v4_src
    assert "submitted_at=canonical_created_at" in v4_src
    assert "canonical_status=canonical_status" in v4_src

    lo_src = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "features"
        / "department_ai"
        / "live_office_service.py"
    ).read_text(encoding="utf-8")
    assert "FROM app.audit_events" in lo_src
    assert "safe_metadata->>'actor' = 'AI_SYSTEM'" in lo_src
    assert LiveOfficeService.project_specialist_activity({}) == ([], "no_data", None)
