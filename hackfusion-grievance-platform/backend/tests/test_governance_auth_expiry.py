"""Unit & SQL-contract tests for expires_at enforcement in governance_auth.py."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import HTTPException

from app.features.governance_auth import (
    authorize_grievance_staff_scope,
    get_active_staff_assignments,
    require_staff_or_platform_admin,
)


class _RecordingCursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows
        self.last_sql = ""
        self.last_params: tuple[Any, ...] = ()

    def __enter__(self) -> _RecordingCursor:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.last_sql = sql
        self.last_params = params

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


class _FakeConn:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.cur = _RecordingCursor(rows)

    def cursor(self) -> _RecordingCursor:
        return self.cur


def test_get_active_staff_assignments_filters_active_and_unexpired() -> None:
    uid = uuid.uuid4()
    dept = uuid.uuid4()
    juris = uuid.uuid4()
    conn = _FakeConn([("supervisor", dept, juris)])

    result = get_active_staff_assignments(conn, uid)  # type: ignore[arg-type]
    sql_norm = " ".join(conn.cur.last_sql.split())
    assert "is_active = true" in sql_norm
    assert "(expires_at IS NULL OR expires_at > now())" in sql_norm
    assert conn.cur.last_params == (uid,)
    assert len(result) == 1
    assert result[0].role == "supervisor"
    assert result[0].department_id == dept
    assert result[0].jurisdiction_id == juris


def test_expired_or_inactive_returns_empty_and_raises_403() -> None:
    uid = uuid.uuid4()

    # First call checks platform_admins (False), second checks staff_assignments (empty)
    class _SeqConn:
        def __init__(self) -> None:
            self.calls = 0

        def cursor(self) -> _RecordingCursor:
            self.calls += 1
            if self.calls == 1:
                return _RecordingCursor([(False,)])
            return _RecordingCursor([])

    with pytest.raises(HTTPException) as exc_info:
        require_staff_or_platform_admin(_SeqConn(), uid)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 403


def test_role_and_jurisdiction_rules_preserved() -> None:
    dept = uuid.uuid4()
    j1 = uuid.uuid4()
    j2 = uuid.uuid4()
    conn_off = _FakeConn([("officer", dept, j1)])
    scopes = get_active_staff_assignments(conn_off, uuid.uuid4())  # type: ignore[arg-type]
    authorize_grievance_staff_scope(
        scopes, department_id=dept, jurisdiction_id=j1, is_sensitive=False
    )
    with pytest.raises(HTTPException):
        authorize_grievance_staff_scope(
            scopes, department_id=dept, jurisdiction_id=j2, is_sensitive=False
        )
    with pytest.raises(HTTPException):
        authorize_grievance_staff_scope(
            scopes, department_id=dept, jurisdiction_id=j1, is_sensitive=True
        )
