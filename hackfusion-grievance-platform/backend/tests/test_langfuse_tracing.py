"""Unit tests for centralized, PII-safe Langfuse tracing integration."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

import pytest

from app.core.config import Settings
from app.core.langfuse_tracing import (
    build_usage_details,
    get_langfuse_client,
    mask_langfuse_data,
    pseudonymize_user_id,
    redact_for_langfuse,
    reset_langfuse_client_for_tests,
)
from app.features.department_ai.agent_runtime import DepartmentEmployeeGraphRunner
from app.features.department_ai.model_client import ModelToolCall, ModelTurnResponse
from app.features.department_ai.tools import PinnedToolExecutionContext, ToolGateOutcome
from app.features.v4_telemetry import LangfuseTraceExporter
from contracts.v4.c7_notices_and_traces import C7ExternalSanitizedTrace


class _FakeObs:
    def __init__(self, *, name: str, as_type: str, kwargs: dict[str, Any]) -> None:
        self.name = name
        self.as_type = as_type
        self.kwargs = kwargs
        self.updates: list[dict[str, Any]] = []
        self.trace_id = "tr_fake_123456"

    def update(self, **kwargs: Any) -> _FakeObs:
        self.updates.append(kwargs)
        return self


class _FakeLangfuseClient:
    def __init__(self) -> None:
        self.observations: list[_FakeObs] = []

    @contextmanager
    def start_as_current_observation(self, *, name: str, as_type: str = "span", **kwargs: Any):
        obs = _FakeObs(name=name, as_type=as_type, kwargs=kwargs)
        self.observations.append(obs)
        yield obs

    def flush(self) -> None:
        return None


def test_redaction_strips_pii_secrets_coords_media_and_forbidden_keys() -> None:
    payload = {
        "message": (
            "Email citizen@example.org phone +91 9876543210 id 123456789012 "
            "coords 19.1383, 77.3210 key sk-lf-abcdefghijklmnop "
            "token Bearer eyJhbGciOiJIUzI1NiJ9.abcdefgh"
        ),
        "system_prompt": "TOP SECRET SYSTEM PROMPT",
        "chain_of_thought": "internal reasoning",
        "thought_signature": "sig_123",
        "private_complaint": "sensitive victim report",
        "api_key": "should-never-appear",
        "nested": {"data_uri": "data:image/jpeg;base64,AAAAAAAAAAAAAAAAAAAA"},
    }
    redacted = mask_langfuse_data(data=payload)
    assert "citizen@example.org" not in redacted["message"]
    assert "9876543210" not in redacted["message"]
    assert "123456789012" not in redacted["message"]
    assert "19.1383, 77.3210" not in redacted["message"]
    assert "sk-lf-abcdefghijklmnop" not in redacted["message"]
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted["message"]
    assert "[redacted-email]" in redacted["message"]
    assert "[redacted-phone]" in redacted["message"]
    assert "[redacted-id]" in redacted["message"]
    assert "[redacted-coords]" in redacted["message"]
    assert "[redacted-secret]" in redacted["message"]
    assert redacted["system_prompt"] == "[redacted-field]"
    assert redacted["chain_of_thought"] == "[redacted-field]"
    assert redacted["thought_signature"] == "[redacted-field]"
    assert redacted["private_complaint"] == "[redacted-field]"
    assert redacted["api_key"] == "[redacted-field]"
    assert redacted["nested"]["data_uri"] == "[redacted-media]"


def test_pseudonymize_user_id_and_usage_details() -> None:
    first = pseudonymize_user_id("citizen@example.org")
    second = pseudonymize_user_id("citizen@example.org")
    assert first is not None and first.startswith("usr_") and len(first) == 16
    assert first == second
    assert "citizen" not in first
    assert pseudonymize_user_id("anonymous") == "anonymous"
    assert pseudonymize_user_id("system") == "system"
    assert pseudonymize_user_id(None) is None

    assert build_usage_details(prompt_tokens=0, completion_tokens=0, total_tokens=0) is None
    assert build_usage_details(prompt_tokens=12, completion_tokens=8) == {
        "input": 12,
        "output": 8,
        "total": 20,
    }


def test_langfuse_auto_disabled_in_test_env_unless_explicit() -> None:
    reset_langfuse_client_for_tests()
    settings = Settings(
        app_env="test",
        langfuse_public_key="pk_test",
        langfuse_secret_key="sk_test",
        langfuse_base_url="https://cloud.langfuse.com",
    )
    assert get_langfuse_client(settings) is None
    reset_langfuse_client_for_tests()


def test_department_agent_emits_nested_agent_generation_and_tool_spans() -> None:
    fake_client = _FakeLangfuseClient()

    class _FakeTransport:
        def __init__(self) -> None:
            self.turn = 0

        def complete_turn(self, **_kwargs: Any) -> ModelTurnResponse:
            self.turn += 1
            if self.turn == 1:
                return ModelTurnResponse(
                    text=None,
                    tool_calls=[
                        ModelToolCall(
                            call_id="call_1",
                            tool_name="search_department_cases",
                            arguments={"query": "broken streetlight Ward 4"},
                        )
                    ],
                    finish_reason="tool_calls",
                    prompt_tokens=120,
                    completion_tokens=24,
                    total_tokens=144,
                )
            return ModelTurnResponse(
                text="Found 1 matching open streetlight case in Ward 4.",
                finish_reason="stop",
                prompt_tokens=160,
                completion_tokens=18,
                total_tokens=178,
            )

    class _FakeToolExec:
        def execute_gated_call(
            self, _ctx: PinnedToolExecutionContext, tool_name: str, _args: dict[str, Any]
        ) -> ToolGateOutcome:
            return ToolGateOutcome(
                allowed=True,
                policy_outcome="ALLOWED",
                safe_summary=f"Executed {tool_name} read-only.",
                result_payload={"matches": 1},
            )

    ctx = PinnedToolExecutionContext(
        actor_user_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        source_department_id="D01",
        scope_mode="department_all",
        allowed_jurisdiction_ids=(),
        employee_status="active",
        granted_tools={"search_department_cases": "read"},
        tool_scope_patterns={},
    )
    runner = DepartmentEmployeeGraphRunner(_FakeTransport(), _FakeToolExec())  # type: ignore[arg-type]

    with (
        patch("app.core.langfuse_tracing.get_langfuse_client", return_value=fake_client),
        patch("langfuse.propagate_attributes") as mock_prop,
    ):
        mock_prop.return_value.__enter__ = lambda *_: None
        mock_prop.return_value.__exit__ = lambda *_: None
        res = runner.run_turn(
            thread_id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            published_revision_id=uuid.uuid4(),
            published_revision_number=1,
            config_snapshot={
                "employee_name": "Roads Coordinator",
                "department_name": "Roads",
                "source_department_id": "D01",
                "model_provider": "google_gemini",
                "model_name": "gemini-3.5-flash-lite",
            },
            tool_context=ctx,
            prior_messages=[],
            user_message="Check streetlight cases in Ward 4",
        )

    assert res.status == "completed"
    obs_types = [(o.as_type, o.name) for o in fake_client.observations]
    assert obs_types == [
        ("agent", "run-department-ai-turn"),
        ("generation", "generate-department-ai-step"),
        ("tool", "tool-search_department_cases"),
        ("generation", "generate-department-ai-step"),
    ]
    gen_usage = fake_client.observations[1].updates[0]["usage_details"]
    assert gen_usage == {"input": 120, "output": 24, "total": 144}
    assert redact_for_langfuse(fake_client.observations[1].kwargs["input"])[0]["content"] == (
        "[system-instructions-redacted]"
    )


def test_langfuse_exporter_fails_cleanly_when_disabled() -> None:
    trace = C7ExternalSanitizedTrace(
        action_id="act_01",
        trace_id="tr_01",
        epoch=1,
        visibility="public_synthetic_sanitized",
        redacted_summary="Synthetic approved test trace.",
        executed_tools=["search_cases"],
        decision_rule_id="R01",
        occurred_at=datetime.now(UTC),
        no_private_payload=True,
    )
    exporter = LangfuseTraceExporter()
    with patch("app.core.langfuse_tracing.get_langfuse_client", return_value=None):
        with pytest.raises(ConnectionError, match="unconfigured or disabled"):
            exporter.export_sanitized_trace(trace)
