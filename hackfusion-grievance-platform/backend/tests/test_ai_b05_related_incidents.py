"""Tests for B05 Duplicate and Related-Incident Detection."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


def _make_client() -> TestClient:
    app = create_app(Settings())
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app)


def test_b05_detects_same_citizen_duplicate_and_multi_citizen_incident() -> None:
    client = _make_client()
    now = datetime.now(UTC).isoformat()
    resp = client.post(
        "/api/v1/ai/case/related-incidents/detect",
        json={
            "source_grievance_id": "grv-src",
            "source_citizen_user_id": "cit-1",
            "category_id": "CAT-WATER-01",
            "title": "Broken water main on Station Road",
            "description": "Large water pipe leaking heavily near Station Road bus stop.",
            "broad_locality": "Station Road",
            "latitude": 19.1383,
            "longitude": 77.3210,
            "created_at": now,
            "candidates": [
                {
                    "grievance_id": "grv-dup",
                    "grievance_reference": "LS-1001",
                    "citizen_user_id": "cit-1",
                    "category_id": "CAT-WATER-01",
                    "title": "Water main broken on Station Road",
                    "description": "Water pipe leaking heavily near Station Road bus stop.",
                    "broad_locality": "Station Road",
                    "latitude": 19.1384,
                    "longitude": 77.3211,
                    "created_at": now,
                },
                {
                    "grievance_id": "grv-multi",
                    "grievance_reference": "LS-1002",
                    "citizen_user_id": "cit-2",
                    "category_id": "CAT-WATER-01",
                    "title": "Heavy water leakage near bus stop",
                    "description": "Water pipe burst at Station Road bus stop.",
                    "broad_locality": "Station Road",
                    "latitude": 19.1385,
                    "longitude": 77.3212,
                    "created_at": now,
                },
                {
                    "grievance_id": "grv-other-loc",
                    "grievance_reference": "LS-1003",
                    "citizen_user_id": "cit-3",
                    "category_id": "CAT-WATER-01",
                    "title": "Water pipe leaking heavily",
                    "description": "Water pipe leaking heavily near market.",
                    "broad_locality": "Cidco",
                    "latitude": 19.1800,
                    "longitude": 77.3600,
                    "created_at": now,
                },
            ],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["preserve_individual_references"] is True
    assert data["auto_merged"] is False
    by_id = {item["target_grievance_id"]: item for item in data["suggestions"]}
    assert by_id["grv-dup"]["match_type"] == "same_citizen_duplicate"
    assert by_id["grv-multi"]["match_type"] == "multi_citizen_same_incident"
    assert by_id["grv-other-loc"]["match_type"] == "similar_different_location"
