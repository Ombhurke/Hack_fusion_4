"""Confidence is scoped to one model result, never inferred from workflow success."""

from contextlib import nullcontext
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.features.department_ai import execution_explorer as explorer
from app.features.department_ai.admin_confidence import audit_confidence, classification_confidence


@pytest.mark.parametrize(
    "value", [True, False, "0.9", None, -0.01, 1.01, float("inf"), float("nan"), Decimal("NaN")]
)
def test_invalid_confidence_is_absent(value: object) -> None:
    assert classification_confidence("google_gemini", "gemini", "VALIDATED", value) is None


def test_only_model_receipts_are_scored() -> None:
    meta = {"actor": "AI_SYSTEM", "model": "gemini-2.5-flash", "confidence": 0.813}
    assert audit_confidence("system", meta, configured_model=None) == 0.813
    assert audit_confidence("officer", meta, configured_model=None) is None
    assert audit_confidence("agent", {"confidence": 1}, configured_model=None) is None
    assert audit_confidence("agent", dict(meta, confidence=None), configured_model=None) is None
    assert (
        audit_confidence(
            "agent", dict(meta, confidence_is_deterministic=True), configured_model=None
        )
        is None
    )
    assert (
        audit_confidence("system", dict(meta, model="v4-a04-a05-planner-v1"), configured_model=None)
        is None
    )
    assert (
        audit_confidence(
            "agent", dict(meta, model="custom", confidence=0), configured_model="custom"
        )
        == 0
    )


def test_retry_replaces_summary_but_preserves_each_event(monkeypatch: pytest.MonkeyPatch) -> None:
    actor, run, other = uuid4(), str(uuid4()), str(uuid4())
    conn = MagicMock()
    transaction = MagicMock(return_value=nullcontext(conn))
    monkeypatch.setattr(explorer, "open_backend_service_transaction", transaction)
    assert explorer._classification_scores(actor, []) == ({}, {})
    transaction.assert_not_called()
    conn.execute.return_value.fetchall.return_value = [
        (run, "first", "local_vllm", "custom", "NEEDS_REVIEW", Decimal("0.346")),
        (other, "zero", "anthropic", "claude", "NEEDS_REVIEW", Decimal(0)),
        (run, "retry", "google_gemini", "gemini", "VALIDATED", Decimal(1)),
        (other, "rules", "deterministic_rules", "intake-fastpath-v1", "VALIDATED", 0.92),
        (run, "failed", "google_gemini", "gemini", "FAILED", None),
    ]
    latest, events = explorer._classification_scores(actor, [run, other])
    transaction.assert_called_once_with(actor_user_id=actor)
    assert conn.execute.call_args.args[1] == ([run, other],)
    assert events == {"first": 0.346, "zero": 0, "retry": 1, "rules": None, "failed": None}
    assert latest == {run: None, other: None}
    conn.execute.return_value.fetchall.return_value = [
        (run, "new", "google_gemini", "gemini", "VALIDATED", Decimal("0.827"))
    ]
    assert explorer._classification_scores(actor, [run]) == ({run: 0.827}, {"new": 0.827})
