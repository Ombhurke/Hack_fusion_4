"""D1 Stage 2 tests: dynamic tool choice, investigation plan, approvals, budgets & safety."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.features.department_ai.action_policy_and_execution import (
    ClaimedWorkItemExecution,
    evaluate_propose_action_policy,
)
from app.features.department_ai.checkpoint_store import _InProcessCheckpointStore
from app.features.department_ai.classification_schemas import DepartmentWorkItemRecord
from app.features.department_ai.model_client import (
    ModelRuntimeError,
    ModelToolCall,
    ModelTurnMessage,
    ModelTurnResponse,
    ToolSchemaSpec,
)
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    DepartmentWorkExecutionRecord,
)
from app.features.department_ai.tools import (
    PHASE2_READ_TOOLS,
    PinnedToolExecutionContext,
    ToolGateOutcome,
)
from app.features.department_ai.work_execution_service import (
    DepartmentWorkExecutionService,
    build_investigation_plan_snapshot,
    build_work_execution_system_prompt,
)


class _ScriptedTransport:
    def __init__(self, turns: list[ModelTurnResponse | BaseException]) -> None:
        self._turns = list(turns)
        self.calls: list[list[ModelTurnMessage]] = []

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
        self.calls.append(messages)
        nxt = self._turns.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt


class _StubToolExecutor:
    def __init__(self, responses: dict[str, ToolGateOutcome] | None = None) -> None:
        self._responses = responses or {}
        self.executed: list[tuple[str, dict[str, Any]]] = []

    def execute_gated_call(self, ctx: PinnedToolExecutionContext, tool_name: str, args: dict):
        self.executed.append((tool_name, args))
        if tool_name in self._responses:
            return self._responses[tool_name]
        return ToolGateOutcome(
            allowed=True,
            policy_outcome="ALLOWED",
            safe_summary=f"Executed {tool_name}",
            result_payload={"ok": True, "tool": tool_name},
        )


class _IsolatedPhase4Repo:
    def __init__(
        self,
        *,
        is_sensitive: bool = False,
        identity_hiding: bool = False,
        auto_resolution_allowed: bool = True,
        grievance_status: str = "ASSIGNED",
        max_steps: int = 6,
        max_tool_calls: int = 6,
        granted_tools: dict[str, str] | None = None,
    ) -> None:
        self.dept_id = uuid.uuid4()
        self.g_id = uuid.uuid4()
        self.wi_id = uuid.uuid4()
        self.run_id = uuid.uuid4()
        self.agent_id = uuid.uuid4()
        self.rev_id = uuid.uuid4()
        self.actor_id = uuid.uuid4()
        self.now = datetime.now(UTC)
        self.is_sensitive = is_sensitive
        self.identity_hiding = identity_hiding
        self.auto_resolution_allowed = auto_resolution_allowed
        self.grievance_status = grievance_status
        self.max_steps = max_steps
        self.max_tool_calls = max_tool_calls
        self.granted_tools = granted_tools or {
            "case.get": "allow",
            "knowledge.retrieve": "allow",
            "detect_related_incidents": "allow",
            "status.propose": "require_approval",
        }
        self.store = _InProcessCheckpointStore()
        self.approvals: list[AiActionApprovalRecord] = []
        self.finished: dict[str, Any] | None = None

    def claim_work_item_execution(self, *_a: Any, **_kw: Any) -> ClaimedWorkItemExecution:
        wi = DepartmentWorkItemRecord(
            id=self.wi_id,
            grievance_id=self.g_id,
            department_id=self.dept_id,
            department_agent_id=self.agent_id,
            pinned_revision_id=self.rev_id,
            workflow_run_id=uuid.uuid4(),
            priority="HIGH",
            status="RUNNING",
            created_at=self.now,
            updated_at=self.now,
        )
        rec = DepartmentWorkExecutionRecord(
            work_item=wi,
            tracking_ref="LS-2026-STG2",
            department_code="WATER",
        )
        ctx = PinnedToolExecutionContext(
            actor_user_id=self.actor_id,
            department_id=self.dept_id,
            source_department_id="WATER",
            scope_mode="department_all",
            allowed_jurisdiction_ids=(),
            employee_status="active",
            granted_tools=dict(self.granted_tools),
            tool_scope_patterns={},
        )
        return ClaimedWorkItemExecution(
            claimed=True,
            block_reason=None,
            work_item=rec,
            employee_run_id=self.run_id,
            department_agent_id=self.agent_id,
            published_revision_id=self.rev_id,
            published_revision_number=1,
            department_id=self.dept_id,
            source_department_id="WATER",
            grievance_id=self.g_id,
            grievance_status=self.grievance_status,
            grievance_version=1,
            workflow_run_id=wi.workflow_run_id,
            workflow_job_id=None,
            correlation_id=uuid.uuid4(),
            is_sensitive=self.is_sensitive,
            identity_hiding=self.identity_hiding,
            auto_resolution_allowed=self.auto_resolution_allowed,
            config_snapshot={
                "employee_name": "Water Supply Coordinator",
                "model_provider": "google_gemini",
                "model_name": "gemini-3.5-flash-lite",
                "temperature": 0.0,
                "operational_limits": {
                    "max_steps_per_run": self.max_steps,
                    "max_tool_calls_per_run": self.max_tool_calls,
                    "max_tokens_per_run": 4096,
                    "timeout_seconds": 30,
                },
            },
            tool_context=ctx,
            checkpoint_store=self.store,
        )

    def request_action_approval(self, _actor: Any, **kw: Any) -> AiActionApprovalRecord:
        appr = AiActionApprovalRecord(
            id=uuid.uuid4(),
            grievance_id=kw["grievance_id"],
            department_id=kw["department_id"],
            tool_name=kw["tool_name"],
            action_type=kw["action_type"],
            target_id=kw["target_id"],
            action_payload=kw["action_payload"],
            action_digest="sha256:stage2",
            expected_case_version=kw["expected_case_version"],
            rationale=kw["rationale"],
            status="PENDING",
            expires_at=self.now,
            execution_idempotency_key=kw["execution_idempotency_key"],
            created_at=self.now,
            updated_at=self.now,
        )
        self.approvals.append(appr)
        return appr

    def finish_work_item_execution(self, _actor: Any, **kw: Any) -> DepartmentWorkExecutionRecord:
        self.finished = kw
        wi = DepartmentWorkItemRecord(
            id=self.wi_id,
            grievance_id=self.g_id,
            department_id=self.dept_id,
            department_agent_id=self.agent_id,
            pinned_revision_id=self.rev_id,
            workflow_run_id=uuid.uuid4(),
            priority="HIGH",
            status=(
                "WAITING_FOR_REVIEW"
                if kw["status"] == "waiting_for_approval"
                else ("FAILED" if kw["status"] == "failed" else "COMPLETED")
            ),
            created_at=self.now,
            updated_at=self.now,
        )
        return DepartmentWorkExecutionRecord(
            work_item=wi,
            tracking_ref="LS-2026-STG2",
            result_summary=kw["result_summary"],
            tool_receipts=kw["tool_receipts"],
        )


def test_different_grievances_choose_different_tools_and_record_plan() -> None:
    repo_a = _IsolatedPhase4Repo()
    exec_a = _StubToolExecutor(
        {
            "knowledge.retrieve": ToolGateOutcome(
                allowed=True,
                policy_outcome="ALLOWED",
                safe_summary="Retrieved water SOP",
                result_payload={
                    "reliable": True,
                    "citations": [{"source_key": "water-sla", "title": "Water SLA"}],
                },
            )
        }
    )
    svc_a = DepartmentWorkExecutionService(
        repo=repo_a,  # type: ignore[arg-type]
        transport=_ScriptedTransport(  # type: ignore[arg-type]
            [
                ModelTurnResponse(
                    text="",
                    tool_calls=[
                        ModelToolCall(
                            call_id="c1",
                            tool_name="knowledge.retrieve",
                            arguments={"query": "water SLA"},
                        )
                    ],
                ),
                ModelTurnResponse(text="Water SLA requires inspection within 24 hours."),
            ]
        ),
        tool_executor=exec_a,  # type: ignore[arg-type]
    )
    svc_a.execute_work_item(AuthenticatedCitizen(user_id=repo_a.actor_id, email=""), repo_a.wi_id)
    assert [t for t, _ in exec_a.executed] == ["knowledge.retrieve"]
    assert repo_a.finished is not None
    plan_a = repo_a.finished["checkpoint_state"]["investigation_plan"]
    assert plan_a["supporting_references"] == ["water-sla"]
    assert plan_a["visibility"] == "public"

    repo_b = _IsolatedPhase4Repo()
    exec_b = _StubToolExecutor(
        {
            "detect_related_incidents": ToolGateOutcome(
                allowed=True,
                policy_outcome="ALLOWED",
                safe_summary="Found 1 related grievance",
                result_payload={
                    "candidates": [{"tracking_ref": "LS-2026-DUP01", "score": 0.88}],
                },
            )
        }
    )
    svc_b = DepartmentWorkExecutionService(
        repo=repo_b,  # type: ignore[arg-type]
        transport=_ScriptedTransport(  # type: ignore[arg-type]
            [
                ModelTurnResponse(
                    text="",
                    tool_calls=[
                        ModelToolCall(
                            call_id="c2",
                            tool_name="detect_related_incidents",
                            arguments={"ref_or_id": "LS-2026-STG2"},
                        )
                    ],
                ),
                ModelTurnResponse(text="Related incident LS-2026-DUP01 identified; do not merge."),
            ]
        ),
        tool_executor=exec_b,  # type: ignore[arg-type]
    )
    svc_b.execute_work_item(AuthenticatedCitizen(user_id=repo_b.actor_id, email=""), repo_b.wi_id)
    assert [t for t, _ in exec_b.executed] == ["detect_related_incidents"]
    assert repo_b.finished is not None
    plan_b = repo_b.finished["checkpoint_state"]["investigation_plan"]
    assert plan_b["related_incidents"] == ["LS-2026-DUP01"]


def test_empty_knowledge_records_evidence_limitation_honestly() -> None:
    plan = build_investigation_plan_snapshot(
        tracking_ref="LS-2026-EMPTY",
        grievance_status="TRIAGED",
        department_code="WATER",
        is_sensitive=False,
        identity_hiding=False,
        auto_resolution_allowed=True,
        tool_receipts=[
            {
                "tool_name": "knowledge.retrieve",
                "allowed": True,
                "policy_outcome": "ALLOWED",
                "output_preview": {
                    "reliable": False,
                    "notice": "No active indexed policy sources available.",
                    "citations": [],
                },
            }
        ],
        summary_text="No SOP found.",
        run_status="completed",
    )
    assert plan["supporting_references"] == []
    assert "No active indexed policy sources available." in plan["evidence_limitations"]


def test_provider_rate_limit_fails_honestly_without_mock_fallback() -> None:
    repo = _IsolatedPhase4Repo()
    svc = DepartmentWorkExecutionService(
        repo=repo,  # type: ignore[arg-type]
        transport=_ScriptedTransport(  # type: ignore[arg-type]
            [
                ModelRuntimeError(
                    "PROVIDER_UNAVAILABLE",
                    "Google Gemini rate limited (HTTP 429). Retry-After: 30s.",
                    status_code=503,
                    retryable=True,
                )
            ]
        ),
        tool_executor=_StubToolExecutor(),  # type: ignore[arg-type]
    )
    svc.execute_work_item(AuthenticatedCitizen(user_id=repo.actor_id, email=""), repo.wi_id)
    assert repo.finished is not None
    assert repo.finished["status"] == "failed"
    assert repo.finished["error_code"] == "PROVIDER_UNAVAILABLE"
    assert "429" in str(repo.finished["error_detail"])


def test_sensitive_grievance_denies_auto_close_and_marks_restricted_visibility() -> None:
    decision = evaluate_propose_action_policy(
        tool_name="status.propose",
        tool_grant_mode="require_approval",
        args={"ref_or_id": "LS-1", "to_status": "CLOSED", "rationale": "trying close"},
        grievance_status="RESOLVED",
        is_sensitive=True,
        identity_hiding=True,
        auto_resolution_allowed=False,
        escalation_policy={},
    )
    assert decision.permitted is False

    prompt = build_work_execution_system_prompt(
        employee_name="Water Coordinator",
        department_code="WATER",
        instructions="",
        permitted_tools=[],
        is_sensitive=True,
        identity_hiding=True,
        auto_resolution_allowed=False,
    )
    assert "RESTRICTED CASE" in prompt
    assert "Auto-resolution is disabled" in prompt


def test_approval_pause_retains_pending_tools_and_prevents_duplicate_execution() -> None:
    repo = _IsolatedPhase4Repo()
    executor = _StubToolExecutor()
    svc = DepartmentWorkExecutionService(
        repo=repo,  # type: ignore[arg-type]
        transport=_ScriptedTransport(  # type: ignore[arg-type]
            [
                ModelTurnResponse(
                    text="",
                    tool_calls=[
                        ModelToolCall(
                            call_id="read-1",
                            tool_name="case.get",
                            arguments={"ref_or_id": "LS-2026-STG2"},
                        ),
                        ModelToolCall(
                            call_id="prop-1",
                            tool_name="status.propose",
                            arguments={
                                "ref_or_id": "LS-2026-STG2",
                                "to_status": "IN_PROGRESS",
                                "rationale": "Dispatch field team",
                            },
                        ),
                        ModelToolCall(
                            call_id="after-1",
                            tool_name="knowledge.retrieve",
                            arguments={"query": "valve shutdown checklist"},
                        ),
                    ],
                )
            ]
        ),
        tool_executor=executor,  # type: ignore[arg-type]
    )
    svc.execute_work_item(AuthenticatedCitizen(user_id=repo.actor_id, email=""), repo.wi_id)
    assert repo.finished is not None
    assert repo.finished["status"] == "waiting_for_approval"
    assert len(repo.approvals) == 1
    cp = repo.finished["checkpoint_state"]
    assert cp["has_remaining_steps"] is True
    assert cp["remaining_tool_call_count"] == 1
    assert cp["pending_tool_calls"][0]["call_id"] == "after-1"
    assert cp["investigation_plan"]["required_approvals"][0]["tool_name"] == "status.propose"
    assert "case.get" in [t for t, _ in executor.executed]
    # Duplicate call-id check: read-1 is already recorded as succeeded
    assert repo.store.get_tool_invocation(repo.run_id, "read-1")["status"] == "succeeded"  # type: ignore[index]


def test_max_steps_and_unauthorized_tool_are_enforced() -> None:
    repo = _IsolatedPhase4Repo(max_steps=1, granted_tools={"case.get": "allow"})
    executor = _StubToolExecutor()
    svc = DepartmentWorkExecutionService(
        repo=repo,  # type: ignore[arg-type]
        transport=_ScriptedTransport(  # type: ignore[arg-type]
            [
                ModelTurnResponse(
                    text="",
                    tool_calls=[
                        ModelToolCall(
                            call_id="bad-1",
                            tool_name="unknown.tool",
                            arguments={},
                        )
                    ],
                ),
            ]
        ),
        tool_executor=executor,  # type: ignore[arg-type]
    )
    svc.execute_work_item(AuthenticatedCitizen(user_id=repo.actor_id, email=""), repo.wi_id)
    assert repo.finished is not None
    assert repo.finished["status"] == "failed"
    assert repo.finished["error_code"] == "BUDGET_EXHAUSTED"
    assert executor.executed == []
    assert "case.get" in PHASE2_READ_TOOLS
