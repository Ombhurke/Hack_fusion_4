"""Read-only model scores for authorized admin logs. Never infer a score from a status."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.features.department_ai.catalog import PROVIDER_CATALOG

_KNOWN_MODELS = {
    model for provider in PROVIDER_CATALOG.values() for model in provider.supported_models
}


def _score(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    if isinstance(value, Decimal) and not value.is_finite():
        return None
    return float(value) if 0 <= value <= 1 else None


def classification_confidence(
    provider: str | None, model: str | None, status: str | None, value: object
) -> float | None:
    # The deterministic intake shortcut also populates the numeric column.
    if provider not in PROVIDER_CATALOG or not model or status not in {"VALIDATED", "NEEDS_REVIEW"}:
        return None
    return _score(value)


def audit_confidence(
    actor_kind: str, metadata: dict[str, Any], *, configured_model: str | None
) -> float | None:
    """Ignore human actions and internal rule/adapter receipts with fixed scores."""
    if actor_kind not in {"agent", "system"} or metadata.get("actor") != "AI_SYSTEM":
        return None
    model = metadata.get("model")
    if not isinstance(model, str) or not model or metadata.get("confidence_is_deterministic"):
        return None
    if model not in _KNOWN_MODELS and model != configured_model:
        return None
    return _score(metadata.get("confidence"))
