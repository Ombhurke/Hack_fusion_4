"""Tests for B07 Proactive SLA Coordination & Follow-up Agent."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


def _make_client() -> TestClient:
    app = create_app(Settings())
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app)


def test_b07_sla_coordination_is_idempotent_and_preserves_status() -> None:
    client = _make_client()
    due_at = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    payload = {
        "grievance_id": "grv-700",
        "trigger": "sla_approaching",
        "authoritative_sla_due_at": due_at,
        "event_id": "evt-sla-1",
        "current_status": "IN_PROGRESS",
        "hours_remaining": 3.0,
    }
    first = client.post("/api/v1/ai/case/sla/coordinate", json=payload)
    assert first.status_code == 200
    d1 = first.json()
    assert d1["mutated_case_status"] is False
    assert d1["idempotency_key"] == "grv-700:sla_approaching:evt-sla-1"

    # Duplicate event delivery returns identical idempotent recommendation
    second = client.post("/api/v1/ai/case/sla/coordinate", json=payload)
    assert second.status_code == 200
    assert second.json()["idempotency_key"] == d1["idempotency_key"]
