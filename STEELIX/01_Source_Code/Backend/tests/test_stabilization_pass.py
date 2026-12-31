"""Targeted regression tests for the LokSuno stabilization pass (feature freeze)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.features.department_ai.classification_service import GrievanceClassificationService
from app.features.department_ai.operations_lifecycle_repository import _OperationsLifecycleMixin
from app.jobs.workflow_worker import ClaimedWorkflowJob, PostgresWorkflowWorker


class _FakeResult:
    def __init__(self, rows: list[tuple] | None = None) -> None:
        self._rows = list(rows or [])

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _RecordingConn:
    def __init__(self, scripted_rows: dict[str, list[tuple]] | None = None) -> None:
        self.queries: list[tuple[str, tuple | None]] = []
        self._scripted = scripted_rows or {}

    def execute(self, sql: str, params=None):
        self.queries.append((sql, params))
        for key, rows in self._scripted.items():
            if key in sql:
                return _FakeResult(rows)
        return _FakeResult([])

    def transaction(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_claim_next_job_excludes_inline_turns_and_closed_grievances() -> None:
    conn = _RecordingConn()
    worker = PostgresWorkflowWorker(
        settings=MagicMock(
            workflow_worker_lease_seconds=60,
            workflow_worker_heartbeat_interval_seconds=10.0,
            workflow_worker_max_concurrency=2,
            workflow_worker_per_department_concurrency=1,
            workflow_worker_per_provider_concurrency=2,
            workflow_worker_aging_priority_boost_seconds=600.0,
            workflow_worker_min_job_interval_seconds=0.0,
            proactive_monitoring_enabled=False,
            proactive_interval_seconds=None,
        )
    )
    with patch(
        "app.jobs.workflow_worker.open_backend_service_transaction",
        return_value=conn,
    ):
        assert worker.claim_next_job() is None

    claim_sql = next(q[0] for q in conn.queries if "WITH active_leases" in q[0])
    assert "j.job_type <> 'department_ai_turn'" in claim_sql
    assert "g.status NOT IN ('CLOSED', 'REJECTED')" in claim_sql


def test_stale_inline_turn_and_closed_case_sweeps_reconcile_linked_rows() -> None:
    jid_1, wr_1 = uuid4(), uuid4()
    jid_2, wr_2 = uuid4(), uuid4()
    conn = _RecordingConn(
        scripted_rows={
            "WHERE job_type = 'department_ai_turn'": [(jid_1, wr_1)],
            "WHERE j.grievance_id = g.id": [(jid_2, wr_2)],
        }
    )
    worker = PostgresWorkflowWorker(
        settings=MagicMock(
            workflow_worker_lease_seconds=60,
            workflow_worker_heartbeat_interval_seconds=10.0,
            workflow_worker_max_concurrency=1,
            workflow_worker_per_department_concurrency=1,
            workflow_worker_per_provider_concurrency=1,
            workflow_worker_aging_priority_boost_seconds=600.0,
            workflow_worker_min_job_interval_seconds=0.0,
            proactive_monitoring_enabled=False,
            proactive_interval_seconds=None,
        )
    )
    with patch(
        "app.jobs.workflow_worker.open_backend_service_transaction",
        return_value=conn,
    ):
        assert worker.reconcile_stale_inline_turn_jobs() == 1
        assert worker.reconcile_obsolete_closed_case_jobs() == 1

    # Both sweeps must reconcile linked department_ai_runs, workflow_runs, and work_items.
    sql_blob = "\n".join(q[0] for q in conn.queries)
    assert "INLINE_TURN_INTERRUPTED" in sql_blob
    assert "GRIEVANCE_ALREADY_CLOSED" in sql_blob
    assert sql_blob.count("UPDATE app.department_ai_runs") == 2
    assert sql_blob.count("UPDATE app.workflow_runs") == 2
    assert sql_blob.count("UPDATE app.department_ai_work_items") == 2


def test_department_ai_turn_never_reports_legacy_unsupported() -> None:
    job = ClaimedWorkflowJob(
        id=uuid4(),
        job_type="department_ai_turn",
        grievance_id=uuid4(),
        workflow_run_id=uuid4(),
        idempotency_key="turn-key",
        attempt_count=1,
        lease_owner="worker-1",
        lease_until=datetime.now(UTC),
    )
    worker = PostgresWorkflowWorker(
        settings=MagicMock(
            workflow_worker_lease_seconds=60,
            workflow_worker_heartbeat_interval_seconds=10.0,
            workflow_worker_max_concurrency=1,
            workflow_worker_per_department_concurrency=1,
            workflow_worker_per_provider_concurrency=1,
            workflow_worker_aging_priority_boost_seconds=600.0,
            workflow_worker_min_job_interval_seconds=0.0,
            proactive_monitoring_enabled=False,
            proactive_interval_seconds=None,
        )
    )
    captured: dict[str, object] = {}

    def _capture_fail(j, *, error_code, error_detail, retryable, actor_user_id=None):
        captured["error_code"] = error_code
        captured["retryable"] = retryable
        return "dead_lettered"

    with (
        patch.object(worker, "_check_not_cancelled_or_stolen", return_value=(True, None)),
        patch.object(
            worker, "_start_lease_heartbeat", return_value=(MagicMock(), MagicMock(), MagicMock())
        ),
        patch.object(worker, "_fail_job", side_effect=_capture_fail),
        patch(
            "app.jobs.workflow_worker.open_backend_service_transaction",
            return_value=_RecordingConn(),
        ),
    ):
        res = worker.process_job(job)

    assert res == "dead_lettered"
    assert captured["error_code"] == "INLINE_TURN_INTERRUPTED"
    assert captured["error_code"] != "LEGACY_JOB_TYPE_UNSUPPORTED"
    assert captured["retryable"] is False


def test_classifier_retry_uses_attempt_scoped_key_on_transient_failure() -> None:
    gid = uuid4()
    uid = uuid4()
    prior_failed = MagicMock(classification_status="FAILED", error_code="PROVIDER_UNAVAILABLE")
    repo = MagicMock()
    repo.get_existing_triage_by_idempotency.return_value = prior_failed
    repo.load_catalogue.return_value = MagicMock(resolve_department_id=lambda c, j: None)

    svc = GrievanceClassificationService(repo=repo, transport=MagicMock(), settings=MagicMock())
    seen_keys: list[str] = []
    with patch.object(
        svc,
        "_run_classification",
        side_effect=lambda **kw: (seen_keys.append(kw["idempotency_key"]), prior_failed)[1],
    ):
        svc.classify_grievance_after_intake(
            actor=AuthenticatedCitizen(user_id=uid, email=""),
            grievance_id=gid,
            tracking_ref="LS-2026-RETRY01",
            title="Test pothole",
            description="Deep pothole on main road needing inspection.",
            broad_taluka="Nagpur Urban",
            broad_locality="Civil Lines",
            submitted_category_id="C001",
            attempt_number=2,
        )
    assert seen_keys == [f"classify:{gid}:v1:attempt:2"]

    # Permanent guardrail block must NOT retry.
    prior_blocked = MagicMock(classification_status="FAILED", error_code="INPUT_GUARDRAIL_BLOCKED")
    repo.get_existing_triage_by_idempotency.return_value = prior_blocked
    seen_keys.clear()
    with patch.object(
        svc, "_run_classification", side_effect=lambda **kw: seen_keys.append("CALLED")
    ):
        out = svc.classify_grievance_after_intake(
            actor=AuthenticatedCitizen(user_id=uid, email=""),
            grievance_id=gid,
            tracking_ref="LS-2026-BLOCK01",
            title="Test",
            description="Blocked payload",
            broad_taluka=None,
            broad_locality=None,
            submitted_category_id="C001",
            attempt_number=2,
        )
    assert out is prior_blocked
    assert seen_keys == []


def test_retry_workflow_job_refuses_closed_grievance_and_inline_turn() -> None:
    class _DummyOps(_OperationsLifecycleMixin):
        def __init__(self, svc_conn):
            self._settings = MagicMock()
            self._svc_conn = svc_conn

        def _open_rls(self, actor_user_id, settings):
            return _RecordingConn({"is_platform_admin": [(True,)]})

        def _open_svc(self, settings, actor_user_id=None):
            return self._svc_conn

    jid = uuid4()
    gid = uuid4()
    dept_id = uuid4()
    now = datetime.now(UTC)

    # Closed grievance must be rejected with 409.
    closed_conn = _RecordingConn(
        {
            "FROM app.workflow_jobs j": [
                (
                    jid,
                    "classify_and_route_grievance",
                    gid,
                    "LS-CLOSED",
                    dept_id,
                    "Water",
                    "DEAD_LETTER",
                    1,
                    "ERR",
                    None,
                    now,
                    None,
                    "CLOSED",
                )
            ]
        }
    )
    with pytest.raises(HTTPException) as exc1:
        _DummyOps(closed_conn).retry_workflow_job(uuid4(), jid, force=True, reason="manual retry")
    assert exc1.value.status_code == 409
    assert "CLOSED" in exc1.value.detail

    # Inline department_ai_turn must be rejected with 409.
    turn_conn = _RecordingConn(
        {
            "FROM app.workflow_jobs j": [
                (
                    jid,
                    "department_ai_turn",
                    gid,
                    "LS-OPEN",
                    dept_id,
                    "Water",
                    "DEAD_LETTER",
                    1,
                    "INLINE_TURN_INTERRUPTED",
                    None,
                    now,
                    None,
                    "ASSIGNED",
                )
            ]
        }
    )
    with pytest.raises(HTTPException) as exc2:
        _DummyOps(turn_conn).retry_workflow_job(uuid4(), jid, force=True, reason="manual retry")
    assert exc2.value.status_code == 409
    assert "department_ai_turn" in exc2.value.detail
