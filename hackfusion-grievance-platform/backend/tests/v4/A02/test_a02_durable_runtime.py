"""Comprehensive A02 verification suite for durable workflow execution."""

from __future__ import annotations

import contextlib
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core.config import Settings
from app.features.v4_runtime import (
    AuthorityCheckContext,
    C1RuntimeAdapters,
    CanonicalLockManager,
    CapacityLimits,
    DurableExecutionContext,
    DurableWorkflowRunner,
    InMemoryV4RuntimeStore,
    LockOrderingViolationError,
    StaleWorkerFenceError,
    StepOutcome,
    UncertainReceiptError,
    clear_v4_worker_handlers,
    register_v4_worker_handler,
)
from app.jobs.workflow_worker import (
    V4_RUNTIME_JOB_TYPES,
    ClaimedWorkflowJob,
    PostgresWorkflowWorker,
)
from contracts.v4 import PILOT_FREEZE_INSTANT, C1EventEnvelope, VirtualClock


@pytest.fixture(autouse=True)
def _clean_handler_registry():
    clear_v4_worker_handlers()
    yield
    clear_v4_worker_handlers()


def test_100_plus_synthetic_jobs_across_multiple_workers_with_metrics() -> None:
    """Prove 120 ready synthetic jobs across 4 workers with exact single committed effects."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store = InMemoryV4RuntimeStore(clock=clock)
    adapters = C1RuntimeAdapters(store)

    committed_effects: dict[str, int] = {}
    first_attempt_failures: set[str] = set()
    lock = threading.Lock()

    def _step_handler(ctx: DurableExecutionContext) -> StepOutcome:
        # Simulate periodic lease extension on every step
        ctx.renew_lease(lease_seconds=120)
        # Inject controlled retryable failures on 10% of jobs on first attempt
        case_idx = int(ctx.job.payload["idx"])
        if case_idx % 10 == 0 and ctx.job.attempt_count == 1:
            with lock:
                first_attempt_failures.add(ctx.job.case_id)
            raise UncertainReceiptError(
                "Simulated transient timeout after first attempt.",
                receipt={"transient": True, "idx": case_idx},
                retryable=True,
            )

        action_key = f"commit-action:{ctx.job.case_id}:v1"

        def _effect() -> dict[str, Any]:
            with lock:
                committed_effects[ctx.job.case_id] = committed_effects.get(ctx.job.case_id, 0) + 1
            return {"applied_by": ctx.worker_id, "idx": case_idx}

        ctx.execute_idempotent_action(
            stable_action_key=action_key,
            action_kind="assign_or_update",
            event_type="v4.case.step_committed",
            correlation_id=f"corr-{case_idx:03d}",
            effect_fn=_effect,
            task_id=f"task-{case_idx:03d}",
            checkpoint_cursor=f"cursor:{case_idx:03d}:done",
        )
        return StepOutcome(
            outcome_kind="COMPLETED",
            next_cursor=f"cursor:{case_idx:03d}:done",
            checkpoint_payload={"worker": ctx.worker_id},
        )

    runner = DurableWorkflowRunner(
        store,
        adapters=adapters,
        local_handlers={"rev-a02-v1": _step_handler},
        base_backoff_seconds=0.01,
    )

    depts = ("RDS", "WTR", "SAN", "ELC")
    total_jobs = 120
    for idx in range(total_jobs):
        case_id = f"case-{idx:03d}"
        dept = depts[idx % len(depts)]
        incident_id = f"inc-{idx % 10:02d}"
        adapters.enqueue(
            case_id=case_id,
            pinned_graph_revision="rev-a02-v1",
            idempotency_key=f"job-idem-{idx:03d}",
            department_code=dept,
            provider_name="gemini-flash",
            incident_id=incident_id,
            payload={"idx": idx},
        )
        # Send duplicate enqueue on every 6th job to exercise deduplication telemetry
        if idx % 6 == 0:
            adapters.enqueue(
                case_id=case_id,
                pinned_graph_revision="rev-a02-v1",
                idempotency_key=f"job-idem-{idx:03d}",
                department_code=dept,
                provider_name="gemini-flash",
                incident_id=incident_id,
                payload={"idx": idx},
            )

    # Simulate 2 leased jobs stalling and expiring before the multi-worker pool drains
    stalled_a = store.claim_next_job("crashed-worker-a", lease_seconds=5)
    stalled_b = store.claim_next_job("crashed-worker-b", lease_seconds=5)
    assert stalled_a is not None and stalled_b is not None
    clock.advance(seconds=10)

    limits = CapacityLimits(
        max_concurrency=4,
        per_department_concurrency=2,
        per_provider_concurrency=2,
        aging_priority_boost_seconds=300.0,
    )
    # Advance clock slightly between waves so retryable backoffs become eligible
    for _ in range(5):
        runner.run_multi_worker_drain(
            worker_ids=("worker-1", "worker-2", "worker-3", "worker-4"),
            limits=limits,
            max_cycles=80,
        )
        clock.advance(seconds=1)

    metrics = store.metrics
    orphaned = store.orphaned_running_job_count()
    jobs = store.list_jobs()

    assert len(jobs) == total_jobs
    assert all(j.status == "COMPLETED" for j in jobs)
    assert len(committed_effects) == total_jobs
    assert all(count == 1 for count in committed_effects.values())
    assert orphaned == 0
    assert metrics.effective_action_count == total_jobs
    assert metrics.lease_renewals >= total_jobs
    assert metrics.duplicate_attempts == 20
    assert metrics.expired_leases_recovered >= 2
    assert len(first_attempt_failures) >= 11
    assert len(metrics.queue_ages_ms) >= total_jobs
    assert len(metrics.recovery_times_ms) >= 2

    summary = metrics.to_dict(orphaned_running_jobs=orphaned)
    print(f"A02_MULTI_WORKER_METRICS={json.dumps(summary, sort_keys=True)}")


def test_cold_restart_recovery_and_external_checkpoint_reconciliation() -> None:
    """Crash after external checkpoint write, cold-restart store, and reconcile once."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store1 = InMemoryV4RuntimeStore(clock=clock)
    adapters1 = C1RuntimeAdapters(store1)

    job, _ = adapters1.enqueue(
        case_id="case-cold-1",
        pinned_graph_revision="rev-cold-v1",
        idempotency_key="idem-cold-1",
        department_code="WTR",
    )
    claimed = store1.claim_next_job("worker-before-crash", lease_seconds=10)
    assert claimed is not None and claimed.job_id == job.job_id

    external_side_effect_calls = 0
    external_checkpoints: set[str] = set()
    stable_key = "action:cold-1:step-1"

    intent, should_dispatch = store1.record_action_intent(
        case_id="case-cold-1",
        stable_action_key=stable_key,
        action_kind="dispatch_work_order",
        epoch=claimed.workflow_epoch,
        worker_id="worker-before-crash",
        job_id=claimed.job_id,
        expected_attempt=claimed.attempt_count,
        checkpoint_cursor="step-0",
    )
    assert should_dispatch and intent.intent_status == "INTENT_RECORDED"
    # External effect succeeds and external checkpoint is saved outside DB tx
    external_side_effect_calls += 1
    external_checkpoints.add(stable_key)

    # Worker crashes before DB transaction commits -> snapshot persisted
    snapshot = store1.export_snapshot()

    # Cold restart onto fresh store instance after lease expiration
    clock.advance(seconds=15)
    store2 = InMemoryV4RuntimeStore.from_snapshot(snapshot, clock=clock)
    adapters2 = C1RuntimeAdapters(store2)

    recovered = store2.expire_stale_leases()
    assert recovered == 1

    reconcile_calls: list[str] = []

    def _resume_after_restart(ctx: DurableExecutionContext) -> StepOutcome:
        if stable_key in external_checkpoints:
            reconcile_calls.append(stable_key)
            ctx.adapters.reconcile_checkpoint(
                stable_action_key=stable_key,
                checkpoint_cursor="step-1-reconciled",
                event_type="v4.work_order.dispatched",
                correlation_id="corr-cold-1",
                safe_payload={"reconciled": True},
                provider_receipt={"ext_cp": stable_key},
            )
            return StepOutcome(outcome_kind="COMPLETED", next_cursor="step-1-reconciled")
        raise AssertionError("Expected external checkpoint to short-circuit duplicate execution")

    runner2 = DurableWorkflowRunner(
        store2,
        adapters=adapters2,
        local_handlers={"rev-cold-v1": _resume_after_restart},
    )
    reclaimed = store2.claim_next_job("worker-after-restart", lease_seconds=60)
    assert reclaimed is not None and reclaimed.attempt_count == 2
    outcome = runner2.process_claimed_job(reclaimed, worker_id="worker-after-restart")

    assert outcome == "completed"
    assert external_side_effect_calls == 1
    assert reconcile_calls == [stable_key]
    reconciled_intent = store2.get_intent(stable_key)
    assert reconciled_intent is not None
    assert reconciled_intent.intent_status == "COMMITTED"
    assert reconciled_intent.checkpoint_reconciled_at is not None
    assert len(adapters2.outbox.list_events(case_id="case-cold-1")) == 1
    assert store2.metrics.effective_action_count == 1
    assert store2.orphaned_running_job_count() == 0


def test_expired_lease_takeover_and_stale_worker_fencing() -> None:
    """Stalled worker past lease TTL must be fenced cleanly against late mutations."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store = InMemoryV4RuntimeStore(clock=clock)
    adapters = C1RuntimeAdapters(store)

    adapters.enqueue(
        case_id="case-fence-1",
        pinned_graph_revision="rev-fence-v1",
        idempotency_key="idem-fence-1",
        department_code="RDS",
    )
    w1_job = store.claim_next_job("worker-1", lease_seconds=10)
    assert w1_job is not None

    # Lease expires while worker-1 stalls
    clock.advance(seconds=12)
    w2_job = store.claim_next_job("worker-2", lease_seconds=60)
    assert w2_job is not None
    assert w2_job.attempt_count == 2
    assert w2_job.lease_owner == "worker-2"

    # Worker 2 commits cleanly
    store.record_action_intent(
        case_id="case-fence-1",
        stable_action_key="act:fence:1",
        action_kind="notice",
        epoch=w2_job.workflow_epoch,
        worker_id="worker-2",
        job_id=w2_job.job_id,
        expected_attempt=w2_job.attempt_count,
    )
    store.commit_action_intent_and_outbox(
        stable_action_key="act:fence:1",
        worker_id="worker-2",
        job_id=w2_job.job_id,
        expected_attempt=w2_job.attempt_count,
        event_type="v4.notice.sent",
        correlation_id="corr-fence",
        safe_payload={"owner": "worker-2"},
    )
    store.complete_job(w2_job, next_cursor="done-by-w2")

    # Late worker-1 calls must all be fenced
    with pytest.raises(StaleWorkerFenceError):
        store.renew_lease(w1_job.job_id, "worker-1", expected_attempt=1)
    with pytest.raises(StaleWorkerFenceError):
        store.persist_wait_and_release_lease(w1_job, wait_kind="TIMER")
    with pytest.raises(StaleWorkerFenceError):
        store.complete_job(w1_job, next_cursor="stale-cursor")

    assert store.metrics.effective_action_count == 1
    assert store.get_thread("case-fence-1").checkpoint_cursor == "done-by-w2"  # type: ignore[union-attr]


def test_early_reply_before_wait_commit_remains_recoverable() -> None:
    """A C1 reply arriving before persist_wait_and_release_lease must wake deterministically."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store = InMemoryV4RuntimeStore(clock=clock)
    adapters = C1RuntimeAdapters(store)

    adapters.enqueue(
        case_id="case-early-1",
        pinned_graph_revision="rev-early-v1",
        idempotency_key="idem-early-1",
        department_code="WTR",
    )
    job = store.claim_next_job("worker-1", lease_seconds=60)
    assert job is not None

    # Reply arrives BEFORE worker commits wait row!
    clock.advance(seconds=2)
    early_envelope = C1EventEnvelope(
        event_id="evt-early-reply-1",
        kind="contractor.reply_correlated",
        case_id="case-early-1",
        epoch=1,
        revision=1,
        occurred_at=clock.now(),
        received_at=clock.now(),
        correlation_id="corr-early-1",
        policy_version="v4-a02",
        department_code="WTR",
        cycle_id="cycle-99",
        idempotency_key="reply-early-1",
    )
    inbound, is_dup, woken = adapters.resume(early_envelope)
    assert not is_dup
    assert woken is None
    assert inbound.processing_status == "BUFFERED"

    # Now worker commits the wait & releases lease -> buffered reply immediately wakes it
    wait, recovered_ev = adapters.schedule(
        case_id="case-early-1",
        wake_at=clock.now() + timedelta(days=7),
        pinned_graph_revision="rev-early-v1",
        wait_kind="EVENT_OR_TIMER",
        resume_event_kind="contractor.reply_correlated",
        cycle_id="cycle-99",
        active_job=job,
        checkpoint_cursor="awaiting-reply",
    )
    assert recovered_ev is not None and recovered_ev.event_id == "evt-early-reply-1"
    assert wait.status == "WOKEN_BY_EVENT"
    assert recovered_ev.processing_status == "CONSUMED"
    assert job.lease_owner is None

    # A resume job is immediately ready in the queue
    next_job = store.claim_next_job("worker-2", lease_seconds=60)
    assert next_job is not None
    assert next_job.payload["woke_by_event_id"] == "evt-early-reply-1"


def test_scheduled_timer_wakes_b05_consultation_cycle_without_ai_provider() -> None:
    """Isolated 7-day timer wakes B05 consultation cycle with zero AI provider calls."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store = InMemoryV4RuntimeStore(clock=clock)
    adapters = C1RuntimeAdapters(store)

    ai_provider_calls = 0
    b05_received_events: list[C1EventEnvelope] = []

    def _b05_cycle_handler(event: C1EventEnvelope) -> dict[str, Any]:
        b05_received_events.append(event)
        return {"cycle_advanced": True, "cycle_id": event.cycle_id}

    adapters.register_b05_wake_handler("b05_consultation_timer", _b05_cycle_handler)

    def _start_consultation_step(ctx: DurableExecutionContext) -> StepOutcome:
        return StepOutcome(
            outcome_kind="WAIT",
            next_cursor="b05-consultation-waiting",
            wait_kind="TIMER",
            resume_event_kind="consultation.timer_expired",
            wake_at=ctx.store.now() + timedelta(days=7),
            cycle_id="b05-cycle-42",
        )

    runner = DurableWorkflowRunner(
        store,
        adapters=adapters,
        local_handlers={"rev-b05-v1": _start_consultation_step},
    )

    adapters.enqueue(
        case_id="case-b05-1",
        pinned_graph_revision="rev-b05-v1",
        idempotency_key="idem-b05-start",
        department_code="RDS",
    )
    job = store.claim_next_job("worker-b05-start", lease_seconds=60)
    assert job is not None
    assert runner.process_claimed_job(job, worker_id="worker-b05-start") == "waiting"

    # Lease must be released cleanly while waiting; worker is completely idle
    thread = store.get_thread("case-b05-1")
    assert thread is not None and thread.status == "WAITING"
    assert thread.active_lease_owner is None
    assert store.claim_next_job("worker-idle-check") is None

    # Advance 3 days -> still waiting
    clock.advance(days=3)
    assert adapters.poll_due_timers() == []

    # Advance past 7 days -> timer fires and queues v4_scheduled_wake
    clock.advance(days=4, seconds=5)
    woken_waits = adapters.poll_due_timers()
    assert len(woken_waits) == 1
    assert woken_waits[0].status == "WOKEN_BY_TIMER"

    wake_job = store.claim_next_job("worker-timer-wake", lease_seconds=60)
    assert wake_job is not None
    assert wake_job.job_type == "v4_scheduled_wake"

    # Run isolated B05 wake through ConsultationWakeDispatch with zero AI calls
    dispatch = adapters.dispatch_consultation_wake(wake_job)
    store.complete_job(wake_job, next_cursor="b05-timer-woken")

    assert ai_provider_calls == 0
    assert dispatch.ai_provider_calls == 0
    assert len(b05_received_events) == 1
    assert b05_received_events[0].kind == "consultation.timer_expired"
    assert b05_received_events[0].cycle_id == "b05-cycle-42"


def test_pinned_graph_revision_and_authority_epoch_checks() -> None:
    """Jobs resume pinned graph revision and fail closed if authority changes mid-flight."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store = InMemoryV4RuntimeStore(clock=clock)
    executed_revisions: list[str] = []

    register_v4_worker_handler(
        "graph-v4.0",
        lambda _ctx: executed_revisions.append("graph-v4.0") or StepOutcome(next_cursor="v40"),
    )
    register_v4_worker_handler(
        "graph-v4.1",
        lambda _ctx: executed_revisions.append("graph-v4.1") or StepOutcome(next_cursor="v41"),
    )

    store.ensure_thread(
        case_id="case-pin-1",
        pinned_graph_revision="graph-v4.0",
        department_code="ELC",
    )
    store.enqueue_job(
        case_id="case-pin-1",
        job_type="v4_durable_workflow_step",
        idempotency_key="idem-pin-1",
        pinned_graph_revision="graph-v4.0",
        department_code="ELC",
        max_attempts=2,
    )
    runner = DurableWorkflowRunner(store)
    j1 = store.claim_next_job("w-pin")
    assert j1 is not None
    assert runner.process_claimed_job(j1, worker_id="w-pin") == "completed"
    assert executed_revisions == ["graph-v4.0"]

    # Now authority shifts out from under a pending job -> runner fails closed to DEAD_LETTER
    store.update_authority_state("case-pin-1", authority_version=2, department_code="WTR")
    j2, _ = store.enqueue_job(
        case_id="case-pin-1",
        job_type="v4_durable_workflow_step",
        idempotency_key="idem-pin-2",
        pinned_graph_revision="graph-v4.0",
        department_code="ELC",
        max_attempts=2,
    )
    auth_runner = DurableWorkflowRunner(
        store,
        authority_resolver=lambda j: AuthorityCheckContext(
            expected_epoch=j.workflow_epoch,
            required_authority_version=1,
            allowed_department_codes=("ELC",),
        ),
    )
    claimed_j2 = store.claim_next_job("w-auth")
    assert claimed_j2 is not None and claimed_j2.job_id == j2.job_id
    assert auth_runner.process_claimed_job(claimed_j2, worker_id="w-auth") == "dead_letter"


def test_uncertain_provider_receipt_dead_letter_and_operator_recovery() -> None:
    """Uncertain receipts are preserved across bounded retries, DEAD_LETTER, and recovery."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store = InMemoryV4RuntimeStore(clock=clock)
    adapters = C1RuntimeAdapters(store)

    provider_calls = 0

    def _uncertain_step(ctx: DurableExecutionContext) -> StepOutcome:
        nonlocal provider_calls

        def _invoke() -> dict[str, Any]:
            nonlocal provider_calls
            provider_calls += 1
            raise UncertainReceiptError(
                "HTTP 504 gateway timeout after upstream submit",
                receipt={"upstream_ref": "gw-tx-771", "uncertain": True},
                retryable=True,
            )

        ctx.execute_idempotent_action(
            stable_action_key="act:uncertain:771",
            action_kind="send_contractor_notice",
            event_type="v4.notice.sent",
            correlation_id="corr-771",
            effect_fn=_invoke,
        )
        return StepOutcome(outcome_kind="COMPLETED")

    runner = DurableWorkflowRunner(
        store,
        adapters=adapters,
        local_handlers={"rev-uncertain-v1": _uncertain_step},
        base_backoff_seconds=0.01,
    )
    job, _ = adapters.enqueue(
        case_id="case-uncertain-1",
        pinned_graph_revision="rev-uncertain-v1",
        idempotency_key="idem-uncertain-1",
        max_attempts=2,
    )

    # Attempt 1 preserves uncertain receipt; Attempt 2 hits retry bound -> DEAD_LETTER
    # without blind re-dispatch.
    c1 = store.claim_next_job("w-u1")
    assert c1 is not None and runner.process_claimed_job(c1, worker_id="w-u1") == "failed"
    clock.advance(seconds=2)
    c2 = store.claim_next_job("w-u2")
    assert c2 is not None and runner.process_claimed_job(c2, worker_id="w-u2") == "dead_letter"

    assert provider_calls == 1
    intent = store.get_intent("act:uncertain:771")
    assert intent is not None and intent.intent_status == "DISPATCHED_UNCERTAIN"
    assert intent.provider_receipt == {"upstream_ref": "gw-tx-771", "uncertain": True}

    # Operator confirms upstream receipt succeeded -> reconcile + recover job cleanly
    reconciled, outbox = adapters.reconcile_checkpoint(
        stable_action_key="act:uncertain:771",
        checkpoint_cursor="notice-confirmed",
        event_type="v4.notice.sent",
        correlation_id="corr-771",
        safe_payload={"confirmed_via": "operator_audit"},
    )
    assert reconciled.intent_status == "COMMITTED"
    assert outbox is not None
    recovered_job = adapters.recover_dead_letter(
        job.job_id, actor_id="ops-admin-1", bump_epoch=True
    )
    assert recovered_job.status == "PENDING"
    assert recovered_job.workflow_epoch == 2


def test_cancellation_and_canonical_lock_ordering_enforcement() -> None:
    """Operator cancel clears queued jobs/waits, and lock manager blocks out-of-order nesting."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    store = InMemoryV4RuntimeStore(clock=clock)
    adapters = C1RuntimeAdapters(store)

    adapters.schedule(
        case_id="case-cancel-1",
        wake_at=clock.now() + timedelta(days=2),
        pinned_graph_revision="rev-cancel-v1",
    )
    adapters.enqueue(
        case_id="case-cancel-1",
        pinned_graph_revision="rev-cancel-v1",
        idempotency_key="idem-cancel-1",
    )
    cancelled_count = adapters.cancel(case_id="case-cancel-1", actor_id="ops-1", reason="duplicate")
    assert cancelled_count == 1
    assert store.get_thread("case-cancel-1").status == "CANCELLED"  # type: ignore[union-attr]
    assert store.claim_next_job("w-cancel-check") is None

    locks = CanonicalLockManager()
    with locks.acquire(case_id="case-1"):
        with locks.acquire(incident_id="inc-1"):
            with locks.acquire(task_id="task-1"):
                with locks.acquire(outbox_key="ob-1"):
                    pass
    with pytest.raises(LockOrderingViolationError):
        with locks.acquire(incident_id="inc-1"):
            with locks.acquire(case_id="case-1"):
                pass


def test_workflow_worker_integration_for_v4_jobs_and_timer_sweep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PostgresWorkflowWorker dispatches V4_RUNTIME_JOB_TYPES and sweeps due v4 timers."""
    assert {"v4_durable_workflow_step", "v4_scheduled_wake"} <= V4_RUNTIME_JOB_TYPES

    dispatched: list[tuple[uuid.UUID, str]] = []
    swept_calls = 0

    class _DummyConn:
        def execute(self, _sql: str, _params: Any = None):
            return self

        def fetchone(self):
            return ("LEASED", "w-pg-test", 1, "RUNNING")

    monkeypatch.setattr(
        "app.jobs.workflow_worker.open_backend_service_transaction",
        lambda *_args, **_kwargs: contextlib.nullcontext(_DummyConn()),
    )

    class _FakePostgresStore:
        def __init__(self, _settings: Any) -> None:
            pass

        def poll_due_timers(self) -> int:
            nonlocal swept_calls
            swept_calls += 1
            return 2

    monkeypatch.setattr(
        "app.features.v4_runtime.store.PostgresV4RuntimeStore",
        _FakePostgresStore,
    )

    settings = Settings(database_url="postgresql://user:pass@localhost:5432/loksuno")
    worker = PostgresWorkflowWorker(
        settings,
        worker_id="w-pg-test",
        v4_job_runner=lambda job: dispatched.append((job.id, job.job_type)),
    )
    job = ClaimedWorkflowJob(
        id=uuid.uuid4(),
        job_type="v4_scheduled_wake",
        grievance_id=None,
        workflow_run_id=None,
        idempotency_key="v4:timer-wake:test",
        attempt_count=1,
        lease_owner="w-pg-test",
        lease_until=datetime.now(UTC) + timedelta(seconds=60),
    )

    assert worker.run_v4_due_timer_sweep() == 2
    assert swept_calls == 1
    assert worker.process_job(job) == "completed"
    assert dispatched == [(job.id, "v4_scheduled_wake")]
