"""D1 Day 1 regression tests for workflow_worker 429 backoff, audit actor scoping & resilience."""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg.errors
import pytest

from app.core.config import Settings
from app.features.department_ai.model_client import HttpxDepartmentModelTransport, ModelRuntimeError
from app.jobs.workflow_worker import (
    ClaimedWorkflowJob,
    PostgresWorkflowWorker,
    WorkflowJobExecutionError,
)


class _FakeResult:
    def __init__(self, one: Any = None) -> None:
        self._one = one

    def fetchone(self) -> Any:
        return self._one


class _ScriptedConn:
    def __init__(self, results: list[Any], *, use_savepoint: bool = False) -> None:
        self._results = list(results)
        self.calls: list[tuple[str, Any]] = []
        self.savepoints = 0
        self._use_savepoint = use_savepoint

    @contextlib.contextmanager
    def transaction(self):
        if self._use_savepoint:
            self.savepoints += 1
        yield self

    def execute(self, sql: str, params: Any = None) -> Any:
        self.calls.append((sql, params))
        nxt = self._results.pop(0) if self._results else _FakeResult()
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt


def _make_job(attempt_count: int = 1, grievance_id: uuid.UUID | None = None) -> ClaimedWorkflowJob:
    return ClaimedWorkflowJob(
        id=uuid.uuid4(),
        job_type="classify_and_route_grievance",
        grievance_id=grievance_id or uuid.uuid4(),
        workflow_run_id=uuid.uuid4(),
        idempotency_key=f"classify:{uuid.uuid4()}:v1",
        attempt_count=attempt_count,
        lease_owner="worker-d1-test",
        lease_until=datetime.now(UTC) + timedelta(seconds=120),
    )


def test_fail_job_passes_resolved_actor_id_and_uses_longer_backoff_on_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(database_url="postgresql://user:pass@localhost:5432/loksuno")
    worker = PostgresWorkflowWorker(
        settings,
        worker_id="worker-d1-test",
        max_attempts=5,
        base_backoff_seconds=5.0,
    )
    job = _make_job(attempt_count=1)
    citizen_id = uuid.uuid4()
    seen_actors: list[uuid.UUID | None] = []
    conn = _ScriptedConn(
        [
            _FakeResult(one=("LEASED", "worker-d1-test", 1, "RUNNING")),
            _FakeResult(one=("LEASED", "worker-d1-test", 1, "RUNNING")),
            _FakeResult(one=(job.id,)),
            _FakeResult(one=(uuid.uuid4(),)),
        ],
        use_savepoint=True,
    )

    def _fake_tx(_s: Settings, *, actor_user_id: uuid.UUID | None = None):
        seen_actors.append(actor_user_id)
        return contextlib.nullcontext(conn)

    def _rate_limited_runner(j: ClaimedWorkflowJob) -> None:
        worker._active_job_actors[j.id] = citizen_id
        raise WorkflowJobExecutionError(
            "CLASSIFICATION_RATE_LIMITED",
            "Google Gemini rate limited (HTTP 429). Retry-After: 30s.",
            retryable=True,
        )

    worker._classification_runner = _rate_limited_runner
    monkeypatch.setattr("app.jobs.workflow_worker.open_backend_service_transaction", _fake_tx)

    outcome = worker.process_job(job)
    assert outcome == "failed_retry_scheduled"
    # Active actor map must be cleaned up after completion so no cross-job leakage occurs.
    assert job.id not in worker._active_job_actors
    # Audit transaction received the resolved citizen actor ID (no RLS bypass).
    assert seen_actors[-1] == citizen_id
    # Rate-limit backoff must be >= 15s base with bounded positive jitter (not 5s).
    upd_params = [p for sql, p in conn.calls if "UPDATE app.workflow_jobs" in sql][0]
    assert upd_params[0] == "FAILED"
    assert 15.0 <= upd_params[2] <= 20.0
    assert upd_params[3] == "CLASSIFICATION_RATE_LIMITED"
    assert conn.savepoints == 1


def test_fail_job_does_not_crash_worker_when_audit_event_raises_insufficient_privilege(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(database_url="postgresql://user:pass@localhost:5432/loksuno")
    worker = PostgresWorkflowWorker(settings, worker_id="worker-d1-test", max_attempts=3)
    job = _make_job(attempt_count=2)
    conn = _ScriptedConn(
        [
            _FakeResult(one=("LEASED", "worker-d1-test", 2, "RUNNING")),
            _FakeResult(one=("LEASED", "worker-d1-test", 2, "RUNNING")),
            _FakeResult(one=(job.id,)),
            psycopg.errors.InsufficientPrivilege(
                "Authenticated actor claim is required for audit events."
            ),
        ],
        use_savepoint=True,
    )
    monkeypatch.setattr(
        "app.jobs.workflow_worker.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(conn),
    )

    def _boom(_j: ClaimedWorkflowJob) -> None:
        raise WorkflowJobExecutionError("CLASSIFICATION_RUN_FAILED", "boom", retryable=True)

    worker._classification_runner = _boom
    assert worker.process_job(job) == "failed_retry_scheduled"
    assert conn.savepoints == 1


def test_run_once_isolates_unexpected_job_exception_and_continues_draining(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(database_url="postgresql://user:pass@localhost:5432/loksuno")
    worker = PostgresWorkflowWorker(
        settings, worker_id="worker-d1-test", min_job_interval_seconds=0
    )
    job1 = _make_job()
    job2 = _make_job()
    queue = [job1, job2]
    outcomes: list[uuid.UUID] = []

    monkeypatch.setattr(
        worker,
        "claim_next_job",
        lambda: queue.pop(0) if queue else None,
    )

    def _flaky_process(j: ClaimedWorkflowJob) -> str:
        outcomes.append(j.id)
        if j.id == job1.id:
            raise RuntimeError("transient DB disconnect")
        return "completed"

    monkeypatch.setattr(
        "app.features.department_ai.operations_repository.PostgresOperationsRepository.activate_due_department_splits",
        lambda self: 0,
    )
    monkeypatch.setattr(worker, "process_job", _flaky_process)
    processed = worker.run_once(max_jobs=10)
    assert processed == 2
    assert outcomes == [job1.id, job2.id]


def test_model_client_surfaces_http_429_rate_limit_with_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_resp = httpx.Response(
        status_code=429,
        headers={"Retry-After": "30"},
        json={"error": {"message": "Quota exceeded"}},
    )
    monkeypatch.setattr(
        "app.features.department_ai.model_client.httpx.post", lambda *a, **kw: fake_resp
    )

    with pytest.raises(ModelRuntimeError) as exc_info:
        HttpxDepartmentModelTransport._post_json(
            "https://example.invalid/v1beta/generateContent",
            headers={},
            payload={},
            timeout_seconds=5.0,
            provider_label="Google Gemini",
        )
    assert exc_info.value.code == "PROVIDER_UNAVAILABLE"
    assert exc_info.value.retryable is True
    assert "429" in exc_info.value.detail
    assert "Retry-After: 30s" in exc_info.value.detail
