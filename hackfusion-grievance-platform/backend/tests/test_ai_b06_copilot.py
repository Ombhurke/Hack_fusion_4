"""Tests for B06 Officer Investigation Copilot."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


def _make_client(uid: uuid.UUID | None = None) -> tuple[TestClient, uuid.UUID]:
    actor_id = uid or uuid.uuid4()
    app = create_app(Settings())
    citizen = AuthenticatedCitizen(user_id=actor_id, email="officer@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app), actor_id


def test_b06_officer_brief_succeeds_and_separates_internal_notes_from_reply() -> None:
    client, officer_id = _make_client()
    resp = client.post(
        "/api/v1/ai/case/copilot/brief",
        headers={"X-Actor-Scope": "officer"},
        json={
            "grievance_id": "grv-500",
            "assigned_officer_user_id": str(officer_id),
            "department_code": "DEPT-WATER",
            "title": "Water main burst near school",
            "description": "Continuous water leak flooding street.",
            "internal_notes": ["CONFIDENTIAL_INTERNAL_NOTE_DO_NOT_EXPOSE"],
            "evidence_summaries": ["Water pooling observed"],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_draft_only"] is True
    assert "SOP-WATER-01" in data["sop_references"][0]
    assert "CONFIDENTIAL_INTERNAL_NOTE_DO_NOT_EXPOSE" not in data["draft_citizen_reply"]


def test_b06_denies_citizen_and_unassigned_officer() -> None:
    client, _officer_id = _make_client()
    citizen_resp = client.post(
        "/api/v1/ai/case/copilot/brief",
        headers={"X-Actor-Scope": "citizen"},
        json={
            "grievance_id": "grv-500",
            "title": "Water leak",
            "description": "Water leak on road.",
        },
    )
    assert citizen_resp.status_code == 403

    unassigned_resp = client.post(
        "/api/v1/ai/case/copilot/brief",
        headers={"X-Actor-Scope": "officer"},
        json={
            "grievance_id": "grv-500",
            "assigned_officer_user_id": str(uuid.uuid4()),
            "title": "Water leak",
            "description": "Water leak on road.",
        },
    )
    assert unassigned_resp.status_code == 403
