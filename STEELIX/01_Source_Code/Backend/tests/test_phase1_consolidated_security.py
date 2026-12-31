"""Phase 1 consolidated security, authorization, RLS-contract, and lifecycle tests.

Covers: O01, O02, O03, A01, A02, A03, A04, A14 (outbox total), F10-06 (SMTP outside lock).
Uses isolated synthetic fakes — zero hosted DB calls, zero external SMTP/LLM calls.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException
from psycopg import errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.access_hierarchy.schemas import StaffProvisioningRequest
from app.features.access_hierarchy.service import provision_staff_role
from app.features.assignments.service import _resolve_staff_role
from app.features.bulk_assignment.schemas import BulkAssignRequest
from app.features.bulk_assignment.service import (
    _resolve_actor_role,
    execute_bulk_assignment,
    preview_bulk_assignment,
)
from app.features.department_ai.operations_lifecycle_repository import _OperationsLifecycleMixin
from app.features.department_ai.operations_split_repository import _OperationsSplitMixin
from app.features.notifications.schemas import SuppressionRequest
from app.features.notifications.service import (
    add_suppression_entry,
    dispatch_outbox_batch,
    list_outbox_items,
)
from app.features.retention_policies.schemas import LegalHoldRequest
from app.features.retention_policies.service import toggle_legal_hold


def _settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


class _FakeCursor:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn
        self._rows: list[tuple[Any, ...]] = []
        self.rowcount = 0

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *args: Any) -> None:
        pass

    def execute(self, sql: str, params: Any = None) -> _FakeCursor:
        self._conn.executed.append((sql, params))
        res = self._conn.handler(sql, params)
        if isinstance(res, Exception):
            raise res
        if isinstance(res, list):
            self._rows = res
            self.rowcount = len(res)
        elif isinstance(res, tuple):
            self._rows = [res]
            self.rowcount = 1
        elif res is None:
            self._rows = []
            self.rowcount = 0
        else:
            self._rows = []
            self.rowcount = int(res)
        return self

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _FakeConn:
    def __init__(self, handler: Any, *, strict: bool = False) -> None:
        self.handler = handler
        self.executed: list[tuple[str, Any]] = []
        self._d3_ops_strict = strict

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def execute(self, sql: str, params: Any = None) -> _FakeCursor:
        return _FakeCursor(self).execute(sql, params)


# ---------------------------------------------------------------------------
# O01 — Dept-scoped admin cannot escalate to global admin across departments
# ---------------------------------------------------------------------------


def test_o01_dept_scoped_admin_denied_on_other_department() -> None:
    dept_a = uuid.uuid4()
    dept_b = uuid.uuid4()
    jur_a = uuid.uuid4()
    user_id = uuid.uuid4()

    def handler(sql: str, params: Any) -> Any:
        if "FROM app.staff_assignments" in sql:
            return [("admin", dept_a, jur_a)]
        return []

    conn = _FakeConn(handler)
    assert _resolve_staff_role(conn, user_id, department_id=dept_a, jurisdiction_id=jur_a) == (
        "admin"
    )
    with pytest.raises(HTTPException) as exc:
        _resolve_staff_role(conn, user_id, department_id=dept_b, jurisdiction_id=None)
    assert exc.value.status_code == 403


def test_o01_bulk_assignment_allows_officer_and_rejects_removed_supervisor_or_citizen() -> None:
    user_id = uuid.uuid4()

    def officer_handler(sql: str, params: Any) -> Any:
        if "FROM app.staff_assignments" in sql:
            return [("officer",)]
        return []

    assert _resolve_actor_role(_FakeConn(officer_handler), user_id) == "officer"

    for denied_rows in ([], [("supervisor",)]):
        def denied_handler(sql: str, params: Any, _r=denied_rows) -> Any:
            if "FROM app.staff_assignments" in sql:
                return _r
            return []

        with pytest.raises(HTTPException) as exc:
            _resolve_actor_role(_FakeConn(denied_handler), user_id)
        assert exc.value.status_code == 403
        assert "officer or administrator" in str(exc.value.detail).lower()


# ---------------------------------------------------------------------------
# O02 — Workflow job recovery enforces supervisor/admin, jur scope & lease
# ---------------------------------------------------------------------------


class _FakeOpsRepo(_OperationsLifecycleMixin):
    def __init__(self, rls_conn: _FakeConn, svc_conn: _FakeConn) -> None:
        self._settings = _settings()
        self._rls_conn = rls_conn
        self._svc_conn = svc_conn
        self.split_activated = False

    def _activate_due_splits_best_effort(self) -> int:
        self.split_activated = True
        return 1

    @contextmanager
    def _open_rls(self, actor_id: uuid.UUID, settings: Settings) -> Any:
        yield self._rls_conn

    @contextmanager
    def _open_svc(self, settings: Settings, *, actor_user_id: uuid.UUID) -> Any:
        yield self._svc_conn


def test_o02_retry_and_dead_letter_deny_officer_and_cross_jurisdiction() -> None:
    actor = uuid.uuid4()
    dept_a = uuid.uuid4()
    jur_a = uuid.uuid4()
    jur_b = uuid.uuid4()
    job_id = uuid.uuid4()

    # Officer denied before service-role query runs
    svc_calls: list[str] = []

    def rls_officer(sql: str, params: Any) -> Any:
        if "is_platform_admin" in sql:
            return (False,)
        return []

    def svc_record(sql: str, params: Any) -> Any:
        svc_calls.append(sql)
        return []

    repo_off = _FakeOpsRepo(_FakeConn(rls_officer), _FakeConn(svc_record))
    with pytest.raises(HTTPException) as exc:
        repo_off.retry_workflow_job(actor, job_id, force=False, reason="retry test")
    assert exc.value.status_code == 403
    assert svc_calls == []

    # Supervisor scoped to jur_a denied for job in jur_b
    def rls_sup_jur_a(sql: str, params: Any) -> Any:
        if "is_platform_admin" in sql:
            return (False,)
        return [(dept_a, jur_a)]

    def svc_job_jur_b(sql: str, params: Any) -> Any:
        if "FROM app.workflow_jobs" in sql:
            return (
                job_id,
                "INVESTIGATE",
                uuid.uuid4(),
                "LS-2026-1",
                dept_a,
                "Water",
                "FAILED",
                1,
                "ERR",
                None,
                datetime.now(UTC),
                jur_b,
            )
        return []

    repo_jur = _FakeOpsRepo(_FakeConn(rls_sup_jur_a), _FakeConn(svc_job_jur_b))
    with pytest.raises(HTTPException) as exc2:
        repo_jur.retry_workflow_job(actor, job_id, force=False, reason="cross jur")
    assert exc2.value.status_code == 403


def test_o02_dead_letter_rejects_active_lease() -> None:
    actor = uuid.uuid4()
    dept_a = uuid.uuid4()
    job_id = uuid.uuid4()
    future_lease = datetime.now(UTC) + timedelta(minutes=10)

    def rls_admin(sql: str, params: Any) -> Any:
        return (True,) if "is_platform_admin" in sql else []

    def svc_leased(sql: str, params: Any) -> Any:
        if "FROM app.workflow_jobs" in sql:
            return (
                job_id,
                "INVESTIGATE",
                uuid.uuid4(),
                "LS-2026-2",
                dept_a,
                "Water",
                "LEASED",
                1,
                datetime.now(UTC),
                future_lease,
                None,
            )
        return []

    repo = _FakeOpsRepo(_FakeConn(rls_admin), _FakeConn(svc_leased))
    with pytest.raises(HTTPException) as exc:
        repo.move_job_to_dead_letter(actor, job_id, reason="operator stop")
    assert exc.value.status_code == 409
    assert "active lease" in str(exc.value.detail).lower()


# ---------------------------------------------------------------------------
# A02 — GET dashboard and list_split_plans never mutate due splits
# ---------------------------------------------------------------------------


def test_a02_get_operations_dashboard_does_not_activate_splits() -> None:
    actor = uuid.uuid4()

    def rls_denied(sql: str, params: Any) -> Any:
        return (False,) if "is_platform_admin" in sql else []

    repo = _FakeOpsRepo(_FakeConn(rls_denied), _FakeConn(lambda s, p: []))
    with pytest.raises(HTTPException):
        repo.get_operations_dashboard(actor)
    assert repo.split_activated is False


def test_a02_list_split_plans_does_not_activate_splits() -> None:
    class _SplitRepo(_OperationsSplitMixin):
        def __init__(self) -> None:
            self._settings = _settings()
            self.split_activated = False

        def _activate_due_splits_best_effort(self) -> int:
            self.split_activated = True
            return 1

        def _require_admin(self, conn: Any, actor_user_id: uuid.UUID) -> None:
            raise HTTPException(status_code=403, detail="forbidden")

        @contextmanager
        def _open_rls(self, actor_id: uuid.UUID, settings: Settings) -> Any:
            yield _FakeConn(lambda s, p: [])

    sr = _SplitRepo()
    with pytest.raises(HTTPException):
        sr.list_split_plans(uuid.uuid4())
    assert sr.split_activated is False


# ---------------------------------------------------------------------------
# O03 — Bulk assignment preview hash detects stale state before execution
# ---------------------------------------------------------------------------


def test_o03_bulk_assignment_preview_hash_blocks_stale_execute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@example.test")
    gid = uuid.uuid4()
    target = uuid.uuid4()
    state = {"status": "SUBMITTED"}

    def handler(sql: str, params: Any) -> Any:
        if "FROM app.staff_assignments" in sql:
            return [("admin",)]
        if "FROM app.grievances" in sql:
            return [("LS-2026-B1", state["status"], None)]
        return []

    @contextmanager
    def fake_tx(uid: uuid.UUID, settings: Settings) -> Any:
        yield _FakeConn(handler)

    monkeypatch.setattr("app.features.bulk_assignment.service.open_rls_transaction", fake_tx)
    req = BulkAssignRequest(
        grievance_ids=[gid],
        assigned_officer_id=target,
        assignment_reason="Redistribute queue",
    )
    prev = preview_bulk_assignment(actor, req, _settings())
    assert prev.preview_hash and prev.eligible_count == 1

    # Case closes after preview
    state["status"] = "CLOSED"
    req_with_hash = req.model_copy(update={"preview_hash": prev.preview_hash})
    with pytest.raises(HTTPException) as exc:
        execute_bulk_assignment(actor, req_with_hash, _settings())
    assert exc.value.status_code == 409
    assert "stale" in str(exc.value.detail).lower()


# ---------------------------------------------------------------------------
# A03 — Legal hold rejects mismatched attachment_id
# ---------------------------------------------------------------------------


def test_a03_legal_hold_rejects_mismatched_attachment(monkeypatch: pytest.MonkeyPatch) -> None:
    user_id = uuid.uuid4()
    gid = uuid.uuid4()
    att_id = uuid.uuid4()

    def handler(sql: str, params: Any) -> Any:
        if "is_platform_admin" in sql:
            return (True,)
        if (
            "FROM app.grievance_attachments" in sql
            or "FROM app.grievance_lifecycle_evidence" in sql
        ):
            return []
        if "INSERT INTO app.retention_holds" in sql:
            raise AssertionError("Must not insert mismatched attachment hold")
        return []

    @contextmanager
    def fake_tx(uid: uuid.UUID, settings: Settings) -> Any:
        yield _FakeConn(handler)

    monkeypatch.setattr("app.features.retention_policies.service.open_rls_transaction", fake_tx)
    monkeypatch.setattr(
        "app.features.retention_policies.service._authorize_retention",
        lambda conn, uid: None,
    )
    with pytest.raises(HTTPException) as exc:
        toggle_legal_hold(
            user_id,
            LegalHoldRequest(
                grievance_id=gid,
                attachment_id=att_id,
                hold_reason="Litigation hold",
                is_active=True,
            ),
            _settings(),
        )
    assert exc.value.status_code == 422


# ---------------------------------------------------------------------------
# A04 — Suppression missing table returns 503 instead of fake is_suppressed=True
# ---------------------------------------------------------------------------


def test_a04_add_suppression_raises_503_on_missing_table(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(sql: str, params: Any) -> Any:
        if "is_platform_admin" in sql:
            return (True,)
        if "INSERT INTO app.notification_suppressions" in sql:
            return errors.UndefinedTable("relation missing")
        return []

    @contextmanager
    def fake_tx(uid: uuid.UUID, settings: Settings) -> Any:
        yield _FakeConn(handler)

    monkeypatch.setattr("app.features.notifications.service.open_rls_transaction", fake_tx)
    monkeypatch.setattr(
        "app.features.notifications.service.require_governance_admin",
        lambda conn, uid, detail="": None,
    )
    with pytest.raises(HTTPException) as exc:
        add_suppression_entry(
            uuid.uuid4(),
            SuppressionRequest(email="citizen@example.test", reason="bounce"),
            _settings(),
        )
    assert exc.value.status_code == 503


# ---------------------------------------------------------------------------
# A14 — list_outbox_items returns true SQL total (>50), not len(items)
# ---------------------------------------------------------------------------


def test_a14_list_outbox_items_uses_sql_total_count(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)
    row = (
        uuid.uuid4(),
        "a@example.test",
        "Subj",
        "Body",
        "SENT",
        0,
        5,
        None,
        "idem-1",
        now,
        now,
        now,
        137,  # total_count from COUNT(*) OVER()
    )

    def handler(sql: str, params: Any) -> Any:
        if "FROM app.notification_outbox" in sql:
            return [row]
        return []

    @contextmanager
    def fake_tx(uid: uuid.UUID, settings: Settings) -> Any:
        yield _FakeConn(handler)

    monkeypatch.setattr("app.features.notifications.service.open_rls_transaction", fake_tx)
    monkeypatch.setattr(
        "app.features.notifications.service.require_staff_or_platform_admin",
        lambda conn, uid, detail="": (True, []),
    )
    res = list_outbox_items(uuid.uuid4(), _settings(), limit=50)
    assert len(res.items) == 1
    assert res.total == 137


# ---------------------------------------------------------------------------
# F10-06 — Outbox SMTP send executes outside any DB transaction
# ---------------------------------------------------------------------------


def test_f10_06_dispatch_outbox_releases_db_tx_before_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    in_tx = {"active": False}
    send_seen_in_tx: list[bool] = []
    mid = uuid.uuid4()

    def handler(sql: str, params: Any) -> Any:
        if "SELECT id, recipient_email" in sql:
            return [(mid, "b@example.test", "Hi", "<p>Hi</p>", "Hi", 0, 5, "k-1")]
        if "notification_suppressions" in sql:
            return []
        return 1

    @contextmanager
    def fake_tx(uid: uuid.UUID, settings: Settings) -> Any:
        in_tx["active"] = True
        try:
            yield _FakeConn(handler)
        finally:
            in_tx["active"] = False

    class _SpyTransport:
        def send_email(self, **kwargs: Any) -> None:
            send_seen_in_tx.append(in_tx["active"])

    monkeypatch.setattr("app.features.notifications.service.open_rls_transaction", fake_tx)
    monkeypatch.setattr(
        "app.features.notifications.service.require_staff_or_platform_admin",
        lambda conn, uid, detail="": (True, []),
    )
    res = dispatch_outbox_batch(uuid.uuid4(), _settings(), transport=_SpyTransport())
    assert res.dispatched_count == 1
    assert send_seen_in_tx == [False]


# ---------------------------------------------------------------------------
# A01 — Exact-ID assignment revocation invokes admin_revoke_staff_assignment
# ---------------------------------------------------------------------------


def test_a01_revoke_by_assignment_id_calls_exact_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    admin_id = uuid.uuid4()
    target_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    assign_id = uuid.uuid4()
    called_sqls: list[tuple[str, Any]] = []

    def handler(sql: str, params: Any) -> Any:
        called_sqls.append((sql, params))
        if "admin_revoke_staff_assignment" in sql:
            return (assign_id,)
        return []

    @contextmanager
    def fake_tx(uid: uuid.UUID, settings: Settings) -> Any:
        yield _FakeConn(handler)

    monkeypatch.setattr("app.features.access_hierarchy.service.open_rls_transaction", fake_tx)
    monkeypatch.setattr(
        "app.features.access_hierarchy.service._is_provisioning_admin",
        lambda conn, uid, dept: True,
    )
    monkeypatch.setattr(
        "app.features.access_hierarchy.service.record_audit_event",
        lambda conn, evt, allow_unprovisioned_fallback=True: None,
    )
    res = provision_staff_role(
        admin_id,
        StaffProvisioningRequest(
            target_user_id=target_id,
            assigned_role="officer",
            department_id=dept_id,
            assignment_id=assign_id,
            action="REVOKE",
            reason="End single assignment",
        ),
        _settings(),
    )
    assert res.new_role == "citizen"
    assert any(
        "admin_revoke_staff_assignment" in sql and params == (assign_id,)
        for sql, params in called_sqls
    )
