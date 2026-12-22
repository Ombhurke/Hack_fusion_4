"""D3 Day 2 tests: Concurrent assignment safety, idempotency, SLA risk & alerts."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.assignments.schemas import AssignGrievanceRequest
from app.features.assignments.service import assign_grievance, validate_target_officer_in_tx
from app.features.reassignment.schemas import ReassignGrievanceRequest
from app.features.reassignment.service import reassign_grievance
from app.features.sla.risk import compute_duration_stats, predict_sla_deadline_risk
from app.features.sla_escalation.service import classify_escalation, evaluate_and_emit_escalations

DEPT_A = uuid.UUID("00000000-0000-4000-8000-00000000d001")
DEPT_B = uuid.UUID("00000000-0000-4000-8000-00000000d002")
JUR_1 = uuid.UUID("00000000-0000-4000-8000-00000000a001")
SUPERVISOR = uuid.UUID("00000000-0000-4000-8000-000000000301")
OFFICER_A = uuid.UUID("00000000-0000-4000-8000-000000000201")
OFFICER_B = uuid.UUID("00000000-0000-4000-8000-000000000202")
GID = uuid.UUID("00000000-0000-4000-8000-000000009001")


def _settings() -> Settings:
    return Settings(
        app_env="test",
        supabase_url="https://example.supabase.co",
        supabase_project_ref="example",
    )


class _StrictAssignCursor:
    def __init__(self, store: _StrictAssignStore) -> None:
        self._store = store
        self._one: tuple[Any, ...] | None = None
        self._rows: list[tuple[Any, ...]] = []

    def __enter__(self) -> _StrictAssignCursor:
        return self

    def __exit__(self, *_a: object) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self._store.executed.append((sql, params))
        norm = " ".join(sql.split())
        if norm.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
            return
        if "FROM app.operational_action_receipts" in norm:
            rec = self._store.receipts.get(params[0])
            self._one = (rec,) if rec is not None else None
        elif "INSERT INTO app.operational_action_receipts" in norm:
            import json

            self._store.receipts[params[0]] = json.loads(params[5])
        elif "WHERE user_id = %s AND is_active = true" in norm:
            self._rows = [("supervisor", DEPT_A, None)]
        elif "FROM app.staff_assignments WHERE user_id = %s" in norm:
            uid = params[0]
            self._rows = list(self._store.staff_dir.get(uid, []))
        elif "FROM app.grievances g" in norm:
            g = self._store.grievance
            self._one = (
                g["id"],
                g["tracking_ref"],
                g["department_id"],
                g["jurisdiction_id"],
                g["status"],
                g["version"],
            )
            if "g.assigned_officer_id" in norm:
                self._one = (
                    g["id"],
                    g["tracking_ref"],
                    g["department_id"],
                    g["jurisdiction_id"],
                    g["assigned_officer_id"],
                    g["status"],
                    g["version"],
                )
        elif "UPDATE app.grievances SET assigned_officer_id = %s" in norm:
            self._store.grievance["assigned_officer_id"] = params[0]
            if len(params) == 4:
                self._store.grievance["status"] = params[1]
            self._store.grievance["version"] = int(self._store.grievance["version"]) + 1
            # Assert SLA deadline columns are NEVER touched in UPDATE statements.
            assert "sla_due_at" not in norm
            assert "critical_ack_due_at" not in norm
        elif "UPDATE app.grievance_assignments SET effective_to = %s" in norm:
            now_val = params[0]
            for row in self._store.assignments:
                if row["effective_to"] is None:
                    row["effective_to"] = now_val
        elif "INSERT INTO app.grievance_assignments" in norm:
            aid = uuid.uuid4()
            self._store.assignments.append(
                {
                    "id": aid,
                    "officer": params[3],
                    "effective_to": None,
                }
            )
            self._one = (aid,)
        elif "INSERT INTO app.notifications" in norm:
            idem = params[5]
            if idem in self._store.notif_keys:
                self._one = None
            else:
                self._store.notif_keys.add(idem)
                self._one = (uuid.uuid4(),)
        elif "app.append_audit_event" in norm:
            self._store.audit_count += 1
            self._one = (uuid.uuid4(),)
        else:
            self._one = None
            self._rows = []

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._one

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _StrictAssignStore:
    _d3_ops_strict = True

    def __init__(self) -> None:
        self.sla_due = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
        self.grievance: dict[str, Any] = {
            "id": GID,
            "tracking_ref": "LS-2026-D201",
            "department_id": DEPT_A,
            "jurisdiction_id": JUR_1,
            "status": "ASSIGNED",
            "assigned_officer_id": None,
            "version": 1,
            "sla_due_at": self.sla_due,
        }
        self.staff_dir: dict[uuid.UUID, list[tuple[Any, ...]]] = {
            OFFICER_A: [("officer", DEPT_A, JUR_1, True, None, "AVAILABLE")],
            OFFICER_B: [("officer", DEPT_A, JUR_1, True, None, "AVAILABLE")],
        }
        self.assignments: list[dict[str, Any]] = []
        self.receipts: dict[str, dict[str, Any]] = {}
        self.notif_keys: set[str] = set()
        self.audit_count = 0
        self.executed: list[tuple[str, Any]] = []

    def cursor(self) -> _StrictAssignCursor:
        return _StrictAssignCursor(self)

    def execute(self, sql: str, params: Any = None) -> _StrictAssignCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield

    @contextmanager
    def rls(
        self, _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_StrictAssignStore]:
        yield self


def test_day2_concurrent_assign_version_conflict_and_single_owner() -> None:
    """Two simultaneous assignments at version 1 yield one owner; second fails 409."""
    store = _StrictAssignStore()
    actor = AuthenticatedCitizen(user_id=SUPERVISOR, email="sup@nanded.gov.in")

    with patch("app.features.assignments.service.open_rls_transaction", store.rls):
        winner = assign_grievance(
            actor,
            "LS-2026-D201",
            AssignGrievanceRequest(
                assigned_officer_id=OFFICER_A,
                assignment_reason="First assignment claim",
                expected_version=1,
            ),
            _settings(),
        )
        assert winner.assigned_officer_id == OFFICER_A
        assert winner.sla_due_at_preserved is True

        # Competing request with stale expected_version=1 is rejected cleanly.
        with pytest.raises(HTTPException) as exc:
            assign_grievance(
                actor,
                "LS-2026-D201",
                AssignGrievanceRequest(
                    assigned_officer_id=OFFICER_B,
                    assignment_reason="Competing stale request",
                    expected_version=1,
                ),
                _settings(),
            )
        assert exc.value.status_code == 409

    active_rows = [r for r in store.assignments if r["effective_to"] is None]
    assert len(active_rows) == 1
    assert active_rows[0]["officer"] == OFFICER_A
    assert store.grievance["sla_due_at"] == store.sla_due


def test_day2_idempotent_assign_and_reassign_preserves_sla() -> None:
    """Repeated assign with same idempotency_key replays; reassign preserves SLA deadline."""
    store = _StrictAssignStore()
    actor = AuthenticatedCitizen(user_id=SUPERVISOR, email="sup@nanded.gov.in")

    with patch("app.features.assignments.service.open_rls_transaction", store.rls):
        req = AssignGrievanceRequest(
            assigned_officer_id=OFFICER_A,
            assignment_reason="Initial dispatch",
            expected_version=1,
            idempotency_key="idem-assign-001",
        )
        first = assign_grievance(actor, "LS-2026-D201", req, _settings())
        replay = assign_grievance(actor, "LS-2026-D201", req, _settings())
        assert first.replayed is False
        assert replay.replayed is True
        assert replay.assignment_id == first.assignment_id
        assert len(store.assignments) == 1
        assert len(store.notif_keys) == 1

    with patch("app.features.reassignment.service.open_rls_transaction", store.rls):
        transfer = reassign_grievance(
            actor,
            "LS-2026-D201",
            ReassignGrievanceRequest(
                new_officer_id=OFFICER_B,
                reassignment_reason="Load balancing handoff",
                expected_version=store.grievance["version"],
                idempotency_key="idem-reassign-001",
            ),
            _settings(),
        )
        assert transfer.previous_officer_id == OFFICER_A
        assert transfer.new_officer_id == OFFICER_B
        assert transfer.sla_due_at_preserved is True
        assert store.grievance["sla_due_at"] == store.sla_due

    active_rows = [r for r in store.assignments if r["effective_to"] is None]
    assert len(active_rows) == 1
    assert active_rows[0]["officer"] == OFFICER_B

    # Reusing same idempotency_key against another grievance is rejected (409).
    with patch("app.features.assignments.service.open_rls_transaction", store.rls):
        with pytest.raises(HTTPException) as cross_exc:
            assign_grievance(
                actor,
                "LS-2026-OTHER",
                AssignGrievanceRequest(
                    assigned_officer_id=OFFICER_A,
                    assignment_reason="Cross-case replay test",
                    idempotency_key="idem-assign-001",
                ),
                _settings(),
            )
        assert cross_exc.value.status_code == 409


def test_day2_target_officer_validation_rejects_expired_wrong_dept_and_unavailable() -> None:
    """Target officer validator blocks expired, wrong-dept, and unavailable officers."""
    store = _StrictAssignStore()
    expired_id = uuid.uuid4()
    unavail_id = uuid.uuid4()
    other_dept_id = uuid.uuid4()
    store.staff_dir[expired_id] = [
        ("officer", DEPT_A, JUR_1, True, datetime.now(UTC) - timedelta(days=1), "AVAILABLE")
    ]
    store.staff_dir[unavail_id] = [("officer", DEPT_A, JUR_1, True, None, "ON_LEAVE")]
    store.staff_dir[other_dept_id] = [("officer", DEPT_B, JUR_1, True, None, "AVAILABLE")]

    exp_res = validate_target_officer_in_tx(
        store,
        target_user_id=expired_id,
        department_id=DEPT_A,
        jurisdiction_id=JUR_1,  # type: ignore[arg-type]
    )
    assert exp_res.eligible is False
    assert exp_res.reason_code == "TARGET_ROLE_EXPIRED"

    unav_res = validate_target_officer_in_tx(
        store,
        target_user_id=unavail_id,
        department_id=DEPT_A,
        jurisdiction_id=JUR_1,  # type: ignore[arg-type]
    )
    assert unav_res.eligible is False
    assert unav_res.reason_code == "TARGET_OFFICER_UNAVAILABLE"

    dept_res = validate_target_officer_in_tx(
        store,
        target_user_id=other_dept_id,
        department_id=DEPT_A,
        jurisdiction_id=JUR_1,  # type: ignore[arg-type]
    )
    assert dept_res.eligible is False
    assert dept_res.reason_code == "TARGET_WRONG_DEPARTMENT"


def test_day2_sla_deadline_risk_prediction_and_pre_deadline_alert_dedup() -> None:
    """Historical duration stats drive AT_RISK pre-deadline alerts without ML claims or dupes."""
    submitted = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    due = submitted + timedelta(hours=72)
    now = submitted + timedelta(hours=36)  # 36h remaining (outside 24h fixed window!)

    hist = compute_duration_stats([78.0, 84.0, 90.0, 96.0, 102.0])
    assert hist is not None and hist.sample_size == 5

    risk = predict_sla_deadline_risk(
        submitted,
        due,
        now,
        canonical_status="IN_PROGRESS",
        historical_stats=hist,
    )
    assert risk.risk_level == "AT_RISK"
    assert risk.basis == "historical_and_age"
    assert risk.is_ml_model is False
    assert "not ML" in risk.explanation

    esc = classify_escalation(
        now=now,
        canonical_status="IN_PROGRESS",
        priority="MEDIUM",
        sla_due_at=due,
        critical_ack_due_at=None,
        risk_prediction=risk,
    )
    assert esc is not None
    assert esc[0] == "L1_WARNING"
    assert esc[1] == "SLA_HISTORICAL_AT_RISK"

    # Normal case with short historical durations stays NORMAL.
    fast_hist = compute_duration_stats([12.0, 16.0, 20.0, 24.0])
    normal_risk = predict_sla_deadline_risk(
        submitted,
        due,
        submitted + timedelta(hours=10),
        canonical_status="IN_PROGRESS",
        historical_stats=fast_hist,
    )
    assert normal_risk.risk_level == "NORMAL"

    # Retry escalation evaluation -> zero duplicate alerts emitted.
    seen_keys: set[str] = set()

    class _EscCursor:
        def __init__(self) -> None:
            self._one: tuple[Any, ...] | None = None
            self._rows: list[tuple[Any, ...]] = []

        def __enter__(self) -> _EscCursor:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def execute(self, sql: str, params: Any = None) -> None:
            if sql.strip().startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
                return
            if "FROM app.staff_assignments" in sql:
                self._rows = [("supervisor",)]
            elif "FROM app.grievances g" in sql:
                self._rows = [
                    (
                        GID,
                        "LS-2026-ESC1",
                        "Main road pothole",
                        "IN_PROGRESS",
                        "HIGH",
                        DEPT_A,
                        "Roads",
                        OFFICER_A,
                        now + timedelta(hours=10),
                        None,
                        "CAT-ROADS",
                        submitted,
                    )
                ]
            elif "app.emit_sla_escalation" in sql:
                idem = params[5]
                existed = idem in seen_keys
                seen_keys.add(idem)
                self._one = (uuid.uuid4(), uuid.uuid4(), existed)
            elif "app.append_audit_event" in sql:
                self._one = (uuid.uuid4(),)

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._one

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self._rows

    class _EscConn:
        def cursor(self) -> _EscCursor:
            return _EscCursor()

        def execute(self, sql: str, params: Any = None) -> _EscCursor:
            cur = self.cursor()
            cur.execute(sql, params)
            return cur

        @contextmanager
        def transaction(self) -> Iterator[None]:
            yield

    @contextmanager
    def _esc_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_EscConn]:
        yield _EscConn()

    actor = AuthenticatedCitizen(user_id=SUPERVISOR, email="sup@nanded.gov.in")
    with patch("app.features.sla_escalation.service.open_rls_transaction", _esc_rls):
        run1 = evaluate_and_emit_escalations(actor, _settings())
        run2 = evaluate_and_emit_escalations(actor, _settings())

    assert run1.newly_escalated_count == 1
    assert run1.duplicate_skipped_count == 0
    assert run2.newly_escalated_count == 0
    assert run2.duplicate_skipped_count == 1
    assert len(seen_keys) == 1
