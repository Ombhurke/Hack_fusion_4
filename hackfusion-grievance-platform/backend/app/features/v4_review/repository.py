"""B07 durable independent review repository port (for Developer A Postgres/RLS adapter)."""

from __future__ import annotations

from typing import Protocol

from app.features.v4_review.service import ReviewQueueEntry


class ReviewDeskRepositoryPort(Protocol):
    def save_entry(self, entry: ReviewQueueEntry) -> None: ...
    def get_entry(self, packet_id: str) -> ReviewQueueEntry | None: ...


class InMemoryReviewDeskRepository:
    """Isolated test-only adapter (never used as live production fallback)."""

    def __init__(self) -> None:
        self._entries: dict[str, ReviewQueueEntry] = {}

    def save_entry(self, entry: ReviewQueueEntry) -> None:
        self._entries[entry.packet.packet_id] = entry

    def get_entry(self, packet_id: str) -> ReviewQueueEntry | None:
        return self._entries.get(packet_id)
