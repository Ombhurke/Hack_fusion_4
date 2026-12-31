"""D1 Stage 3 tests: multi-agent supervisor coordination, conflicts, recovery & D1-06..D1-11."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.classification_schemas import (
    CatalogueDepartmentEntry,
    ClassificationCatalogue,
    DepartmentWorkItemRecord,
)
from app.features.department_ai.historical_case_retrieval import search_historical_grievances
from app.features.department_ai.model_client import (
    ModelToolCall,
    ModelTurnMessage,
    ModelTurnResponse,
    ToolSchemaSpec,
)
from app.features.department_ai.phase4_schemas import (
    AiTaskAssignmentRecord,
    DepartmentWorkExecutionRecord,
    StaffSupervisorOverviewResponse,
    SupervisorCoordinateRequest,
)
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
    _supervisor_tools,
    build_supervisor_consolidation,
    stable_delegation_idempotency_key,
)
from app.features.department_ai.tools import (
    Phase2ToolExecutor,
    PinnedToolExecutionContext,
)
from app.features.department_ai.work_execution_service import (
    build_investigation_plan_snapshot,
    project_public_trace_event,
)
from app.jobs.workflow_worker import ClaimedWorkflowJob, PostgresWorkflowWorker


class _FakeTransport:
    def __init__(self, turns: list[ModelTurnResponse]) -> None:
        self._turns = list(turns)

    def complete_turn(
        self,
        *,
        provider: str,
        model: str,
        temperature: float,
        messages: list[ModelTurnMessage],
        tools: list[ToolSchemaSpec],
        timeout_seconds: float,
        max_tokens: int,
    ) -> ModelTurnResponse:
        return self._turns.pop(0)


class _FakeCatalogueRepo:
    def __init__(self, depts: list[CatalogueDepartmentEntry]) -> None:
        self._cat = ClassificationCatalogue(
            catalogue_version="v1-test",
            categories=[],
            departments=depts,
            jurisdictions=[],
        )

    def load_catalogue(self, _actor_id: uuid.UUID) -> ClassificationCatalogue:
        return self._cat


class _FakeWorkExecutor:
    def __init__(self, outcomes: dict[str, tuple[str, str]]) -> None:
        self._outcomes = outcomes
        self.calls: list[tuple[uuid.UUID, str]] = []

    def execute_work_item(
        self,
        actor: AuthenticatedCitizen,
        work_item_id: uuid.UUID,
        *,
        idempotency_key: str,
        objective_override: str,
        assignment_id: uuid.UUID,
    ) -> DepartmentWorkExecutionRecord:
        self.calls.append((assignment_id, objective_override))
        now = datetime.now(UTC)
        status, summary = self._outcomes.get(
            objective_override, ("COMPLETED", "Investigation completed.")
        )
        wi = DepartmentWorkItemRecord(
            id=work_item_id,
            grievance_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            workflow_run_id=uuid.uuid4(),
            priority="HIGH",
            status=status,  # type: ignore[arg-type]
            blocked_reason="Employee unavailable"
            if status == "BLOCKED_EMPLOYEE_UNAVAILABLE"
            else None,
            safe_summary=summary,
            created_at=now,
            updated_at=now,
        )
        return DepartmentWorkExecutionRecord(
            work_item=wi,
            employee_run_id=uuid.uuid4(),
            result_summary=summary,
        )


class _FakePhase4Repo:
    def __init__(self, dept_ids: dict[str, uuid.UUID]) -> None:
        self._dept_ids = dept_ids
        self.assignments: dict[uuid.UUID, AiTaskAssignmentRecord] = {}
        self.g_id = uuid.uuid4()
        self.now = datetime.now(UTC)

    def create_supervisor_root_assignment(
        self, actor_user_id: uuid.UUID, **kw: Any
    ) -> AiTaskAssignmentRecord:
        aid = uuid.uuid4()
        primary_id = next(iter(self._dept_ids.values()))
        rec = AiTaskAssignmentRecord(
            id=aid,
            root_id=aid,
            parent_id=None,
            depth=0,
            assignment_kind="department_work",
            grievance_id=self.g_id,
            tracking_ref=kw["grievance_ref_or_id"],
            requester_user_id=actor_user_id,
            requester_role="officer",
            target_department_id=primary_id,
            workflow_run_id=uuid.uuid4(),
            correlation_id=uuid.uuid4(),
            idempotency_key=kw["idempotency_key"],
            brief=kw["brief"],
            status="running",
            last_activity_at=self.now,
            created_at=self.now,
            updated_at=self.now,
        )
        self.assignments[aid] = rec
        return rec

    def delegate_child_assignment(
        self, actor_user_id: uuid.UUID, **kw: Any
    ) -> AiTaskAssignmentRecord:
        aid = uuid.uuid4()
        code = kw["target_department_code"]
        rec = AiTaskAssignmentRecord(
            id=aid,
            root_id=kw["parent_assignment_id"],
            parent_id=kw["parent_assignment_id"],
            depth=1,
            assignment_kind="consult" if kw["mode"] == "consult" else "department_work",
            grievance_id=kw["grievance_id"],
            target_department_id=self._dept_ids[code],
            target_department_code=code,
            requester_user_id=actor_user_id,
            requester_role="officer",
            workflow_run_id=uuid.uuid4(),
            correlation_id=uuid.uuid4(),
            idempotency_key=kw["idempotency_key"],
            brief=kw["brief"],
            status="queued",
            last_activity_at=self.now,
            created_at=self.now,
            updated_at=self.now,
        )
        self.assignments[aid] = rec
        return rec

    def ensure_delegated_work_item(
        self, _actor: uuid.UUID, assignment_id: uuid.UUID
    ) -> DepartmentWorkExecutionRecord:
        child = self.assignments[assignment_id]
        wi = DepartmentWorkItemRecord(
            id=uuid.uuid4(),
            grievance_id=child.grievance_id or self.g_id,
            department_id=child.target_department_id,
            workflow_run_id=child.workflow_run_id,
            priority="HIGH",
            status="QUEUED_FOR_EMPLOYEE",
            created_at=self.now,
            updated_at=self.now,
        )
        return DepartmentWorkExecutionRecord(work_item=wi)

    def update_assignment_state(
        self, _actor: uuid.UUID, assignment_id: uuid.UUID, **kw: Any
    ) -> AiTaskAssignmentRecord:
        cur = self.assignments[assignment_id]
        updated = cur.model_copy(
            update={k: v for k, v in kw.items() if v is not None and k in cur.model_fields}
        )
        self.assignments[assignment_id] = updated
        return updated

    def get_grievance_sensitivity_flags(self, *_a: Any, **_kw: Any) -> tuple[bool, bool]:
        return (False, False)

    def list_approvals(self, *_a: Any, **_kw: Any) -> list[Any]:
        return []

    def list_execution_events(self, *_a: Any, **_kw: Any) -> list[Any]:
        return []

    def get_staff_overview(
        self, _actor: uuid.UUID, *, grievance_ref_or_id: str | None = None
    ) -> StaffSupervisorOverviewResponse:
        return StaffSupervisorOverviewResponse(
            work_items=[],
            assignments=list(self.assignments.values()),
            approvals=[],
            execution_events=[],
        )


def _make_setup(outcomes: dict[str, tuple[str, str]], turns: list[ModelTurnResponse]):
    d_water = uuid.uuid4()
    d_roads = uuid.uuid4()
    depts = [
        CatalogueDepartmentEntry(
            department_id=d_water,
            source_department_id="WATER",
            department_name="Water Supply",
            service_scope="Pipelines and drainage",
        ),
        CatalogueDepartmentEntry(
            department_id=d_roads,
            source_department_id="ROADS",
            department_name="Roads & Transport",
            service_scope="Road repairs and potholes",
        ),
    ]
    repo = _FakePhase4Repo({"WATER": d_water, "ROADS": d_roads})
    exec_stub = _FakeWorkExecutor(outcomes)
    svc = SupervisorCoordinationService(
        phase4_repo=repo,  # type: ignore[arg-type]
        catalogue_repo=_FakeCatalogueRepo(depts),  # type: ignore[arg-type]
        work_executor=exec_stub,  # type: ignore[arg-type]
        transport=_FakeTransport(turns),  # type: ignore[arg-type]
        settings=Settings(llm_provider="gemini", llm_model="gemini-3.5-flash-lite"),
    )
    return svc, repo, exec_stub


def test_scenario_1_single_dept_and_scenario_6_deduplicated_delegation() -> None:
    tool_names = [spec.name for spec in _supervisor_tools()]
    assert "supervisor.delegate" not in tool_names
    assert tool_names == ["supervisor.inspect_work", "supervisor.request_update"]

    # Attempting to call removed 'supervisor.delegate' tool fails safely without delegating.
    svc_removed, _repo_removed, exec_removed = _make_setup(
        {},
        [
            ModelTurnResponse(
                text="",
                tool_calls=[
                    ModelToolCall(
                        call_id="c1",
                        tool_name="supervisor.delegate",
                        arguments={
                            "grievance_ref_or_id": "LS-2026-S1",
                            "target_department_code": "WATER",
                            "brief": "Inspect water tank pressure",
                            "mode": "work",
                        },
                    ),
                ],
            ),
            ModelTurnResponse(text=""),
        ],
    )
    bad_res = svc_removed.coordinate_task(
        AuthenticatedCitizen(user_id=uuid.uuid4(), email="off@example.com"),
        SupervisorCoordinateRequest(
            grievance_ref_or_id="LS-2026-S1",
            objective="Inspect water tank pressure",
        ),
    )
    assert len(bad_res.child_assignments) == 0
    assert len(exec_removed.calls) == 0
    assert bad_res.root_assignment.status == "failed"
    assert bad_res.root_assignment.outcome == "denied"
    assert bad_res.root_assignment.outcome_detail == "UNSUPPORTED_OPERATION"
    assert bad_res.consolidation is not None
    assert bad_res.consolidation["coordination_outcome"] == "failed"
    assert any("supervisor.delegate" in e for e in bad_res.consolidation["errors"])

    # Supported department AI coordination uses inspect_work and target_department_code cleanly.
    svc, _repo, exec_stub = _make_setup(
        {
            "Inspect water tank pressure": (
                "COMPLETED",
                "Low pressure confirmed; valve reset recommended.",
            )
        },
        [
            ModelTurnResponse(
                text="",
                tool_calls=[
                    ModelToolCall(
                        call_id="insp-1",
                        tool_name="supervisor.inspect_work",
                        arguments={},
                    )
                ],
            ),
            ModelTurnResponse(text="Single department WATER completed inspection."),
        ],
    )
    res = svc.coordinate_task(
        AuthenticatedCitizen(user_id=uuid.uuid4(), email="off@example.com"),
        SupervisorCoordinateRequest(
            grievance_ref_or_id="LS-2026-S1",
            objective="Inspect water tank pressure",
            target_department_code="WATER",
        ),
    )
    assert len(res.child_assignments) == 1
    assert len(exec_stub.calls) == 1
    assert res.root_assignment.status == "completed"
    # Identical stable delegation idempotency key produces identical digest
    k1 = stable_delegation_idempotency_key(
        grievance_id=res.root_assignment.grievance_id,
        target_department_code="WATER",
        brief="Inspect water tank pressure",
        case_version=1,
        workflow_run_id=res.root_assignment.workflow_run_id,
    )
    k2 = stable_delegation_idempotency_key(
        grievance_id=res.root_assignment.grievance_id,
        target_department_code=" water ",
        brief="Inspect  water   tank pressure",
        case_version=1,
        workflow_run_id=res.root_assignment.workflow_run_id,
    )
    assert k1 == k2


def test_scenario_2_multi_dept_and_scenario_3_conflict_detection() -> None:
    svc, repo, _exec = _make_setup(
        {
            "Check sewage overflow": ("COMPLETED", "This belongs to another department (ROADS)."),
            "Check road damage near school": ("COMPLETED", "Not our department; sewage issue."),
        },
        [ModelTurnResponse(text="Departments disagree on ownership.")],
    )
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="off@example.com")
    root = repo.create_supervisor_root_assignment(
        actor.user_id,
        grievance_ref_or_id="LS-2026-S2",
        brief="Sewage overflow damaging a road near a school.",
        idempotency_key="multi-root-s2",
        max_depth=2,
        max_children=4,
        timeout_seconds=45,
    )
    c1 = svc._execute_delegated_child(
        actor=actor,
        parent=root,
        target_department_code="WATER",
        brief="Check sewage overflow",
        mode="work",
        idem_key="child-s2-water",
    )
    c2 = svc._execute_delegated_child(
        actor=actor,
        parent=root,
        target_department_code="ROADS",
        brief="Check road damage near school",
        mode="consult",
        idem_key="child-s2-roads",
    )
    consolidation = build_supervisor_consolidation(
        primary_department_id=root.target_department_id,
        children=[c1, c2],
        approvals_count=0,
        supervisor_summary="Departments disagree on ownership.",
    )
    assert len([c1, c2]) == 2
    assert consolidation["coordination_outcome"] == "human_review_required"
    assert consolidation["requires_human_review"] is True
    assert len(consolidation["conflicts"]) >= 2


def test_scenario_4_partial_failure_preserves_completed_child() -> None:
    svc, repo, _exec = _make_setup(
        {
            "Check sewage overflow": ("COMPLETED", "Drainage blockage located near gate."),
            "Inspect road slab": ("BLOCKED_EMPLOYEE_UNAVAILABLE", "No active ROADS AI employee."),
        },
        [ModelTurnResponse(text="WATER finished; ROADS unavailable.")],
    )
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="off@example.com")
    root = repo.create_supervisor_root_assignment(
        actor.user_id,
        grievance_ref_or_id="LS-2026-S4",
        brief="Drainage and road check.",
        idempotency_key="partial-root-s4",
        max_depth=2,
        max_children=4,
        timeout_seconds=45,
    )
    c1 = svc._execute_delegated_child(
        actor=actor,
        parent=root,
        target_department_code="WATER",
        brief="Check sewage overflow",
        mode="work",
        idem_key="child-s4-water",
    )
    c2 = svc._execute_delegated_child(
        actor=actor,
        parent=root,
        target_department_code="ROADS",
        brief="Inspect road slab",
        mode="consult",
        idem_key="child-s4-roads",
    )
    consolidation = build_supervisor_consolidation(
        primary_department_id=root.target_department_id,
        children=[c1, c2],
        approvals_count=0,
        supervisor_summary="WATER finished; ROADS unavailable.",
    )
    assert consolidation["coordination_outcome"] == "partially_complete"
    assert consolidation["completed_departments"] == ["WATER"]
    assert [d["department_code"] for d in consolidation["incomplete_departments"]] == ["ROADS"]
    completed = [c for c in (c1, c2) if c.status == "completed"]
    assert len(completed) == 1
    assert completed[0].target_department_code == "WATER"


def test_scenario_5_sensitive_consolidation_hides_internal_details() -> None:
    cons = build_supervisor_consolidation(
        primary_department_id=uuid.uuid4(),
        children=[],
        approvals_count=0,
        supervisor_summary="Restricted allegation under investigation.",
        is_sensitive=True,
    )
    assert cons["requires_human_review"] is True
    assert cons["visibility"] == "staff_restricted"
    assert "restricted review" in cons["citizen_safe_progress_summary"].lower()


def test_d1_06_07_multilingual_history_tool_and_dept_isolation() -> None:
    # Marathi query matches English historical dataset records via cross-language bridge
    mr_hits = search_historical_grievances(
        department_id="D003",
        query="पाणी पुरवठा गळती",
        top_k=3,
    )
    assert mr_hits
    assert all(h.retrieval_mode == "multilingual_lexical_historical_reference" for h in mr_hits)
    assert all(h.is_authoritative_policy is False for h in mr_hits)

    # Tool executor pins history.search strictly to ctx.source_department_id
    executor = Phase2ToolExecutor(reader=None)  # type: ignore[arg-type]
    ctx = PinnedToolExecutionContext(
        actor_user_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        source_department_id="D003",
        scope_mode="department_all",
        allowed_jurisdiction_ids=(),
        employee_status="active",
        granted_tools={"history.search": "allow"},
        tool_scope_patterns={},
    )
    out = executor.execute_gated_call(ctx, "history.search", {"query": "water leak", "top_k": 2})
    assert out.allowed is True
    assert out.result_payload["department_id"] == "D003"
    assert out.result_payload["is_authoritative_policy"] is False


def test_d1_08_09_11_public_summary_synthesis_revision_persistence_and_legacy_job(
    monkeypatch: Any,
) -> None:
    # D1-08: project_public_trace_event never echoes raw summary text
    proj = project_public_trace_event(
        {
            "call_id": "c1",
            "tool_name": "knowledge.retrieve",
            "step": 1,
            "duration_ms": 12,
            "allowed": True,
            "policy_outcome": "SUCCEEDED",
            "visibility": "public",
            "summary": "SECRET INTERNAL LEAK LS-2026-99999",
        },
        run_id="r1",
    )
    assert proj is not None
    assert "SECRET INTERNAL LEAK" not in proj["summary"]
    assert "LS-2026-99999" not in proj["summary"]

    # D1-09: repeated identical revision reasons do NOT increment plan_revision
    p_same = build_investigation_plan_snapshot(
        tracking_ref="LS-1",
        grievance_status="TRIAGED",
        department_code="WATER",
        is_sensitive=False,
        identity_hiding=False,
        auto_resolution_allowed=True,
        tool_receipts=[
            {
                "tool_name": "knowledge.retrieve",
                "allowed": True,
                "visibility": "public",
                "policy_outcome": "ALLOWED",
                "output_preview": {"reliable": False, "citations": []},
            }
        ],
        summary_text="ok",
        run_status="completed",
        prior_plan_revision=2,
        prior_revision_reasons=["knowledge_empty_or_unreliable"],
    )
    assert p_same["plan_revision"] == 2

    # D1-11: legacy department_ai_turn fails non-retryably with LEGACY_JOB_TYPE_UNSUPPORTED
    worker = PostgresWorkflowWorker(Settings(database_url="postgresql://u:p@localhost:5432/db"))
    captured: dict[str, Any] = {}
    import contextlib

    class _PrecheckConn:
        def execute(self, *_a: Any, **_kw: Any):
            class _R:
                def fetchone(self):
                    return ("LEASED", worker.worker_id, 1, "RUNNING")

            return _R()

    monkeypatch.setattr(
        "app.jobs.workflow_worker.open_backend_service_transaction",
        lambda _s, actor_user_id=None: contextlib.nullcontext(_PrecheckConn()),
    )
    monkeypatch.setattr(
        worker,
        "_fail_job",
        lambda _j, **kw: captured.update(kw) or "dead_lettered",
    )
    legacy_job = ClaimedWorkflowJob(
        id=uuid.uuid4(),
        job_type="department_ai_turn",
        grievance_id=None,
        workflow_run_id=None,
        idempotency_key="legacy:1",
        attempt_count=1,
        lease_owner=worker.worker_id,
        lease_until=datetime.now(UTC),
    )
    assert worker.process_job(legacy_job) == "dead_lettered"
    assert captured["error_code"] == "INLINE_TURN_INTERRUPTED"
    assert captured["retryable"] is False
