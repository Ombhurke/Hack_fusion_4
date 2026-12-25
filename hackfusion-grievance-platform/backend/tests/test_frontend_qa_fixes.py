"""Focused regression tests for frontend-first QA fixes (items 2, 3, 4, 8)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.features.department_ai.conversation_repository import _parse_tool_summary
from app.features.department_ai.schemas import DepartmentAiRunRecord


def test_parse_tool_summary_accepts_extended_persisted_telemetry_safely() -> None:
    raw = [
        {
            "call_id": "call_123",
            "tool_name": "detect_related_incidents",
            "arguments_preview": {"ref_or_id": "LS-2026-DDB32EFA"},
            "allowed": True,
            "policy_outcome": "SUCCEEDED",
            "summary": "Evaluated 2 candidates.",
            "output_preview": {"candidate_pool_size": 2},
            "step": 2,
            "visibility": "staff_restricted",
            "duration_ms": 1420,
            "unexpected_future_field": "ignored_safely",
        }
    ]
    parsed = _parse_tool_summary(raw)
    assert len(parsed) == 1
    assert parsed[0].tool_name == "detect_related_incidents"
    assert parsed[0].step == 2
    assert parsed[0].visibility == "staff_restricted"
    assert parsed[0].duration_ms == 1420


def test_department_ai_run_record_allows_null_thread_id_for_work_item_runs() -> None:
    now = datetime.now(UTC)
    rec = DepartmentAiRunRecord(
        id=uuid4(),
        thread_id=None,
        department_id=uuid4(),
        published_revision_id=uuid4(),
        published_revision_number=2,
        workflow_run_id=uuid4(),
        correlation_id=uuid4(),
        status="completed",
        model_provider="google_gemini",
        model_name="gemini-3.5-flash-lite",
        steps_used=2,
        tool_calls_used=4,
        duration_ms=43687,
        created_at=now,
    )
    assert rec.thread_id is None
    assert rec.status == "completed"
