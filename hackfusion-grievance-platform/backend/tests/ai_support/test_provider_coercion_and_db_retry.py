"""Regression tests for SupportLLMResponse known_facts coercion and DB setup retry."""

from __future__ import annotations

import uuid
from unittest.mock import patch

import psycopg
import pytest

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.ai_support.provider import SupportLLMResponse


def test_support_llm_response_coerces_scalar_known_facts() -> None:
    parsed = SupportLLMResponse.model_validate(
        {
            "intent": "support.submission_guidance",
            "reply": "Got it — the problem started about 10 days ago.",
            "known_facts": {
                "location_confirmed": True,
                "has_reference": False,
                "days_ago": 10,
                "severity_score": 0.9,
                "ignored_none": None,
                "tags": ["water", "leak", True, None],
                "issue": "Pipeline leakage",
                "nested_ignored": {"a": 1},
            },
        }
    )

    assert parsed.known_facts == {
        "location_confirmed": "true",
        "has_reference": "false",
        "days_ago": "10",
        "severity_score": "0.9",
        "tags": "water, leak, true",
        "issue": "Pipeline leakage",
    }


class _FakeTx:
    def __enter__(self) -> _FakeTx:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


class _FakeConn:
    def __init__(self, *, fail_set_config: bool = False) -> None:
        self.fail_set_config = fail_set_config
        self.calls: list[str] = []

    def __enter__(self) -> _FakeConn:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def transaction(self) -> _FakeTx:
        return _FakeTx()

    def execute(self, sql: str, _params: object = None) -> None:
        self.calls.append(sql)
        if self.fail_set_config and "request.jwt.claim.sub" in sql:
            raise psycopg.OperationalError("server closed the connection unexpectedly")


def test_open_rls_transaction_retries_once_on_preamble_disconnect() -> None:
    attempts: list[_FakeConn] = []

    def _fake_connect(_url: str, *, connect_timeout: int = 15) -> _FakeConn:
        assert connect_timeout == 15
        conn = _FakeConn(fail_set_config=(len(attempts) == 0))
        attempts.append(conn)
        return conn

    cfg = Settings(_env_file=None, database_url="postgresql://example/db")
    with patch("app.core.database.psycopg.connect", side_effect=_fake_connect):
        with open_rls_transaction(uuid.uuid4(), settings=cfg) as conn:
            conn.execute("SELECT 1")  # type: ignore[arg-type]

    assert len(attempts) == 2
    assert "SELECT 1" in attempts[1].calls


def test_open_rls_transaction_never_retries_caller_query_errors() -> None:
    attempts: list[_FakeConn] = []

    def _fake_connect(_url: str, *, connect_timeout: int = 15) -> _FakeConn:
        conn = _FakeConn(fail_set_config=False)
        attempts.append(conn)
        return conn

    cfg = Settings(_env_file=None, database_url="postgresql://example/db")
    with patch("app.core.database.psycopg.connect", side_effect=_fake_connect):
        with pytest.raises(psycopg.OperationalError, match="mid-query drop"):
            with open_rls_transaction(uuid.uuid4(), settings=cfg):
                raise psycopg.OperationalError("mid-query drop")

    assert len(attempts) == 1
