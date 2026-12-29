"""Automated tests for Group 2: Officer Command Center backend features."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.officer_scheduling.service import derive_contractor_response_status
from app.main import create_app


class _FakeCursor:
    def __init__(
        self, responses: list[object], executed: list[tuple[str, object]] | None = None
    ) -> None:
        self._responses = responses
        self._current: object = None
        self._executed = executed if executed is not None else []

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, params: object = None) -> None:
        self._executed.append((sql, params))
        if self._responses:
            nxt = self._responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            self._current = nxt
        else:
            self._current = []

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._current if isinstance(self._current, list) else []

    def fetchone(self) -> tuple[object, ...] | None:
        return self._current if isinstance(self._current, tuple) else None


class _FakeConnection:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.executed: list[tuple[str, object]] = []

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self._responses, self.executed)

    def execute(self, sql: str, params: object = None) -> _FakeCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


def _client(actor_id: uuid.UUID) -> TestClient:
    app = create_app(
        Settings(
            app_env="test",
            supabase_url="https://example.supabase.co",
            supabase_project_ref="example",
        )
    )
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=actor_id,
        email="officer@nanded.gov.in",
    )
    return TestClient(app)


def test_group2_auth_and_non_staff_forbidden() -> None:
    """Unauthenticated callers get 401 and citizen callers without staff assignments get 403."""
    anon = TestClient(
        create_app(
            Settings(
                app_env="test",
                supabase_url="https://example.supabase.co",
                supabase_project_ref="example",
            )
        )
    )
    assert anon.get("/api/v1/officer/command-center").status_code == 401
    assert anon.get("/api/v1/officer/grievances/LS-2026-1/priority-intelligence").status_code == 401
    assert anon.get("/api/v1/officer/schedules").status_code == 401

    client = _client(uuid.uuid4())

    @contextmanager
    def _empty_staff(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection([[]])

    with patch("app.features.officer_dashboard.service.open_rls_transaction", _empty_staff):
        assert client.get("/api/v1/officer/command-center").status_code == 403
        assert (
            client.post(
                "/api/v1/officer/grievances/LS-2026-1/reject",
                json={"reason": "Invalid duplicate grievance submitted twice"},
            ).status_code
            == 403
        )
    with patch("app.features.priority_intelligence.service.open_rls_transaction", _empty_staff):
        assert (
            client.get("/api/v1/officer/grievances/LS-2026-1/priority-intelligence").status_code
            == 403
        )
    with patch("app.features.officer_scheduling.service.open_rls_transaction", _empty_staff):
        assert client.get("/api/v1/officer/schedules").status_code == 403


def test_group2_cross_department_and_jurisdiction_restrictions() -> None:
    """Officers cannot access cases outside assigned department or jurisdiction."""
    actor_id = uuid.uuid4()
    dept_a = uuid.uuid4()
    dept_b = uuid.uuid4()
    jur_1 = uuid.uuid4()
    jur_2 = uuid.uuid4()
    gid = uuid.uuid4()
    client = _client(actor_id)

    @contextmanager
    def _cross_dept_cc(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_a, "D001", "Public Works", jur_1, "Nanded", True)],
                [(dept_a, "D001", "Public Works", "officer", jur_1, "Nanded")],
            ]
        )

    with patch("app.features.officer_dashboard.service.open_rls_transaction", _cross_dept_cc):
        res = client.get(f"/api/v1/officer/command-center?department_id={dept_b}")
    assert res.status_code == 403

    now = datetime.now(UTC)

    @contextmanager
    def _other_jur_case(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_a, "D001", "Public Works", jur_1, "Nanded", True)],
                (
                    gid,
                    "LS-2026-J9",
                    "Bridge crack",
                    "Deck damage",
                    "ASSIGNED",
                    "MEDIUM",
                    1,
                    "C001",
                    "Roads",
                    "MEDIUM",
                    False,
                    dept_a,
                    jur_2,
                    now + timedelta(hours=10),
                    None,
                ),
            ]
        )

    with patch("app.features.priority_intelligence.service.open_rls_transaction", _other_jur_case):
        res_prio = client.get("/api/v1/officer/grievances/LS-2026-J9/priority-intelligence")
    assert res_prio.status_code == 403


def test_group2_command_center_metrics_and_breakdowns() -> None:
    """Command center returns all 9 metrics and real breakdowns within authorized scope."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    ev_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    @contextmanager
    def _cc_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                [(dept_id, "D002", "Water Supply", "officer", None, None)],
                # agg_row (22 columns)
                (4, 9, 2, 3, 2, 1, 2, 2, 2, 1, 3, 1, 1, 1, 1, 2, 4, 2, 2, 1, 0, 0),
                # dept_rows
                [(dept_id, "Water Supply", 9, 7, 2, 3, 2, 2)],
                # act_rows
                [
                    (
                        ev_id,
                        gid,
                        "LS-2026-W1",
                        "Burst main",
                        "STATUS_CHANGE",
                        "officer",
                        "ASSIGNED -> IN_PROGRESS",
                        now,
                    )
                ],
                # action_rows
                [
                    (
                        gid,
                        "LS-2026-W1",
                        "Burst main",
                        "Water Supply",
                        "CRITICAL",
                        "IN_PROGRESS",
                        actor_id,
                        now - timedelta(hours=3),
                    )
                ],
            ]
        )

    with patch("app.features.officer_dashboard.service.open_rls_transaction", _cc_rls):
        res = client.get("/api/v1/officer/command-center")

    assert res.status_code == 200
    body = res.json()
    assert body["metrics"] == {
        "total_assigned": 4,
        "total_in_scope": 9,
        "newly_received": 2,
        "pending_review": 3,
        "high_priority": 2,
        "critical_public_safety": 1,
        "in_progress": 2,
        "overdue": 2,
        "resolved": 2,
        "awaiting_verification": 1,
    }
    assert body["sla_overview"]["overdue"] == 2
    assert body["sla_overview"]["on_track_pct"] == 66.7
    assert body["department_workload"][0]["department_name"] == "Water Supply"
    assert body["pending_actions"][0]["action_kind"] == "OVERDUE_SLA"
    assert body["recent_activity"][0]["tracking_ref"] == "LS-2026-W1"


def test_group2_queue_sla_state_filter_and_sorting() -> None:
    """Queue filters by sla_state, sorts by priority/SLA, and computes SLA deltas."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)
    captured_sql: list[str] = []

    @contextmanager
    def _q_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        conn = _FakeConnection(
            [
                [(dept_id, "D002", "Water Supply", "officer", None, None)],
                (1, 1, 0, 0, 0, 0),
                [
                    (
                        gid,
                        "LS-2026-Q1",
                        "Leak near ward 3",
                        "Pipeline ruptured",
                        "C002",
                        "Water",
                        "Leak",
                        dept_id,
                        "Water Supply",
                        None,
                        "Nanded",
                        "Ward 3",
                        "IN_PROGRESS",
                        "CRITICAL",
                        now - timedelta(hours=4),
                        actor_id,
                        False,
                        now - timedelta(days=1),
                        now,
                    )
                ],
                [],
                [],
            ]
        )
        original_exec = conn.execute

        def _spy(sql: str, params: object = None) -> _FakeCursor:
            captured_sql.append(sql)
            return original_exec(sql, params)

        conn.execute = _spy  # type: ignore[method-assign]
        yield conn

    with patch("app.services.officer_queue_service.open_rls_transaction", _q_rls):
        res = client.get("/api/v1/officer/grievances?sla_state=overdue&sort=sla_deadline")

    assert res.status_code == 200
    body = res.json()
    assert body["applied_filters"]["sla_state"] == "overdue"
    assert body["applied_filters"]["sort"] == "sla_deadline"
    card = body["items"][0]
    assert card["sla_state"] == "overdue"
    assert card["overdue_seconds"] >= 14000
    assert card["ai_risk_level"] == "OVERDUE"
    assert any(
        "g.sla_due_at < now()" in s and "g.sla_due_at ASC NULLS LAST" in s
        for s in captured_sql
    )


def test_group2_priority_intelligence_and_manual_override_with_audit() -> None:
    """Priority intelligence explains factors honestly and override requires reason + audits."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    dec_id = uuid.uuid4()
    audit_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # Reject short/blank explanation
    res_short = client.post(
        "/api/v1/officer/grievances/LS-2026-P1/priority-decision",
        json={"action": "override", "target_priority": "HIGH", "explanation": "ok"},
    )
    assert res_short.status_code == 422

    recorded: list[_FakeConnection] = []

    @contextmanager
    def _prio_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        conn = _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                (
                    gid,
                    "LS-2026-P1",
                    "Live wire and flooding hazard",
                    "Waterlogging blocking road near junction",
                    "ASSIGNED",
                    "LOW",
                    2,
                    "C002",
                    "Electricity & Flooding",
                    "MEDIUM",
                    True,
                    dept_id,
                    None,
                    now - timedelta(hours=2),
                    None,
                ),
                (3, now),  # UPDATE app.grievances
                (dec_id, now),  # INSERT app.grievance_priority_decisions
                (audit_id,),  # SELECT app.append_audit_event
            ]
        )
        recorded.append(conn)
        yield conn

    with patch("app.features.priority_intelligence.service.open_rls_transaction", _prio_rls):
        res_ok = client.post(
            "/api/v1/officer/grievances/LS-2026-P1/priority-decision",
            json={
                "action": "override",
                "target_priority": "CRITICAL",
                "explanation": "Verified exposed high-voltage cable in standing water.",
                "expected_version": 2,
            },
        )
    assert res_ok.status_code == 200
    body = res_ok.json()
    assert body["previous_priority"] == "LOW"
    assert body["recommended_priority"] == "CRITICAL"
    assert body["updated_priority"] == "CRITICAL"
    assert body["decision_kind"] == "MANUAL_OVERRIDE"
    assert body["audit_event_id"] == str(audit_id)

    # Also test GET intelligence honest unavailable flags
    @contextmanager
    def _get_prio(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                (
                    gid,
                    "LS-2026-P1",
                    "Exposed live wire hazard",
                    "Waterlogging blocking road",
                    "ASSIGNED",
                    "LOW",
                    2,
                    "C002",
                    "Public Safety",
                    "MEDIUM",
                    True,
                    dept_id,
                    None,
                    now - timedelta(hours=2),
                    None,
                ),
            ]
        )

    with patch("app.features.priority_intelligence.service.open_rls_transaction", _get_prio):
        res_intel = client.get("/api/v1/officer/grievances/LS-2026-P1/priority-intelligence")
    assert res_intel.status_code == 200
    intel = res_intel.json()
    assert intel["original_priority"] == "LOW"
    assert intel["recommended_priority"] == "CRITICAL"
    assert intel["data_availability"]["verified_public_assets_available"] is False
    assert intel["data_availability"]["affected_people_available"] is False
    assert len(intel["data_availability"]["unavailable_reasons"]) >= 2


def test_group2_review_reject_and_forward_department() -> None:
    """Reject requires min 10-char reason; forward transfers cleanly via routing RPC + audits."""
    actor_id = uuid.uuid4()
    dept_a = uuid.uuid4()
    dept_b = uuid.uuid4()
    gid = uuid.uuid4()
    audit_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    assert (
        client.post(
            "/api/v1/officer/grievances/LS-2026-R1/reject",
            json={"reason": "too short"},
        ).status_code
        == 422
    )

    @contextmanager
    def _reject_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_a, "D001", "Roads", None, None, True)],
                (gid, "LS-2026-R1", dept_a, "Roads", None, "C001", "TRIAGE_PENDING", 1),
                (2, now),
                (),
                (audit_id,),
            ]
        )

    with patch("app.features.officer_dashboard.service.open_rls_transaction", _reject_rls):
        res_rej = client.post(
            "/api/v1/officer/grievances/LS-2026-R1/reject",
            json={"reason": "Duplicate submission already resolved under LS-2026-0001"},
        )
    assert res_rej.status_code == 200
    assert res_rej.json()["action"] == "REJECTED_INVALID"
    assert res_rej.json()["canonical_status"] == "CLOSED"

    @contextmanager
    def _fwd_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_a, "D001", "Roads", None, None, True)],
                (gid, "LS-2026-F1", dept_a, None, "C001", "HIGH", "TRIAGE_PENDING", 1),
                (dept_b, "Water Supply Department", "C002", True),
                (gid, "LS-2026-F1", "C002", dept_b, None, "HIGH", "TRIAGE_PENDING", 2),
                (audit_id,),
            ]
        )

    with patch("app.features.officer_dashboard.service.open_rls_transaction", _fwd_rls):
        res_fwd = client.post(
            "/api/v1/officer/grievances/LS-2026-F1/forward-department",
            json={
                "target_department_id": str(dept_b),
                "reason": "Belongs to Water Supply distribution pipeline jurisdiction.",
            },
        )
    assert res_fwd.status_code == 200
    assert res_fwd.json()["action"] == "FORWARDED_DEPARTMENT"
    assert res_fwd.json()["department_id"] == str(dept_b)


def test_group2_contractor_status_derivation_never_auto_accepts() -> None:
    """Contractor status never reports Accepted merely because assignment/schedule exists."""
    now = datetime.now(UTC)

    st, lbl, _ = derive_contractor_response_status(
        schedule_status="SCHEDULED",
        reschedule_count=0,
        has_reassignment_history=False,
        workflow_state=None,
        accepted_at=None,
        due_at=now + timedelta(hours=24),
        reminders_sent=0,
        max_reminders=2,
        outbound_sent_count=0,
        latest_inbound_interpretation=None,
        now_utc=now,
    )
    assert st == "NOT_CONTACTED"
    assert lbl == "Not yet contacted"

    st_wait, _, _ = derive_contractor_response_status(
        schedule_status="SCHEDULED",
        reschedule_count=0,
        has_reassignment_history=False,
        workflow_state="WAITING_FIELD_RESPONSE",
        accepted_at=None,
        due_at=now + timedelta(hours=12),
        reminders_sent=0,
        max_reminders=2,
        outbound_sent_count=1,
        latest_inbound_interpretation=None,
        now_utc=now,
    )
    assert st_wait == "AWAITING_RESPONSE"

    st_fail, _, _ = derive_contractor_response_status(
        schedule_status="SCHEDULED",
        reschedule_count=0,
        has_reassignment_history=False,
        workflow_state="WAITING_FIELD_RESPONSE",
        accepted_at=None,
        due_at=now - timedelta(hours=2),
        reminders_sent=2,
        max_reminders=2,
        outbound_sent_count=1,
        latest_inbound_interpretation=None,
        now_utc=now,
    )
    assert st_fail == "FAILED_TO_RESPOND"

    st_acc, _, _ = derive_contractor_response_status(
        schedule_status="SCHEDULED",
        reschedule_count=0,
        has_reassignment_history=False,
        workflow_state="COMPLETED",
        accepted_at=None,
        due_at=now + timedelta(hours=12),
        reminders_sent=0,
        max_reminders=2,
        outbound_sent_count=1,
        latest_inbound_interpretation="acknowledgment",
        now_utc=now,
    )
    assert st_acc == "ACCEPTED"

    st_dec, _, _ = derive_contractor_response_status(
        schedule_status="SCHEDULED",
        reschedule_count=0,
        has_reassignment_history=False,
        workflow_state="BLOCKED",
        accepted_at=None,
        due_at=now + timedelta(hours=12),
        reminders_sent=0,
        max_reminders=2,
        outbound_sent_count=1,
        latest_inbound_interpretation="unsuccessful_repair",
        now_utc=now,
    )
    assert st_dec == "DECLINED"


def test_group2_schedule_creation_conflict_and_reschedule() -> None:
    """Scheduling enforces time order, detects conflicts (409), and reschedules with reason."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    sid = uuid.uuid4()
    audit_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # Conflict detected -> 409
    @contextmanager
    def _conflict_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                (gid, "LS-2026-S1", dept_id, None, "ASSIGNED"),
                [
                    (
                        uuid.uuid4(),
                        "LS-2026-OTHER",
                        date(2026, 12, 30),
                        time(10, 0),
                        time(12, 0),
                        actor_id,
                        None,
                    )
                ],
            ]
        )

    with patch("app.features.officer_scheduling.service.open_rls_transaction", _conflict_rls):
        res_conf = client.post(
            "/api/v1/officer/schedules",
            json={
                "grievance_ref_or_id": "LS-2026-S1",
                "scheduled_date": "2026-12-30",
                "time_window_start": "11:00:00",
                "time_window_end": "13:00:00",
                "assigned_officer_id": str(actor_id),
            },
        )
    assert res_conf.status_code == 409

    # Reschedule with mandatory reason succeeds -> 200
    assert (
        client.patch(
            f"/api/v1/officer/schedules/{sid}/reschedule",
            json={
                "scheduled_date": "2026-12-31",
                "time_window_start": "09:00:00",
                "time_window_end": "11:00:00",
                "reschedule_reason": "bad",
            },
        ).status_code
        == 422
    )

    @contextmanager
    def _resched_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                (
                    sid,
                    gid,
                    dept_id,
                    None,
                    date(2026, 12, 30),
                    time(10, 0),
                    time(12, 0),
                    actor_id,
                    None,
                    "SCHEDULED",
                    0,
                    "LS-2026-S1",
                ),
                [],  # conflict check
                (),  # update schedule
                (),  # insert history
                (audit_id,),  # audit event
                [
                    (
                        sid,
                        gid,
                        "LS-2026-S1",
                        "Burst pipe",
                        dept_id,
                        "Water Supply",
                        date(2026, 12, 31),
                        time(9, 0),
                        time(11, 0),
                        actor_id,
                        None,
                        None,
                        "RESCHEDULED",
                        1,
                        "Contractor equipment delayed due to rain",
                        "",
                        now,
                        now,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        0,
                        0,
                    )
                ],
            ]
        )

    with patch("app.features.officer_scheduling.service.open_rls_transaction", _resched_rls):
        res_ok = client.patch(
            f"/api/v1/officer/schedules/{sid}/reschedule",
            json={
                "scheduled_date": "2026-12-31",
                "time_window_start": "09:00:00",
                "time_window_end": "11:00:00",
                "reschedule_reason": "Contractor equipment delayed due to rain",
            },
        )
    assert res_ok.status_code == 200
    assert res_ok.json()["schedule_status"] == "RESCHEDULED"
    assert res_ok.json()["reschedule_count"] == 1
    assert res_ok.json()["contractor_response_status"] == "NOT_CONTACTED"


def test_group2_manual_sla_escalation_and_audit_failure_handling() -> None:
    """Manual SLA escalation audits cleanly; AuditPersistenceError surfaces HTTP 500."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    esc_id = uuid.uuid4()
    audit_id = uuid.uuid4()
    client = _client(actor_id)

    @contextmanager
    def _esc_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                (gid, "LS-2026-E9", dept_id, None, "IN_PROGRESS"),
                (),
                (esc_id, uuid.uuid4(), False),
                (),
                (audit_id,),
            ]
        )

    with patch("app.features.sla_escalation.service.open_rls_transaction", _esc_rls):
        res = client.post(
            "/api/v1/officer/escalations/grievances/LS-2026-E9",
            json={
                "tier": "L2_CRITICAL_ACK",
                "reason": "Citizen reports active flooding worsening near ward clinic.",
            },
        )
    assert res.status_code == 200
    assert res.json()["trigger_kind"] == "MANUAL_OFFICER_ESCALATION"
    assert res.json()["escalation_tier"] == "L2_CRITICAL_ACK"

    # Simulate audit failure propagation -> 500 rather than silent success
    @contextmanager
    def _audit_fail_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                (gid, "LS-2026-R1", dept_id, "Roads", None, "C001", "TRIAGE_PENDING", 1),
                (2, datetime.now(UTC)),
                (),
            ]
        )

    from app.features.audit.service import AuditPersistenceError

    with (
        patch("app.features.officer_dashboard.service.open_rls_transaction", _audit_fail_rls),
        patch(
            "app.features.audit.service.record_audit_event",
            side_effect=AuditPersistenceError("Audit offline"),
        ),
    ):
        res_fail = client.post(
            "/api/v1/officer/grievances/LS-2026-R1/reject",
            json={"reason": "Confirmed duplicate invalid complaint entry"},
        )
    assert res_fail.status_code == 500
    assert "Audit offline" in res_fail.json()["detail"]
