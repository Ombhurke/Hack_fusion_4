"""Opt-in live proof for D1-20: natural-language autonomous department selection.

Loads canonical departments dynamically from data/source/department_directory.csv.
Sends ONLY a natural complaint (NO department IDs, names, agent counts, or tool hints).
Uses real SupervisorCoordinationService + real DepartmentWorkExecutionService +
real Gemini model transport + real history.search tool over official CSV.

No hosted DB writes. Run from backend/:
    .\\.venv\\Scripts\\python.exe scripts/verify_d1_stage4_autonomous_live.py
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
from app.features.department_ai.official_directory import load_official_department_directory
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
        self.call_log.append(
            {
                "model": kwargs.get("model"),
                "tools_offered": len(kwargs.get("tools") or []),
                "tools_chosen": [tc.tool_name for tc in resp.tool_calls],
                "total_tokens": resp.total_tokens,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        )
        return resp


def main() -> int:
    settings = get_settings()
    model_name = settings.llm_model or "gemini-3.5-flash-lite"
    actor_id = uuid.uuid4()
    g_id = uuid.uuid4()
    now = datetime.now(UTC)

    # D1-19: Load departments dynamically from official department_directory.csv
    official = load_official_department_directory()[:6]
    dept_uuids = {rec.department_id: uuid.uuid4() for rec in official}
    cat = ClassificationCatalogue(
        catalogue_version="official-csv-v1",
        categories=[],
        jurisdictions=[],
        departments=[
            CatalogueDepartmentEntry(
                department_id=dept_uuids[rec.department_id],
                source_department_id=rec.department_id,
                department_name=rec.department_name,
                service_scope=rec.service_scope,
            )
            for rec in official
        ],
    )
    code_to_uuid = {rec.department_id: dept_uuids[rec.department_id] for rec in official}
    transport = _CountingTransport(settings)
    real_tools = Phase2ToolExecutor(reader=None)  # type: ignore[arg-type]

    class _CatRepo:
        def load_catalogue(self, _u: uuid.UUID) -> ClassificationCatalogue:
            return cat

    class _Repo:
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

        def create_supervisor_root_assignment(self, uid: uuid.UUID, **kw: Any):
            aid = uuid.uuid4()
            primary_uuid = code_to_uuid.get("D002", next(iter(code_to_uuid.values())))
            r = AiTaskAssignmentRecord(
                id=aid,
                root_id=aid,
                depth=0,
                assignment_kind="supervisor_root",
                grievance_id=g_id,
                tracking_ref=kw["grievance_ref_or_id"],
                requester_user_id=uid,
                requester_role="supervisor",
                target_department_id=primary_uuid,
                workflow_run_id=uuid.uuid4(),
                correlation_id=uuid.uuid4(),
                idempotency_key=kw["idempotency_key"],
                brief=kw["brief"],
                status="running",
                last_activity_at=now,
                created_at=now,
                updated_at=now,
            )
            self.assignments[aid] = r
            return r

        def delegate_child_assignment(self, uid: uuid.UUID, **kw: Any):
            aid = uuid.uuid4()
            code = str(kw["target_department_code"]).upper()
            tid = code_to_uuid.get(code, next(iter(code_to_uuid.values())))
            r = AiTaskAssignmentRecord(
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
            self.assignments[aid] = r
            return r

        def ensure_delegated_work_item(self, _u: uuid.UUID, aid: uuid.UUID):
            c = self.assignments[aid]
            wi = DepartmentWorkItemRecord(
                id=uuid.uuid4(),
                grievance_id=c.grievance_id or g_id,
                department_id=c.target_department_id,
                department_agent_id=uuid.uuid4(),
                pinned_revision_id=uuid.uuid4(),
                workflow_run_id=c.workflow_run_id,
                priority="HIGH",
                status="QUEUED_FOR_EMPLOYEE",
                created_at=now,
                updated_at=now,
            )
            self.work_items[wi.id] = (c, wi)
            return DepartmentWorkExecutionRecord(work_item=wi)

        def claim_work_item_execution(self, _u: uuid.UUID, wi_id: uuid.UUID, **_kw: Any):
            c, wi = self.work_items[wi_id]
            code = c.target_department_code or "D002"
            ctx = PinnedToolExecutionContext(
                actor_user_id=actor_id,
                department_id=c.target_department_id,
                source_department_id=code,
                scope_mode="department_all",
                allowed_jurisdiction_ids=(),
                employee_status="active",
                granted_tools={"history.search": "allow"},
                tool_scope_patterns={},
            )
            return ClaimedWorkItemExecution(
                claimed=True,
                block_reason=None,
                work_item=DepartmentWorkExecutionRecord(
                    work_item=wi.model_copy(update={"status": "RUNNING"}),
                    tracking_ref="LS-2026-AUTO1",
                    department_code=code,
                ),
                employee_run_id=uuid.uuid4(),
                department_agent_id=wi.department_agent_id or uuid.uuid4(),
                published_revision_id=wi.pinned_revision_id or uuid.uuid4(),
                published_revision_number=1,
                department_id=c.target_department_id,
                source_department_id=code,
                grievance_id=g_id,
                grievance_status="TRIAGED",
                grievance_version=1,
                workflow_run_id=wi.workflow_run_id,
                workflow_job_id=None,
                correlation_id=c.correlation_id,
                is_sensitive=False,
                identity_hiding=False,
                auto_resolution_allowed=True,
                config_snapshot={
                    "employee_name": f"{code} AI Coordinator",
                    "model_provider": "google_gemini",
                    "model_name": model_name,
                    "temperature": 0.0,
                    "instructions": (
                        f"You represent department {code}. Review the assigned brief, "
                        "optionally check history.search, and return a concise structured "
                        "finding including responsibility: PRIMARY or SUPPORTING or "
                        "NOT_RESPONSIBLE."
                    ),
                    "operational_limits": {
                        "max_steps_per_run": 4,
                        "max_tool_calls_per_run": 4,
                        "max_tokens_per_run": 2048,
                        "timeout_seconds": 30,
                    },
                },
                tool_context=ctx,
                checkpoint_store=self.stores.setdefault(wi_id, _InProcessCheckpointStore()),
            )

        def finish_work_item_execution(self, _u: uuid.UUID, **kw: Any):
            c, wi = self.work_items[kw["work_item_id"]]
            self.child_runs.append(
                {
                    "department_code": c.target_department_code,
                    "status": kw["status"],
                    "tools_called": [r["tool_name"] for r in kw["tool_receipts"]],
                    "duration_ms": kw["duration_ms"],
                }
            )
            upd = wi.model_copy(
                update={
                    "status": "COMPLETED" if kw["status"] == "completed" else "FAILED",
                    "safe_summary": (kw.get("result_summary") or "")[:300],
                }
            )
            self.work_items[wi.id] = (c, upd)
            return DepartmentWorkExecutionRecord(
                work_item=upd,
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

    repo = _Repo()
    work_exec = DepartmentWorkExecutionService(
        repo=repo,
        transport=transport,
        tool_executor=real_tools,
        settings=settings,  # type: ignore[arg-type]
    )
    sup = SupervisorCoordinationService(
        phase4_repo=repo,  # type: ignore[arg-type]
        catalogue_repo=_CatRepo(),  # type: ignore[arg-type]
        work_executor=work_exec,
        transport=transport,
        settings=settings,
    )

    t0 = time.monotonic()
    # D1-20: Natural complaint ONLY — ZERO department IDs, names, counts, or tool hints!
    res = sup.coordinate_task(
        AuthenticatedCitizen(user_id=actor_id, email="sup-auto@example.com"),
        SupervisorCoordinateRequest(
            grievance_ref_or_id="LS-2026-AUTO1",
            objective=(
                "A water pipeline has burst near a school. Water has damaged the road "
                "and vehicles are facing difficulties."
            ),
        ),
    )
    print(
        json.dumps(
            {
                "total_duration_ms": int((time.monotonic() - t0) * 1000),
                "total_model_calls": len(transport.call_log),
                "total_tokens": sum(int(c.get("total_tokens") or 0) for c in transport.call_log),
                "root_status": res.root_assignment.status,
                "departments_selected_autonomously": [
                    c.target_department_code for c in res.child_assignments
                ],
                "child_runs": repo.child_runs,
                "consolidation": res.consolidation,
                "model_call_log": transport.call_log,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
