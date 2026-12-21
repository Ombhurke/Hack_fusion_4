"""D1 Stage 3.5 tests: TOOL_CATALOG history.search, sensitivity, conflicts & idempotency."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.catalog import TOOL_CATALOG
from app.features.department_ai.classification_schemas import (
    CatalogueDepartmentEntry,
    ClassificationCatalogue,
)
from app.features.department_ai.model_client import (
    ModelTurnMessage,
    ModelTurnResponse,
    ToolSchemaSpec,
)
from app.features.department_ai.phase4_schemas import (
    AiTaskAssignmentRecord,
    DepartmentWorkExecutionRecord,
    SupervisorCoordinateRequest,
)
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
    build_supervisor_consolidation,
    detect_circular_dependencies,
    parse_department_responsibility,
    stable_delegation_idempotency_key,
)


def test_d1_12_history_search_is_registered_in_tool_catalog() -> None:
    assert "history.search" in TOOL_CATALOG
    entry = TOOL_CATALOG["history.search"]
    assert entry.category == "read"
    assert entry.is_read_only is True
    assert entry.requires_human_approval is False
    assert entry.risk_tier == "low"


def test_d1_15_negated_conflict_and_multilingual_responsibility_parsing() -> None:
    # Negated conflict language must NOT trigger false positives!
    d1 = uuid.uuid4()
    d2 = uuid.uuid4()
    now = datetime.now(UTC)

    def _child(dept_id: uuid.UUID, code: str, summary: str) -> AiTaskAssignmentRecord:
        aid = uuid.uuid4()
        return AiTaskAssignmentRecord(
            id=aid,
            root_id=uuid.uuid4(),
            parent_id=uuid.uuid4(),
            depth=1,
            assignment_kind="department_work",
            grievance_id=uuid.uuid4(),
            target_department_id=dept_id,
            target_department_code=code,
            requester_role="supervisor",
            workflow_run_id=uuid.uuid4(),
            correlation_id=uuid.uuid4(),
            idempotency_key=f"k:{code}",
            brief="check",
            status="completed",
            outcome="done",
            result_summary=summary,
            last_activity_at=now,
            created_at=now,
            updated_at=now,
        )

    c_neg = build_supervisor_consolidation(
        primary_department_id=d1,
        children=[
            _child(d1, "WATER", "There is no conflict between departments. Primary responsible."),
            _child(d2, "ROADS", "Supporting role confirmed; कोणताही वाद नाही."),
        ],
        approvals_count=0,
        supervisor_summary="Coordinated smoothly.",
    )
    assert c_neg["conflicts"] == []
    assert c_neg["coordination_outcome"] == "complete"
    assert c_neg["responsibility_assessments"] == {"WATER": "PRIMARY", "ROADS": "SUPPORTING"}

    # Marathi & Hindi responsibility parsing
    assert parse_department_responsibility("आमच्या विभागाचा नाही; रस्ता विभाग") == "NOT_RESPONSIBLE"
    assert parse_department_responsibility("हमारे विभाग का नहीं") == "NOT_RESPONSIBLE"
    assert parse_department_responsibility("मुख्य जबाबदारी पाणी पुरवठा") == "PRIMARY"
    assert parse_department_responsibility("प्राथमिक जिम्मेदारी") == "PRIMARY"
    assert parse_department_responsibility("तपासणी आवश्यक") == "REQUIRES_INSPECTION"

    # Multiple incompatible PRIMARY claims -> conflict
    c_multi = build_supervisor_consolidation(
        primary_department_id=d1,
        children=[
            _child(d1, "WATER", "Primary responsible for site repair."),
            _child(d2, "ROADS", "Primary department for site repair."),
        ],
        approvals_count=0,
        supervisor_summary="Both claim primary ownership.",
    )
    assert any("PRIMARY" in x for x in c_multi["conflicts"])
    assert c_multi["coordination_outcome"] == "human_review_required"

    # All NOT_RESPONSIBLE -> conflict
    c_none = build_supervisor_consolidation(
        primary_department_id=d1,
        children=[
            _child(d1, "WATER", "Not our department."),
            _child(d2, "ROADS", "Outside our scope."),
        ],
        approvals_count=0,
        supervisor_summary="No owner accepted.",
    )
    assert any("All investigated departments declined" in x for x in c_none["conflicts"])

    # Circular dependencies
    assert detect_circular_dependencies([("A", "B"), ("B", "C"), ("C", "A")]) is True
    assert detect_circular_dependencies([("ROAD_REPAIR", "WATER_FIX")]) is False


def test_d1_17_stable_delegation_key_is_independent_of_tool_call_id() -> None:
    gid = uuid.uuid4()
    k1 = stable_delegation_idempotency_key(
        grievance_id=gid, target_department_code="water", brief="Check valve leak"
    )
    k2 = stable_delegation_idempotency_key(
        grievance_id=gid, target_department_code="WATER", brief="check   valve   leak"
    )
    k3 = stable_delegation_idempotency_key(
        grievance_id=gid, target_department_code="WATER", brief="Inspect updated photo"
    )
    assert k1 == k2
    assert k1 != k3


def test_d1_13_14_16_coordinate_task_returns_consolidation_and_enforces_sensitivity() -> None:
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
            return ModelTurnResponse(text="Restricted review escalated to human supervisor.")

    class _CatRepo:
        def load_catalogue(self, _u: uuid.UUID) -> ClassificationCatalogue:
            return ClassificationCatalogue(
                catalogue_version="v1",
                categories=[],
                jurisdictions=[],
                departments=[
                    CatalogueDepartmentEntry(
                        department_id=d_water,
                        source_department_id="WATER",
                        department_name="Water Supply",
                        service_scope="Water",
                    )
                ],
            )

    class _Repo:
        def __init__(self) -> None:
            self.assignments: dict[uuid.UUID, AiTaskAssignmentRecord] = {}
            self.g_id = uuid.uuid4()

        def get_grievance_sensitivity_flags(self, _u: uuid.UUID, _gid: uuid.UUID):
            return (True, True)

        def create_supervisor_root_assignment(
            self, uid: uuid.UUID, **kw: Any
        ) -> AiTaskAssignmentRecord:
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

        def update_assignment_state(
            self, _u: uuid.UUID, aid: uuid.UUID, **kw: Any
        ) -> AiTaskAssignmentRecord:
            cur = self.assignments[aid]
            upd = cur.model_copy(
                update={
                    k: v for k, v in kw.items() if v is not None and k in type(cur).model_fields
                }
            )
            self.assignments[aid] = upd
            return upd

        def list_approvals(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

        def list_execution_events(self, *_a: Any, **_kw: Any) -> list[Any]:
            return []

    class _NoExec:
        def execute_work_item(self, *a: Any, **kw: Any) -> DepartmentWorkExecutionRecord:
            raise AssertionError("Should not execute child")

    svc = SupervisorCoordinationService(
        phase4_repo=_Repo(),  # type: ignore[arg-type]
        catalogue_repo=_CatRepo(),  # type: ignore[arg-type]
        work_executor=_NoExec(),  # type: ignore[arg-type]
        transport=_Transport(),  # type: ignore[arg-type]
        settings=Settings(llm_provider="gemini", llm_model="gemini-3.5-flash-lite"),
    )
    res = svc.coordinate_task(
        AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@example.com"),
        SupervisorCoordinateRequest(
            grievance_ref_or_id="LS-2026-SENS1",
            objective="Sensitive grievance requiring restricted review.",
        ),
    )
    assert res.consolidation is not None
    assert res.consolidation["requires_human_review"] is True
    assert res.consolidation["coordination_outcome"] == "human_review_required"
    assert res.root_assignment.status == "blocked"
    assert res.created_approvals == []
    assert "restricted review" in res.consolidation["citizen_safe_progress_summary"].lower()
