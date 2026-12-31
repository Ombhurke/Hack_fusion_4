"""Automated tests for Group 4 Work Orders & Centralized Contractor Management."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.work_orders.schemas import WorkOrderWorkspaceResponse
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


def _settings() -> Settings:
    return Settings(
        app_env="test",
        supabase_url="https://example.supabase.co",
        supabase_project_ref="example",
        email_delivery_mode="disabled",
        twilio_provider_enabled=False,
    )


def _client(actor_id: uuid.UUID) -> TestClient:
    cfg = _settings()
    app = create_app(cfg)
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=actor_id,
        email="officer@nanded.gov.in",
    )
    app.dependency_overrides[
        __import__("app.core.config", fromlist=["get_settings"]).get_settings
    ] = lambda: cfg
    return TestClient(app)


def _contractor_row(
    cid: uuid.UUID,
    dept_id: uuid.UUID,
    *,
    name: str = "Ramesh Drain Ops",
    is_active: bool = True,
    availability: str = "AVAILABLE",
    max_jobs: int = 5,
    now: datetime,
) -> tuple[object, ...]:
    return (
        cid,
        dept_id,
        "Sanitation Department",
        None,
        "Nanded",
        "Ward 12",
        name,
        "ramesh@ops.in",
        True,
        "+919876543210",
        True,
        "Field Contractor",
        "Team A",
        "drainage clearance",
        ["drainage clearance", "desilting"],
        ["C003"],
        availability,
        max_jobs,
        is_active,
        "",
        now,
        now,
    )


def _work_order_row(
    wo_id: uuid.UUID,
    wo_num: str,
    gid: uuid.UUID,
    dept_id: uuid.UUID,
    con_id: uuid.UUID | None,
    *,
    status_val: str = "READY_FOR_ASSIGNMENT",
    now: datetime,
) -> tuple[object, ...]:
    return (
        wo_id,
        wo_num,
        gid,
        "LS-2026-WO1",
        "ASSIGNED",
        dept_id,
        "Sanitation Department",
        None,
        None,
        con_id,
        "Ramesh Drain Ops" if con_id else None,
        "Team A" if con_id else None,
        uuid.uuid4() if con_id else None,
        uuid.uuid4() if con_id else None,
        "PENDING_CONFIRMATION" if con_id else None,
        status_val,
        "HIGH",
        "Main market drain overflow",
        "Blocked chamber overflowing onto main road",
        "Ward 12, Nanded",
        "Drainage",
        ["drainage clearance"],
        "Inspect manhole chamber and restore drainage flow",
        (now + timedelta(days=1)).date() if con_id else None,
        time(10, 0) if con_id else None,
        time(13, 0) if con_id else None,
        now + timedelta(hours=12),
        now + timedelta(hours=48),
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        1,
        now,
        now,
    )


def test_workspace_schema_resolves_v4_task_priority() -> None:
    schema = WorkOrderWorkspaceResponse.model_json_schema()
    assert "v4_tasks" in schema["properties"]
    task = {"id": "1", "task_id": "T1", "case_id": "C1", "title": "Repair", "status": "PLANNED"}
    for priority in ("LOW", "MEDIUM", "HIGH", "CRITICAL", None):
        workspace = WorkOrderWorkspaceResponse.model_validate(
            {"kpis": {}, "v4_tasks": [{**task, "priority": priority}]}
        )
        assert workspace.v4_tasks[0].priority == priority
    with pytest.raises(ValidationError, match="priority"):
        WorkOrderWorkspaceResponse.model_validate(
            {"kpis": {}, "v4_tasks": [{**task, "priority": "UNKNOWN"}]}
        )


def test_group4_contractor_directory_crud_and_cross_dept_blocked() -> None:
    """Registering/deactivating contractors enforces department scope and returns live workload."""
    actor_id = uuid.uuid4()
    dept_a = uuid.uuid4()
    dept_b = uuid.uuid4()
    cid = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # Cross-department creation rejected -> 403
    @contextmanager
    def _unauth_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [[(uuid.uuid4(), "officer", dept_a, "D001", "Sanitation", None, None, True)]]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _unauth_rls):
        res_403 = client.post(
            "/api/v1/officer/contractors",
            json={
                "department_id": str(dept_b),
                "full_name": "Outside Contractor",
                "phone": "+919876543210",
            },
        )
    assert res_403.status_code == 403

    # Authorized contractor creation -> 201
    @contextmanager
    def _create_con_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_a, "D001", "Sanitation", None, None, True)],
                (cid,),  # insert field_contacts RETURNING id
                (uuid.uuid4(),),  # record_audit_event
                [_contractor_row(cid, dept_a, now=now)],  # hydrate SELECT
                [],  # active work orders load
                [],  # active standalone assignments load
                [],  # scheduled visits load
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _create_con_rls):
        res_ok = client.post(
            "/api/v1/officer/contractors",
            json={
                "department_id": str(dept_a),
                "full_name": "Ramesh Drain Ops",
                "email": "ramesh@ops.in",
                "phone": "9876543210",
                "skills": ["drainage clearance", "desilting"],
                "availability_status": "AVAILABLE",
                "max_concurrent_work_orders": 5,
            },
        )
    assert res_ok.status_code == 201
    body = res_ok.json()
    assert body["full_name"] == "Ramesh Drain Ops"
    assert body["whatsapp_phone"] == "+919876543210"
    assert body["is_eligible_for_assignment"] is True

    # Deactivation -> is_active False & eligible blocked
    @contextmanager
    def _deact_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (dept_a, True),
                [(uuid.uuid4(), "officer", dept_a, "D001", "Sanitation", None, None, True)],
                (),  # update field_contacts is_active
                (uuid.uuid4(),),  # record_audit_event
                [_contractor_row(cid, dept_a, is_active=False, now=now)],
                [],
                [],
                [],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _deact_rls):
        res_deact = client.post(
            f"/api/v1/officer/contractors/{cid}/status",
            json={"is_active": False, "reason": "Contract suspended"},
        )
    assert res_deact.status_code == 200
    assert res_deact.json()["is_active"] is False
    assert res_deact.json()["is_eligible_for_assignment"] is False


def test_group4_work_order_requires_approval_prevents_duplicates_and_assigns() -> None:
    """Rejects unapproved/duplicate grievances; valid order syncs schedule + assignment."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    wo_id = uuid.uuid4()
    con_id = uuid.uuid4()
    sched_id = uuid.uuid4()
    assign_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # 1. Unapproved grievance (TRIAGE_PENDING) blocked -> 409
    @contextmanager
    def _unapproved_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    gid,
                    "LS-2026-NEW",
                    "Drain",
                    "Desc",
                    "Nanded",
                    dept_id,
                    "Sanitation",
                    None,
                    "TRIAGE_PENDING",
                    "HIGH",
                    "Drainage",
                    None,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _unapproved_rls):
        res_unapp = client.post(
            "/api/v1/officer/work-orders",
            json={
                "grievance_ref_or_id": "LS-2026-NEW",
                "work_instructions": "Clear blocked drain chamber",
            },
        )
    assert res_unapp.status_code == 409

    # 2. Duplicate active work order blocked -> 409
    @contextmanager
    def _dup_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    gid,
                    "LS-2026-WO1",
                    "Drain",
                    "Desc",
                    "Nanded",
                    dept_id,
                    "Sanitation",
                    None,
                    "ASSIGNED",
                    "HIGH",
                    "Drainage",
                    None,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                (wo_id, "WO-2026-ABC123", "ASSIGNED"),
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _dup_rls):
        res_dup = client.post(
            "/api/v1/officer/work-orders",
            json={
                "grievance_ref_or_id": "LS-2026-WO1",
                "work_instructions": "Clear blocked drain chamber",
            },
        )
    assert res_dup.status_code == 409

    # 3. Valid creation with eligible contractor -> 201 AWAITING_CONFIRMATION
    @contextmanager
    def _create_ok_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    gid,
                    "LS-2026-WO1",
                    "Main market drain overflow",
                    "Blocked",
                    "Ward 12",
                    dept_id,
                    "Sanitation Department",
                    None,
                    "ASSIGNED",
                    "HIGH",
                    "Drainage",
                    None,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                None,  # no duplicate active work order
                (
                    con_id,
                    dept_id,
                    "Ramesh Drain Ops",
                    "r@ops.in",
                    "+919876543210",
                    True,
                    "AVAILABLE",
                    5,
                ),
                (1,),  # active workload check (< 5)
                None,  # no schedule conflict
                (sched_id,),  # schedule insert
                (),  # schedule history insert
                (),  # cancel overlapping standalone assignment update
                (assign_id,),  # insert contractor_assignments
                (wo_id,),  # insert work_orders RETURNING id
                (),  # insert work_order_history
                (uuid.uuid4(),),  # record_audit_event
                [
                    _work_order_row(
                        wo_id,
                        "WO-2026-AAA111",
                        gid,
                        dept_id,
                        con_id,
                        status_val="AWAITING_CONFIRMATION",
                        now=now,
                    )
                ],
                [],  # history hydration
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _create_ok_rls):
        res_ok = client.post(
            "/api/v1/officer/work-orders",
            json={
                "grievance_ref_or_id": "LS-2026-WO1",
                "work_instructions": "Inspect manhole chamber and restore drainage flow",
                "required_skills": ["drainage clearance"],
                "contractor_contact_id": str(con_id),
                "visit_date": (now + timedelta(days=1)).date().isoformat(),
                "visit_window_start": "10:00:00",
                "visit_window_end": "13:00:00",
                "resolution_deadline": (now + timedelta(hours=48)).isoformat(),
            },
        )
    assert res_ok.status_code == 201
    assert res_ok.json()["status"] == "AWAITING_CONFIRMATION"
    assert res_ok.json()["contractor_assignment_id"] is not None


def test_group4_inactive_or_conflicted_contractor_blocked_on_assign() -> None:
    """Assigning inactive contractor (409) or overlapping schedule conflict (409) is rejected."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    wo_id = uuid.uuid4()
    con_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # Inactive contractor -> 409
    @contextmanager
    def _inactive_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    wo_id,
                    "WO-2026-111",
                    gid,
                    dept_id,
                    None,
                    "READY_FOR_ASSIGNMENT",
                    "Inst",
                    None,
                    None,
                    None,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                (con_id, dept_id, "Old Team", None, None, False, "AVAILABLE", 5),
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _inactive_rls):
        res_inact = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/assign",
            json={
                "contractor_contact_id": str(con_id),
                "visit_date": (now + timedelta(days=1)).date().isoformat(),
                "visit_window_start": "10:00:00",
                "visit_window_end": "13:00:00",
                "resolution_deadline": (now + timedelta(hours=48)).isoformat(),
            },
        )
    assert res_inact.status_code == 409
    assert "inactive" in res_inact.json()["detail"].lower()

    # Schedule overlap conflict -> 409
    @contextmanager
    def _conflict_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    wo_id,
                    "WO-2026-111",
                    gid,
                    dept_id,
                    None,
                    "READY_FOR_ASSIGNMENT",
                    "Inst",
                    None,
                    None,
                    None,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                (con_id, dept_id, "Busy Team", None, "+919876543210", True, "AVAILABLE", 5),
                (1,),  # load < 5
                (uuid.uuid4(), time(11, 0), time(12, 30)),  # schedule conflict row
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _conflict_rls):
        res_conf = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/assign",
            json={
                "contractor_contact_id": str(con_id),
                "visit_date": (now + timedelta(days=1)).date().isoformat(),
                "visit_window_start": "10:00:00",
                "visit_window_end": "13:00:00",
                "resolution_deadline": (now + timedelta(hours=48)).isoformat(),
            },
        )
    assert res_conf.status_code == 409
    assert "conflict" in res_conf.json()["detail"].lower()


def test_group4_lifecycle_transitions_reassignment_and_performance() -> None:
    """Validates 12-state transitions, reassignment history sync, and zero-fabrication KPIs."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    wo_id = uuid.uuid4()
    new_wo_id = uuid.uuid4()
    old_con = uuid.uuid4()
    new_con = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # Invalid transition DRAFT -> COMPLETED blocked -> 409
    @contextmanager
    def _bad_trans(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (wo_id, "WO-2026-222", gid, dept_id, None, "DRAFT", None, None),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _bad_trans):
        res_bad = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/transition",
            json={"to_status": "COMPLETED", "reason": "Try skip"},
        )
    assert res_bad.status_code == 409

    # Valid transition ACCEPTED -> IN_PROGRESS -> 200
    @contextmanager
    def _good_trans(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (wo_id, "WO-2026-222", gid, dept_id, None, "ACCEPTED", None, None),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                (),  # update work_orders
                (),  # insert history
                (uuid.uuid4(),),  # audit event
                [
                    _work_order_row(
                        wo_id,
                        "WO-2026-222",
                        gid,
                        dept_id,
                        old_con,
                        status_val="IN_PROGRESS",
                        now=now,
                    )
                ],
                [],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _good_trans):
        res_good = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/transition",
            json={"to_status": "IN_PROGRESS", "reason": "Crew arrived on site"},
        )
    assert res_good.status_code == 200
    assert res_good.json()["status"] == "IN_PROGRESS"

    # Reassignment preserves REASSIGNED old order & creates new linked work order
    @contextmanager
    def _reassign_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    wo_id,
                    "WO-2026-222",
                    gid,
                    dept_id,
                    None,
                    old_con,
                    None,
                    None,
                    "REJECTED",
                    "HIGH",
                    "Drain block",
                    "Desc",
                    "Nanded",
                    "Drainage",
                    ["desilting"],
                    "Clear drain",
                    (now + timedelta(days=1)).date(),
                    time(10, 0),
                    time(13, 0),
                    now + timedelta(hours=12),
                    now + timedelta(hours=48),
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                (
                    new_con,
                    dept_id,
                    "Backup Crew",
                    "b@ops.in",
                    "+919876543211",
                    True,
                    "AVAILABLE",
                    5,
                ),
                (0,),  # active workload
                None,  # schedule conflict check
                (),  # mark old work_order REASSIGNED
                (),  # old work_order history
                (uuid.uuid4(),),  # new schedule
                (),  # schedule history
                (),  # cancel overlapping standalone assignment
                (uuid.uuid4(),),  # new contractor assignment
                (new_wo_id,),  # new work_order RETURNING id
                (),  # new work_order history
                (uuid.uuid4(),),  # audit event
                [
                    _work_order_row(
                        new_wo_id,
                        "WO-2026-333",
                        gid,
                        dept_id,
                        new_con,
                        status_val="AWAITING_CONFIRMATION",
                        now=now,
                    )
                ],
                [],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _reassign_rls):
        res_reas = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/reassign",
            json={
                "new_contractor_contact_id": str(new_con),
                "reason": "Original contractor declined due to equipment breakdown",
            },
        )
    assert res_reas.status_code == 200
    assert res_reas.json()["status"] == "AWAITING_CONFIRMATION"

    # Real performance metrics never fabricate scores when zero history
    @contextmanager
    def _perf_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                [
                    (
                        old_con,
                        "New Untested Contractor",
                        dept_id,
                        "Sanitation",
                        "Unit B",
                        True,
                        "AVAILABLE",
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        None,
                        0,
                    ),
                    (
                        new_con,
                        "Reliable Crew",
                        dept_id,
                        "Sanitation",
                        "Unit A",
                        True,
                        "AVAILABLE",
                        4,
                        4,
                        0,
                        3,
                        0,
                        0,
                        14.5,
                        3,
                    ),
                ],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _perf_rls):
        res_perf = client.get("/api/v1/officer/contractors/performance")
    assert res_perf.status_code == 200
    items = res_perf.json()["items"]
    untested = next(i for i in items if i["contractor_name"] == "New Untested Contractor")
    reliable = next(i for i in items if i["contractor_name"] == "Reliable Crew")
    assert untested["reliability_score"] is None
    assert untested["data_status"] == "INSUFFICIENT_HISTORY"
    assert reliable["reliability_score"] == 100.0
    assert reliable["on_time_completion_rate_pct"] == 100.0


def test_group4_unverified_contractor_blocked_and_on_hold_concurrency() -> None:
    """Rejects UNVERIFIED contractor assignment and enforces ON_HOLD & expected_version."""
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    wo_id = uuid.uuid4()
    con_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    @contextmanager
    def _unverified_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    wo_id,
                    "WO-2026-UNV",
                    gid,
                    dept_id,
                    None,
                    "READY_FOR_ASSIGNMENT",
                    "Repair valve",
                    None,
                    None,
                    None,
                    1,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Water", None, None, True)],
                (
                    con_id,
                    dept_id,
                    "Unverified Agency",
                    "u@ops.in",
                    "+919876543219",
                    True,
                    "AVAILABLE",
                    5,
                    "UNVERIFIED",
                    None,
                    None,
                    None,
                ),
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _unverified_rls):
        res = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/assign",
            json={
                "contractor_contact_id": str(con_id),
                "visit_date": (now + timedelta(days=1)).date().isoformat(),
                "visit_window_start": "10:00:00",
                "visit_window_end": "12:00:00",
                "resolution_deadline": (now + timedelta(hours=48)).isoformat(),
            },
        )
    assert res.status_code == 409
    assert "VERIFIED" in res.json()["detail"]

    # Stale expected_version -> 409 Conflict
    @contextmanager
    def _stale_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (wo_id, "WO-2026-V", gid, dept_id, None, "IN_PROGRESS", None, None, 3),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Water", None, None, True)],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _stale_rls):
        res_stale = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/transition",
            json={
                "to_status": "ON_HOLD",
                "reason": "Waiting for road closure",
                "expected_version": 1,
            },
        )
    assert res_stale.status_code == 409

    # Valid IN_PROGRESS -> ON_HOLD transition -> 200
    @contextmanager
    def _on_hold_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (wo_id, "WO-2026-V", gid, dept_id, None, "IN_PROGRESS", None, None, 3),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Water", None, None, True)],
                (),  # update status ON_HOLD
                (),  # append history
                (uuid.uuid4(),),  # audit event
                [
                    _work_order_row(
                        wo_id, "WO-2026-V", gid, dept_id, con_id, status_val="ON_HOLD", now=now
                    )
                ],
                [],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _on_hold_rls):
        res_hold = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/transition",
            json={
                "to_status": "ON_HOLD",
                "reason": "Awaiting traffic permit",
                "expected_version": 3,
            },
        )
    assert res_hold.status_code == 200
    assert res_hold.json()["status"] == "ON_HOLD"


def test_group4_deterministic_discovery_distance_skill_and_missing_location() -> None:
    """Nearby unskilled contractor stays ineligible; missing coordinates report Unavailable."""
    from app.features.work_orders.service import _haversine_km

    assert 0.0 < _haversine_km(19.1663, 77.3104, 19.1700, 77.3150) < 2.0

    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    jur_id = uuid.uuid4()
    near_unskilled_id = uuid.uuid4()
    eligible_id = uuid.uuid4()
    out_of_area_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    def _full_contractor(
        cid: uuid.UUID,
        name: str,
        *,
        skills: list[str],
        service_areas: list[str],
        lat: float | None,
        lon: float | None,
        radius_km: float | None,
        ver: str = "VERIFIED",
    ) -> tuple[object, ...]:
        return (
            cid,
            dept_id,
            "Water Supply",
            jur_id,
            "Nanded",
            "Ward 4",
            name,
            f"{name.lower().replace(' ', '')}@ops.in",
            True,
            "+919876543210",
            True,
            "Contractor",
            "Team",
            "Field ops",
            skills,
            ["Water Leakage"],
            "AVAILABLE",
            5,
            True,
            "",
            now,
            now,
            f"{name} Org",
            ver,
            service_areas,
            lat,
            lon,
            radius_km,
        )

    @contextmanager
    def _disc_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    gid,
                    "LS-2026-D1",
                    dept_id,
                    "Water Supply",
                    jur_id,
                    "Nanded",
                    "Ward 4, Nanded",
                    "Water Leakage",
                    "Ward 4",
                    "Nanded",
                ),
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                [
                    _full_contractor(
                        near_unskilled_id,
                        "Nearby Wrong Trade",
                        skills=["streetlights"],
                        service_areas=["Ward 4"],
                        lat=19.1665,
                        lon=77.3105,
                        radius_km=10.0,
                    ),
                    _full_contractor(
                        eligible_id,
                        "Qualified Valve Crew",
                        skills=["valve repair"],
                        service_areas=["Ward 4"],
                        lat=19.1800,
                        lon=77.3200,
                        radius_km=15.0,
                    ),
                    _full_contractor(
                        out_of_area_id,
                        "Too Far Crew",
                        skills=["valve repair"],
                        service_areas=["Ward 99"],
                        lat=19.9000,
                        lon=77.9000,
                        radius_km=5.0,
                    ),
                ],
                [],  # wo_loads
                [],  # assign_loads
                [],  # sched_loads
                [],  # perf_map
                (uuid.uuid4(),),  # record_audit_event
            ]
        )

    with (
        patch("app.features.work_orders.service.open_rls_transaction", _disc_rls),
        patch(
            "app.features.work_orders.service._resolve_grievance_location_in_tx",
            return_value=(19.1663, 77.3104, "gps", 12.0),
        ),
    ):
        res = client.get(
            "/api/v1/officer/work-orders/discover",
            params={"grievance_ref_or_id": "LS-2026-D1", "required_skills": ["valve repair"]},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["location_available"] is True
    assert body["eligible_count"] == 1
    assert body["recommended_contractor_id"] == str(eligible_id)
    assert "Intelligence is not Authority" in body["advisory_notice"]

    by_id = {c["contractor"]["id"]: c for c in body["candidates"]}
    assert by_id[str(near_unskilled_id)]["eligible"] is False
    assert by_id[str(near_unskilled_id)]["skill_match"] == "MISMATCH"
    assert by_id[str(out_of_area_id)]["eligible"] is False
    assert by_id[str(out_of_area_id)]["service_area_match"] == "OUT_OF_AREA"
    assert by_id[str(eligible_id)]["eligible"] is True
    assert by_id[str(eligible_id)]["distance_km"] is not None

    # Missing coordinates + zero eligible contractors handled honestly
    @contextmanager
    def _missing_loc_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    gid,
                    "LS-2026-NOLOC",
                    dept_id,
                    "Water Supply",
                    jur_id,
                    "Nanded",
                    "Nanded",
                    "Water Leakage",
                    "",
                    "Nanded",
                ),
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", None, None, True)],
                [
                    _full_contractor(
                        near_unskilled_id,
                        "Pending Crew",
                        skills=["valve repair"],
                        service_areas=[],
                        lat=None,
                        lon=None,
                        radius_km=None,
                        ver="PENDING",
                    )
                ],
                [],
                [],
                [],
                [],
                (uuid.uuid4(),),
            ]
        )

    with (
        patch("app.features.work_orders.service.open_rls_transaction", _missing_loc_rls),
        patch(
            "app.features.work_orders.service._resolve_grievance_location_in_tx",
            return_value=(None, None, None, None),
        ),
    ):
        res_noloc = client.get(
            "/api/v1/officer/work-orders/discover",
            params={"grievance_ref_or_id": "LS-2026-NOLOC", "required_skills": ["valve repair"]},
        )
    assert res_noloc.status_code == 200
    b2 = res_noloc.json()
    assert b2["location_available"] is False
    assert "grievance_coordinates" in b2["unavailable_fields"]
    assert b2["eligible_count"] == 0
    assert b2["recommended_contractor_id"] is None
    assert b2["candidates"][0]["distance_km"] is None
    assert "distance_km" in b2["candidates"][0]["unavailable_fields"]


def test_group4_acknowledgement_events_and_contractor_detail() -> None:
    """Explicit acknowledgement, domain event publishing, event feed & contractor profile work."""
    from app.features.work_orders.service import publish_work_order_domain_event

    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    gid = uuid.uuid4()
    wo_id = uuid.uuid4()
    con_id = uuid.uuid4()
    assign_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    # Event helper writes idempotently without conflating delivery with acceptance
    fake_evt_conn = _FakeConnection([(), (), ()])
    publish_work_order_domain_event(
        fake_evt_conn,  # type: ignore[arg-type]
        event_type="contractor.assignment.created",
        work_order_id=wo_id,
        work_order_number="WO-2026-EVT1",
        assignment_id=assign_id,
        grievance_id=gid,
        department_id=dept_id,
        contractor_contact_id=con_id,
        correlation_id="corr-123",
        idempotency_key="idem-evt-1",
        delivery_status="SENT",
        contractor_response=None,
        force_in_mock=True,
    )
    assert any("work_order_domain_events" in sql for sql, _ in fake_evt_conn.executed)

    # Acknowledgement ACCEPTED -> 200 ACCEPTED
    @contextmanager
    def _ack_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                (
                    wo_id,
                    "WO-2026-ACK",
                    gid,
                    dept_id,
                    None,
                    "AWAITING_CONFIRMATION",
                    con_id,
                    assign_id,
                    None,
                ),
                [(uuid.uuid4(), "officer", dept_id, "D001", "Water", None, None, True)],
                (),  # update work_orders
                (),  # update contractor_assignments
                (),  # history
                (uuid.uuid4(),),  # audit event
                [
                    _work_order_row(
                        wo_id,
                        "WO-2026-ACK",
                        gid,
                        dept_id,
                        con_id,
                        status_val="ACCEPTED",
                        now=now,
                    )
                ],
                [],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _ack_rls):
        res_ack = client.post(
            f"/api/v1/officer/work-orders/{wo_id}/acknowledgement",
            json={"decision": "ACCEPTED", "channel": "PORTAL", "note": "Team ready at 10am"},
        )
    assert res_ack.status_code == 200
    assert res_ack.json()["status"] == "ACCEPTED"

    # List domain events
    @contextmanager
    def _events_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D001", "Water", None, None, True)],
                [
                    (
                        uuid.uuid4(),
                        "contractor.assignment.accepted",
                        wo_id,
                        "WO-2026-ACK",
                        assign_id,
                        gid,
                        dept_id,
                        con_id,
                        "corr-123",
                        "ack-1",
                        "SENT",
                        "ACCEPTED",
                        {"channel": "PORTAL"},
                        now,
                    )
                ],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _events_rls):
        res_ev = client.get(f"/api/v1/officer/work-orders/{wo_id}/events")
    assert res_ev.status_code == 200
    assert res_ev.json()["events"][0]["event_type"] == "contractor.assignment.accepted"

    # Contractor detail with history
    @contextmanager
    def _detail_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [_contractor_row(con_id, dept_id, now=now)],
                [(uuid.uuid4(), "officer", dept_id, "D001", "Water", None, None, True)],
                [],
                [],
                [],
                [],
                [
                    (
                        wo_id,
                        "WO-2026-ACK",
                        gid,
                        "LS-2026-WO1",
                        "Pipe leak",
                        "ACCEPTED",
                        "HIGH",
                        now.date(),
                        now + timedelta(hours=48),
                        now,
                        None,
                        now,
                    )
                ],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _detail_rls):
        res_det = client.get(f"/api/v1/officer/contractors/{con_id}")
    assert res_det.status_code == 200
    assert res_det.json()["recent_work_orders"][0]["work_order_number"] == "WO-2026-ACK"


def test_group4_workspace_endpoint_returns_v4_tasks_with_priority() -> None:
    """GET /officer/work-orders serializes v4 task rows, including their priority."""
    dept_id = uuid.uuid4()
    now = datetime.now(UTC)
    v4_row = (
        "row-1", "task-1", "case-1", "LS-2026-V4A", "Clear blocked chamber", dept_id,
        "Sanitation Department", "HIGH", "PLANNED", "Ramesh Drain Ops", 1, now, now,
    )  # fmt: skip

    @contextmanager
    def _rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [(uuid.uuid4(), "officer", dept_id, "D001", "Sanitation", None, None, True)],
                [],  # overdue sweep
                [],  # work orders
                [],  # contractors
                [],  # eligible grievances
                (True,),  # v4 task table exists
                [v4_row],
            ]
        )

    with patch("app.features.work_orders.service.open_rls_transaction", _rls):
        res = _client(uuid.uuid4()).get("/api/v1/officer/work-orders")

    assert res.status_code == 200
    assert [(t["task_id"], t["priority"]) for t in res.json()["v4_tasks"]] == [("task-1", "HIGH")]
