"""B08 durable recurrence watch repository port (for Developer A Postgres/RLS adapter)."""

from __future__ import annotations

from typing import Protocol

from app.features.v4_recurrence.service import RecurrenceMatchOutcome, RecurrenceWatchRecord


class RecurrenceRepositoryPort(Protocol):
    def save_watch(self, watch: RecurrenceWatchRecord) -> None: ...
    def get_watch(self, watch_id: str) -> RecurrenceWatchRecord | None: ...
    def save_match(self, dedupe_key: str, outcome: RecurrenceMatchOutcome) -> None: ...
    def get_match(self, dedupe_key: str) -> RecurrenceMatchOutcome | None: ...


class InMemoryRecurrenceRepository:
    """Isolated test-only adapter (never used as live production fallback)."""

    def __init__(self) -> None:
        self._watches: dict[str, RecurrenceWatchRecord] = {}
        self._matches: dict[str, RecurrenceMatchOutcome] = {}

    def save_watch(self, watch: RecurrenceWatchRecord) -> None:
        self._watches[watch.watch_id] = watch

    def get_watch(self, watch_id: str) -> RecurrenceWatchRecord | None:
        return self._watches.get(watch_id)

    def save_match(self, dedupe_key: str, outcome: RecurrenceMatchOutcome) -> None:
        self._matches[dedupe_key] = outcome

    def get_match(self, dedupe_key: str) -> RecurrenceMatchOutcome | None:
        return self._matches.get(dedupe_key)
