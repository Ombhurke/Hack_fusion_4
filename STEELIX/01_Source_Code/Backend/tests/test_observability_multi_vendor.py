"""Unit tests for multi-vendor Arize AX (OpenInference) & LangSmith tracing."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

import pytest

from app.core.arize_tracing import (
    ArizeSpanHandle,
    get_arize_tracer_provider,
    reset_arize_for_tests,
)
from app.core.config import Settings
from app.core.langfuse_tracing import observe_operation, propagate_trace_attributes
from app.core.langsmith_tracing import (
    LangSmithRunHandle,
    get_langsmith_client,
    reset_langsmith_for_tests,
)
from app.features.v4_telemetry import LangSmithTraceExporter
from contracts.v4.c7_notices_and_traces import C7ExternalSanitizedTrace


def test_arize_and_langsmith_auto_disable_in_test_env() -> None:
    reset_arize_for_tests()
    reset_langsmith_for_tests()
    settings = Settings(
        app_env="test",
        arize_space_id="space_test",
        arize_api_key="ak_test",
        langsmith_api_key="lsv2_test",
    )
    assert get_arize_tracer_provider(settings) is None
    assert get_langsmith_client(settings) is None


def test_composite_fanout_sends_redacted_payload_to_arize_and_langsmith() -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    class _FakeArize(ArizeSpanHandle):
        def __init__(self, name: str, as_type: str, safe_input: Any) -> None:
            events.append(("arize.start", {"name": name, "as_type": as_type, "input": safe_input}))

        def update(self, **kwargs: Any) -> None:
            events.append(("arize.update", kwargs))

        def finish(self) -> None:
            events.append(("arize.finish", {}))

    class _FakeLS(LangSmithRunHandle):
        def __init__(self, name: str, as_type: str, safe_input: Any) -> None:
            events.append(("ls.start", {"name": name, "as_type": as_type, "input": safe_input}))

        def update(self, **kwargs: Any) -> None:
            events.append(("ls.update", kwargs))

        def finish(self) -> None:
            events.append(("ls.finish", {}))

    def _start_arize(**kw: Any) -> _FakeArize:
        return _FakeArize(kw["name"], kw["as_type"], kw.get("safe_input"))

    def _start_ls(**kw: Any) -> _FakeLS:
        return _FakeLS(kw["name"], kw["as_type"], kw.get("safe_input"))

    with (
        patch("app.core.langfuse_tracing.get_langfuse_client", return_value=None),
        patch("app.core.arize_tracing.start_arize_span", side_effect=_start_arize),
        patch("app.core.langsmith_tracing.start_langsmith_run", side_effect=_start_ls),
        patch("app.core.arize_tracing.get_arize_tracer_provider", return_value=object()),
        patch("app.core.langsmith_tracing.get_langsmith_client", return_value=object()),
    ):
        with observe_operation(
            name="run-citizen-support-turn",
            as_type="agent",
            input={"message": "Track complaint. Email citizen@example.org phone 9876543210"},
        ) as obs:
            with propagate_trace_attributes(user_id="citizen@example.org", session_id="sess-1"):
                obs.update(output={"reply": "Check your tracking page."})

    arize_in = events[0][1]["input"]["message"]
    ls_in = events[1][1]["input"]["message"]
    assert "citizen@example.org" not in arize_in
    assert "9876543210" not in arize_in
    assert "[redacted-email]" in arize_in
    assert "[redacted-phone]" in ls_in
    names = [e[0] for e in events]
    assert "arize.finish" in names
    assert "ls.finish" in names


def test_langsmith_exporter_fails_cleanly_when_disabled() -> None:
    trace = C7ExternalSanitizedTrace(
        action_id="act_02",
        trace_id="tr_02",
        epoch=1,
        visibility="public_synthetic_sanitized",
        redacted_summary="Synthetic approved test trace.",
        executed_tools=["search_cases"],
        decision_rule_id="R01",
        occurred_at=datetime.now(UTC),
        no_private_payload=True,
    )
    exporter = LangSmithTraceExporter()
    with patch("app.core.langsmith_tracing.get_langsmith_client", return_value=None):
        with pytest.raises(ConnectionError, match="unconfigured or disabled"):
            exporter.export_sanitized_trace(trace)
