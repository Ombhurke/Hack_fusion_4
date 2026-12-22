"""Real E2E behavioural tests for WP1 durable continuation -> queue -> worker -> outcome."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.features.department_ai.continuation_service import (
    get_continuation_service,
    record_domain_continuation,
)
from app.jobs.workflow_worker import ClaimedWorkflowJob, PostgresWorkflowWorker


def test_continuation_enqueues_durable_job_consumed_by_worker_then_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = get_continuation_service()
    queue: list[ClaimedWorkflowJob] = []
    executed_work_runs: list[str] = []
    event_id = f"e2e-cont-{uuid4().hex[:8]}"
    gid = uuid4()
    wf_run_id = uuid4()

    def _enqueue(**kw: object) -> str:
        jid = uuid4()
        queue.append(
            ClaimedWorkflowJob(
                id=jid,
                job_type="execute_department_ai_work_item",
                grievance_id=gid,
                workflow_run_id=wf_run_id,
                idempotency_key=f"cont:{kw['event_id']}",
                attempt_count=1,
                lease_owner="w-e2e",
                lease_until=datetime.now(UTC),
            )
        )
        return str(jid)

    decision, should_exec, status = record_domain_continuation(
        event_id=event_id,
        grievance_id=str(gid),
        trigger="grievance_version_change",
        previous_version=2,
        current_version=3,
        execution_completed=False,
        enqueue_fn=_enqueue,
    )
    assert decision.should_continue is True
    assert should_exec is True
    assert status == "queued_for_reassessment"
    assert len(queue) == 1
    assert svc.get_record(event_id).job_id == str(queue[0].id)  # type: ignore[union-attr]

    # Duplicate delivery MUST NOT enqueue a second job.
    _, dup_exec, dup_status = record_domain_continuation(
        event_id=event_id,
        grievance_id=str(gid),
        trigger="grievance_version_change",
        previous_version=2,
        current_version=3,
        execution_completed=False,
        enqueue_fn=_enqueue,
    )
    assert dup_exec is False
    assert dup_status == "queued_for_reassessment"
    assert len(queue) == 1
    worker = PostgresWorkflowWorker(
        worker_id="w-e2e",
        min_job_interval_seconds=0.0,
        staged_cleanup_interval_seconds=0.0,
        proactive_interval_seconds=0.0,
    )
    monkeypatch.setattr(worker, "claim_next_job", lambda: queue.pop(0) if queue else None)

    def _run_job(job: ClaimedWorkflowJob) -> str:
        executed_work_runs.append(job.idempotency_key)
        svc.mark_completed(event_id)
        return "completed"

    monkeypatch.setattr(worker, "process_job", _run_job)
    assert worker.run_once(max_jobs=1) == 1
    assert executed_work_runs == [f"cont:{event_id}"]
    assert svc.get_record(event_id).status == "completed"  # type: ignore[union-attr]


def test_continuation_enqueue_failure_marks_retryable_not_queued() -> None:
    svc = get_continuation_service()
    event_id = f"e2e-fail-{uuid4().hex[:8]}"

    def _broken_enqueue(**_kw: object) -> str:
        raise RuntimeError("DB temporarily unreachable")

    _, _, status = record_domain_continuation(
        event_id=event_id,
        grievance_id=str(uuid4()),
        trigger="new_evidence",
        previous_version=1,
        current_version=2,
        enqueue_fn=_broken_enqueue,
    )
    assert status == "retryable_failure"
    assert svc.get_record(event_id).job_id is None  # type: ignore[union-attr]


def test_continuation_without_work_item_marks_waiting_not_queued() -> None:
    event_id = f"e2e-nowi-{uuid4().hex[:8]}"
    _, _, status = record_domain_continuation(
        event_id=event_id,
        grievance_id=str(uuid4()),
        trigger="citizen_clarification",
        previous_version=1,
        current_version=2,
        enqueue_fn=lambda **_kw: None,
    )
    assert status == "waiting_for_intervention"


def test_rejected_approval_replans_without_reproposing_rejected_action() -> None:
    enqueued: list[str] = []
    event_id = f"e2e-rej-{uuid4().hex[:8]}"
    decision, should_exec, status = record_domain_continuation(
        event_id=event_id,
        grievance_id=str(uuid4()),
        trigger="approval_rejected",
        previous_version=2,
        current_version=2,
        enqueue_fn=lambda **kw: enqueued.append(str(kw["event_id"])) or "job-replan-1",
    )
    assert decision.should_continue is True
    assert decision.wait_state == "waiting_for_officer"
    assert "without re-proposing" in decision.reason
    assert should_exec is True
    assert status == "queued_for_reassessment"
    assert enqueued == [event_id]
