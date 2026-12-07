"""Tests for I7 Offline Field-Staff Capture & Idempotent Sync."""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.main import create_app

STAFF_ID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_STAFF_ID = UUID("99999999-9999-4999-8999-999999999999")
DEPT_A = UUID("22222222-2222-4222-8222-222222222222")
DEPT_B = UUID("33333333-3333-4333-8333-333333333333")
JUR_A = UUID("44444444-4444-4444-8444-444444444444")
JUR_B = UUID("55555555-5555-4555-8555-555555555555")
IDEMPOTENCY_KEY = UUID("66666666-6666-4666-8666-666666666666")
GRIEVANCE_ID = UUID("77777777-7777-4777-8777-777777777777")


class FakeCursor:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows or []

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, handler):
        self._handler = handler
        self.queries: list[str] = []

    def execute(self, sql: str, params=None):
        self.queries.append(" ".join(sql.split()))
        return self._handler(sql, params)

    @contextmanager
    def transaction(self):
        yield


def _client_with_auth(user_id: UUID = STAFF_ID) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=user_id,
        email="officer@loksuno.gov.in",
    )
    return TestClient(app)


def _valid_payload(**overrides) -> dict:
    base = {
        "idempotency_key": str(IDEMPOTENCY_KEY),
        "client_captured_at": "2026-11-30T08:15:00Z",
        "client_base_version": 1,
        "resolution_strategy": "FAIL_ON_CONFLICT",
        "title": "Broken water main near Market Road",
        "category_id": "CAT-WATER",
        "subcategory": "Pipeline Leak",
        "description": "Field inspection confirmed major water main leak near Ward 4 junction.",
        "jurisdiction_id": str(JUR_A),
        "locality": "Ward 4 Market Road",
    }
    base.update(overrides)
    return base


def test_i7_auth_fail_closed_and_department_jurisdiction_scope() -> None:
    app = create_app()
    anon_client = TestClient(app)
    assert anon_client.get("/api/v1/field-capture/staff-context").status_code == 401
    assert anon_client.post("/api/v1/field-capture/sync", json=_valid_payload()).status_code == 401

    client = _client_with_auth()

    # No active staff assignment -> 403 fail closed
    @contextmanager
    def _no_staff(_uid, settings=None):
        yield FakeConn(lambda _sql, _p: FakeCursor(row=None))

    with patch("app.services.field_capture_service.open_rls_transaction", _no_staff):
        assert client.get("/api/v1/field-capture/staff-context").status_code == 403
        assert client.post("/api/v1/field-capture/sync", json=_valid_payload()).status_code == 403

    # Officer scoped to DEPT_A & JUR_A attempting JUR_B -> 403
    @contextmanager
    def _officer_scope(_uid, settings=None):
        yield FakeConn(
            lambda sql, _p: (
                FakeCursor(row=("officer", DEPT_A, JUR_A, True))
                if "FROM app.staff_assignments" in sql
                else FakeCursor(
                    row=(
                        "CAT-WATER",
                        "Water Supply",
                        "Pipeline Leak",
                        DEPT_B,
                        "Water Department",
                        False,
                        3,
                        False,
                        False,
                        "HIGH",
                        False,
                    )
                )
                if "FROM app.category_master" in sql
                else FakeCursor(row=None)
            )
        )

    with patch("app.services.field_capture_service.open_rls_transaction", _officer_scope):
        assert (
            client.post(
                "/api/v1/field-capture/sync",
                json=_valid_payload(jurisdiction_id=str(JUR_B)),
            ).status_code
            == 403
        )
        # Officer scoped to DEPT_A attempting category owned by DEPT_B -> 403
        assert client.post("/api/v1/field-capture/sync", json=_valid_payload()).status_code == 403


def test_i7_invalid_payload_and_c1_attachment_validation() -> None:
    client = _client_with_auth()
    # Disallowed MIME type (.exe) -> 422
    bad_mime = _valid_payload(
        attachments=[
            {
                "filename": "payload.exe",
                "mime_type": "application/x-msdownload",
                "byte_size": 1024,
                "sha256": "a" * 64,
                "upload_status": "LOCAL_QUEUED_NOT_UPLOADED",
            }
        ]
    )
    assert client.post("/api/v1/field-capture/sync", json=bad_mime).status_code == 422

    # Oversized attachment (> 10 MiB) -> 422
    too_large = _valid_payload(
        attachments=[
            {
                "filename": "photo.jpg",
                "mime_type": "image/jpeg",
                "byte_size": 11 * 1024 * 1024,
                "sha256": "b" * 64,
                "upload_status": "LOCAL_QUEUED_NOT_UPLOADED",
            }
        ]
    )
    assert client.post("/api/v1/field-capture/sync", json=too_large).status_code == 422


def test_i7_idempotent_accept_duplicate_and_stale_version_conflict() -> None:
    payload = _valid_payload()
    digest = hashlib.sha256(
        json.dumps(
            {
                "title": payload["title"],
                "category_id": payload["category_id"],
                "subcategory": payload["subcategory"],
                "description": payload["description"],
                "jurisdiction_id": payload["jurisdiction_id"],
                "locality": payload["locality"],
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    accepted_at = datetime(2026, 11, 30, 8, 20, tzinfo=UTC)
    store: dict[str, tuple] = {}
    recorded_conns: list[FakeConn] = []

    def _handler(sql: str, params):
        if "FROM app.staff_assignments" in sql:
            return FakeCursor(row=("officer", DEPT_A, JUR_A, True))
        if "FROM app.category_master" in sql:
            return FakeCursor(
                row=(
                    "CAT-WATER",
                    "Water Supply",
                    "Pipeline Leak",
                    DEPT_A,
                    "Water Department",
                    False,
                    3,
                    False,
                    False,
                    "HIGH",
                    False,
                )
            )
        if "SELECT name FROM app.jurisdictions" in sql:
            return FakeCursor(row=("Nanded",))
        if "FROM app.department_sla_calendars" in sql:
            return FakeCursor(
                row=("MAHARASHTRA-DEFAULT-V1", "Asia/Kolkata", [1, 2, 3, 4, 5], False)
            )
        if "FROM app.holiday_calendars" in sql:
            return FakeCursor(rows=[])
        if "FROM app.field_capture_idempotency i" in sql:
            return FakeCursor(row=store.get("entry"))
        if "INSERT INTO app.grievances" in sql:
            return FakeCursor(row=(GRIEVANCE_ID, str(params[0]), accepted_at, accepted_at))
        if "INSERT INTO app.grievance_status_history" in sql:
            return FakeCursor(row=(uuid.uuid4(), accepted_at))
        if "app.append_audit_event" in sql:
            return FakeCursor(row=(uuid.uuid4(),))
        if "INSERT INTO app.field_capture_idempotency" in sql:
            tracking_ref = params[3]
            store["entry"] = (
                STAFF_ID,
                GRIEVANCE_ID,
                tracking_ref,
                digest,
                1,
                accepted_at,
                payload["title"],
                "SUBMITTED",
                1,
            )
            return FakeCursor()
        return FakeCursor()

    @contextmanager
    def _fake_rls(_uid, settings=None):
        conn = FakeConn(_handler)
        recorded_conns.append(conn)
        yield conn

    client = _client_with_auth()
    with patch("app.services.field_capture_service.open_rls_transaction", _fake_rls):
        # 1. First sync -> 201 ACCEPTED
        resp1 = client.post("/api/v1/field-capture/sync", json=payload)
        assert resp1.status_code == 201
        assert resp1.json()["status"] == "ACCEPTED"
        tracking_ref = resp1.json()["tracking_ref"]
        assert tracking_ref.startswith("LS-")
        # Ensure real cm.sensitive column is queried (never non-existent cm.is_sensitive)
        cat_queries = [q for q in recorded_conns[-1].queries if "FROM app.category_master" in q]
        assert cat_queries and "is_sensitive" not in cat_queries[0]
        assert "cm.sensitive" in cat_queries[0]
        assert any("sla_due_at" in q for q in recorded_conns[-1].queries)
        assert any(
            "INSERT INTO app.grievance_private_details" in q for q in recorded_conns[-1].queries
        )
        assert any(
            "app.enqueue_grievance_classification_job" in q for q in recorded_conns[-1].queries
        )

        # 2. Exact retry -> 200 DUPLICATE_IDEMPOTENT (no duplicate created)
        resp2 = client.post("/api/v1/field-capture/sync", json=payload)
        assert resp2.status_code == 200
        assert resp2.json()["status"] == "DUPLICATE_IDEMPOTENT"
        assert resp2.json()["grievance_id"] == str(GRIEVANCE_ID)
        assert resp2.json()["tracking_ref"] == tracking_ref

        # 3. Server moved to version 2, client sends stale version 1 -> 409 CONFLICT
        old_entry = store["entry"]
        store["entry"] = (*old_entry[:-1], 2)
        resp_conflict = client.post("/api/v1/field-capture/sync", json=payload)
        assert resp_conflict.status_code == 409
        assert resp_conflict.json()["status"] == "CONFLICT"
        assert resp_conflict.json()["conflict_detail"]["server_version"] == 2
        assert resp_conflict.json()["conflict_detail"]["reason"] == "STALE_VERSION_CONFLICT"
