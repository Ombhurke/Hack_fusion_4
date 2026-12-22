"""Regression tests for D1 Batch C Final Fixes (C-01, C-02, C-03, C-04)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.features.department_ai.agent_ops_routes import (
    PlaygroundPreviewRequest,
    PromoteFeedbackRequest,
    promote_agent_feedback,
    run_live_isolated_playground,
)
from app.features.department_ai.historical_case_retrieval import (
    HistoricalEmbeddingIndexEntry,
    load_historical_embedding_index,
    save_historical_embedding_index,
)
from app.features.department_ai.model_client import ModelRuntimeError, ModelTurnResponse
from app.features.department_ai.operations_schemas import (
    ConnectorHealthSummary,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    QueueHealthSummary,
)


class _AdminOpsSvc:
    def get_dashboard(self, _actor: Any, department_id: Any = None) -> OperationsDashboardResponse:
        _ = department_id
        return OperationsDashboardResponse(
            scope="platform_admin",
            queue_health=QueueHealthSummary(status="healthy"),
            knowledge_health=KnowledgeHealthSummary(status="healthy"),
            connector_health=ConnectorHealthSummary(),
            employees=[],
        )


def test_c01_live_playground_uses_complete_turn_and_typed_error() -> None:
    admin = AuthenticatedCitizen(user_id=uuid.uuid4(), email="admin@gov.in")
    captured: dict[str, Any] = {}

    def _fake_complete_turn(self: Any, **kwargs: Any) -> ModelTurnResponse:
        captured.update(kwargs)
        return ModelTurnResponse(text="Sandbox assessment complete.")

    with patch(
        "app.features.department_ai.model_client.HttpxDepartmentModelTransport.complete_turn",
        _fake_complete_turn,
    ):
        res = run_live_isolated_playground(
            payload=PlaygroundPreviewRequest(
                department_code="D002",
                synthetic_complaint="Low water pressure near school",
            ),
            actor=admin,
            ops_svc=_AdminOpsSvc(),  # type: ignore[arg-type]
        )
    assert res["provider_available"] is True
    assert res["model_response"] == "Sandbox assessment complete."
    assert "model" in captured
    assert "max_tokens" in captured
    assert "model_name" not in captured

    def _fake_error(self: Any, **kwargs: Any) -> ModelTurnResponse:
        raise ModelRuntimeError("PROVIDER_UNAVAILABLE", "Upstream timeout")

    with patch(
        "app.features.department_ai.model_client.HttpxDepartmentModelTransport.complete_turn",
        _fake_error,
    ):
        err_res = run_live_isolated_playground(
            payload=PlaygroundPreviewRequest(
                department_code="D002",
                synthetic_complaint="Low water pressure near school",
            ),
            actor=admin,
            ops_svc=_AdminOpsSvc(),  # type: ignore[arg-type]
        )
    assert err_res["provider_available"] is False
    assert "PROVIDER_UNAVAILABLE" in err_res["error_summary"]


def test_c02_promote_feedback_rejects_plain_officer() -> None:
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@d002.gov.in")
    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=None,
        ),
        pytest.raises(HTTPException) as exc,
    ):
        promote_agent_feedback(
            feedback_id="fb-1",
            payload=PromoteFeedbackRequest(department_id="D002"),
            actor=officer,
        )
    assert exc.value.status_code == 403


def test_c03_vector_index_roundtrip_and_tools_dynamic_mode(tmp_path: Path) -> None:
    idx_file = tmp_path / "hist_idx.json"
    entry = HistoricalEmbeddingIndexEntry(
        grievance_id="H-1",
        department_id="D002",
        category_id="CAT_WATER",
        content_sha256="abc123",
        embedding_model="gemini-embedding-001",
        embedding_version="v1beta",
        dimensions=3,
        vector=(0.8, 0.2, 0.0),
        broad_location_taluka="Nanded",
        broad_location_locality="Sector 4",
        status="Resolved",
        resolution_summary="Repaired valve.",
        sla_days=3,
    )
    save_historical_embedding_index([entry], idx_file)
    loaded = load_historical_embedding_index(idx_file)
    assert len(loaded) == 1
    assert loaded[0].grievance_id == "H-1"
    assert loaded[0].vector == (0.8, 0.2, 0.0)

    tools_src = Path("app/features/department_ai/tools.py").read_text(encoding="utf-8")
    assert '"retrieval_mode": retrieval_mode' in tools_src
    assert "load_historical_embedding_index" in tools_src


def test_c04_memory_repo_references_new_tables() -> None:
    src = Path("app/features/department_ai/agent_memory_repository.py").read_text(encoding="utf-8")
    assert "app.agent_memory_records" in src
    assert "app.proactive_scan_state" in src
