"""Phase 4 — Autonomous AI Concurrency, Fair Scheduling, Lease Heartbeat & Fencing Tests.

NOTE: Uses controlled in-memory PostgreSQL-semantics simulator + controlled provider stubs
for high-volume burst testing (10 / 50 / 100 cases). Does NOT claim stubbed runs are live AI
proof or live hosted PostgreSQL RLS proof.
"""

from __future__ import annotations

import inspect
import statistics
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.api.v1 import citizen as citizen_routes
from app.core.config import Settings
from app.features.department_ai.ai_status import derive_officer_ai_status
from app.jobs.workflow_worker import (
    ClaimedWorkflowJob,
    PostgresWorkflowWorker,
    WorkflowJobExecutionError,
)


@dataclass
class _SimJob:
    id: uuid.UUID
    job_type: str
    grievance_id: uuid.UUID
    department_id: uuid.UUID
    jurisdiction_id: uuid.UUID
    priority: str
    is_sensitive: bool
    sla_due_at: datetime
    created_at: datetime
    next_retry_at: datetime
    idempotency_key: str
    status: str = "PENDING"
    attempt_count: int = 0
    lease_owner: str | None = None
    lease_until: datetime | None = None
    last_error_code: str | None = None
    completed_at: datetime | None = None
    enqueued_mono: float = field(default_factory=time.monotonic)
    started_mono: float | None = None


class _AtomicSimQueue:
    """Thread-safe queue enforcing exact worker_worker.py claim/heartbeat/fencing SQL semantics."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.jobs: dict[uuid.UUID, _SimJob] = {}
        self.idem_keys: set[str] = set()
        self.active_by_dept: dict[uuid.UUID, int] = {}
        self.max_active_by_dept: dict[uuid.UUID, int] = {}
        self.active_global: int = 0
        self.max_active_global: int = 0
        self.executions_by_job: dict[uuid.UUID, int] = {}
        self.duplicate_active_detected = False

    def enqueue(self, job: _SimJob) -> bool:
        with self.lock:
            if job.idempotency_key in self.idem_keys:
                return False
            self.idem_keys.add(job.idempotency_key)
            self.jobs[job.id] = job
            return True

    def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: float,
        max_attempts: int,
        max_concurrency: int,
        per_dept_concurrency: int,
        aging_boost_s: float,
    ) -> ClaimedWorkflowJob | None:
        with self.lock:
            now = datetime.now(UTC)
            active = [
                j
                for j in self.jobs.values()
                if j.status == "LEASED" and j.lease_until is not None and j.lease_until > now
            ]
            if len(active) >= max_concurrency:
                return None

            dept_counts: dict[uuid.UUID, int] = {}
            for a in active:
                dept_counts[a.department_id] = dept_counts.get(a.department_id, 0) + 1

            eligible = [
                j
                for j in self.jobs.values()
                if (
                    (j.status == "PENDING" and j.next_retry_at <= now)
                    or (
                        j.status == "FAILED"
                        and j.attempt_count < max_attempts
                        and j.next_retry_at <= now
                    )
                    or (
                        j.status == "LEASED"
                        and j.attempt_count < max_attempts
                        and j.lease_until is not None
                        and j.lease_until <= now
                    )
                )
                and dept_counts.get(j.department_id, 0) < per_dept_concurrency
            ]
            if not eligible:
                return None

            def _rank(j: _SimJob) -> tuple[int, float, datetime, datetime]:
                base_p = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}.get(j.priority, 3)
                age_s = max(0.0, (now - j.next_retry_at).total_seconds())
                boost = min(4.0, age_s / aging_boost_s)
                return (0 if j.is_sensitive else 1, base_p - boost, j.sla_due_at, j.created_at)

            chosen = min(eligible, key=_rank)
            chosen.status = "LEASED"
            chosen.lease_owner = worker_id
            chosen.lease_until = now + timedelta(seconds=lease_seconds)
            chosen.attempt_count += 1
            if chosen.started_mono is None:
                chosen.started_mono = time.monotonic()
            return ClaimedWorkflowJob(
                id=chosen.id,
                job_type=chosen.job_type,
                grievance_id=chosen.grievance_id,
                workflow_run_id=None,
                idempotency_key=chosen.idempotency_key,
                attempt_count=chosen.attempt_count,
                lease_owner=worker_id,
                lease_until=chosen.lease_until,
                department_id=chosen.department_id,
            )

    def renew_lease(self, job: ClaimedWorkflowJob, lease_seconds: float) -> bool:
        with self.lock:
            row = self.jobs.get(job.id)
            if (
                row is None
                or row.status != "LEASED"
                or row.lease_owner != job.lease_owner
                or row.attempt_count != job.attempt_count
            ):
                return False
            row.lease_until = datetime.now(UTC) + timedelta(seconds=lease_seconds)
            return True

    def complete(self, job: ClaimedWorkflowJob) -> str:
        with self.lock:
            row = self.jobs.get(job.id)
            if (
                row is None
                or row.status != "LEASED"
                or row.lease_owner != job.lease_owner
                or row.attempt_count != job.attempt_count
            ):
                return "skipped"
            row.status = "COMPLETED"
            row.lease_owner = None
            row.lease_until = None
            row.completed_at = datetime.now(UTC)
            return "completed"

    def fail(
        self,
        job: ClaimedWorkflowJob,
        *,
        error_code: str,
        retryable: bool,
        max_attempts: int,
    ) -> str:
        with self.lock:
            row = self.jobs.get(job.id)
            if (
                row is None
                or row.status != "LEASED"
                or row.lease_owner != job.lease_owner
                or row.attempt_count != job.attempt_count
            ):
                return "skipped"
            terminal = (not retryable) or row.attempt_count >= max_attempts
            row.status = "DEAD_LETTER" if terminal else "FAILED"
            row.last_error_code = error_code
            row.lease_owner = None
            row.lease_until = None
            if not terminal:
                row.next_retry_at = datetime.now(UTC) + timedelta(seconds=0.05)
            return "dead_lettered" if terminal else "failed_retry_scheduled"


def _make_worker(
    sim: _AtomicSimQueue,
    *,
    worker_id: str,
    max_concurrency: int,
    per_dept_concurrency: int,
    lease_seconds: int = 120,
    heartbeat_interval_seconds: float = 0.05,
    aging_boost_s: float = 300.0,
    runner: Any = None,
) -> PostgresWorkflowWorker:
    w = PostgresWorkflowWorker(
        Settings(app_env="test", _env_file=None),
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        heartbeat_interval_seconds=heartbeat_interval_seconds,
        max_concurrency=max_concurrency,
        per_department_concurrency=per_dept_concurrency,
        aging_priority_boost_seconds=aging_boost_s,
        classification_runner=runner,
        work_item_runner=runner,
    )
    w.claim_next_job = lambda **kw: sim.claim_next(  # type: ignore[method-assign]
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        max_attempts=5,
        max_concurrency=max_concurrency,
        per_dept_concurrency=per_dept_concurrency,
        aging_boost_s=aging_boost_s,
    )
    w.renew_job_lease = lambda job: sim.renew_lease(job, lease_seconds)  # type: ignore[method-assign]
    w._complete_job = lambda job: sim.complete(job)  # type: ignore[method-assign]
    w._fail_job = lambda job, **kw: sim.fail(  # type: ignore[method-assign]
        job,
        error_code=kw["error_code"],
        retryable=kw["retryable"],
        max_attempts=5,
    )

    class _NoopConn:
        def execute(self, *args: Any, **kwargs: Any) -> Any:
            return self

        def fetchone(self) -> tuple[Any, ...]:
            return ("LEASED", worker_id, 1, "")

    @contextmanager
    def _noop_tx(_settings: Any, actor_user_id: Any = None) -> Any:
        yield _NoopConn()

    # Bind pre-execution check directly to sim state
    def _check(_conn: Any, job: ClaimedWorkflowJob) -> tuple[bool, str | None]:
        row = sim.jobs.get(job.id)
        if row is None or row.status != "LEASED" or row.lease_owner != job.lease_owner:
            return False, "lease lost"
        return True, None

    w._check_not_cancelled_or_stolen = _check  # type: ignore[method-assign]
    return w


def _run_burst(case_count: int) -> dict[str, Any]:
    sim = _AtomicSimQueue()
    dept_water = uuid.uuid4()
    dept_roads = uuid.uuid4()
    jur_a = uuid.uuid4()
    jur_b = uuid.uuid4()
    now = datetime.now(UTC)

    # Enqueue synthetic cases + intentional duplicates (idempotency keys)
    for i in range(case_count):
        dept = dept_water if i % 2 == 0 else dept_roads
        jur = jur_a if i % 3 == 0 else jur_b
        gid = uuid.uuid4()
        job = _SimJob(
            id=uuid.uuid4(),
            job_type="execute_department_ai_work_item",
            grievance_id=gid,
            department_id=dept,
            jurisdiction_id=jur,
            priority="CRITICAL" if i % 10 == 0 else ("HIGH" if i % 3 == 0 else "MEDIUM"),
            is_sensitive=(i % 15 == 0),
            sla_due_at=now + timedelta(hours=24 if i % 10 == 0 else 72),
            created_at=now + timedelta(milliseconds=i),
            next_retry_at=now,
            idempotency_key=f"burst:{case_count}:{i}",
        )
        assert sim.enqueue(job) is True
        # Duplicate submission with same key MUST deduplicate
        assert sim.enqueue(job) is False

    seen_contexts: dict[uuid.UUID, uuid.UUID] = {}

    def _stub_runner(job: ClaimedWorkflowJob) -> None:
        assert job.department_id is not None and job.grievance_id is not None
        with sim.lock:
            sim.executions_by_job[job.id] = sim.executions_by_job.get(job.id, 0) + 1
            if sim.executions_by_job[job.id] > 1:
                sim.duplicate_active_detected = True
            seen_contexts[job.id] = job.grievance_id
            sim.active_global += 1
            sim.max_active_global = max(sim.max_active_global, sim.active_global)
            d_cnt = sim.active_by_dept.get(job.department_id, 0) + 1
            sim.active_by_dept[job.department_id] = d_cnt
            sim.max_active_by_dept[job.department_id] = max(
                sim.max_active_by_dept.get(job.department_id, 0), d_cnt
            )
        time.sleep(0.01)
        with sim.lock:
            sim.active_global -= 1
            sim.active_by_dept[job.department_id] -= 1

    # Patch open_backend_service_transaction inside workflow_worker for isolated test
    import app.jobs.workflow_worker as ww_mod

    orig_tx = ww_mod.open_backend_service_transaction

    class _Noop:
        def execute(self, *a: Any, **k: Any) -> Any:
            return self

        def fetchone(self) -> None:
            return None

    @contextmanager
    def _fake_tx(_s: Any, actor_user_id: Any = None) -> Any:
        yield _Noop()

    ww_mod.open_backend_service_transaction = _fake_tx  # type: ignore[assignment]
    try:
        t0 = time.monotonic()
        workers = [
            _make_worker(
                sim,
                worker_id=f"w-{k}",
                max_concurrency=2,
                per_dept_concurrency=1,
                runner=_stub_runner,
            )
            for k in range(2)
        ]
        threads = [
            threading.Thread(target=lambda wk=w: wk.run_once(max_jobs=case_count + 5))
            for w in workers
        ]
        for th in threads:
            th.start()
        for th in threads:
            th.join(timeout=30)
        elapsed = max(0.001, time.monotonic() - t0)
    finally:
        ww_mod.open_backend_service_transaction = orig_tx  # type: ignore[assignment]

    completed = [j for j in sim.jobs.values() if j.status == "COMPLETED"]
    latencies_ms = [
        (j.started_mono - j.enqueued_mono) * 1000.0
        for j in completed
        if j.started_mono is not None
    ]
    return {
        "cases": case_count,
        "completed": len(completed),
        "duplicates_detected": sim.duplicate_active_detected,
        "unique_contexts": len(set(seen_contexts.values())),
        "max_global": sim.max_active_global,
        "max_per_dept": max(sim.max_active_by_dept.values(), default=0),
        "depts_parallel": sim.max_active_global >= 2,
        "throughput_jps": round(len(completed) / elapsed, 1),
        "p50_latency_ms": round(statistics.median(latencies_ms), 1) if latencies_ms else 0.0,
        "max_latency_ms": round(max(latencies_ms), 1) if latencies_ms else 0.0,
    }


def test_bursts_10_50_100_bounded_per_dept_and_zero_duplicates() -> None:
    for n in (10, 50, 100):
        stats = _run_burst(n)
        assert stats["completed"] == n, f"Lost jobs in burst {n}: {stats}"
        assert stats["duplicates_detected"] is False
        assert stats["unique_contexts"] == n
        assert stats["max_per_dept"] <= 1, f"Per-dept concurrency violated: {stats}"
        assert stats["depts_parallel"] is True, f"Independent depts did not overlap: {stats}"
        print(f"BURST_{n}_STATS: {stats}")


def test_aging_fairness_prevents_low_priority_starvation() -> None:
    sim = _AtomicSimQueue()
    dept = uuid.uuid4()
    now = datetime.now(UTC)
    low_aged = _SimJob(
        id=uuid.uuid4(),
        job_type="execute_department_ai_work_item",
        grievance_id=uuid.uuid4(),
        department_id=dept,
        jurisdiction_id=uuid.uuid4(),
        priority="LOW",
        is_sensitive=False,
        sla_due_at=now + timedelta(days=5),
        created_at=now - timedelta(hours=1),
        next_retry_at=now - timedelta(minutes=20),
        idempotency_key="low-aged",
    )
    fresh_crit = _SimJob(
        id=uuid.uuid4(),
        job_type="execute_department_ai_work_item",
        grievance_id=uuid.uuid4(),
        department_id=dept,
        jurisdiction_id=uuid.uuid4(),
        priority="CRITICAL",
        is_sensitive=False,
        sla_due_at=now + timedelta(hours=4),
        created_at=now,
        next_retry_at=now,
        idempotency_key="fresh-crit",
    )
    sim.enqueue(low_aged)
    sim.enqueue(fresh_crit)
    first = sim.claim_next(
        worker_id="w-1",
        lease_seconds=120,
        max_attempts=5,
        max_concurrency=4,
        per_dept_concurrency=1,
        aging_boost_s=300.0,
    )
    assert first is not None and first.id == low_aged.id


def test_heartbeat_prevents_second_worker_stealing_long_run() -> None:
    import app.jobs.workflow_worker as ww_mod

    sim = _AtomicSimQueue()
    job = _SimJob(
        id=uuid.uuid4(),
        job_type="execute_department_ai_work_item",
        grievance_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        jurisdiction_id=uuid.uuid4(),
        priority="HIGH",
        is_sensitive=False,
        sla_due_at=datetime.now(UTC) + timedelta(days=1),
        created_at=datetime.now(UTC),
        next_retry_at=datetime.now(UTC),
        idempotency_key="long-run-1",
    )
    sim.enqueue(job)
    stolen: list[ClaimedWorkflowJob | None] = []

    def _long_runner(_j: ClaimedWorkflowJob) -> None:
        # Exceeds lease_seconds=1 (we simulate tight 0.3s lease below!)
        time.sleep(0.35)
        stolen.append(
            sim.claim_next(
                worker_id="w-rival",
                lease_seconds=1.0,
                max_attempts=5,
                max_concurrency=4,
                per_dept_concurrency=1,
                aging_boost_s=300.0,
            )
        )
        time.sleep(0.25)

    class _Noop:
        def execute(self, *a: Any, **k: Any) -> Any:
            return self

        def fetchone(self) -> None:
            return None

    @contextmanager
    def _fake_tx(_s: Any, actor_user_id: Any = None) -> Any:
        yield _Noop()

    orig_tx = ww_mod.open_backend_service_transaction
    ww_mod.open_backend_service_transaction = _fake_tx  # type: ignore[assignment]
    try:
        # Claim with short 0.25s lease, heartbeat every 0.06s
        claimed = sim.claim_next(
            worker_id="w-owner",
            lease_seconds=0.25,
            max_attempts=5,
            max_concurrency=4,
            per_dept_concurrency=1,
            aging_boost_s=300.0,
        )
        assert claimed is not None
        worker = _make_worker(
            sim,
            worker_id="w-owner",
            max_concurrency=1,
            per_dept_concurrency=1,
            lease_seconds=1,
            heartbeat_interval_seconds=0.06,
            runner=_long_runner,
        )
        worker._lease_seconds = 1  # noqa: SLF001
        outcome = worker.process_job(claimed)
    finally:
        ww_mod.open_backend_service_transaction = orig_tx  # type: ignore[assignment]

    assert outcome == "completed"
    assert stolen == [None], "Rival worker stole an actively heartbeated job!"


def test_lost_lease_aborts_completion_write() -> None:
    import app.jobs.workflow_worker as ww_mod

    sim = _AtomicSimQueue()
    job = _SimJob(
        id=uuid.uuid4(),
        job_type="execute_department_ai_work_item",
        grievance_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        jurisdiction_id=uuid.uuid4(),
        priority="HIGH",
        is_sensitive=False,
        sla_due_at=datetime.now(UTC) + timedelta(days=1),
        created_at=datetime.now(UTC),
        next_retry_at=datetime.now(UTC),
        idempotency_key="lost-lease",
    )
    sim.enqueue(job)
    claimed = sim.claim_next(
        worker_id="w-1",
        lease_seconds=10,
        max_attempts=5,
        max_concurrency=4,
        per_dept_concurrency=1,
        aging_boost_s=300.0,
    )
    assert claimed is not None

    def _runner(_j: ClaimedWorkflowJob) -> None:
        # Simulate external takeover / cancellation mid-run
        sim.jobs[job.id].lease_owner = "w-other"
        time.sleep(0.15)

    class _Noop:
        def execute(self, *a: Any, **k: Any) -> Any:
            return self

        def fetchone(self) -> None:
            return None

    @contextmanager
    def _fake_tx(_s: Any, actor_user_id: Any = None) -> Any:
        yield _Noop()

    orig_tx = ww_mod.open_backend_service_transaction
    ww_mod.open_backend_service_transaction = _fake_tx  # type: ignore[assignment]
    try:
        worker = _make_worker(
            sim,
            worker_id="w-1",
            max_concurrency=1,
            per_dept_concurrency=1,
            lease_seconds=10,
            heartbeat_interval_seconds=0.05,
            runner=_runner,
        )
        outcome = worker.process_job(claimed)
    finally:
        ww_mod.open_backend_service_transaction = orig_tx  # type: ignore[assignment]

    assert outcome == "skipped"
    assert sim.jobs[job.id].status == "LEASED"
    assert sim.jobs[job.id].lease_owner == "w-other"


def test_blocked_employee_raises_non_retryable_visible_error() -> None:
    import app.jobs.workflow_worker as ww_mod

    sim = _AtomicSimQueue()
    job = _SimJob(
        id=uuid.uuid4(),
        job_type="execute_department_ai_work_item",
        grievance_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        jurisdiction_id=uuid.uuid4(),
        priority="MEDIUM",
        is_sensitive=False,
        sla_due_at=datetime.now(UTC) + timedelta(days=2),
        created_at=datetime.now(UTC),
        next_retry_at=datetime.now(UTC),
        idempotency_key="blocked-emp",
    )
    sim.enqueue(job)
    claimed = sim.claim_next(
        worker_id="w-1",
        lease_seconds=10,
        max_attempts=5,
        max_concurrency=4,
        per_dept_concurrency=1,
        aging_boost_s=300.0,
    )
    assert claimed is not None

    def _blocked_runner(_j: ClaimedWorkflowJob) -> None:
        raise WorkflowJobExecutionError(
            "EMPLOYEE_BLOCKED",
            "Department AI employee is paused.",
            retryable=False,
        )

    class _Noop:
        def execute(self, *a: Any, **k: Any) -> Any:
            return self

        def fetchone(self) -> None:
            return None

    @contextmanager
    def _fake_tx(_s: Any, actor_user_id: Any = None) -> Any:
        yield _Noop()

    orig_tx = ww_mod.open_backend_service_transaction
    ww_mod.open_backend_service_transaction = _fake_tx  # type: ignore[assignment]
    try:
        worker = _make_worker(
            sim,
            worker_id="w-1",
            max_concurrency=1,
            per_dept_concurrency=1,
            runner=_blocked_runner,
        )
        outcome = worker.process_job(claimed)
    finally:
        ww_mod.open_backend_service_transaction = orig_tx  # type: ignore[assignment]

    assert outcome == "dead_lettered"
    assert sim.jobs[job.id].status == "DEAD_LETTER"
    assert sim.jobs[job.id].last_error_code == "EMPLOYEE_BLOCKED"


def test_citizen_intake_no_longer_uses_competing_background_tasks() -> None:
    sig = inspect.signature(citizen_routes.submit_grievance)
    assert "background_tasks" not in sig.parameters
    assert "classifier" not in sig.parameters


def test_canonical_seven_officer_ai_statuses() -> None:
    assert derive_officer_ai_status("QUEUED_FOR_EMPLOYEE").label == "Queued"
    assert derive_officer_ai_status("RUNNING").label == "Investigating"
    assert derive_officer_ai_status("WAITING_FOR_REVIEW").label == "Waiting for officer"
    assert (
        derive_officer_ai_status("WAITING_FOR_REVIEW", has_pending_approval=True).label
        == "Waiting for supervisor approval"
    )
    done_open = derive_officer_ai_status("COMPLETED", grievance_status="IN_PROGRESS")
    assert done_open.label == "AI work complete"
    assert done_open.human_action_needed is True
    assert "awaiting officer resolution" in done_open.actor_hint.lower()

    done_closed = derive_officer_ai_status("COMPLETED", grievance_status="CLOSED")
    assert done_closed.label == "AI work complete"
    assert done_closed.human_action_needed is False

    assert derive_officer_ai_status("BLOCKED_EMPLOYEE_UNAVAILABLE").label == "Blocked"
    assert derive_officer_ai_status("FAILED").label == "Failed"
