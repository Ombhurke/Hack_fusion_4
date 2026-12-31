"""B07 durable independent review repository port (for Developer A Postgres/RLS adapter)."""

from __future__ import annotations

from typing import Protocol

from app.features.v4_review.service import ReviewQueueEntry


class ReviewDeskRepositoryPort(Protocol):
    def save_entry(self, entry: ReviewQueueEntry) -> None: ...
    def get_entry(self, packet_id: str) -> ReviewQueueEntry | None: ...
    def list_entries_for_case(self, case_id: str) -> list[ReviewQueueEntry]: ...
    def list_queue_entries(self, *, status: str | None = None) -> list[ReviewQueueEntry]: ...


class InMemoryReviewDeskRepository:
    """Isolated test-only adapter (never used as live production fallback)."""

    def __init__(self) -> None:
        self._entries: dict[str, ReviewQueueEntry] = {}

    def save_entry(self, entry: ReviewQueueEntry) -> None:
        self._entries[entry.packet.packet_id] = entry

    def get_entry(self, packet_id: str) -> ReviewQueueEntry | None:
        return self._entries.get(packet_id)

    def list_entries_for_case(self, case_id: str) -> list[ReviewQueueEntry]:
        return [e for e in self._entries.values() if e.packet.case_id == case_id]

    def list_queue_entries(self, *, status: str | None = None) -> list[ReviewQueueEntry]:
        items = list(self._entries.values())
        if status is not None:
            items = [e for e in items if e.status == status]
        return items
