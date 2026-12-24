"""Pass 1 behavioural integration tests (WP1, WP2, WP4, WP8) without bypassing auth."""

from __future__ import annotations

import contextlib
import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.classification_schemas import GrievanceTriageRunRecord
from app.features.department_ai.classification_service import should_escalate_to_supervisor
from app.features.department_ai.continuation_service import enqueue_continuation_job
from app.features.department_ai.phase4_repository import PostgresPhase4Repository
from app.features.department_ai.phase4_schemas import (
    AiTaskAssignmentRecord,
    SupervisorCoordinateRequest,
)
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
)
from app.jobs.workflow_worker import ClaimedWorkflowJob, PostgresWorkflowWorker


class _FakeCursorResult:
    def __init__(self, one: Any = None, many: list[Any] | None = None) -> None:
        self._one = one
        self._many = many if many is not None else []

    def fetchone(self) -> Any:
        return self._one

    def fetchall(self) -> list[Any]:
        return list(self._many)


class _RecordingConn:
    def __init__(self, results: list[_FakeCursorResult]) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def transaction(self) -> Any:
        return contextlib.nullcontext()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeCursorResult:
        self.calls.append((sql, params))
        return self.results.pop(0) if self.results else _FakeCursorResult()


def _make_triage(**overrides: object) -> GrievanceTriageRunRecord:
    now = datetime.now(UTC)
    base: dict[str, object] = {
        "id": uuid4(),
        "grievance_id": uuid4(),
        "tracking_ref": "LS-2026-P1",
        "grievance_title": "Pipeline burst damaging road near school",
        "grievance_status": "TRIAGED",
        "grievance_version": 3,
        "current_category_id": "C003",
        "current_department_id": uuid4(),
        "is_sensitive": False,
        "identity_hiding": False,
        "workflow_run_id": uuid4(),
        "correlation_id": uuid4(),
        "idempotency_key": f"cls:{uuid4().hex[:8]}",
        "classification_status": "VALIDATED",
        "prompt_version": "v1",
        "catalogue_version": "v1",
        "policy_version": "CATEGORY_MASTER_V1",
        "validation_outcome": "AMBIGUOUS",
        "rationale": "Water leak also damaged road surface.",
        "uncertainty_reasons": ["cross_department_impact"],
        "requires_human_review": True,
        "dispatch_status": "DISPATCHED_TO_EMPLOYEE",
        "human_review_status": "NONE",
        "created_at": now,
        "updated_at": now,
    }
    base.update(overrides)
    return GrievanceTriageRunRecord(**base)  # type: ignore[arg-type]


def _make_assignment_row(
    *,
    root_id: UUID,
    grievance_id: UUID,
    dept_id: UUID,
    wf_run_id: UUID,
    requester_user_id: UUID | None,
    requester_role: str,
    idem_key: str,
) -> tuple[Any, ...]:
    now = datetime.now(UTC)
    return (
        root_id,
        root_id,
        None,
        0,
        "supervisor_root",
        grievance_id,
        "LS-2026-P1",
        None,
        requester_user_id,
        requester_role,
        dept_id,
        dept_id,
        "D002",
        "Water Supply Department",
        None,
        None,
        None,
        None,
        wf_run_id,
        None,
        None,
        uuid4(),
        idem_key,
        "Evaluate cross-department ownership",
        {"origin": "system_workflow" if requester_user_id is None else "manual_staff"},
        "running",
        None,
        None,
        None,
        0,
        0,
        2,
        4,
        8,
        12,
        45,
        0,
        now,
        now,
        None,
        now,
        now,
    )


def test_wp1_manual_citizen_denied_while_system_workflow_creates_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = PostgresPhase4Repository(
        Settings(database_url="postgresql://user:pass@localhost:5432/loksuno")
    )
    citizen_id = uuid4()
    grievance_id = uuid4()
    dept_id = uuid4()
    wf_run_id = uuid4()

    # 1. Manual citizen path MUST be denied by _require_staff.
    manual_conn = _RecordingConn(
        [
            _FakeCursorResult(one=(False,)),  # is_platform_admin
            _FakeCursorResult(one=None),  # no active staff assignment
        ]
    )
    monkeypatch.setattr(
        "app.features.department_ai.phase4_repository.open_rls_transaction",
        lambda _u, _s: contextlib.nullcontext(manual_conn),
    )
    with pytest.raises(HTTPException) as exc_info:
        repo.create_supervisor_root_assignment(
            citizen_id,
            grievance_ref_or_id=str(grievance_id),
            brief="Manual citizen attempt",
            idempotency_key="sup:manual:citizen",
            max_depth=2,
            max_children=4,
            timeout_seconds=45,
            is_system_orchestrator=False,
        )
    assert exc_info.value.status_code == 403

    # 2. Trusted system path uses canonical DB role 'system' with requester_user_id=NULL
    #    and preserves origin='system_workflow' in allowed_scope metadata.
    root_row = _make_assignment_row(
        root_id=uuid4(),
        grievance_id=grievance_id,
        dept_id=dept_id,
        wf_run_id=wf_run_id,
        requester_user_id=None,
        requester_role="system",
        idem_key=f"auto-sup:{grievance_id}:v3",
    )
    svc_conn = _RecordingConn(
        [
            _FakeCursorResult(one=(grievance_id, dept_id, None, False, None, False, 3)),
            _FakeCursorResult(one=None),  # no existing assignment
            _FakeCursorResult(one=(wf_run_id,)),  # INSERT workflow_runs
            _FakeCursorResult(),  # INSERT ai_task_assignments
            _FakeCursorResult(one=root_row),  # SELECT back
        ]
    )
    monkeypatch.setattr(
        "app.features.department_ai.phase4_repository.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(svc_conn),
    )
    created = repo.create_supervisor_root_assignment(
        citizen_id,
        grievance_ref_or_id=str(grievance_id),
        brief="System coordination brief",
        idempotency_key=f"auto-sup:{grievance_id}:v3",
        max_depth=2,
        max_children=4,
        timeout_seconds=45,
        is_system_orchestrator=True,
    )
    assert isinstance(created, AiTaskAssignmentRecord)
    assert created.requester_role == "system"
    assert created.requester_user_id is None
    assert created.allowed_scope.get("origin") == "system_workflow"
    insert_call = next(
        p for sql, p in svc_conn.calls if "INSERT INTO app.ai_task_assignments" in sql
    )
    assert insert_call[3] is None  # requester_user_id stored as NULL, never citizen or admin
    assert insert_call[4] == "system"


def test_wp1_worker_passes_system_flag_versioned_key_and_rich_context() -> None:
    worker = PostgresWorkflowWorker(settings=Settings())
    grievance_id = uuid4()
    job = ClaimedWorkflowJob(
        id=uuid4(),
        job_type="classify_and_route_grievance",
        grievance_id=grievance_id,
        workflow_run_id=uuid4(),
        idempotency_key=f"cls:{grievance_id}",
        attempt_count=1,
        lease_owner="worker-1",
        lease_until=None,
    )
    triage = _make_triage(grievance_id=grievance_id, grievance_version=3)
    actor = AuthenticatedCitizen(user_id=uuid4(), email="")
    mock_sup = MagicMock(spec=SupervisorCoordinationService)
    mock_sup.coordinate_task.return_value = MagicMock(
        root_assignment=MagicMock(status="completed", id=uuid4(), outcome="done")
    )
    with patch(
        "app.features.department_ai.supervisor_coordination_service."
        "build_supervisor_coordination_service",
        return_value=mock_sup,
    ):
        worker._maybe_trigger_supervisor_coordination(actor, job, triage)

    mock_sup.coordinate_task.assert_called_once()
    call_args, call_kwargs = mock_sup.coordinate_task.call_args
    req: SupervisorCoordinateRequest = call_args[1]
    assert call_kwargs.get("is_system_orchestrator") is True
    assert req.idempotency_key == f"auto-sup:{grievance_id}:v3"
    assert "Pipeline burst damaging road near school" in req.objective
    assert "C003" in req.objective
    assert "AMBIGUOUS" in req.objective


def test_wp1_multilingual_escalation_signals() -> None:
    mr = _make_triage(
        validation_outcome="VALIDATED",
        rationale="एकापेक्षा जास्त विभाग जबाबदार आहेत.",
        uncertainty_reasons=[],
    )
    hi = _make_triage(
        validation_outcome="VALIDATED",
        rationale="संयुक्त जांच आवश्यक है क्योंकि एक से अधिक विभाग शामिल हैं।",
        uncertainty_reasons=[],
    )
    routine = _make_triage(
        validation_outcome="VALIDATED",
        rationale="Simple single streetlight repair.",
        uncertainty_reasons=[],
    )
    assert should_escalate_to_supervisor(mr) is True
    assert should_escalate_to_supervisor(hi) is True
    assert should_escalate_to_supervisor(routine) is False


def test_wp2_running_work_item_defers_continuation_and_pending_approval_audits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    g_id = str(uuid4())
    dept_id = str(uuid4())
    agent_id = str(uuid4())
    rev_id = str(uuid4())
    wi_id = str(uuid4())
    job_id = str(uuid4())
    run_id = str(uuid4())

    # Case A: RUNNING work item, no active approval -> defer 30s
    conn_run = _RecordingConn(
        [
            _FakeCursorResult(one=None),  # existing check
            _FakeCursorResult(
                one=(wi_id, dept_id, agent_id, rev_id, None, "HIGH", "RUNNING", False)
            ),
            _FakeCursorResult(one=(job_id,)),
            _FakeCursorResult(one=(run_id,)),
        ]
    )
    monkeypatch.setattr(
        "app.core.database.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(conn_run),
    )
    out = enqueue_continuation_job(
        event_id="new_evidence:ev1",
        grievance_id=g_id,
        trigger="new_evidence",
        settings=Settings(database_url="postgresql://user:pass@localhost:5432/loksuno"),
    )
    assert out is not None and out.id == job_id
    insert_job = next(p for sql, p in conn_run.calls if "INSERT INTO app.workflow_jobs" in sql)
    assert insert_job[2] == "30"

    # Case B: Pending approval with authenticated actor -> audit event emitted & defer 60s
    conn_appr = _RecordingConn(
        [
            _FakeCursorResult(one=None),
            _FakeCursorResult(
                one=(wi_id, dept_id, agent_id, rev_id, None, "HIGH", "WAITING_FOR_REVIEW", True)
            ),
            _FakeCursorResult(),  # append_audit_event (inside savepoint)
            _FakeCursorResult(one=(job_id,)),
            _FakeCursorResult(one=(run_id,)),
        ]
    )
    monkeypatch.setattr(
        "app.core.database.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(conn_appr),
    )
    enqueue_continuation_job(
        event_id="new_evidence:ev2",
        grievance_id=g_id,
        trigger="new_evidence",
        settings=Settings(database_url="postgresql://user:pass@localhost:5432/loksuno"),
        actor_user_id=uuid4(),
    )
    audit_sqls = [
        (sql, p)
        for sql, p in conn_appr.calls
        if "append_audit_event" in sql and "approval.evidence_updated_while_pending" in p
    ]
    assert len(audit_sqls) == 1
    insert_appr = next(p for sql, p in conn_appr.calls if "INSERT INTO app.workflow_jobs" in sql)
    assert insert_appr[2] == "60"

    # Case C: No eligible AI employee with actor -> observable human-review audit event
    conn_none = _RecordingConn(
        [
            _FakeCursorResult(one=None),
            _FakeCursorResult(one=None),
            _FakeCursorResult(),  # append_audit_event (inside savepoint)
            _FakeCursorResult(one=None),
        ]
    )
    monkeypatch.setattr(
        "app.core.database.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(conn_none),
    )
    res_none = enqueue_continuation_job(
        event_id="new_evidence:ev3",
        grievance_id=g_id,
        trigger="new_evidence",
        settings=Settings(database_url="postgresql://user:pass@localhost:5432/loksuno"),
        actor_user_id=uuid4(),
    )
    assert res_none is None
    assert any(
        "append_audit_event" in sql and "continuation.needs_human_review" in p
        for sql, p in conn_none.calls
    )

    # Case D: Unattributed system enqueue MUST skip append_audit_event (no 42501 abort)
    conn_no_actor = _RecordingConn(
        [
            _FakeCursorResult(one=None),
            _FakeCursorResult(one=None),
            _FakeCursorResult(one=None),
        ]
    )
    monkeypatch.setattr(
        "app.core.database.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(conn_no_actor),
    )
    assert (
        enqueue_continuation_job(
            event_id="new_evidence:ev4",
            grievance_id=g_id,
            trigger="new_evidence",
            settings=Settings(database_url="postgresql://user:pass@localhost:5432/loksuno"),
        )
        is None
    )
    assert not any("append_audit_event" in sql for sql, _ in conn_no_actor.calls)


def test_pass2_stale_evidence_invalidates_pending_approval_even_same_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta

    from app.features.department_ai.phase4_schemas import ApprovalDecisionRequest

    repo = PostgresPhase4Repository(
        Settings(database_url="postgresql://user:pass@localhost:5432/loksuno")
    )
    sup_id = uuid4()
    approval_id = uuid4()
    g_id = uuid4()
    now = datetime.now(UTC)
    conn = _RecordingConn(
        [
            _FakeCursorResult(one=(False,)),  # is_platform_admin
            _FakeCursorResult(one=("supervisor",)),  # active supervisor role
            _FakeCursorResult(
                one=("PENDING", now + timedelta(hours=1), 2, 2, g_id, now - timedelta(minutes=5))
            ),
            _FakeCursorResult(one=(True,)),  # new attachment arrived after ap.created_at
            _FakeCursorResult(),  # UPDATE status = 'FAILED'
        ]
    )
    monkeypatch.setattr(
        "app.features.department_ai.phase4_repository.open_rls_transaction",
        lambda _u, _s: contextlib.nullcontext(conn),
    )
    with pytest.raises(HTTPException) as exc:
        repo.decide_and_execute_approval(
            sup_id,
            approval_id,
            ApprovalDecisionRequest(decision="approve", decision_note="Approve action"),
        )
    assert exc.value.status_code == 409
    assert "new evidence" in str(exc.value.detail).lower()
    assert any("UPDATE app.ai_action_approvals" in sql and "FAILED" in sql for sql, _ in conn.calls)


def test_pass2_worker_targeted_claim_binds_grievance_and_job_uuids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = PostgresWorkflowWorker(
        settings=Settings(database_url="postgresql://user:pass@localhost:5432/loksuno")
    )
    g_id = uuid4()
    j_id = uuid4()
    conn = _RecordingConn([_FakeCursorResult(), _FakeCursorResult(one=None)])
    monkeypatch.setattr(
        "app.jobs.workflow_worker.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(conn),
    )
    assert worker.claim_next_job(target_grievance_id=g_id, target_job_id=j_id) is None
    assert "pg_advisory_xact_lock" in conn.calls[0][0]
    sql, params = conn.calls[1]
    assert "j.grievance_id = %s::uuid" in sql
    assert "j.id = %s::uuid" in sql
    assert str(g_id) in params
    assert str(j_id) in params


def test_wp8_four_dept_config_prep_validates_tools_and_preserves_scope() -> None:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "prepare_four_dept_configs.py"
    spec = importlib.util.spec_from_file_location("prepare_four_dept_configs", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    proposals = mod.build_four_dept_proposals(
        {
            "D002": {
                "employee_name": "Mr. Patrick Jr.",
                "scope_mode": "selected_jurisdictions",
                "revision_number": 1,
                "tool_names": ["case.get"],
                "active_sops": 0,
            }
        }
    )
    assert [p["department_code"] for p in proposals] == ["D001", "D002", "D005", "D007"]
    d002 = next(p for p in proposals if p["department_code"] == "D002")
    assert d002["preserved_scope_mode"] == "selected_jurisdictions"
    assert d002["dry_run"] is True
    assert all(
        g["requires_human_approval"] is True
        for g in d002["proposed_tool_grants"]
        if g["tool_name"] in {"status.propose", "assignment.propose", "copilot_draft_reply"}
    )
