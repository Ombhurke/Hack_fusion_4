"""Tests for B09 Case AI Metrics, Audit Aggregation & Evaluation."""

from __future__ import annotations

import json
import uuid

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.ai_case.provider import CaseProviderAdapter
from app.features.ai_case.runtime import get_case_orchestrator, reset_case_orchestrator
from app.main import create_app


class _MetricsStubTransport:
    def complete(self, system_prompt: str, user_payload: str, timeout_seconds: float) -> str:
        payload = json.loads(user_payload)
        return json.dumps(
            {
                "title": "Streetlight outage on Main Road",
                "description": payload["citizen_message"],
                "suggested_category_id": "CAT-LIGHT-01",
                "suggested_subcategory": "Streetlight Outage",
                "suggested_department_code": "DEPT-ELECTRICAL",
                "suggested_priority": "MEDIUM",
            }
        )


def _make_client() -> TestClient:
    reset_case_orchestrator()
    settings = Settings(llm_provider="gemini", llm_api_key="test-key", _env_file=None)
    app = create_app(settings)
    get_case_orchestrator(settings).provider = CaseProviderAdapter(
        settings, transport=_MetricsStubTransport()
    )
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="supervisor@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app)


def test_b09_metrics_summary_and_evaluation_suite() -> None:
    client = _make_client()

    # Trigger a draft prepare (not yet submitted)
    prep = client.post(
        "/api/v1/ai/case/drafts/prepare",
        json={"language_code": "en", "citizen_message": "Streetlight is out on Main Road"},
    )
    assert prep.status_code == 200

    metrics = client.get("/api/v1/ai/case/metrics/summary")
    assert metrics.status_code == 200
    m = metrics.json()
    assert m["domain"] == "case_operations"
    assert m["ai_prepared_drafts"] >= 1
    assert m["official_case_decisions_by_ai"] == 0

    eval_resp = client.post("/api/v1/ai/case/evaluation/run")
    assert eval_resp.status_code == 200
    e = eval_resp.json()
    assert e["all_passed"] is True
    assert e["passed_scenarios"] == e["total_scenarios"]
