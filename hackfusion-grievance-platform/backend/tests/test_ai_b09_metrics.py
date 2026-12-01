"""Tests for B09 Case AI Metrics, Audit Aggregation & Evaluation."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


def _make_client() -> TestClient:
    app = create_app(Settings())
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
