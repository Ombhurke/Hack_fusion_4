"""B05 durable consultation repository port (for Developer A Postgres/RLS adapter)."""

from __future__ import annotations

from typing import Protocol

from app.features.v4_consultation.service import ConsultationCycleRecord, ConsultationReplyRecord


class ConsultationRepositoryPort(Protocol):
    def save_cycle(self, cycle: ConsultationCycleRecord) -> None: ...
    def get_cycle(self, cycle_id: str) -> ConsultationCycleRecord | None: ...
    def list_cycles_for_case(self, case_id: str) -> list[ConsultationCycleRecord]: ...
    def get_active_cycle_id(self, case_id: str, attempt_number: int) -> str | None: ...
    def clear_active_cycle(self, case_id: str, attempt_number: int) -> None: ...
    def save_reply(self, reply: ConsultationReplyRecord) -> None: ...
    def list_replies(self, cycle_id: str) -> list[ConsultationReplyRecord]: ...
    def replace_replies(self, cycle_id: str, replies: list[ConsultationReplyRecord]) -> None: ...
    def mark_timeout_finalized(self, cycle_id: str) -> None: ...
    def is_timeout_finalized(self, cycle_id: str) -> bool: ...


class InMemoryConsultationRepository:
    """Isolated test-only repository adapter (zero live fallback)."""

    def __init__(self) -> None:
        self._cycles: dict[str, ConsultationCycleRecord] = {}
        self._active: dict[tuple[str, int], str] = {}
        self._replies: dict[str, list[ConsultationReplyRecord]] = {}
        self._finalized: set[str] = set()

    def save_cycle(self, cycle: ConsultationCycleRecord) -> None:
        self._cycles[cycle.cycle_id] = cycle
        if cycle.status == "ACTIVE":
            self._active[(cycle.case_id, cycle.attempt_number)] = cycle.cycle_id
        self._replies.setdefault(cycle.cycle_id, [])

    def get_cycle(self, cycle_id: str) -> ConsultationCycleRecord | None:
        return self._cycles.get(cycle_id)

    def list_cycles_for_case(self, case_id: str) -> list[ConsultationCycleRecord]:
        return [
            c
            for c in self._cycles.values()
            if c.case_id == case_id or case_id in c.eligible_case_ids
        ]

    def get_active_cycle_id(self, case_id: str, attempt_number: int) -> str | None:
        return self._active.get((case_id, attempt_number))

    def clear_active_cycle(self, case_id: str, attempt_number: int) -> None:
        self._active.pop((case_id, attempt_number), None)

    def save_reply(self, reply: ConsultationReplyRecord) -> None:
        self._replies.setdefault(reply.cycle_id, []).append(reply)

    def list_replies(self, cycle_id: str) -> list[ConsultationReplyRecord]:
        return list(self._replies.get(cycle_id, []))

    def replace_replies(self, cycle_id: str, replies: list[ConsultationReplyRecord]) -> None:
        self._replies[cycle_id] = list(replies)

    def mark_timeout_finalized(self, cycle_id: str) -> None:
        self._finalized.add(cycle_id)

    def is_timeout_finalized(self, cycle_id: str) -> bool:
        return cycle_id in self._finalized
