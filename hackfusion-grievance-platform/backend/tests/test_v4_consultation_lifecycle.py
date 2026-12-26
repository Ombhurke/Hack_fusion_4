"""Focused regression tests for B05 atomic consultation wait, reply reconciliation,
timeout escalation, late/duplicate replies, and rubric-gated final officer decisions.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.features.v4_consultation.service import ConsultationCycleService
from app.features.v4_workspace import consultation_lifecycle, lifecycle_service
from app.features.v4_workspace.lifecycle_service import (
    FinalOfficerDecisionRequest,
    PostgresV4LifecycleCoordinator,
    StartCitizenVerificationRequest,
)


class _FakeResult:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self._rows = rows or []

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _FakeConn:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _FakeResult:
        p = tuple(params) if not isinstance(params, tuple) else params
        self.queries.append((sql, p))
        return self._handler(sql, p)


def _actor(uid: str = "31348238-fad9-4803-836a-78c16c4617af") -> AuthenticatedCitizen:
    return AuthenticatedCitizen(user_id=UUID(uid), email="officer@example.org")


def _grievance(
    *,
    status: str = "RESOLUTION_PENDING_REVIEW",
    dept_code: str = "D002",
    category_id: str = "C004",
    subcategory: str = "Irregular water supply",
    title: str = "Very low water pressure in Dharampeth",
    is_sensitive: bool = False,
    top_role: str = "officer",
) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "id": "d83c06e5-c751-416f-82de-6e2b40b2cbc1",
        "tracking_ref": "LS-2026-34B4FD2D",
        "department_id": "46f58429-cbb5-481b-aa05-88c9161211c0",
        "department_code": dept_code,
        "department_name": "Water Supply Department",
        "title": title,
        "public_summary": "Low pressure in morning supply.",
        "status": status,
        "priority": "MEDIUM",
        "broad_taluka": "Nagpur Urban",
        "broad_locality": "Dharampeth",
        "sla_due_at": now + timedelta(days=5),
        "assigned_officer_id": "officer-1",
        "version": 5,
        "category_id": category_id,
        "is_sensitive": is_sensitive,
        "subcategory": subcategory,
        "policy_note": None,
        "top_role": top_role,
    }


def test_ensure_active_consultation_wait_is_idempotent_and_preserves_deadline() -> None:
    waits: dict[str, tuple[str, datetime]] = {}
    due1 = datetime(2026, 12, 29, 21, 11, 33, tzinfo=UTC)
    due2 = due1 + timedelta(days=5)

    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        if "FROM app.v4_workflow_waits" in sql:
            key = f"{params[0]}|{params[1]}"
            if key in waits:
                return _FakeResult([(waits[key][0],)])
            return _FakeResult([])
        if "INSERT INTO app.v4_workflow_waits" in sql:
            wid = f"wait-{len(waits) + 1}"
            key = f"{params[0]}|{params[3]}"
            waits[key] = (wid, params[7])
            return _FakeResult([(wid,)])
        raise AssertionError(f"Unexpected SQL: {sql}")

    conn = _FakeConn(handler)
    w1, c1 = consultation_lifecycle.ensure_active_consultation_wait_in_tx(
        conn,
        thread_id="thread-1",
        case_id="case-1",
        incident_id=None,
        cycle_id="cyc-1",
        epoch=1,
        citizen_due_at=due1,
    )
    w2, c2 = consultation_lifecycle.ensure_active_consultation_wait_in_tx(
        conn,
        thread_id="thread-1",
        case_id="case-1",
        incident_id=None,
        cycle_id="cyc-1",
        epoch=1,
        citizen_due_at=due2,
    )
    assert c1 is True
    assert c2 is False
    assert w1 == w2
    assert waits["thread-1|cyc-1"][1] == due1


def test_next_cursor_for_all_citizen_outcomes_and_late_replies() -> None:
    assert consultation_lifecycle._next_cursor_for_citizen_outcome("confirm", is_late=False)[0] == (
        "b05:CITIZEN_CONFIRMED_READY_FOR_OFFICER_FINAL"
    )
    assert consultation_lifecycle._next_cursor_for_citizen_outcome("partial", is_late=False)[0] == (
        "b05:CITIZEN_DISPUTED_ACTION_REQUIRED"
    )
    assert consultation_lifecycle._next_cursor_for_citizen_outcome(
        "unresolved", is_late=False
    )[0] == "b05:CITIZEN_DISPUTED_ACTION_REQUIRED"
    assert consultation_lifecycle._next_cursor_for_citizen_outcome("unsure", is_late=False)[0] == (
        "b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW"
    )
    # Late confirm must NOT route to confirmed-ready!
    assert consultation_lifecycle._next_cursor_for_citizen_outcome("confirm", is_late=True)[0] == (
        "b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW"
    )


def test_repeated_start_verification_recovers_active_cycle_without_extending_deadline() -> None:
    preserved_due = datetime(2026, 12, 29, 21, 11, 33, 953275, tzinfo=UTC)
    sla_due = datetime(2026, 12, 31, 18, 31, 37, tzinfo=UTC)
    replaced_called = False
    inserted_cycle = False
    inserted_wait = False

    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        nonlocal replaced_called, inserted_cycle, inserted_wait
        if "FROM app.v4_workflow_threads" in sql:
            return _FakeResult([("475f282e-2750-4665-9b29-1ddf0f5205a8", 1)])
        if "FROM app.v4_consultation_cycles c" in sql:
            return _FakeResult(
                [("cyc-LS-2026-34B4FD2D-e1-v1-d67a87", "ACTIVE", 1, preserved_due, sla_due, 1, 0)]
            )
        if "SET status = 'REPLACED'" in sql:
            replaced_called = True
        if "INSERT INTO app.v4_consultation_cycles" in sql:
            inserted_cycle = True
        if "FROM app.v4_workflow_waits" in sql:
            return _FakeResult([])
        if "INSERT INTO app.v4_workflow_waits" in sql:
            inserted_wait = True
            return _FakeResult([("wait-recovered-1",)])
        if "FROM app.v4_consultation_replies" in sql:
            return _FakeResult([])
        return _FakeResult([])

    conn = _FakeConn(handler)

    @contextmanager
    def fake_tx(_cfg: Any):
        yield conn

    svc = PostgresV4LifecycleCoordinator()
    with (
        patch.object(svc, "_authorize_staff_case", return_value=_grievance()),
        patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
    ):
        res = svc.start_citizen_verification(
            _actor(), "d83c06e5-c751-416f-82de-6e2b40b2cbc1", StartCitizenVerificationRequest()
        )
    assert res.cycleId == "cyc-LS-2026-34B4FD2D-e1-v1-d67a87"
    assert res.recoveredExisting is True
    assert res.waitActive is True
    assert res.citizenDueIso == preserved_due.isoformat()
    assert res.waitWakeAtIso == preserved_due.isoformat()
    assert replaced_called is False
    assert inserted_cycle is False
    assert inserted_wait is True


def test_start_verification_refuses_terminal_case() -> None:
    svc = PostgresV4LifecycleCoordinator()
    with patch.object(svc, "_authorize_staff_case", return_value=_grievance(status="RESOLVED")):
        with pytest.raises(HTTPException) as exc:
            svc.start_citizen_verification(
                _actor(), "case-1", StartCitizenVerificationRequest()
            )
    assert exc.value.status_code == 409


def test_timeout_wake_reconciles_existing_timely_reply_before_expiring() -> None:
    updates: list[str] = []

    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        updates.append(sql)
        if "FROM app.v4_consultation_cycles" in sql:
            return _FakeResult([("cyc-1", "ACTIVE", datetime.now(UTC) - timedelta(hours=1))])
        if "FROM app.v4_consultation_replies" in sql:
            return _FakeResult([("rep-1", "confirm", False)])
        return _FakeResult([])

    conn = _FakeConn(handler)

    @contextmanager
    def fake_tx(_cfg: Any):
        yield conn

    with patch.object(consultation_lifecycle, "open_backend_service_transaction", fake_tx):
        out = consultation_lifecycle.handle_consultation_timeout_wake(
            thread_id="t-1", case_id="c-1", cycle_id="cyc-1", epoch=1
        )
    assert out["outcome"] == "reconciled_existing_reply"
    assert out["cursor"] == "b05:CITIZEN_CONFIRMED_READY_FOR_OFFICER_FINAL"
    assert not any("v4_independent_review_entries" in s for s in updates)
    assert not any("SET status = 'EXPIRED'" in s for s in updates)


def test_timeout_wake_with_no_reply_escalates_and_never_auto_resolves() -> None:
    updates: list[str] = []

    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        updates.append(sql)
        if "FROM app.v4_consultation_cycles" in sql:
            return _FakeResult([("cyc-1", "ACTIVE", datetime.now(UTC) - timedelta(hours=2))])
        if "FROM app.v4_consultation_replies" in sql:
            return _FakeResult([])
        return _FakeResult([])

    conn = _FakeConn(handler)

    @contextmanager
    def fake_tx(_cfg: Any):
        yield conn

    with patch.object(consultation_lifecycle, "open_backend_service_transaction", fake_tx):
        out = consultation_lifecycle.handle_consultation_timeout_wake(
            thread_id="t-1", case_id="c-1", cycle_id="cyc-1", epoch=1
        )
    assert out["outcome"] == "escalated_timeout"
    assert out["review_packet_id"] == "rev-timeout-cyc-1"
    assert any("SET status = 'EXPIRED'" in s for s in updates)
    assert any("INSERT INTO app.v4_independent_review_entries" in s for s in updates)
    assert not any("OFFICER_RESOLVED" in s for s in updates)


def test_late_and_duplicate_citizen_replies_preserve_history() -> None:
    base = datetime(2026, 12, 27, 10, 0, 0, tzinfo=UTC)
    now = [base]
    svc = ConsultationCycleService(clock=lambda: now[0], consultation_days=2)
    cyc = svc.open_cycle(
        case_id="case-1",
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=["case-1"],
        notice_verified_at=base,
        proof_accessible_at=base,
        official_sla_due_at=base + timedelta(days=5),
        acknowledgement_due_at=base + timedelta(days=1),
        committed_completion_at=base + timedelta(days=2),
    )
    first = svc.submit_reply(
        cycle_id=cyc.cycle_id,
        case_id="case-1",
        owner_user_id="citizen-1",
        expected_case_owner_id="citizen-1",
        epoch=1,
        outcome="unresolved",
        note="Still low pressure",
    )
    assert first.reply.is_effective is True
    assert first.reply.is_late is False
    assert first.immediate_work_required is True

    # Second timely reply supersedes prior effective flag while preserving audit history
    second = svc.submit_reply(
        cycle_id=cyc.cycle_id,
        case_id="case-1",
        owner_user_id="citizen-1",
        expected_case_owner_id="citizen-1",
        epoch=1,
        outcome="confirm",
        note="Updated timely confirmation",
    )
    assert second.reply.is_effective is True
    assert second.reply.is_late is False
    hist_mid = svc.get_reply_history(cyc.cycle_id)
    assert len(hist_mid) == 2
    assert sum(1 for r in hist_mid if r.is_effective and not r.is_late) == 1

    # Late reply after deadline is preserved in audit history as late & non-effective
    now[0] = cyc.citizen_due_at + timedelta(hours=3)
    late = svc.submit_reply(
        cycle_id=cyc.cycle_id,
        case_id="case-1",
        owner_user_id="citizen-1",
        expected_case_owner_id="citizen-1",
        epoch=1,
        outcome="partial",
        note="Late follow-up",
    )
    assert late.reply.is_late is True
    assert late.reply.is_effective is False
    hist_end = svc.get_reply_history(cyc.cycle_id)
    assert len(hist_end) == 3
    assert sum(1 for r in hist_end if r.is_effective and not r.is_late) == 1


def test_final_decision_blocks_lowercase_citizen_dispute_for_officer() -> None:
    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        if "FROM app.v4_work_order_tasks" in sql:
            return _FakeResult([("wo-pk", "wo-1", "APPROVED_FOR_DISPATCH")])
        if "FROM app.v4_workflow_threads" in sql:
            return _FakeResult([(1, datetime.now(UTC) - timedelta(days=1))])
        if "FROM app.v4_consultation_cycles" in sql:
            return _FakeResult([("cyc-1", "ACTIVE", 1)])
        if "FROM app.v4_proof_packages" in sql:
            return _FakeResult([("pkg-1", 1, False, "pressure log ok", 0)])
        if "FROM app.field_work_communications" in sql:
            return _FakeResult([])
        if "FROM app.v4_consultation_replies" in sql:
            if "SELECT 1" in sql:
                return _FakeResult([(1,)])
            return _FakeResult([("unresolved",)])
        return _FakeResult([])

    conn = _FakeConn(handler)

    @contextmanager
    def fake_tx(_cfg: Any):
        yield conn

    svc = PostgresV4LifecycleCoordinator()
    with (
        patch.object(svc, "_authorize_staff_case", return_value=_grievance(top_role="officer")),
        patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
    ):
        with pytest.raises(HTTPException) as exc:
            svc.submit_final_officer_decision(
                _actor(),
                "case-1",
                FinalOfficerDecisionRequest(
                    decision="RESOLVE", rationale="Attempting close despite dispute"
                ),
            )
    assert exc.value.status_code == 409
    assert "unresolved" in str(exc.value.detail)


def test_final_decision_rejects_short_note_empty_proof_unsure_and_unverified_attachment() -> None:
    import json

    now = datetime.now(UTC)
    cases = [
        # (desc, proof_count, inbound_rows, cycle_outcome, has_conflict, non_photo_note)
        ("10-char non-photo note alone", 0, [], None, False, "All good here ok"),
        ("empty proof package row alone", 0, [], None, False, None),
        (
            "merely format-validated attachment without adequate proof",
            0,
            [
                (
                    "inbound",
                    "CORRELATED",
                    None,
                    json.dumps(
                        {
                            "has_completion_proof": False,
                            "evidence_adequacy": "missing_evidence",
                        }
                    ),
                    now,
                )
            ],
            None,
            False,
            None,
        ),
        ("unsure citizen reply without verified proof", 0, [], "unsure", True, "Looks fine maybe"),
    ]

    for label, proof_count, inbound_rows, outcome, has_conflict, note in cases:
        def handler(
            sql: str,
            params: tuple[Any, ...],
            _pc: int = proof_count,
            _in: list[Any] = inbound_rows,
            _out: str | None = outcome,
            _conf: bool = has_conflict,
        ) -> _FakeResult:
            if "FROM app.v4_work_order_tasks" in sql:
                return _FakeResult([("wo-pk", "wo-1", "APPROVED_FOR_DISPATCH")])
            if "FROM app.v4_workflow_threads" in sql:
                return _FakeResult([(1, now - timedelta(days=1))])
            if "FROM app.v4_consultation_cycles" in sql:
                return _FakeResult([("cyc-1", "ACTIVE", 1)])
            if "FROM app.v4_proof_packages" in sql:
                return _FakeResult([("pkg-1", 1, False, "note", _pc)])
            if "FROM app.field_work_communications" in sql:
                return _FakeResult(_in)
            if "FROM app.v4_consultation_replies" in sql:
                if "SELECT 1" in sql:
                    return _FakeResult([(1,)] if _conf else [])
                return _FakeResult([(_out,)] if _out else [])
            return _FakeResult([])

        conn = _FakeConn(handler)

        @contextmanager
        def fake_tx(_cfg: Any, _c: _FakeConn = conn):
            yield _c

        svc = PostgresV4LifecycleCoordinator()
        with (
            patch.object(svc, "_authorize_staff_case", return_value=_grievance()),
            patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
        ):
            with pytest.raises(HTTPException) as exc:
                svc.submit_final_officer_decision(
                    _actor(),
                    "case-1",
                    FinalOfficerDecisionRequest(
                        decision="RESOLVE",
                        rationale=f"Trying unsafe closure: {label}",
                        nonPhotoJustification=note,
                    ),
                )
        assert exc.value.status_code == 409, f"Expected 409 for {label}"


def test_final_decision_blocks_bypassing_physical_or_sensitive_evidence_with_citizen_confirm() -> None:
    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        if "FROM app.v4_work_order_tasks" in sql:
            return _FakeResult([("wo-pk", "wo-1", "APPROVED_FOR_DISPATCH")])
        if "FROM app.v4_workflow_threads" in sql:
            return _FakeResult([(1, datetime.now(UTC) - timedelta(days=1))])
        if "FROM app.v4_consultation_cycles" in sql:
            return _FakeResult([("cyc-1", "ACTIVE", 1)])
        if "FROM app.v4_proof_packages" in sql:
            return _FakeResult([])
        if "FROM app.field_work_communications" in sql:
            return _FakeResult([])
        if "FROM app.v4_consultation_replies" in sql:
            if "SELECT 1" in sql:
                return _FakeResult([])
            return _FakeResult([("confirm",)])
        return _FakeResult([])

    conn = _FakeConn(handler)

    @contextmanager
    def fake_tx(_cfg: Any):
        yield conn

    svc = PostgresV4LifecycleCoordinator()
    # Physical leak repair (photo_required=True)
    with (
        patch.object(
            svc,
            "_authorize_staff_case",
            return_value=_grievance(title="Burst water pipe leak on main road"),
        ),
        patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
    ):
        with pytest.raises(HTTPException) as exc1:
            svc.submit_final_officer_decision(
                _actor(),
                "case-1",
                FinalOfficerDecisionRequest(
                    decision="RESOLVE",
                    rationale="Trying to resolve leak on confirm only",
                    nonPhotoJustification="citizen says looks fine",
                ),
            )
    assert exc1.value.status_code == 409
    assert "do not qualify" in str(exc1.value.detail)

    # Sensitive case even in low-pressure category
    with (
        patch.object(svc, "_authorize_staff_case", return_value=_grievance(is_sensitive=True)),
        patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
    ):
        with pytest.raises(HTTPException) as exc2:
            svc.submit_final_officer_decision(
                _actor(),
                "case-1",
                FinalOfficerDecisionRequest(
                    decision="RESOLVE",
                    rationale="Trying to resolve sensitive case without proof",
                ),
            )
    assert exc2.value.status_code == 409
    assert "sensitive case" in str(exc2.value.detail)


def test_final_decision_allows_non_photo_water_pressure_resolve_with_timely_citizen_confirm() -> None:
    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        if "FROM app.v4_work_order_tasks" in sql:
            return _FakeResult([("wo-pk", "wo-1", "APPROVED_FOR_DISPATCH")])
        if "FROM app.v4_workflow_threads" in sql:
            return _FakeResult([(1, datetime.now(UTC) - timedelta(days=1))])
        if "FROM app.v4_consultation_cycles" in sql:
            return _FakeResult([("cyc-1", "ACTIVE", 1)])
        if "FROM app.v4_proof_packages" in sql:
            return _FakeResult([])
        if "FROM app.field_work_communications" in sql:
            return _FakeResult([])
        if "FROM app.v4_consultation_replies" in sql:
            if "SELECT 1" in sql:
                return _FakeResult([])
            return _FakeResult([("confirm",)])
        return _FakeResult([])

    conn = _FakeConn(handler)

    @contextmanager
    def fake_tx(_cfg: Any):
        yield conn

    class _FakeTr:
        to_status = "RESOLVED"
        version = 6

    svc = PostgresV4LifecycleCoordinator()
    with (
        patch.object(svc, "_authorize_staff_case", return_value=_grievance()),
        patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
        patch.object(lifecycle_service, "transition_grievance_status", return_value=_FakeTr()),
    ):
        res = svc.submit_final_officer_decision(
            _actor(),
            "case-1",
            FinalOfficerDecisionRequest(
                decision="RESOLVE",
                rationale="Pressure restored and confirmed by resident.",
            ),
        )
    assert res.officialStatus == "RESOLVED"
    assert res.checkpointCursor == "a08:OFFICER_RESOLVED"


def test_resolve_consultation_wait_state_distinguishes_all_four_states() -> None:
    resolve = lifecycle_service._resolve_consultation_wait_state
    assert resolve(
        cycle_status="ACTIVE",
        has_effective_timely_reply=False,
        active_wait_exists=True,
        consumed_wait_exists=False,
    ) == "pending_response"
    assert resolve(
        cycle_status="ACTIVE",
        has_effective_timely_reply=True,
        active_wait_exists=False,
        consumed_wait_exists=True,
    ) == "response_received"
    assert resolve(
        cycle_status="ACTIVE",
        has_effective_timely_reply=False,
        active_wait_exists=False,
        consumed_wait_exists=True,
    ) == "response_received"
    assert resolve(
        cycle_status="EXPIRED",
        has_effective_timely_reply=False,
        active_wait_exists=False,
        consumed_wait_exists=False,
    ) == "expired"
    assert resolve(
        cycle_status="ACTIVE",
        has_effective_timely_reply=False,
        active_wait_exists=False,
        consumed_wait_exists=False,
    ) == "missing_wait"


def test_start_verification_never_recreates_consumed_wait_after_citizen_reply() -> None:
    preserved_due = datetime(2026, 12, 29, 21, 11, 33, 953275, tzinfo=UTC)
    sla_due = datetime(2026, 12, 31, 18, 31, 37, tzinfo=UTC)
    inserted_wait = False

    def handler(sql: str, params: tuple[Any, ...]) -> _FakeResult:
        nonlocal inserted_wait
        if "FROM app.v4_workflow_threads" in sql:
            return _FakeResult([("475f282e-2750-4665-9b29-1ddf0f5205a8", 1)])
        if "FROM app.v4_consultation_cycles c" in sql:
            return _FakeResult(
                [("cyc-LS-2026-34B4FD2D-e1-v1-d67a87", "ACTIVE", 1, preserved_due, sla_due, 1, 1)]
            )
        if "FROM app.v4_consultation_replies" in sql:
            return _FakeResult([("unsure", "Not sure yet", datetime.now(UTC))])
        if "FROM app.v4_workflow_waits" in sql:
            if "WOKEN_BY_EVENT" in sql:
                return _FakeResult([(1,)])
            return _FakeResult([])
        if "INSERT INTO app.v4_workflow_waits" in sql:
            inserted_wait = True
            return _FakeResult([("should-not-create",)])
        return _FakeResult([])

    conn = _FakeConn(handler)

    @contextmanager
    def fake_tx(_cfg: Any):
        yield conn

    svc = PostgresV4LifecycleCoordinator()
    with (
        patch.object(svc, "_authorize_staff_case", return_value=_grievance()),
        patch.object(lifecycle_service, "open_backend_service_transaction", fake_tx),
    ):
        res = svc.start_citizen_verification(
            _actor(), "d83c06e5-c751-416f-82de-6e2b40b2cbc1", StartCitizenVerificationRequest()
        )
    assert res.waitState == "response_received"
    assert res.waitActive is False
    assert res.latestOutcome == "unsure"
    assert res.citizenDueIso == preserved_due.isoformat()
    assert inserted_wait is False


def test_repeated_response_changes_before_deadline_and_separate_late_reply() -> None:
    base = datetime(2026, 12, 27, 10, 0, 0, tzinfo=UTC)
    clock = [base]
    svc = ConsultationCycleService(clock=lambda: clock[0], consultation_days=2)
    cyc = svc.open_cycle(
        case_id="case-1",
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=["case-1"],
        notice_verified_at=base,
        proof_accessible_at=base,
        official_sla_due_at=base + timedelta(days=5),
        acknowledgement_due_at=base + timedelta(days=1),
        committed_completion_at=base + timedelta(days=2),
    )

    # Unsure -> Not resolved -> Resolved BEFORE deadline
    r1 = svc.submit_reply(
        cycle_id=cyc.cycle_id, case_id="case-1", owner_user_id="c1",
        expected_case_owner_id="c1", epoch=1, outcome="unsure", note="First check",
    )
    clock[0] = base + timedelta(hours=2)
    r2 = svc.submit_reply(
        cycle_id=cyc.cycle_id, case_id="case-1", owner_user_id="c1",
        expected_case_owner_id="c1", epoch=1, outcome="unresolved", note="Pressure dropped",
    )
    clock[0] = base + timedelta(hours=5)
    r3 = svc.submit_reply(
        cycle_id=cyc.cycle_id, case_id="case-1", owner_user_id="c1",
        expected_case_owner_id="c1", epoch=1, outcome="confirm", note="Restored now",
    )
    assert r1.reply.is_late is False and r2.reply.is_late is False and r3.reply.is_late is False
    hist = svc.get_reply_history(cyc.cycle_id)
    assert len(hist) == 3
    effective = [r for r in hist if r.is_effective and not r.is_late]
    assert len(effective) == 1
    assert effective[0].outcome == "confirm"

    # Late response AFTER deadline remains separate (never overwrites effective timely reply)
    clock[0] = cyc.citizen_due_at + timedelta(hours=1)
    r4 = svc.submit_reply(
        cycle_id=cyc.cycle_id, case_id="case-1", owner_user_id="c1",
        expected_case_owner_id="c1", epoch=1, outcome="unresolved", note="Late dispute",
    )
    assert r4.reply.is_late is True and r4.reply.is_effective is False
    hist_after = svc.get_reply_history(cyc.cycle_id)
    assert len(hist_after) == 4
    effective_after = [r for r in hist_after if r.is_effective and not r.is_late]
    assert len(effective_after) == 1 and effective_after[0].outcome == "confirm"
    assert sum(1 for r in hist_after if r.is_late) == 1


def test_typed_evidence_assessment_contract_positive_and_negative_paths() -> None:
    from app.features.v4_workspace.reply_lifecycle import (
        build_evidence_assessment_contract,
        evaluate_inbound_evidence_for_closure,
    )

    # 1. Negative: format-valid PDF/photo that is irrelevant MUST FAIL
    irrel = build_evidence_assessment_contract(
        category="unrelated",
        validated_photo_count=1,
        validated_doc_count=1,
        rejected_count=0,
        claims_completion=True,
        has_substantive_findings=False,
        citizen_confirmed=False,
        photo_required=True,
        verification_status="verified",
    )
    assert irrel.relevance_status == "irrelevant"
    assert irrel.qualifies_for_closure(photo_required=True, is_sensitive=False) is False
    assert irrel.qualifies_for_closure(photo_required=False, is_sensitive=False) is False

    # 2. Negative: format-valid relevant photo still pending_officer_verification MUST FAIL
    pending = build_evidence_assessment_contract(
        category="claimed_completion",
        validated_photo_count=1,
        validated_doc_count=0,
        rejected_count=0,
        claims_completion=True,
        has_substantive_findings=True,
        citizen_confirmed=False,
        photo_required=True,
    )
    assert pending.verification_status == "pending_officer_verification"
    assert pending.qualifies_for_closure(photo_required=True, is_sensitive=False) is False

    # 3. Negative: verified document alone MUST FAIL on photo_required=True or is_sensitive=True
    doc_only = build_evidence_assessment_contract(
        category="claimed_completion",
        validated_photo_count=0,
        validated_doc_count=1,
        rejected_count=0,
        claims_completion=True,
        has_substantive_findings=True,
        citizen_confirmed=False,
        photo_required=False,
        verification_status="verified",
    )
    assert doc_only.qualifies_for_closure(photo_required=True, is_sensitive=False) is False
    assert doc_only.qualifies_for_closure(photo_required=False, is_sensitive=True) is False
    # 4. Positive: verified relevant document PASSES on non-photo non-sensitive case (e.g. C004)
    assert doc_only.qualifies_for_closure(photo_required=False, is_sensitive=False) is True

    # 5. Positive: verified relevant photo PASSES on physical repair and sensitive cases
    photo_ok = build_evidence_assessment_contract(
        category="claimed_completion",
        validated_photo_count=1,
        validated_doc_count=0,
        rejected_count=0,
        claims_completion=True,
        has_substantive_findings=True,
        citizen_confirmed=False,
        photo_required=True,
        is_sensitive=True,
        verification_status="verified",
    )
    assert photo_ok.qualifies_for_closure(photo_required=True, is_sensitive=True) is True

    # 6. Persisted JSON evaluator rejects legacy text_only_claim & unverified legacy photo
    assert evaluate_inbound_evidence_for_closure(
        {"has_completion_proof": True, "evidence_adequacy": "photo"},
        photo_required=True,
        is_sensitive=False,
    ) is False
    assert evaluate_inbound_evidence_for_closure(
        {
            "has_completion_proof": True,
            "evidence_adequacy": "document",
            "evidence_format": "validated_document",
            "evidence_relevance": "relevant",
            "evidence_adequacy_status": "adequate_for_rubric",
            "evidence_verification": "verified",
        },
        photo_required=False,
        is_sensitive=False,
    ) is True
    assert evaluate_inbound_evidence_for_closure(
        {
            "has_completion_proof": True,
            "evidence_adequacy": "document",
            "evidence_format": "validated_document",
            "evidence_relevance": "relevant",
            "evidence_adequacy_status": "adequate_for_rubric",
            "evidence_verification": "pending_officer_verification",
        },
        photo_required=False,
        is_sensitive=False,
    ) is False
