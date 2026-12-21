"""Event-driven Investigation Continuation Service (D1 Batch C, Part 6).

Connects `evaluate_investigation_continuation()` to concrete D1/D2/D3 event payloads
with durable-key idempotency so paused investigations resume cleanly when new evidence,
citizen clarifications, approval decisions, or department responses arrive — without
repeating already-executed consequential actions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.features.department_ai.agent_memory import (
    ContinuationDecision,
    ReassessmentTrigger,
    evaluate_investigation_continuation,
)


@dataclass(frozen=True)
class ContinuationEvent:
    event_id: str
    grievance_id: str
    trigger: ReassessmentTrigger
    previous_version: int
    current_version: int
    previous_revision: int = 1
    completed_tool_ids: tuple[str, ...] = ()
    consequential_tool_ids: tuple[str, ...] = ()
    provider_available: bool = True
    received_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


class InvestigationContinuationService:
    """Idempotent receiver translating workflow/D2/D3 events into continuation decisions."""

    def __init__(self) -> None:
        self._processed_event_ids: dict[str, ContinuationDecision] = {}

    def handle_event(self, event: ContinuationEvent) -> tuple[ContinuationDecision, bool]:
        """Return `(decision, is_new)`. Duplicate `event_id` returns cached decision."""
        existing = self._processed_event_ids.get(event.event_id)
        if existing is not None:
            return existing, False
        decision = evaluate_investigation_continuation(
            grievance_id=event.grievance_id,
            previous_version=event.previous_version,
            current_version=event.current_version,
            previous_revision=event.previous_revision,
            trigger=event.trigger,
            completed_tool_ids=event.completed_tool_ids,
            consequential_tool_ids=event.consequential_tool_ids,
            provider_available=event.provider_available,
        )
        self._processed_event_ids[event.event_id] = decision
        return decision, True

    def processed_count(self) -> int:
        return len(self._processed_event_ids)
