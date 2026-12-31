"""Offline continuation tests using isolated database and provider boundaries."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.features.department_ai.continuation_service import (
    get_continuation_service,
    record_domain_continuation,
)
from app.features.department_ai.model_client import ModelToolCall, ModelTurnResponse
from app.features.department_ai.work_execution_service import DepartmentWorkExecutionService
from app.jobs.workflow_worker import ClaimedWorkflowJob, PostgresWorkflowWorker
from tests.test_d1_stage2_autonomous_employee import (
    _IsolatedPhase4Repo,
    _ScriptedTransport,
    _StubToolExecutor,
)


def test_continuation_enqueues_durable_job_consumed_by_worker_then_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = get_continuation_service()
    queue: list[ClaimedWorkflowJob] = []
    repo = _IsolatedPhase4Repo()
    event_id = f"e2e-cont-{uuid4().hex[:8]}"
    gid = repo.g_id
    wf_run_id = uuid4()

    prior_id = uuid4()

    class QueueConnection:
        job_id = None

        def execute(self, sql, params):
            self.result = None
            if "SELECT id, status FROM app.workflow_jobs" in sql:
                if self.job_id:
                    self.result = (self.job_id, "PENDING")
            elif "FROM app.grievances g" in sql:
                assert "wi.department_id = g.department_id" in sql
                assert params[0] == str(gid)
                self.result = (
                    prior_id,
                    repo.dept_id,
                    repo.agent_id,
                    repo.rev_id,
                    None,
                    "HIGH",
                    "COMPLETED",
                )
            elif "INSERT INTO app.workflow_jobs" in sql:
                assert not self.job_id
                self.job_id = uuid4()
                self.key = params[1]
                self.result = (self.job_id,)
            elif "INSERT INTO app.workflow_runs" in sql:
                self.result = (wf_run_id,)
            elif "UPDATE app.workflow_jobs" in sql:
                assert params == (wf_run_id, self.job_id)
            elif "INSERT INTO app.department_ai_work_items" in sql:
                assert params[6:9] == (
                    wf_run_id,
                    self.job_id,
                    "Reassessment: grievance_version_change",
                )
                assert str(prior_id) in params[9]
                queue.append(
                    ClaimedWorkflowJob(
                        id=self.job_id,
                        job_type="execute_department_ai_work_item",
                        grievance_id=gid,
                        workflow_run_id=wf_run_id,
                        idempotency_key=self.key,
                        attempt_count=1,
                        lease_owner="w-e2e",
                        lease_until=datetime.now(UTC),
                    )
                )
            else:
                raise AssertionError(sql)
            return self

        def fetchone(self):
            return self.result

    database = QueueConnection()
    monkeypatch.setattr(
        "app.core.database.open_backend_service_transaction", lambda *_: nullcontext(database)
    )

    decision, should_exec, status = record_domain_continuation(
        event_id=event_id,
        grievance_id=str(gid),
        trigger="grievance_version_change",
        previous_version=2,
        current_version=3,
        execution_completed=False,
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

    claimed = queue[0]

    class Connection:
        completed = False

        def execute(self, sql, params):
            if "SELECT j.status" in sql:
                self.result = ("LEASED", "w-e2e", 1, "RUNNING")
            elif "SELECT wi.id" in sql:
                assert "ORDER BY wi.created_at" not in sql
                assert params[:3] == (claimed.id, wf_run_id, gid)
                self.result = (repo.wi_id, "QUEUED_FOR_EMPLOYEE", repo.actor_id, False)
            elif "SET status = 'COMPLETED'" in sql:
                assert repo.finished and repo.finished["status"] == "completed"
                self.completed = True
                self.result = (claimed.id,)
            else:
                raise AssertionError(sql)
            return self

        def fetchone(self):
            return self.result

    conn = Connection()
    tools = _StubToolExecutor()
    transport = _ScriptedTransport(
        [
            ModelTurnResponse(
                text="",
                tool_calls=[
                    ModelToolCall(
                        call_id="case",
                        tool_name="case.get",
                        arguments={"ref_or_id": "LS-2026-STG2"},
                    )
                ],
            ),
            ModelTurnResponse(text="New inspection requested."),
        ]
    )
    original = repo.claim_work_item_execution

    def claim(actor, item, **kwargs):
        assert item == repo.wi_id
        result = original(actor, item, **kwargs)
        result.work_item.work_item.safe_summary = "Reassessment: grievance_version_change"
        return result

    monkeypatch.setattr(repo, "claim_work_item_execution", claim)
    monkeypatch.setattr(
        "app.jobs.workflow_worker.open_backend_service_transaction", lambda *_: nullcontext(conn)
    )
    monkeypatch.setattr(
        "app.features.department_ai.work_execution_service.build_work_execution_service",
        lambda *_: DepartmentWorkExecutionService(
            repo=repo, transport=transport, tool_executor=tools
        ),
    )
    assert worker.run_once(max_jobs=1) == 1
    assert conn.completed
    assert [name for name, _ in tools.executed] == ["case.get"]
    assert len(transport.calls) == 2
    assert "Reassessment:" in transport.calls[0][-1].content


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


def test_read_only_reassessment_blocks_unexpected_write(monkeypatch):
    from app.core.auth import AuthenticatedCitizen

    repo = _IsolatedPhase4Repo()
    claim = repo.claim_work_item_execution()
    claim.work_item.work_item.safe_summary = "Reassessment: approval_rejected"
    monkeypatch.setattr(repo, "claim_work_item_execution", lambda *args, **kwargs: claim)
    tools = _StubToolExecutor()
    transport = _ScriptedTransport(
        [
            ModelTurnResponse(
                text="",
                tool_calls=[
                    ModelToolCall(
                        call_id="bad",
                        tool_name="status.propose",
                        arguments={"target_status": "IN_PROGRESS"},
                    )
                ],
            )
        ]
    )
    service = DepartmentWorkExecutionService(repo=repo, transport=transport, tool_executor=tools)
    service.execute_work_item(AuthenticatedCitizen(user_id=repo.actor_id, email=""), repo.wi_id)
    assert repo.finished["error_code"] == "REASSESSMENT_WRITE_DENIED"
    assert not tools.executed and not repo.approvals
