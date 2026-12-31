"""B06 durable coverage snapshot repository port (for Developer A Postgres/RLS adapter)."""

from __future__ import annotations

from typing import Protocol

from app.features.v4_coverage.service import CoverageEvaluationResult


class CoverageSnapshotRepositoryPort(Protocol):
    def save_result(self, result: CoverageEvaluationResult) -> None: ...
    def get_snapshot(self, snapshot_id: str) -> CoverageEvaluationResult | None: ...
    def list_snapshots_for_cycle(self, cycle_id: str) -> list[CoverageEvaluationResult]: ...


class InMemoryCoverageSnapshotRepository:
    """Isolated test-only adapter (never used as live production fallback)."""

    def __init__(self) -> None:
        self._by_id: dict[str, CoverageEvaluationResult] = {}

    def save_result(self, result: CoverageEvaluationResult) -> None:
        self._by_id[result.snapshot.snapshot_id] = result

    def get_snapshot(self, snapshot_id: str) -> CoverageEvaluationResult | None:
        return self._by_id.get(snapshot_id)

    def list_snapshots_for_cycle(self, cycle_id: str) -> list[CoverageEvaluationResult]:
        items = [r for r in self._by_id.values() if r.snapshot.cycle_id == cycle_id]
        items.sort(key=lambda r: r.snapshot.frozen_at, reverse=True)
        return items
