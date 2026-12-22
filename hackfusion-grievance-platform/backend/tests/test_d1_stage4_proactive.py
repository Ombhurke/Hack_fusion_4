"""D1 Stage 4 tests: official directory, fail-closed sensitivity, dependencies & proactive layer."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.classification_schemas import (
    CatalogueDepartmentEntry,
    ClassificationCatalogue,
)
from app.features.department_ai.model_client import (
    ModelTurnMessage,
    ModelTurnResponse,
    ToolSchemaSpec,
)
from app.features.department_ai.official_directory import official_department_map
from app.features.department_ai.phase4_schemas import (
    AiTaskAssignmentRecord,
    DepartmentWorkExecutionRecord,
    SupervisorCoordinateRequest,
)
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    ProactiveCooldownRegistry,
    assess_sla_risk,
    build_proactive_alert_event,
    detect_recurring_patterns,
    evaluate_proactive_triggers,
    filter_monitoring_cycle,
)
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
    build_supervisor_consolidation,
    parse_department_responsibility,
    stable_delegation_idempotency_key,
    validate_action_plan_dependencies,
)


def test_d1_19_official_department_directory_matches_source_csv() -> None:
    dmap = official_department_map()
    assert dmap["D001"].department_name == "Public Works Department"
    assert dmap["D002"].department_name == "Water Supply Department"
    assert dmap["D003"].department_name == "Sanitation Department"
    assert dmap["D004"].department_name == "Public Health Department"


def test_d1_21_sensitivity_lookup_failure_fails_closed() -> None:
    d_water = uuid.uuid4()
    now = datetime.now(UTC)

    class _Transport:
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
            return ModelTurnResponse(text="Escalated for restricted review.")

    class _CatRepo:
        def load_catalogue(self, _u: uuid.UUID) -> ClassificationCatalogue:
            return ClassificationCatalogue(
                catalogue_version="v1",
                categories=[],
                jurisdictions=[],
                departments=[
                    CatalogueDepartmentEntry(
                        department_id=d_water,
                        source_department_id="D002",
                        department_name="Water Supply Department",
                        service_scope="Water",
                    )
                ],
            )

    class _BrokenFlagsRepo:
        def __init__(self) -> None:
            self.assignments: dict[uuid.UUID, AiTaskAssignmentRecord] = {}
            self.g_id = uuid.uuid4()

        def get_grievance_sensitivity_flags(self, _u: uuid.UUID, _gid: uuid.UUID):
            raise RuntimeError("DB lookup failed")

        def create_supervisor_root_assignment(self, uid: uuid.UUID, **kw: Any):
            aid = uuid.uuid4()
            r = AiTaskAssignmentRecord(
                id=aid,
                root_id=aid,
                depth=0,
                assignment_kind="supervisor_root",
                grievance_id=self.g_id,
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
            self.assignments[aid] = r
            return r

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

    class _NoExec:
        def execute_work_item(self, *a: Any, **kw: Any) -> DepartmentWorkExecutionRecord:
            raise AssertionError("Should not run child")

    svc = SupervisorCoordinationService(
        phase4_repo=_BrokenFlagsRepo(),  # type: ignore[arg-type]
        catalogue_repo=_CatRepo(),  # type: ignore[arg-type]
        work_executor=_NoExec(),  # type: ignore[arg-type]
        transport=_Transport(),  # type: ignore[arg-type]
        settings=Settings(llm_provider="gemini", llm_model="gemini-3.5-flash-lite"),
    )
    res = svc.coordinate_task(
        AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@example.com"),
        SupervisorCoordinateRequest(grievance_ref_or_id="LS-2026-ERR", objective="Check leak."),
    )
    assert res.consolidation is not None
    assert res.consolidation["requires_human_review"] is True
    assert res.consolidation["coordination_outcome"] == "human_review_required"
    assert res.root_assignment.status == "blocked"


def test_d1_22_23_24_action_dependencies_version_keys_and_structured_conflicts() -> None:
    norm, errs = validate_action_plan_dependencies(
        [
            {"action_id": "stop_leak", "department_code": "D002", "description": "Shut valve"},
            {
                "action_id": "repair_road",
                "department_code": "D001",
                "description": "Patch asphalt",
                "prerequisite_action_ids": ["stop_leak"],
            },
        ]
    )
    assert errs == []
    assert norm[0]["execution_mode"] == "independent"
    assert norm[1]["execution_mode"] == "sequential"
    assert norm[1]["readiness"] == "blocked_by_prerequisite"

    # Unknown prerequisite + circular graph rejected
    _, bad_errs = validate_action_plan_dependencies(
        [
            {"action_id": "a", "prerequisite_action_ids": ["b"]},
            {"action_id": "b", "prerequisite_action_ids": ["a", "missing"]},
        ]
    )
    assert any("unknown prerequisite" in e for e in bad_errs)
    assert any("Circular dependency" in e for e in bad_errs)

    # D1-23: key changes when case_version changes
    gid = uuid.uuid4()
    k_v1 = stable_delegation_idempotency_key(
        grievance_id=gid, target_department_code="D002", brief="Inspect leak", case_version=1
    )
    k_v2 = stable_delegation_idempotency_key(
        grievance_id=gid, target_department_code="D002", brief="Inspect leak", case_version=2
    )
    assert k_v1 != k_v2

    # D1-24: structured responsibility field takes precedence
    assert (
        parse_department_responsibility('{"responsibility": "PRIMARY", "note": "ok"}') == "PRIMARY"
    )
    assert parse_department_responsibility("responsibility: NOT_RESPONSIBLE") == "NOT_RESPONSIBLE"
    d1, d2, now = uuid.uuid4(), uuid.uuid4(), datetime.now(UTC)

    def _c(did: uuid.UUID, code: str, txt: str) -> AiTaskAssignmentRecord:
        aid = uuid.uuid4()
        return AiTaskAssignmentRecord(
            id=aid,
            root_id=uuid.uuid4(),
            parent_id=uuid.uuid4(),
            depth=1,
            assignment_kind="department_work",
            grievance_id=gid,
            target_department_id=did,
            target_department_code=code,
            requester_role="supervisor",
            workflow_run_id=uuid.uuid4(),
            correlation_id=uuid.uuid4(),
            idempotency_key=f"k:{code}",
            brief="check",
            status="completed",
            outcome="done",
            result_summary=txt,
            last_activity_at=now,
            created_at=now,
            updated_at=now,
        )

    conflict_res = build_supervisor_consolidation(
        primary_department_id=d1,
        children=[
            _c(d1, "D002", '{"responsibility": "PRIMARY"}'),
            _c(d2, "D001", '{"responsibility": "PRIMARY"}'),
        ],
        approvals_count=0,
        supervisor_summary="Both claim primary.",
    )
    assert any("PRIMARY" in x for x in conflict_res["conflicts"])
    assert conflict_res["coordination_outcome"] == "human_review_required"


def test_proactive_scenarios_a_to_h_and_cooldown_dedup() -> None:
    normal = ProactiveCaseSnapshot(
        grievance_id="G-NORMAL",
        grievance_version=1,
        department_id="D002",
        category_id="C004",
        status="IN_PROGRESS",
        assigned_officer_id="O-1",
        is_sensitive=False,
        identity_hiding=False,
        remaining_hours=60.0,
        sla_total_hours=72.0,
    )
    assert evaluate_proactive_triggers(normal).requires_ai_investigation is False

    sla_risk = ProactiveCaseSnapshot(
        grievance_id="G-SLA",
        grievance_version=1,
        department_id="D002",
        category_id="C004",
        status="IN_PROGRESS",
        assigned_officer_id="O-1",
        is_sensitive=False,
        identity_hiding=False,
        remaining_hours=4.0,
        sla_total_hours=72.0,
    )
    unassigned = ProactiveCaseSnapshot(
        grievance_id="G-UNASS",
        grievance_version=1,
        department_id="D001",
        category_id="C001",
        status="TRIAGED",
        assigned_officer_id=None,
        is_sensitive=False,
        identity_hiding=False,
        remaining_hours=40.0,
        sla_total_hours=72.0,
        hours_unassigned=20.0,
    )
    sensitive = ProactiveCaseSnapshot(
        grievance_id="G-SENS",
        grievance_version=1,
        department_id="D004",
        category_id="C010",
        status="TRIAGED",
        assigned_officer_id=None,
        is_sensitive=True,
        identity_hiding=True,
        remaining_hours=10.0,
        sla_total_hours=72.0,
        hours_unassigned=15.0,
    )
    emp_unavail = ProactiveCaseSnapshot(
        grievance_id="G-UNAVAIL",
        grievance_version=1,
        department_id="D003",
        category_id="C008",
        status="TRIAGED",
        assigned_officer_id=None,
        is_sensitive=False,
        identity_hiding=False,
        remaining_hours=24.0,
        sla_total_hours=72.0,
        employee_unavailable=True,
    )

    reg = ProactiveCooldownRegistry(cooldown_seconds=900.0, max_per_cycle=5)
    t0 = datetime.now(UTC)
    first = filter_monitoring_cycle(
        [normal, sla_risk, unassigned, sensitive, emp_unavail], registry=reg, now=t0
    )
    assert [c.grievance_id for c in first] == ["G-SENS", "G-SLA", "G-UNASS", "G-UNAVAIL"]
    # Scenario E: repeated monitoring of unchanged cases produces 0 dispatches within cooldown
    second = filter_monitoring_cycle(
        [sla_risk, unassigned, sensitive, emp_unavail], registry=reg, now=t0 + timedelta(seconds=60)
    )
    assert second == []

    # B6 alert event is fail-closed staff_restricted
    ev = build_proactive_alert_event(first[0])
    assert ev["visibility"] == "staff_restricted"
    assert ev["requires_human_review"] is True

    # Scenario G: insufficient historical records reported honestly
    sla_insuff = assess_sla_risk(
        department_id="D999",
        category_id="C999",
        remaining_hours=20.0,
        sla_total_hours=48.0,
    )
    assert sla_insuff.historical_evidence_sufficient is False
    assert "Insufficient historical evidence" in sla_insuff.evidence_limitations

    # Scenario H: recurring patterns aggregated from real CSV with strict dept isolation
    patterns = detect_recurring_patterns(department_id="D002", min_count=2)
    assert isinstance(patterns, list)
    assert all(p["department_id"] == "D002" for p in patterns)
