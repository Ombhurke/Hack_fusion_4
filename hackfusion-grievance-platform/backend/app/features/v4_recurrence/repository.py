"""B08 durable recurrence watch repository port (for Developer A Postgres/RLS adapter)."""

from __future__ import annotations

from typing import Protocol

from app.features.v4_recurrence.service import RecurrenceMatchOutcome, RecurrenceWatchRecord


class RecurrenceRepositoryPort(Protocol):
    def save_watch(self, watch: RecurrenceWatchRecord) -> None: ...
    def get_watch(self, watch_id: str) -> RecurrenceWatchRecord | None: ...
    def list_watches_for_case(self, case_id: str) -> list[RecurrenceWatchRecord]: ...
    def save_match(
        self,
        dedupe_key: str,
        outcome: RecurrenceMatchOutcome,
        *,
        watch_id: str | None = None,
        source_event_id: str | None = None,
        candidate_grievance_id: str | None = None,
    ) -> None: ...
    def get_match(self, dedupe_key: str) -> RecurrenceMatchOutcome | None: ...
    def list_candidates_for_watch(self, watch_id: str) -> list[RecurrenceMatchOutcome]: ...


class InMemoryRecurrenceRepository:
    """Isolated test-only adapter (never used as live production fallback)."""

    def __init__(self) -> None:
        self._watches: dict[str, RecurrenceWatchRecord] = {}
        self._matches: dict[str, RecurrenceMatchOutcome] = {}
        self._match_watch_ids: dict[str, str] = {}

    def save_watch(self, watch: RecurrenceWatchRecord) -> None:
        self._watches[watch.watch_id] = watch

    def get_watch(self, watch_id: str) -> RecurrenceWatchRecord | None:
        return self._watches.get(watch_id)

    def list_watches_for_case(self, case_id: str) -> list[RecurrenceWatchRecord]:
        return [w for w in self._watches.values() if w.case_id == case_id]

    def save_match(
        self,
        dedupe_key: str,
        outcome: RecurrenceMatchOutcome,
        *,
        watch_id: str | None = None,
        source_event_id: str | None = None,
        candidate_grievance_id: str | None = None,
    ) -> None:
        self._matches[dedupe_key] = outcome
        resolved_wid = watch_id or (
            dedupe_key.split(":", 1)[0] if ":" in dedupe_key else dedupe_key
        )
        self._match_watch_ids[dedupe_key] = resolved_wid

    def get_match(self, dedupe_key: str) -> RecurrenceMatchOutcome | None:
        return self._matches.get(dedupe_key)

    def list_candidates_for_watch(self, watch_id: str) -> list[RecurrenceMatchOutcome]:
        return [
            m
            for dk, m in self._matches.items()
            if self._match_watch_ids.get(dk) == watch_id
        ]
