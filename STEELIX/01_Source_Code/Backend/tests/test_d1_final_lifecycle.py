"""Behavioral lifecycle tests for Final D1: continuation retry/preview/concurrency &
worker run_once(max_jobs=1)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.features.department_ai.continuation_service import (
    ContinuationEvent,
    InvestigationContinuationService,
)
from app.jobs.workflow_worker import ClaimedWorkflowJob, PostgresWorkflowWorker


def test_continuation_preview_does_not_consume_event_id() -> None:
    svc = InvestigationContinuationService()
    ev = ContinuationEvent(
        event_id="evt-preview-1",
        grievance_id="G-1",
        trigger="citizen_clarification",
        previous_version=1,
        current_version=2,
    )
    decision, should_exec, status = svc.begin_event(ev, preview=True)
    assert decision.should_continue is True
    assert should_exec is False
    assert status == "validated"
    assert svc.get_record("evt-preview-1") is None

    # Subsequent real dispatch still proceeds cleanly.
    _, should_exec_real, status_real = svc.begin_event(ev, preview=False)
    assert should_exec_real is True
    assert status_real == "processing"


def test_continuation_blocks_concurrent_duplicate_and_allows_retry_after_failure() -> None:
    svc = InvestigationContinuationService()
    ev = ContinuationEvent(
        event_id="evt-retry-1",
        grievance_id="G-2",
        trigger="new_evidence",
        previous_version=1,
        current_version=2,
    )
    _, exec1, st1 = svc.begin_event(ev)
    assert exec1 is True and st1 == "processing"

    # Concurrent duplicate while processing MUST NOT execute again.
    _, exec_dup, st_dup = svc.begin_event(ev)
    assert exec_dup is False and st_dup == "processing"

    # Failure marks retryable_failure, allowing a legitimate retry.
    assert svc.mark_failed("evt-retry-1", "Transient provider error", retryable=True) == (
        "retryable_failure"
    )
    _, exec_retry, st_retry = svc.begin_event(ev)
    assert exec_retry is True and st_retry == "processing"

    # Once completed, duplicate calls remain idempotent.
    assert svc.mark_completed("evt-retry-1") == "completed"
    _, exec_after, st_after = svc.begin_event(ev)
    assert exec_after is False and st_after == "completed"
    assert svc.processed_count() == 1


def test_continuation_rejects_stale_version_event() -> None:
    svc = InvestigationContinuationService()
    stale = ContinuationEvent(
        event_id="evt-stale-1",
        grievance_id="G-3",
        trigger="department_response",
        previous_version=3,
        current_version=2,
    )
    with pytest.raises(ValueError, match="Stale"):
        svc.begin_event(stale)


def test_worker_run_once_respects_max_jobs_1_and_isolates_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    jobs = [
        ClaimedWorkflowJob(
            id=uuid4(),
            job_type="classify_and_route_grievance",
            grievance_id=uuid4(),
            workflow_run_id=uuid4(),
            idempotency_key=f"k-{i}",
            attempt_count=1,
            lease_owner="w-test",
            lease_until=now,
        )
        for i in range(3)
    ]
    claimed_idx = {"n": 0}
    processed: list[str] = []

    def _fake_claim() -> ClaimedWorkflowJob | None:
        if claimed_idx["n"] >= len(jobs):
            return None
        j = jobs[claimed_idx["n"]]
        claimed_idx["n"] += 1
        return j

    def _fake_process(job: ClaimedWorkflowJob) -> str:
        processed.append(str(job.id))
        if len(processed) == 1:
            raise RuntimeError("Simulated single-job error")
        return "completed"

    worker = PostgresWorkflowWorker(
        worker_id="w-test",
        min_job_interval_seconds=0.0,
        staged_cleanup_interval_seconds=0.0,
        proactive_interval_seconds=0.0,
    )
    monkeypatch.setattr(worker, "claim_next_job", _fake_claim)
    monkeypatch.setattr(worker, "process_job", _fake_process)

    # max_jobs=1 processes strictly one job and does NOT crash on its failure.
    count_one = worker.run_once(max_jobs=1)
    assert count_one == 1
    assert len(processed) == 1
    assert len(jobs) - claimed_idx["n"] == 2
