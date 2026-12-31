"""Tests for B08 Resolution Verification & Dispute Assistance (authoritative DB derived)."""

from __future__ import annotations

import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


class _FakeResult:
    def __init__(self, row=None, rows=None) -> None:
        self._row = row
        self._rows = rows if rows is not None else []

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, responses: list[_FakeResult]) -> None:
        self._responses = list(responses)
        self._supports_lifecycle_evidence = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def execute(self, sql: str, _params=None):
        if "to_regclass" in sql.lower():
            return _FakeResult(row=(True,))
        return self._responses.pop(0) if self._responses else _FakeResult()


def _make_client(owner_id: uuid.UUID) -> TestClient:
    app = create_app(Settings(database_url="postgresql://synthetic/test"))
    citizen = AuthenticatedCitizen(user_id=owner_id, email="cit@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app)


def test_b08_verifies_resolution_and_flags_unresolved_dispute() -> None:
    owner_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    g_ok = uuid.uuid4()
    g_dispute = uuid.uuid4()
    att_ok = uuid.uuid4()
    ev_comp = uuid.uuid4()
    client = _make_client(owner_id)

    conn_ok = _FakeConn(
        [
            _FakeResult(
                row=(
                    g_ok,
                    "LS-2026-800",
                    owner_id,
                    dept_id,
                    jur_id,
                    "RESOLVED",
                    "Deep pothole on Station Road",
                    "Large pothole near Station Road bus stop.",
                )
            ),
            _FakeResult(rows=[]),
            _FakeResult(
                row=(
                    att_ok,
                    "Patched the pothole on Station Road with cold-mix asphalt.",
                    "APPROVED",
                )
            ),
            _FakeResult(rows=[(ev_comp,)]),
        ]
    )
    with patch(
        "app.features.ai_case.resolution_service.open_rls_transaction",
        return_value=conn_ok,
    ):
        ok_resp = client.post(
            "/api/v1/ai/case/resolution/verify",
            json={
                "grievance_id": str(g_ok),
                "original_title": "Client ignored",
                "original_description": "Client ignored",
            },
        )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["recommends_reopen_or_dispute"] is False
    assert ok_resp.json()["official_status_changed"] is False

    conn_dispute = _FakeConn(
        [
            _FakeResult(
                row=(
                    g_dispute,
                    "LS-2026-801",
                    owner_id,
                    dept_id,
                    jur_id,
                    "RESOLVED",
                    "Broken water pipe",
                    "Water pipe leaking outside house 12.",
                )
            ),
            _FakeResult(rows=[]),
            _FakeResult(row=(uuid.uuid4(), "Inspected street area.", "APPROVED")),
            _FakeResult(rows=[]),
        ]
    )
    with patch(
        "app.features.ai_case.resolution_service.open_rls_transaction",
        return_value=conn_dispute,
    ):
        dispute_resp = client.post(
            "/api/v1/ai/case/resolution/verify",
            json={
                "grievance_id": str(g_dispute),
                "original_title": "Client ignored",
                "original_description": "Client ignored",
                "citizen_feedback_note": "Pipe is still leaking, not fixed.",
            },
        )
    assert dispute_resp.status_code == 200
    d2 = dispute_resp.json()
    assert d2["recommends_reopen_or_dispute"] is True
    assert d2["official_status_changed"] is False
    assert len(d2["unresolved_points"]) >= 2
