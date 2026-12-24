"""Tests for #4 Vulnerable-Landmark Priority Multiplier & #5 Live Ward Queue Window."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app
from app.services.civic_impact_service import assess_vulnerable_proximity
from app.services.ward_queue_service import get_citizen_ward_queue_status


def test_vulnerable_landmark_boost_within_100m_of_school() -> None:
    # ~40m from ZP Primary School, Vazirabad (19.1615, 77.3112)
    risk = assess_vulnerable_proximity(19.1618, 77.3114)
    assert risk.has_vulnerable_proximity is True
    assert risk.nearest_landmark_type == "school"
    assert risk.distance_meters is not None and risk.distance_meters <= 100
    assert risk.risk_multiplier == 2.0
    assert "Public Safety Boost" in (risk.risk_boost_reason or "")


def test_vulnerable_landmark_none_when_far_away_or_missing_coords() -> None:
    assert assess_vulnerable_proximity(None, None).has_vulnerable_proximity is False
    # Far outside 250m radius
    far = assess_vulnerable_proximity(19.2500, 77.4500)
    assert far.has_vulnerable_proximity is False
    assert far.risk_multiplier == 1.0


def test_ward_queue_status_endpoint_returns_privacy_safe_position() -> None:
    citizen_id = uuid.uuid4()
    grievance_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    sla_due = datetime.now(UTC) + timedelta(days=2)
    created_at = datetime.now(UTC) - timedelta(hours=5)

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.side_effect = [
        (
            grievance_id,
            "GRV-2026-0042",
            dept_id,
            "Sanitation & Solid Waste",
            jur_id,
            "Nanded",
            "IN_PROGRESS",
            "MEDIUM",
            sla_due,
            created_at,
        ),
        (7, 2, 1),
    ]

    @contextmanager
    def _fake_rls(_user_id, _settings):
        yield mock_conn

    settings = Settings(supabase_url="https://example.supabase.co")
    app = create_app(settings=settings)
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=citizen_id, email="citizen@example.com"
    )
    client = TestClient(app)

    with patch("app.services.ward_queue_service.open_rls_transaction", _fake_rls):
        resp = client.get("/api/v1/grievances/GRV-2026-0042/queue-status")

    assert resp.status_code == 200
    body = resp.json()
    assert body["tracking_ref"] == "GRV-2026-0042"
    assert body["queue_position"] == 2
    assert body["total_active_in_ward"] == 7
    assert body["higher_urgency_ahead"] == 1
    assert "Tomorrow" in body["expected_visit_window"]
    assert "1 higher-urgency safety case ahead" in body["transparency_note"]


def test_ward_queue_status_terminal_case() -> None:
    citizen_id = uuid.uuid4()
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = (
        uuid.uuid4(),
        "GRV-2026-0099",
        uuid.uuid4(),
        "Water Supply",
        None,
        None,
        "RESOLVED",
        "HIGH",
        None,
        datetime.now(UTC),
    )

    @contextmanager
    def _fake_rls(_user_id, _settings):
        yield mock_conn

    with patch("app.services.ward_queue_service.open_rls_transaction", _fake_rls):
        res = get_citizen_ward_queue_status(
            AuthenticatedCitizen(user_id=citizen_id, email="c@example.com"),
            "GRV-2026-0099",
            Settings(),
        )

    assert res.queue_position is None
    assert res.expected_visit_window == "Completed"
