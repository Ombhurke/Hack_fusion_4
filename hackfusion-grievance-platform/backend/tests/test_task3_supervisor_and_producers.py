"""Tests for Task 3 continuation triggers, dynamic model/SOP resolution, and
structural supervisor escalation + idempotency."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.ai_case.copilot_service import normalize_sop_department_code
from app.features.department_ai.classification_schemas import GrievanceTriageRunRecord
from app.features.department_ai.classification_service import (
    resolve_classifier_provider_and_model,
    should_escalate_to_supervisor,
)
from app.features.department_ai.model_client import resolve_runtime_provider_and_model
from app.jobs.workflow_worker import ClaimedWorkflowJob, PostgresWorkflowWorker


def _make_triage(**overrides: object) -> GrievanceTriageRunRecord:
    now = datetime.now(UTC)
    base: dict[str, object] = {
        "id": uuid4(),
        "grievance_id": uuid4(),
        "tracking_ref": "LS-2026-SUP",
        "grievance_title": "Test grievance",
        "grievance_status": "TRIAGED",
        "grievance_version": 1,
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
        "validation_outcome": "VALIDATED",
        "requires_human_review": False,
        "dispatch_status": "DISPATCHED_TO_EMPLOYEE",
        "human_review_status": "NONE",
        "created_at": now,
        "updated_at": now,
    }
    base.update(overrides)
    return GrievanceTriageRunRecord(**base)  # type: ignore[arg-type]


def test_should_escalate_to_supervisor_uses_structural_signals_only() -> None:
    routine = _make_triage(rationale="Single-department water pressure issue.")
    assert should_escalate_to_supervisor(routine) is False

    ambiguous = _make_triage(validation_outcome="AMBIGUOUS")
    assert should_escalate_to_supervisor(ambiguous) is True

    cross_dept = _make_triage(
        rationale="Issue spans multiple department responsibilities (pipe leak and road surface)."
    )
    assert should_escalate_to_supervisor(cross_dept) is True

    failed = _make_triage(classification_status="FAILED", validation_outcome="AMBIGUOUS")
    assert should_escalate_to_supervisor(failed) is False


def test_runtime_provider_and_model_resolver_single_source_of_truth() -> None:
    explicit = Settings(llm_provider="gemini", llm_model="gemini-2.5-pro")
    assert resolve_runtime_provider_and_model(explicit) == ("google_gemini", "gemini-2.5-pro")
    assert resolve_classifier_provider_and_model(explicit) == ("google_gemini", "gemini-2.5-pro")

    openai_cfg = Settings(llm_provider="openai", llm_model="")
    provider, model = resolve_runtime_provider_and_model(openai_cfg)
    assert provider == "openai_compatible"
    assert model  # resolved dynamically from PROVIDER_CATALOG


def test_sop_department_code_matches_official_directory_without_d004_misroute() -> None:
    assert normalize_sop_department_code("D001") == "DEPT-ROADS"
    assert normalize_sop_department_code("D002") == "DEPT-WATER"
    assert normalize_sop_department_code("D003") == "DEPT-SANITATION"
    # D004 is Public Health Department — must NOT map to electricity or sanitation SOPs.
    assert normalize_sop_department_code("D004") == "D004"
    # D005 is Electricity Distribution Department.
    assert normalize_sop_department_code("D005") == "DEPT-ELECTRICAL"


def test_worker_supervisor_trigger_uses_real_idempotency_key_field() -> None:
    worker = PostgresWorkflowWorker(settings=Settings())
    grievance_id = uuid4()
    job = ClaimedWorkflowJob(
        id=uuid4(),
        job_type="classify_and_route_grievance",
        grievance_id=grievance_id,
        workflow_run_id=uuid4(),
        idempotency_key=f"cls:{grievance_id}",
        attempt_count=1,
        lease_owner="test-worker",
        lease_until=None,
    )
    triage = _make_triage(grievance_id=grievance_id, validation_outcome="AMBIGUOUS")
    actor = AuthenticatedCitizen(user_id=uuid4(), email="")
    mock_sup = MagicMock()
    with patch(
        "app.features.department_ai.supervisor_coordination_service."
        "build_supervisor_coordination_service",
        return_value=mock_sup,
    ):
        worker._maybe_trigger_supervisor_coordination(actor, job, triage)

    mock_sup.coordinate_task.assert_called_once()
    req = mock_sup.coordinate_task.call_args.args[1]
    assert req.idempotency_key == f"auto-sup:{grievance_id}:v1"
    assert "idempotency_key=" not in req.objective
    assert isinstance(SimpleNamespace(req=req).req.grievance_ref_or_id, str)
