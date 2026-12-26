"""B06 PostgreSQL repository adapter implementing CoverageSnapshotRepositoryPort.

Operates inside caller-owned `psycopg.Connection` transaction (no internal commit).
Targets `docs/v4/B06/draft_migration.sql`.
"""

from __future__ import annotations

from typing import Any

import psycopg

from app.features.v4_coverage.service import CoverageEvaluationResult
from contracts.v4 import C4ConsultationCoverageSnapshot


class PostgresCoverageSnapshotRepository:
    """Durable psycopg repository for immutable frozen C4 coverage snapshots."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def save_result(self, result: CoverageEvaluationResult) -> None:
        snap = result.snapshot
        self._conn.execute(
            """
            INSERT INTO app.v4_coverage_snapshots (
                snapshot_id, cycle_id, evidence_version, due_at, frozen_at,
                eligible_cohort_count, contacted_count, delivered_count,
                responded_count, confirmed_count, partial_count, denied_count,
                unsure_count, invalid_count, timed_out_count, unreachable_count,
                coverage_ratio, unresolved_segments, read_only_counters
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s
            )
            ON CONFLICT (snapshot_id) DO NOTHING
            """,
            (
                snap.snapshot_id,
                snap.cycle_id,
                snap.evidence_version,
                snap.due_at,
                snap.frozen_at,
                snap.eligible_cohort_count,
                snap.contacted_count,
                snap.delivered_count,
                snap.responded_count,
                snap.confirmed_count,
                snap.partial_count,
                snap.denied_count,
                snap.unsure_count,
                snap.invalid_count,
                snap.timed_out_count,
                snap.unreachable_count,
                snap.coverage_ratio,
                list(snap.unresolved_segments),
                snap.read_only_counters,
            ),
        )

    def _row_to_result(self, row: tuple[Any, ...]) -> CoverageEvaluationResult:
        unresolved = list(row[17] or [])
        denied = int(row[11])
        partial = int(row[10])
        eligible_count = int(row[5])
        responded = int(row[8])
        snap = C4ConsultationCoverageSnapshot(
            snapshot_id=row[0],
            cycle_id=row[1],
            evidence_version=int(row[2]),
            due_at=row[3],
            frozen_at=row[4],
            eligible_cohort_count=eligible_count,
            contacted_count=int(row[6]),
            delivered_count=int(row[7]),
            responded_count=responded,
            confirmed_count=int(row[9]),
            partial_count=partial,
            denied_count=denied,
            unsure_count=int(row[12]),
            invalid_count=int(row[13]),
            timed_out_count=int(row[14]),
            unreachable_count=int(row[15]),
            coverage_ratio=row[16],
            unresolved_segments=unresolved,
            read_only_counters=bool(row[18]),
        )
        proposals = [
            f"Targeted follow-up inspection recommended for segment '{seg}' "
            "(do not duplicate the original shared repair or close dissenting case)."
            for seg in sorted(unresolved)
        ]
        return CoverageEvaluationResult(
            snapshot=snap,
            localized_followup_proposals=proposals,
            requires_targeted_review=(denied > 0 or partial > 0),
            dissent_retained=(denied > 0 or partial > 0),
            silence_counted_as_agreement=False,
            no_location_review_required=False,
            denominator_label=(
                f"{responded}/{eligible_count}"
                if eligible_count > 0
                else "unavailable (empty cohort)"
            ),
        )

    _COLS = """
        snapshot_id, cycle_id, evidence_version, due_at, frozen_at,
        eligible_cohort_count, contacted_count, delivered_count,
        responded_count, confirmed_count, partial_count, denied_count,
        unsure_count, invalid_count, timed_out_count, unreachable_count,
        coverage_ratio, unresolved_segments, read_only_counters
    """

    def get_snapshot(self, snapshot_id: str) -> CoverageEvaluationResult | None:
        row = self._conn.execute(
            f"SELECT {self._COLS} FROM app.v4_coverage_snapshots WHERE snapshot_id = %s",
            (snapshot_id,),
        ).fetchone()
        return self._row_to_result(row) if row else None

    def list_snapshots_for_cycle(self, cycle_id: str) -> list[CoverageEvaluationResult]:
        rows = self._conn.execute(
            f"SELECT {self._COLS} FROM app.v4_coverage_snapshots "
            "WHERE cycle_id = %s ORDER BY frozen_at DESC",
            (cycle_id,),
        ).fetchall()
        return [self._row_to_result(r) for r in rows]
