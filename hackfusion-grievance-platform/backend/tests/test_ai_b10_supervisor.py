"""Tests for B10 Supervisor Operations Dashboard & 21-Day Geographic Intelligence."""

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


def test_b10_supervisor_dashboard_enforces_privacy_suppression_and_map_states() -> None:
    client = _make_client()

    # Citizen must be denied (403)
    denied = client.post(
        "/api/v1/ai/case/supervisor/dashboard",
        headers={"X-Actor-Scope": "citizen"},
        json={"geo_clusters": []},
    )
    assert denied.status_code == 403

    resp = client.post(
        "/api/v1/ai/case/supervisor/dashboard",
        headers={"X-Actor-Scope": "supervisor"},
        json={
            "include_historical_demo": False,
            "geo_clusters": [
                {
                    "zone_code": "Z-LOW",
                    "zone_name": "Low Count Ward",
                    "total_count": 3,
                    "resolved_last_21d_count": 3,
                    "data_source_type": "operational",
                },
                {
                    "zone_code": "Z-RED",
                    "zone_name": "Station Road Zone",
                    "total_count": 8,
                    "overdue_or_critical_count": 2,
                    "data_source_type": "operational",
                },
                {
                    "zone_code": "Z-GREEN",
                    "zone_name": "Cidco North",
                    "total_count": 6,
                    "resolved_last_21d_count": 6,
                    "data_source_type": "operational",
                },
                {
                    "zone_code": "Z-DEMO",
                    "zone_name": "Historical Demo Zone",
                    "total_count": 10,
                    "resolved_last_21d_count": 10,
                    "data_source_type": "historical_demo",
                },
            ],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["suppressed_cells_count"] == 1
    by_zone = {c["zone_code"]: c for c in data["geo_cells"]}
    assert by_zone["Z-LOW"]["suppressed_for_privacy"] is True
    assert by_zone["Z-LOW"]["display_count"] is None
    assert by_zone["Z-LOW"]["map_state"] == "grey"
    assert by_zone["Z-RED"]["map_state"] == "red"
    assert by_zone["Z-GREEN"]["map_state"] == "green"
    assert "Z-DEMO" not in by_zone
