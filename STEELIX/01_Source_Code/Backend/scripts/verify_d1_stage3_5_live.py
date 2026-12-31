"""Opt-in live multi-agent verification script for D1 Stage 3.5 (NOT run in CI).

Demonstrates REAL SupervisorCoordinationService + REAL DepartmentWorkExecutionService
+ REAL configured Gemini model transport for BOTH supervisor AND each child department
AI employee + REAL Phase2ToolExecutor (`history.search` over official 800-row CSV).

No hosted Supabase writes. No real notifications. Safe non-personal synthetic input.
Run from backend/:
    .\\.venv\\Scripts\\python.exe scripts/verify_d1_stage3_5_live.py
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.core.config import get_settings
from app.features.department_ai.action_policy_and_execution import ClaimedWorkItemExecution
from app.features.department_ai.checkpoint_store import _InProcessCheckpointStore
from app.features.department_ai.classification_schemas import (
    CatalogueDepartmentEntry,
    ClassificationCatalogue,
    DepartmentWorkItemRecord,
)
from app.features.department_ai.model_client import HttpxDepartmentModelTransport
from app.features.department_ai.phase4_schemas import (
    AiTaskAssignmentRecord,
    DepartmentWorkExecutionRecord,
    StaffSupervisorOverviewResponse,
    SupervisorCoordinateRequest,
)
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
)
from app.features.department_ai.tools import Phase2ToolExecutor, PinnedToolExecutionContext
from app.features.department_ai.work_execution_service import DepartmentWorkExecutionService


class _CountingTransport(HttpxDepartmentModelTransport):
    def __init__(self, settings: Any) -> None:
        super().__init__(settings)
        self.call_log: list[dict[str, Any]] = []

    def complete_turn(self, **kwargs: Any) -> Any:
        t0 = time.monotonic()
        resp = super().complete_turn(**kwargs)
        ms = int((time.monotonic() - t0) * 1000)
        self.call_log.append(
            {
                "model": kwargs.get("model"),
                "tool_count_offered": len(kwargs.get("tools") or []),
                "tool_calls_chosen": [tc.tool_name for tc in resp.tool_calls],
                "total_tokens": resp.total_tokens,
                "duration_ms": ms,
            }
        )
        return resp


def main() -> int:
    settings = get_settings()
    model_name = settings.llm_model or "gemini-3.5-flash-lite"
    actor_id = uuid.uuid4()
    g_id = uuid.uuid4()
    d_water = uuid.uuid4()
    d_roads = uuid.uuid4()
    now = datetime.now(UTC)

    cat = ClassificationCatalogue(
        catalogue_version="live-stage3-5-v1",
        categories=[],
        jurisdictions=[],
        departments=[
            CatalogueDepartmentEntry(
                department_id=d_water,
                source_department_id="D003",
                department_name="Water Supply & Drainage",
                service_scope="Piped water supply, leaks, drainage and sewage overflow.",
            ),
            CatalogueDepartmentEntry(
                department_id=d_roads,
                source_department_id="D004",
                department_name="Roads & Transport",
                service_scope="Potholes, asphalt subsidence and road damage near public areas.",
            ),
        ],
    )

    transport = _CountingTransport(settings)
    # Real Phase2ToolExecutor with `history.search` reading official mock_grievance_history.csv
    real_tool_executor = Phase2ToolExecutor(reader=None)  # type: ignore[arg-type]

    class _IsolatedCatRepo:
        def load_catalogue(self, _u: uuid.UUID) -> ClassificationCatalogue:
            return cat

    class _IsolatedRepo:
        def __init__(self) -> None:
            self.assignments: dict[uuid.UUID, AiTaskAssignmentRecord] = {}
            self.work_items: dict[
                uuid.UUID, tuple[AiTaskAssignmentRecord, DepartmentWorkItemRecord]
            ] = {}
            self.stores: dict[uuid.UUID, _InProcessCheckpointStore] = {}
            self.child_runs: list[dict[str, Any]] = []

        def get_grievance_sensitivity_flags(self, _u: uuid.UUID, _gid: uuid.UUID):
            return (False, False)

        def get_staff_overview(self, *_a: Any, **_kw: Any) -> StaffSupervisorOverviewResponse:
            return StaffSupervisorOverviewResponse(
                work_items=[], assignments=[], approvals=[], execution_events=[]
            )

        def create_supervisor_root_assignment(
            self, uid: uuid.UUID, **kw: Any
        ) -> AiTaskAssignmentRecord:
            aid = uuid.uuid4()
            rec = AiTaskAssignmentRecord(
                id=aid,
                root_id=aid,
                depth=0,
                assignment_kind="supervisor_root",
                grievance_id=g_id,
                tracking_ref=kw["grievance_ref_or_id"],
                requester_user_id=uid,
                requester_role="supervisor",
                target_department_id=d_water,
                workflow_run_id=uuid.uuid4(),
                correlation_id=uuid.uuid4(),
                idempotency_key=kw["idempotency_key"],
                brief=kw["brief"],
                status="running",
                last_activity_at=now,
                created_at=now,
                updated_at=now,
            )
            self.assignments[aid] = rec
            return rec

        def delegate_child_assignment(self, uid: uuid.UUID, **kw: Any) -> AiTaskAssignmentRecord:
            aid = uuid.uuid4()
            code = str(kw["target_department_code"]).upper()
            tid = d_water if code == "D003" else d_roads
            rec = AiTaskAssignmentRecord(
                id=aid,
                root_id=kw["parent_assignment_id"],
                parent_id=kw["parent_assignment_id"],
                depth=1,
                assignment_kind="consult" if kw["mode"] == "consult" else "department_work",
                grievance_id=kw["grievance_id"],
                target_department_id=tid,
                target_department_code=code,
                requester_user_id=uid,
                requester_role="supervisor",
                workflow_run_id=uuid.uuid4(),
                correlation_id=uuid.uuid4(),
                idempotency_key=kw["idempotency_key"],
                brief=kw["brief"],
                status="queued",
                last_activity_at=now,
                created_at=now,
                updated_at=now,
            )
            self.assignments[aid] = rec
            return rec

        def ensure_delegated_work_item(
            self, _uid: uuid.UUID, assignment_id: uuid.UUID
        ) -> DepartmentWorkExecutionRecord:
            child = self.assignments[assignment_id]
            wi = DepartmentWorkItemRecord(
                id=uuid.uuid4(),
                grievance_id=child.grievance_id or g_id,
                department_id=child.target_department_id,
                department_agent_id=uuid.uuid4(),
                pinned_revision_id=uuid.uuid4(),
                workflow_run_id=child.workflow_run_id,
                priority="HIGH",
                status="QUEUED_FOR_EMPLOYEE",
                created_at=now,
                updated_at=now,
            )
            self.work_items[wi.id] = (child, wi)
            return DepartmentWorkExecutionRecord(work_item=wi)

        def claim_work_item_execution(self, _uid: uuid.UUID, wi_id: uuid.UUID, **_kw: Any):
            child, wi = self.work_items[wi_id]
            code = child.target_department_code or "D003"
            store = self.stores.setdefault(wi_id, _InProcessCheckpointStore())
            ctx = PinnedToolExecutionContext(
                actor_user_id=actor_id,
                department_id=child.target_department_id,
                source_department_id=code,
                scope_mode="department_all",
                allowed_jurisdiction_ids=(),
                employee_status="active",
                granted_tools={"history.search": "allow"},
                tool_scope_patterns={},
            )
            rec = DepartmentWorkExecutionRecord(
                work_item=wi.model_copy(update={"status": "RUNNING"}),
                tracking_ref="LS-2026-LIVE35",
                department_code=code,
            )
            return ClaimedWorkItemExecution(
                claimed=True,
                block_reason=None,
                work_item=rec,
                employee_run_id=uuid.uuid4(),
                department_agent_id=wi.department_agent_id or uuid.uuid4(),
                published_revision_id=wi.pinned_revision_id or uuid.uuid4(),
                published_revision_number=1,
                department_id=child.target_department_id,
                source_department_id=code,
                grievance_id=g_id,
                grievance_status="TRIAGED",
                grievance_version=1,
                workflow_run_id=wi.workflow_run_id,
                workflow_job_id=None,
                correlation_id=child.correlation_id,
                is_sensitive=False,
                identity_hiding=False,
                auto_resolution_allowed=True,
                config_snapshot={
                    "employee_name": f"{code} Department AI Coordinator",
                    "model_provider": "google_gemini",
                    "model_name": model_name,
                    "temperature": 0.0,
                    "instructions": (
                        f"You are the independent AI employee for department {code}. "
                        "Use history.search to inspect past resolved cases in your own department, "
                        "then state your responsibility assessment (PRIMARY or SUPPORTING) and "
                        "concise recommended action."
                    ),
                    "operational_limits": {
                        "max_steps_per_run": 4,
                        "max_tool_calls_per_run": 4,
                        "max_tokens_per_run": 2048,
                        "timeout_seconds": 30,
                    },
                },
                tool_context=ctx,
                checkpoint_store=store,
            )

        def finish_work_item_execution(self, _uid: uuid.UUID, **kw: Any):
            child, wi = self.work_items[kw["work_item_id"]]
            self.child_runs.append(
                {
                    "department_code": child.target_department_code,
                    "status": kw["status"],
                    "steps_used": kw["steps_used"],
                    "tools_called": [r["tool_name"] for r in kw["tool_receipts"]],
                    "duration_ms": kw["duration_ms"],
                    "public_trace_count": len(
                        kw["checkpoint_state"].get("public_trace_events", [])
                    ),
                }
            )
            upd = wi.model_copy(
                update={
                    "status": "COMPLETED" if kw["status"] == "completed" else "FAILED",
                    "safe_summary": (kw.get("result_summary") or "")[:300],
                }
            )
            self.work_items[wi.id] = (child, upd)
            return DepartmentWorkExecutionRecord(
                work_item=upd,
                tracking_ref="LS-2026-LIVE35",
                employee_run_id=kw["run_id"],
                result_summary=kw.get("result_summary"),
                tool_receipts=kw["tool_receipts"],
            )

        def update_assignment_state(self, _u: uuid.UUID, aid: uuid.UUID, **kw: Any):
            cur = self.assignments[aid]
            upd = cur.model_copy(
                update={
                    k: v for k, v in kw.items() if v is not None and k in type(cur).model_fields
                }
            )
            self.assignments[aid] = upd
            return upd

        def list_approvals(self, *_a: Any, **_kw: Any):
            return []

        def list_execution_events(self, *_a: Any, **_kw: Any):
            return []

    repo = _IsolatedRepo()
    real_work_executor = DepartmentWorkExecutionService(
        repo=repo,  # type: ignore[arg-type]
        transport=transport,
        tool_executor=real_tool_executor,
        settings=settings,
    )
    supervisor = SupervisorCoordinationService(
        phase4_repo=repo,  # type: ignore[arg-type]
        catalogue_repo=_IsolatedCatRepo(),  # type: ignore[arg-type]
        work_executor=real_work_executor,
        transport=transport,
        settings=settings,
    )

    t0 = time.monotonic()
    res = supervisor.coordinate_task(
        AuthenticatedCitizen(user_id=actor_id, email="sup-live@example.com"),
        SupervisorCoordinateRequest(
            grievance_ref_or_id="LS-2026-LIVE35",
            objective=(
                "A sewage/water leakage is damaging the road near a school gate. "
                "Delegate scoped investigations to both D003 (Water Supply & Drainage) and "
                "D004 (Roads & Transport), then consolidate their findings."
            ),
        ),
    )
    total_ms = int((time.monotonic() - t0) * 1000)

    report = {
        "total_duration_ms": total_ms,
        "total_real_model_calls": len(transport.call_log),
        "total_tokens": sum(int(c.get("total_tokens") or 0) for c in transport.call_log),
        "root_status": res.root_assignment.status,
        "child_runs": repo.child_runs,
        "consolidation": res.consolidation,
        "model_call_log": transport.call_log,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
