"""Tests for #2 90-Day Zombie-Fix Relapse Radar & Fix Durability Rate."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app
from app.services.relapse_radar_service import (
    compute_durability_metrics,
    detect_relapse_for_grievance,
)


def test_detect_relapse_within_50m_and_90_days() -> None:
    now = datetime(2026, 12, 24, 10, 0, 0, tzinfo=UTC)
    fixed_at = now - timedelta(days=19)
    prior_id = uuid.uuid4()

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = (
        prior_id,
        "GRV-2026-0012",
        fixed_at,
        18,
    )

    relapse = detect_relapse_for_grievance(
        mock_conn,
        grievance_id=uuid.uuid4(),
        category_id="ROAD_POTHOLE",
        latitude=19.1615,
        longitude=77.3112,
        created_at=now,
    )

    assert relapse.is_relapse is True
    assert relapse.prior_grievance_id == prior_id
    assert relapse.prior_tracking_ref == "GRV-2026-0012"
    assert relapse.distance_meters == 18
    assert relapse.survival_days == 19
    assert "Zombie-Fix Relapse" in (relapse.relapse_reason or "")
    assert "survived 19 days" in (relapse.relapse_reason or "")


def test_detect_relapse_returns_false_without_coords_or_match() -> None:
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = None

    assert (
        detect_relapse_for_grievance(
            mock_conn,
            grievance_id=uuid.uuid4(),
            category_id="ROAD_POTHOLE",
            latitude=None,
            longitude=None,
            created_at=datetime.now(UTC),
        ).is_relapse
        is False
    )
    assert (
        detect_relapse_for_grievance(
            mock_conn,
            grievance_id=uuid.uuid4(),
            category_id="ROAD_POTHOLE",
            latitude=19.16,
            longitude=77.31,
            created_at=datetime.now(UTC),
        ).is_relapse
        is False
    )


def test_compute_durability_metrics() -> None:
    summary = compute_durability_metrics(
        total_closed=10,
        relapsed_count=2,
        survival_days_list=[19, 25],
    )
    assert summary.durability_rate_pct == 80.0
    assert summary.avg_survival_days == 22.0


def test_relapse_check_endpoint_returns_relapse_context() -> None:
    staff_id = uuid.uuid4()
    grievance_id = uuid.uuid4()
    prior_id = uuid.uuid4()
    now = datetime(2026, 12, 24, 10, 0, 0, tzinfo=UTC)

    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.side_effect = [
        (1,),
        (grievance_id, "WATER_LEAK", now, False, 19.1615, 77.3112),
        (prior_id, "GRV-2026-0005", now - timedelta(days=12), 24),
    ]

    @contextmanager
    def _fake_rls(*_args, **_kwargs):
        yield mock_conn

    settings = Settings(supabase_url="https://example.supabase.co")
    app = create_app(settings=settings)
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=staff_id, email="officer@example.com"
    )
    client = TestClient(app)

    with patch("app.services.relapse_radar_service.open_rls_transaction", _fake_rls):
        resp = client.get("/api/v1/officer/grievances/GRV-2026-0088/relapse-check")

    assert resp.status_code == 200
    body = resp.json()
    assert body["is_relapse"] is True
    assert body["prior_tracking_ref"] == "GRV-2026-0005"
    assert body["survival_days"] == 12
    assert body["distance_meters"] == 24


def test_create_legacy_closed_record_persists_and_rejects_future_date() -> None:
    staff_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchone.return_value = ("officer",)

    @contextmanager
    def _fake_rls(*_args, **_kwargs):
        yield mock_conn

    settings = Settings(supabase_url="https://example.supabase.co")
    app = create_app(settings=settings)
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=staff_id, email="officer@example.com"
    )
    client = TestClient(app)

    past_closed = (datetime.now(UTC) - timedelta(days=15)).isoformat()
    with (
        patch("app.services.relapse_radar_service.open_rls_transaction", _fake_rls),
        patch("app.services.relapse_radar_service.open_backend_service_transaction", _fake_rls),
    ):
        resp = client.post(
            "/api/v1/officer/grievances/legacy-closed",
            json={
                "title": "Old pothole patched in Shivaji Nagar",
                "category_id": "ROAD_POTHOLE",
                "department_id": str(dept_id),
                "locality": "Shivaji Nagar",
                "latitude": 19.1615,
                "longitude": 77.3112,
                "closed_at": past_closed,
                "prior_reference": "NMC-2025-114",
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tracking_ref"].startswith("LEGACY-")
    assert body["status"] == "CLOSED"

    future_closed = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    with patch("app.services.relapse_radar_service.open_rls_transaction", _fake_rls):
        bad_resp = client.post(
            "/api/v1/officer/grievances/legacy-closed",
            json={
                "title": "Future date should fail",
                "category_id": "ROAD_POTHOLE",
                "department_id": str(dept_id),
                "locality": "Shivaji Nagar",
                "latitude": 19.1615,
                "longitude": 77.3112,
                "closed_at": future_closed,
            },
        )
    assert bad_resp.status_code == 422
