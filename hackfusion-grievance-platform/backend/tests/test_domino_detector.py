"""Tests for #3 Cross-Department Domino Effect Detector."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app
from app.services.domino_detector_service import (
    detect_domino_dependency,
    recommend_sequence,
)


def test_recommend_sequence_subsurface_before_surface() -> None:
    seq = recommend_sequence(
        "Roads & PWD",
        "ROAD_POTHOLE",
        "Water Supply",
        "WATER_PIPE_LEAK",
    )
    assert "Water Supply" in seq
    assert "BEFORE" in seq
    assert "Roads & PWD" in seq


def test_detect_domino_dependency_within_100m_and_21_days() -> None:
    peer_id = uuid.uuid4()
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = (
        peer_id,
        "GRV-2026-0102",
        "Water Supply",
        "WATER_PIPE_LEAK",
        22,
    )

    res = detect_domino_dependency(
        mock_conn,
        grievance_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        department_name="Roads & PWD",
        category_id="ROAD_POTHOLE",
        latitude=19.1615,
        longitude=77.3112,
        created_at=datetime(2026, 12, 25, 10, 0, tzinfo=UTC),
    )

    assert res.has_cross_dept_dependency is True
    assert res.peer_grievance_id == peer_id
    assert res.peer_tracking_ref == "GRV-2026-0102"
    assert res.peer_department_name == "Water Supply"
    assert res.distance_meters == 22
    assert "Resolve Water Supply BEFORE Roads & PWD" in (res.recommended_sequence or "")
    assert "Joint Action" in (res.coordination_reason or "")


def test_domino_check_endpoint_returns_coordination_alert() -> None:
    staff_id = uuid.uuid4()
    grievance_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    peer_id = uuid.uuid4()
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.side_effect = [
        (1,),
        (grievance_id, dept_id, "Roads & PWD", "ROAD_POTHOLE", now, False, 19.1615, 77.3112),
        (peer_id, "GRV-2026-0102", "Water Supply", "WATER_PIPE_LEAK", 30),
    ]

    @contextmanager
    def _fake_rls(_user_id, _settings):
        yield mock_conn

    settings = Settings(supabase_url="https://example.supabase.co")
    app = create_app(settings=settings)
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=staff_id, email="officer@example.com"
    )
    client = TestClient(app)

    with patch("app.services.domino_detector_service.open_rls_transaction", _fake_rls):
        resp = client.get("/api/v1/officer/grievances/GRV-2026-0200/domino-check")

    assert resp.status_code == 200
    body = resp.json()
    assert body["has_cross_dept_dependency"] is True
    assert body["peer_tracking_ref"] == "GRV-2026-0102"
    assert body["distance_meters"] == 30
