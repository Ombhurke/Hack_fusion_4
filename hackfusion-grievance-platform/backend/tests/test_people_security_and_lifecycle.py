"""Focused security, classification, lifecycle & cross-portal tests for Admin People."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from psycopg import errors

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.access_hierarchy.service import evaluate_access
from app.main import create_app


def _make_settings() -> Settings:
    return Settings(
        app_env="test",
        supabase_url="https://example.supabase.co",
        supabase_project_ref="example",
        supabase_publishable_key="sb_publishable_test",
        supabase_secret_key="sb_secret_test",
        database_url="postgresql://hackfusion_app:pw@localhost:5432/postgres",
    )


def _client_for(actor: AuthenticatedCitizen) -> TestClient:
    app = create_app(_make_settings())
    app.dependency_overrides[get_current_citizen] = lambda: actor
    app.dependency_overrides[get_settings] = _make_settings
    return TestClient(app)


def test_self_appointment_and_self_invite_denied_403(monkeypatch) -> None:
    admin_id = uuid.uuid4()
    admin_email = "admin.self@example.gov.in"
    client = _client_for(AuthenticatedCitizen(user_id=admin_id, email=admin_email))

    # Appoint self via /api/v1/admin/officers/appoint
    r1 = client.post(
        "/api/v1/admin/officers/appoint",
        json={
            "user_id": str(admin_id),
            "source_department_id": "D001",
            "jurisdiction_code": "JUR_1",
            "role": "officer",
            "reason": "Testing self-appointment denial",
        },
    )
    assert r1.status_code == 403

    # Invite self via email
    r2 = client.post(
        "/api/v1/admin/officers/invite",
        json={
            "email": f"  {admin_email.upper()}  ",
            "source_department_id": "D001",
            "jurisdiction_code": "JUR_1",
            "role": "officer",
        },
    )
    assert r2.status_code == 403

    # Invite returns same user_id as caller -> denied 403 before local appointment
    @contextmanager
    def _admin_tx(_uid, settings=None):
        conn = MagicMock()

        def _exec(sql: str, params=None):
            res = MagicMock()
            if "FROM app.platform_admins" in sql:
                res.fetchone.return_value = (True,)
            elif "app.admin_find_user_by_email" in sql:
                res.fetchone.return_value = None
            elif "FROM app.departments" in sql:
                res.fetchone.return_value = (uuid.uuid4(), uuid.uuid4())
            return res

        conn.execute.side_effect = _exec
        yield conn

    monkeypatch.setattr("app.services.admin_service.open_rls_transaction", _admin_tx)
    monkeypatch.setattr(
        "app.services.admin_service.httpx.post",
        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: {"id": str(admin_id)}),
    )
    r3 = client.post(
        "/api/v1/admin/officers/invite",
        json={
            "email": "alias.of.admin@example.gov.in",
            "source_department_id": "D001",
            "jurisdiction_code": "JUR_1",
            "role": "officer",
        },
    )
    assert r3.status_code == 403


def test_validation_rejects_short_reason_past_expiry_and_officer_without_jurisdiction() -> None:
    admin_id = uuid.uuid4()
    target_id = uuid.uuid4()
    client = _client_for(AuthenticatedCitizen(user_id=admin_id, email="admin@example.gov.in"))

    assert (
        client.post(
            "/api/v1/admin/officers/appoint",
            json={
                "user_id": str(target_id),
                "source_department_id": "D001",
                "jurisdiction_code": "JUR_1",
                "reason": "ab",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/admin/officers/appoint",
            json={
                "user_id": str(target_id),
                "source_department_id": "D001",
                "jurisdiction_code": "JUR_1",
                "expires_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/admin/officers/appoint",
            json={
                "user_id": str(target_id),
                "source_department_id": "D001",
                "jurisdiction_code": "JUR_1",
                "expires_at": "2030-01-01T12:00:00",  # naive timestamp rejected
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/admin/officers/appoint",
            json={
                "user_id": str(target_id),
                "source_department_id": "D001",
                "role": "officer",
            },
        ).status_code
        == 422
    )


def test_dept_scoped_admin_cannot_provision_other_dept_or_when_expired(monkeypatch) -> None:
    dept_admin_id = uuid.uuid4()
    target_id = uuid.uuid4()
    dept_a = uuid.uuid4()
    dept_b = uuid.uuid4()
    client = _client_for(AuthenticatedCitizen(user_id=dept_admin_id, email="da@example.gov.in"))

    state = {"rows": []}

    @contextmanager
    def _tx(_uid, settings=None):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value

        def _exec(sql: str, params=None):
            if "WHERE user_id = %s" in sql and "AND department_id = %s" in sql:
                # Only match Dept A if unexpired row configured
                if params and params[1] == dept_a:
                    cur.fetchall.return_value = state["rows"]
                else:
                    cur.fetchall.return_value = []
            elif "app.admin_provision_staff_role" in sql:
                cur.fetchone.return_value = (uuid.uuid4(),)
            return None

        cur.execute.side_effect = _exec
        yield conn

    monkeypatch.setattr("app.features.access_hierarchy.service.open_rls_transaction", _tx)
    monkeypatch.setattr(
        "app.features.access_hierarchy.service.is_active_platform_admin", lambda _c, _u: False
    )

    # Expired Dept A admin -> 403
    state["rows"] = [(datetime.now(UTC) - timedelta(minutes=5),)]
    r_exp = client.post(
        "/api/v1/access/provision-staff",
        json={
            "target_user_id": str(target_id),
            "assigned_role": "officer",
            "department_id": str(dept_a),
            "jurisdiction_id": str(uuid.uuid4()),
            "action": "ASSIGN",
            "reason": "Assign officer",
        },
    )
    assert r_exp.status_code == 403

    # Active Dept A admin attempting to manage Dept B -> 403
    state["rows"] = [(datetime.now(UTC) + timedelta(days=30),)]
    r_cross = client.post(
        "/api/v1/access/provision-staff",
        json={
            "target_user_id": str(target_id),
            "assigned_role": "officer",
            "department_id": str(dept_b),
            "jurisdiction_id": str(uuid.uuid4()),
            "action": "ASSIGN",
            "reason": "Cross department attempt",
        },
    )
    assert r_cross.status_code == 403

    # Active Dept A admin managing Dept A -> 200
    r_ok = client.post(
        "/api/v1/access/provision-staff",
        json={
            "target_user_id": str(target_id),
            "assigned_role": "officer",
            "department_id": str(dept_a),
            "jurisdiction_id": str(uuid.uuid4()),
            "action": "ASSIGN",
            "reason": "Valid dept A assignment",
        },
    )
    assert r_ok.status_code == 200

    # Deprecated supervisor role is rejected -> 422
    r_sup = client.post(
        "/api/v1/access/provision-staff",
        json={
            "target_user_id": str(target_id),
            "assigned_role": "supervisor",
            "department_id": str(dept_a),
            "action": "ASSIGN",
            "reason": "Removed supervisor role attempt",
        },
    )
    assert r_sup.status_code == 422


def test_directory_classification_supervisor_dept_admin_multirole_expired_and_503(
    monkeypatch,
) -> None:
    admin_id = uuid.uuid4()
    sup_id = uuid.uuid4()
    da_id = uuid.uuid4()
    exp_id = uuid.uuid4()
    d1 = uuid.uuid4()
    d2 = uuid.uuid4()
    j1 = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client_for(AuthenticatedCitizen(user_id=admin_id, email="admin@example.gov.in"))
    mode = {"v2": True}

    @contextmanager
    def _admin_tx(_uid, settings=None):
        conn = MagicMock()

        def _exec(sql: str, params=None):
            res = MagicMock()
            if "FROM app.platform_admins" in sql:
                res.fetchone.return_value = (True,)
            elif "FROM app.admin_list_people" in sql:
                if not mode["v2"]:
                    raise errors.UndefinedFunction("app.admin_list_people missing")
                res.fetchall.return_value = [
                    (
                        sup_id,
                        "Officer Only",
                        "sup@example.gov.in",
                        "Officer",
                        False,
                        ["officer"],
                        d1,
                        "Dept Alpha",
                        None,
                        None,
                        ["Dept Alpha"],
                        1,
                        "Active",
                        uuid.uuid4(),
                        [],
                        now,
                        3,
                    ),
                    (
                        da_id,
                        "Multi Role Admin",
                        "da@example.gov.in",
                        "Officer",
                        False,
                        ["admin", "officer"],
                        d1,
                        "Dept Alpha",
                        j1,
                        "Zone One",
                        ["Dept Alpha", "Dept Beta"],
                        2,
                        "Active",
                        uuid.uuid4(),
                        [],
                        now,
                        3,
                    ),
                    (
                        exp_id,
                        "Expired Staff",
                        "exp@example.gov.in",
                        "Officer",
                        False,
                        [],
                        d2,
                        "Dept Beta",
                        j1,
                        "Zone One",
                        [],
                        0,
                        "Expired",
                        uuid.uuid4(),
                        [],
                        now,
                        3,
                    ),
                ]
            return res

        conn.execute.side_effect = _exec
        yield conn

    monkeypatch.setattr("app.services.admin_service.open_rls_transaction", _admin_tx)

    resp = client.get("/api/v1/admin/users?user_type=staff")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    by_email = {i["email"]: i for i in body["items"]}
    assert by_email["sup@example.gov.in"]["staff_roles"] == ["officer"]
    assert by_email["sup@example.gov.in"]["user_type"] != "Citizen"
    assert by_email["da@example.gov.in"]["assigned_departments"] == ["Dept Alpha", "Dept Beta"]
    assert by_email["exp@example.gov.in"]["status"] == "Expired"

    # When new RPC missing, staff/dept_admin/expired return honest 503.
    mode["v2"] = False
    assert client.get("/api/v1/admin/users?user_type=dept_admin").status_code == 503
    assert client.get("/api/v1/admin/users?officer_status=expired").status_code == 503
    assert client.get("/api/v1/admin/users?user_type=supervisor").status_code == 422


def test_duplicate_invite_prevented_and_partial_failure_returns_user_id(monkeypatch) -> None:
    admin_id = uuid.uuid4()
    pending_id = uuid.uuid4()
    new_uid = uuid.uuid4()
    client = _client_for(AuthenticatedCitizen(user_id=admin_id, email="admin@example.gov.in"))
    state = {"existing": (pending_id, "pending@example.gov.in", True), "appoint_err": False}
    http_calls = []

    @contextmanager
    def _admin_tx(_uid, settings=None):
        conn = MagicMock()

        def _exec(sql: str, params=None):
            res = MagicMock()
            if "FROM app.platform_admins" in sql:
                res.fetchone.return_value = (True,)
            elif "FROM app.departments" in sql:
                res.fetchone.return_value = (uuid.uuid4(), uuid.uuid4())
            elif "app.admin_find_user_by_email" in sql:
                res.fetchone.return_value = state["existing"]
            elif "app.admin_appoint_officer" in sql:
                if state["appoint_err"]:
                    raise errors.SerializationFailure("concurrent conflict")
                res.fetchone.return_value = (uuid.uuid4(),)
            return res

        conn.execute.side_effect = _exec
        yield conn

    def _fake_post(*args, **kwargs):
        http_calls.append(kwargs.get("json"))
        return SimpleNamespace(status_code=200, json=lambda: {"id": str(new_uid)})

    monkeypatch.setattr("app.services.admin_service.open_rls_transaction", _admin_tx)
    monkeypatch.setattr("app.services.admin_service.httpx.post", _fake_post)

    # Pending invite exists -> 409 and NO external Auth call made
    r_dup = client.post(
        "/api/v1/admin/officers/invite",
        json={
            "email": "pending@example.gov.in",
            "source_department_id": "D001",
            "jurisdiction_code": "JUR_1",
        },
    )
    assert r_dup.status_code == 409
    assert str(pending_id) in r_dup.json()["detail"]
    assert len(http_calls) == 0

    # New invite succeeds at Auth, local assignment hits SerializationFailure -> 409 w/ user_id
    state["existing"] = None
    state["appoint_err"] = True
    r_partial = client.post(
        "/api/v1/admin/officers/invite",
        json={
            "email": "fresh@example.gov.in",
            "source_department_id": "D001",
            "jurisdiction_code": "JUR_1",
        },
    )
    assert r_partial.status_code == 409
    assert str(new_uid) in r_partial.json()["detail"]
    assert len(http_calls) == 1


def test_cross_portal_supervisor_citizen_and_unstaffed_scopes(monkeypatch) -> None:
    sup_id = uuid.uuid4()
    cit_id = uuid.uuid4()
    d1 = uuid.uuid4()
    j1 = uuid.uuid4()

    @contextmanager
    def _sup_tx(_uid, settings=None):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [("officer", None)]
        cur.fetchone.return_value = (False,)
        yield conn

    monkeypatch.setattr("app.features.access_hierarchy.service.open_rls_transaction", _sup_tx)
    assert evaluate_access(sup_id, "grievance:view_dept", _make_settings()).is_allowed
    assert not evaluate_access(sup_id, "grievance:supervisor_review", _make_settings()).is_allowed
    assert not evaluate_access(sup_id, "admin:manage_staff", _make_settings()).is_allowed

    @contextmanager
    def _cit_tx(_uid, settings=None):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = []
        cur.fetchone.return_value = (False,)
        yield conn

    monkeypatch.setattr("app.features.access_hierarchy.service.open_rls_transaction", _cit_tx)
    assert evaluate_access(cit_id, "grievance:view_own", _make_settings()).is_allowed
    assert not evaluate_access(cit_id, "grievance:view_dept", _make_settings()).is_allowed

    # Unstaffed scopes endpoint returns real data and rejects non-admin
    client = _client_for(AuthenticatedCitizen(user_id=uuid.uuid4(), email="admin@example.gov.in"))

    @contextmanager
    def _scope_tx(_uid, settings=None):
        conn = MagicMock()

        def _exec(sql: str, params=None):
            res = MagicMock()
            if "FROM app.platform_admins" in sql:
                res.fetchone.return_value = (True,)
            elif "app.admin_get_unstaffed_scopes" in sql:
                res.fetchall.return_value = [(d1, "Dept Alpha", j1, "Zone One", 1)]
            return res

        conn.execute.side_effect = _exec
        yield conn

    monkeypatch.setattr("app.services.admin_service.open_rls_transaction", _scope_tx)
    u_resp = client.get("/api/v1/admin/unstaffed-scopes")
    assert u_resp.status_code == 200
    assert u_resp.json()["total"] == 1
    assert u_resp.json()["items"][0]["department_name"] == "Dept Alpha"
