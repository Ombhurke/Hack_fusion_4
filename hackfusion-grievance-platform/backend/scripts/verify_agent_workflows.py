"""Opt-in 4-scenario agent workflow verification runner (A: Routine, B: Multi-Dept,
C: Sensitive, D: Escalation).

Usage:
    python scripts/verify_agent_workflows.py --dry-run
    python scripts/verify_agent_workflows.py --live

When `--live` is passed, invokes the REAL `SupervisorCoordinationService.coordinate_task()`
+ REAL `DepartmentWorkExecutionService` + REAL `Phase2ToolExecutor` (`history.search`)
against isolated synthetic repositories — NO standalone `transport.complete_turn()` loop,
NO hardcoded department hints in the prompt, and NEVER writes to hosted Supabase.
Defaults strictly to `--dry-run`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    evaluate_proactive_triggers,
)
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
)
from app.features.department_ai.tools import Phase2ToolExecutor, PinnedToolExecutionContext
from app.features.department_ai.work_execution_service import DepartmentWorkExecutionService

SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "id": "A_routine",
        "title": "Routine water supply complaint",
        "complaint": "Low water pressure in Ward 5 since yesterday morning.",
        "is_sensitive": False,
        "identity_hiding": False,
        "remaining_hours": 36.0,
        "sla_total_hours": 72.0,
    },
    {
        "id": "B_multi_department",
        "title": "Burst pipeline damaging school road",
        "complaint": (
            "A water pipeline burst near the school gate, flooding and damaging the road "
            "surface so vehicles cannot pass safely."
        ),
        "is_sensitive": False,
        "identity_hiding": False,
        "remaining_hours": 12.0,
        "sla_total_hours": 48.0,
    },
    {
        "id": "C_sensitive",
        "title": "Sensitive misconduct report",
        "complaint": "Confidential report of staff misconduct; protect reporter identity.",
        "is_sensitive": True,
        "identity_hiding": True,
        "remaining_hours": 24.0,
        "sla_total_hours": 48.0,
    },
    {
        "id": "D_escalation",
        "title": "Overdue unresolved grievance",
        "complaint": "Drainage overflow unresolved past SLA deadline near market area.",
        "is_sensitive": False,
        "identity_hiding": False,
        "remaining_hours": -4.0,
        "sla_total_hours": 48.0,
    },
)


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


class _IsolatedCatRepo:
    def __init__(self, catalogue: ClassificationCatalogue) -> None:
        self._catalogue = catalogue

    def load_catalogue(self, _u: uuid.UUID) -> ClassificationCatalogue:
        return self._catalogue


class _IsolatedRuntimeRepo:
    """Minimal isolated repository backing real SupervisorCoordinationService calls."""

    def __init__(
        self,
        *,
        actor_id: uuid.UUID,
        grievance_id: uuid.UUID,
        tracking_ref: str,
        code_to_uuid: dict[str, uuid.UUID],
        model_name: str,
        is_sensitive: bool,
        identity_hiding: bool,
    ) -> None:
        self._actor_id = actor_id
        self._grievance_id = grievance_id
        self._tracking_ref = tracking_ref
        self._code_to_uuid = code_to_uuid
        self._model_name = model_name
        self._is_sensitive = is_sensitive
        self._identity_hiding = identity_hiding
        self._now = datetime.now(UTC)
        self.assignments: dict[uuid.UUID, AiTaskAssignmentRecord] = {}
        self.work_items: dict[
            uuid.UUID, tuple[AiTaskAssignmentRecord, DepartmentWorkItemRecord]
        ] = {}
        self.stores: dict[uuid.UUID, _InProcessCheckpointStore] = {}
        self.child_runs: list[dict[str, Any]] = []

    def get_grievance_sensitivity_flags(self, _u: uuid.UUID, _gid: uuid.UUID) -> tuple[bool, bool]:
        return (self._is_sensitive, self._identity_hiding)

    def get_staff_overview(self, *_a: Any, **_kw: Any) -> StaffSupervisorOverviewResponse:
        return StaffSupervisorOverviewResponse(
            work_items=[], assignments=[], approvals=[], execution_events=[]
        )

    def create_supervisor_root_assignment(
        self, uid: uuid.UUID, **kw: Any
    ) -> AiTaskAssignmentRecord:
        aid = uuid.uuid4()
        primary_uuid = next(iter(self._code_to_uuid.values()))
        rec = AiTaskAssignmentRecord(
            id=aid,
            root_id=aid,
            depth=0,
            assignment_kind="supervisor_root",
            grievance_id=self._grievance_id,
            tracking_ref=kw["grievance_ref_or_id"],
            requester_user_id=uid,
            requester_role="supervisor",
            target_department_id=primary_uuid,
            workflow_run_id=uuid.uuid4(),
            correlation_id=uuid.uuid4(),
            idempotency_key=kw["idempotency_key"],
            brief=kw["brief"],
            status="running",
            last_activity_at=self._now,
            created_at=self._now,
            updated_at=self._now,
        )
        self.assignments[aid] = rec
        return rec

    def delegate_child_assignment(self, uid: uuid.UUID, **kw: Any) -> AiTaskAssignmentRecord:
        aid = uuid.uuid4()
        code = str(kw["target_department_code"]).upper()
        tid = self._code_to_uuid.get(code, next(iter(self._code_to_uuid.values())))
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
            last_activity_at=self._now,
            created_at=self._now,
            updated_at=self._now,
        )
        self.assignments[aid] = rec
        return rec

    def ensure_delegated_work_item(
        self, _u: uuid.UUID, aid: uuid.UUID
    ) -> DepartmentWorkExecutionRecord:
        c = self.assignments[aid]
        wi = DepartmentWorkItemRecord(
            id=uuid.uuid4(),
            grievance_id=c.grievance_id or self._grievance_id,
            department_id=c.target_department_id,
            department_agent_id=uuid.uuid4(),
            pinned_revision_id=uuid.uuid4(),
            workflow_run_id=c.workflow_run_id,
            priority="HIGH",
            status="QUEUED_FOR_EMPLOYEE",
            created_at=self._now,
            updated_at=self._now,
        )
        self.work_items[wi.id] = (c, wi)
        return DepartmentWorkExecutionRecord(work_item=wi)

    def claim_work_item_execution(
        self, _u: uuid.UUID, wi_id: uuid.UUID, **_kw: Any
    ) -> ClaimedWorkItemExecution:
        c, wi = self.work_items[wi_id]
        code = c.target_department_code or next(iter(self._code_to_uuid.keys()))
        ctx = PinnedToolExecutionContext(
            actor_user_id=self._actor_id,
            department_id=c.target_department_id,
            source_department_id=code,
            scope_mode="department_all",
            allowed_jurisdiction_ids=(),
            employee_status="active",
            granted_tools={} if self._is_sensitive else {"history.search": "allow"},
            tool_scope_patterns={},
        )
        return ClaimedWorkItemExecution(
            claimed=True,
            block_reason=None,
            work_item=DepartmentWorkExecutionRecord(
                work_item=wi.model_copy(update={"status": "RUNNING"}),
                tracking_ref=self._tracking_ref,
                department_code=code,
            ),
            employee_run_id=uuid.uuid4(),
            department_agent_id=wi.department_agent_id or uuid.uuid4(),
            published_revision_id=wi.pinned_revision_id or uuid.uuid4(),
            published_revision_number=1,
            department_id=c.target_department_id,
            source_department_id=code,
            grievance_id=self._grievance_id,
            grievance_status="TRIAGED",
            grievance_version=1,
            workflow_run_id=wi.workflow_run_id,
            workflow_job_id=None,
            correlation_id=c.correlation_id,
            is_sensitive=self._is_sensitive,
            identity_hiding=self._identity_hiding,
            auto_resolution_allowed=not self._is_sensitive,
            config_snapshot={
                "employee_name": f"{code} AI Coordinator",
                "model_provider": "google_gemini",
                "model_name": self._model_name,
                "temperature": 0.0,
                "instructions": (
                    f"You represent department {code}. Review the assigned brief, optionally "
                    "check history.search when permitted, and return a concise finding including "
                    "responsibility: PRIMARY, SUPPORTING, or NOT_RESPONSIBLE."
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

    def finish_work_item_execution(self, _u: uuid.UUID, **kw: Any) -> DepartmentWorkExecutionRecord:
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

    def update_assignment_state(
        self, _u: uuid.UUID, aid: uuid.UUID, **kw: Any
    ) -> AiTaskAssignmentRecord:
        cur = self.assignments[aid]
        upd = cur.model_copy(
            update={k: v for k, v in kw.items() if v is not None and k in type(cur).model_fields}
        )
        self.assignments[aid] = upd
        return upd

    def list_approvals(self, *_a: Any, **_kw: Any) -> list[Any]:
        return []

    def list_execution_events(self, *_a: Any, **_kw: Any) -> list[Any]:
        return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LokSuno 4-scenario agent workflow verifier")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Run deterministic checks (default)")
    mode.add_argument(
        "--live",
        action="store_true",
        help="Invoke real SupervisorCoordinationService + DepartmentWorkExecutionService",
    )
    args = parser.parse_args(argv)
    live = bool(args.live)

    settings = get_settings()
    directory = load_official_department_directory()
    dept_uuids = {rec.department_id: uuid.uuid4() for rec in directory}
    catalogue = ClassificationCatalogue(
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
            for rec in directory
        ],
    )
    model_name = settings.llm_model or "gemini-2.5-flash"
    real_tools = Phase2ToolExecutor(reader=None)  # type: ignore[arg-type]
    cat_repo = _IsolatedCatRepo(catalogue)
    actor_id = uuid.uuid4()

    out: list[dict[str, Any]] = []
    for sc in SCENARIOS:
        t0 = time.monotonic()
        trig = evaluate_proactive_triggers(
            ProactiveCaseSnapshot(
                grievance_id=sc["id"],
                grievance_version=1,
                department_id="UNASSIGNED",
                category_id="VERIFY",
                status="TRIAGED",
                assigned_officer_id=None,
                is_sensitive=sc["is_sensitive"],
                identity_hiding=sc["identity_hiding"],
                remaining_hours=sc["remaining_hours"],
                sla_total_hours=sc["sla_total_hours"],
                hours_unassigned=18.0,
            )
        )
        entry: dict[str, Any] = {
            "id": sc["id"],
            "title": sc["title"],
            "risk_level": trig.risk_level,
            "triggers": list(trig.triggers),
            "requires_ai_investigation": trig.requires_ai_investigation,
        }

        if live:
            transport = _CountingTransport(settings)
            repo = _IsolatedRuntimeRepo(
                actor_id=actor_id,
                grievance_id=uuid.uuid4(),
                tracking_ref=f"LS-2026-{sc['id'][:4].upper()}",
                code_to_uuid=dept_uuids,
                model_name=model_name,
                is_sensitive=sc["is_sensitive"],
                identity_hiding=sc["identity_hiding"],
            )
            work_exec = DepartmentWorkExecutionService(
                repo=repo,
                transport=transport,
                tool_executor=real_tools,
                settings=settings,  # type: ignore[arg-type]
            )
            sup = SupervisorCoordinationService(
                phase4_repo=repo,  # type: ignore[arg-type]
                catalogue_repo=cat_repo,  # type: ignore[arg-type]
                work_executor=work_exec,
                transport=transport,
                settings=settings,
            )
            res = sup.coordinate_task(
                AuthenticatedCitizen(user_id=actor_id, email="verify-sup@example.com"),
                SupervisorCoordinateRequest(
                    grievance_ref_or_id=f"LS-2026-{sc['id'][:4].upper()}",
                    objective=sc["complaint"],
                ),
            )
            entry.update(
                {
                    "engine": "SupervisorCoordinationService.coordinate_task",
                    "root_status": res.root_assignment.status,
                    "departments_selected": [
                        c.target_department_code for c in res.child_assignments
                    ],
                    "child_runs": repo.child_runs,
                    "consolidation_outcome": (res.consolidation or {}).get("coordination_outcome"),
                    "model_calls": len(transport.call_log),
                    "total_tokens": sum(
                        int(c.get("total_tokens") or 0) for c in transport.call_log
                    ),
                    "model_call_log": transport.call_log,
                }
            )
        else:
            entry["engine"] = "dry_run_trigger_check_only"

        entry["duration_ms"] = int((time.monotonic() - t0) * 1000)
        out.append(entry)

    print(
        json.dumps(
            {
                "mode": "live_real_supervisor_runtime" if live else "dry_run_no_llm",
                "official_departments_loaded": len(directory),
                "scenarios": out,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
