"""Regression tests for live QA bugs caught across canonical intake, tools, and retries."""

from __future__ import annotations

import inspect
import time

import pytest

from app.core.config import Settings
from app.features.department_ai import classification_repository, incident_repository, tools
from app.features.department_ai.model_client import (
    HttpxDepartmentModelTransport,
    ModelRuntimeError,
    ModelTurnMessage,
)
from app.features.department_ai.schemas import OperationalLimits


def test_sql_column_regressions_fixed() -> None:
    # 1. grievance_status_history has safe_note + reason_code (no change_reason)
    tools_src = inspect.getsource(tools.PostgresDepartmentCaseDataReader.get_scoped_grievance)
    assert "h.change_reason" not in tools_src
    assert "h.safe_note" in tools_src and "h.reason_code" in tools_src

    # 2. grievance_private_details uses raw_complaint_text; exact_point lives on grievance_locations
    cand_sql = incident_repository.PostgresIncidentRepository._CAND_SELECT
    assert "gpd.detailed_description" not in cand_sql
    assert "gpd.exact_location" not in cand_sql
    assert "gpd.raw_complaint_text" in cand_sql
    assert "app.grievance_locations gl" in cand_sql
    assert "gl.exact_point" in cand_sql

    # 3. record_grievance_triage_result casts confidence explicitly to ::numeric
    cls_src = inspect.getsource(
        classification_repository.PostgresClassificationRepository.save_triage_and_dispatch
    )
    assert "%s::numeric" in cls_src


def test_operational_limits_default_headroom_for_multiturn_tools() -> None:
    limits = OperationalLimits()
    assert limits.max_tokens_per_run >= 24576
    assert limits.timeout_seconds >= 90


def test_model_client_refuses_doomed_429_retry_inside_min_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        llm_provider="gemini",
        llm_api_key="test-key-not-real",
        llm_model="gemini-3.5-flash-lite",
        llm_max_retries=2,
    )
    transport = HttpxDepartmentModelTransport(settings)
    calls: list[float] = []
    sleeps: list[float] = []

    def _fake_call_gemini(**kwargs):  # type: ignore[no-untyped-def]
        calls.append(kwargs["timeout_seconds"])
        raise ModelRuntimeError(
            "PROVIDER_UNAVAILABLE",
            "Google Gemini rate limited (HTTP 429). Retry-After: 8s.",
            status_code=503,
            retryable=True,
        )

    monkeypatch.setattr(transport, "_call_gemini", _fake_call_gemini)
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))

    # With a 5.0s budget and Retry-After: 8s, sleeping leaves < min_attempt_budget (3.0s).
    # Transport MUST fail immediately with retryable PROVIDER_UNAVAILABLE.
    with pytest.raises(ModelRuntimeError) as exc_info:
        transport.complete_turn(
            provider="google_gemini",
            model="gemini-3.5-flash-lite",
            temperature=0.1,
            messages=[ModelTurnMessage(role="user", content="test")],
            tools=[],
            timeout_seconds=5.0,
            max_tokens=256,
        )
    assert exc_info.value.code == "PROVIDER_UNAVAILABLE"
    assert exc_info.value.retryable is True
    assert len(calls) == 1
    assert sleeps == []


def test_model_client_retries_429_when_budget_allows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.features.department_ai.model_client import ModelTurnResponse

    settings = Settings(
        llm_provider="gemini",
        llm_api_key="test-key-not-real",
        llm_model="gemini-3.5-flash-lite",
        llm_max_retries=2,
    )
    transport = HttpxDepartmentModelTransport(settings)
    calls: list[float] = []
    sleeps: list[float] = []

    def _fake_call_gemini(**kwargs):  # type: ignore[no-untyped-def]
        calls.append(kwargs["timeout_seconds"])
        if len(calls) == 1:
            raise ModelRuntimeError(
                "PROVIDER_UNAVAILABLE",
                "Google Gemini rate limited (HTTP 429). Retry-After: 2s.",
                status_code=503,
                retryable=True,
            )
        return ModelTurnResponse(text="OK", total_tokens=4)

    monkeypatch.setattr(transport, "_call_gemini", _fake_call_gemini)
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))

    resp = transport.complete_turn(
        provider="google_gemini",
        model="gemini-3.5-flash-lite",
        temperature=0.1,
        messages=[ModelTurnMessage(role="user", content="test")],
        tools=[],
        timeout_seconds=30.0,
        max_tokens=256,
    )
    assert resp.text == "OK"
    assert len(calls) == 2
    assert sleeps == [2.0]
