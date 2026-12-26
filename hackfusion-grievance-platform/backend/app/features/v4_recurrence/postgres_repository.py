"""B08 PostgreSQL repository adapter implementing RecurrenceRepositoryPort.

Operates inside caller-owned `psycopg.Connection` transaction (no internal commit).
Targets `docs/v4/B08/draft_migration.sql`.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg

from app.features.v4_recurrence.service import RecurrenceMatchOutcome, RecurrenceWatchRecord
from contracts.v4 import C6RecurrenceOrDisputeEvent


class PostgresRecurrenceRepository:
    """Durable psycopg repository for read-only recurrence watches and candidate matches."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def save_watch(self, watch: RecurrenceWatchRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO app.v4_recurrence_watches (
                watch_id, grievance_id, prior_resolution_id, prior_epoch,
                department_code, category_id, asset_or_segment_id,
                opened_at, expires_at, active
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (watch_id) DO UPDATE SET active = EXCLUDED.active
            """,
            (
                watch.watch_id,
                watch.case_id,
                watch.prior_resolution_id,
                watch.prior_epoch,
                watch.department_code,
                watch.category_id,
                watch.asset_or_segment_id,
                watch.opened_at,
                watch.expires_at,
                watch.active,
            ),
        )

    def get_watch(self, watch_id: str) -> RecurrenceWatchRecord | None:
        row = self._conn.execute(
            """
            SELECT watch_id, grievance_id::text, prior_resolution_id, prior_epoch,
                   department_code, category_id, asset_or_segment_id,
                   opened_at, expires_at, active
            FROM app.v4_recurrence_watches
            WHERE watch_id = %s
            """,
            (watch_id,),
        ).fetchone()
        if row is None:
            return None
        return RecurrenceWatchRecord(
            watch_id=row[0],
            case_id=row[1],
            prior_resolution_id=row[2],
            prior_epoch=int(row[3]),
            department_code=row[4],
            category_id=row[5],
            asset_or_segment_id=row[6],
            opened_at=row[7],
            expires_at=row[8],
            active=bool(row[9]),
        )

    def list_watches_for_case(self, case_id: str) -> list[RecurrenceWatchRecord]:
        rows = self._conn.execute(
            """
            SELECT watch_id, grievance_id::text, prior_resolution_id, prior_epoch,
                   department_code, category_id, asset_or_segment_id,
                   opened_at, expires_at, active
            FROM app.v4_recurrence_watches
            WHERE grievance_id = %s
            ORDER BY opened_at DESC
            """,
            (case_id,),
        ).fetchall()
        return [
            RecurrenceWatchRecord(
                watch_id=row[0],
                case_id=row[1],
                prior_resolution_id=row[2],
                prior_epoch=int(row[3]),
                department_code=row[4],
                category_id=row[5],
                asset_or_segment_id=row[6],
                opened_at=row[7],
                expires_at=row[8],
                active=bool(row[9]),
            )
            for row in rows
        ]

    def save_match(
        self,
        dedupe_key: str,
        outcome: RecurrenceMatchOutcome,
        *,
        watch_id: str | None = None,
        source_event_id: str | None = None,
        candidate_grievance_id: str | None = None,
    ) -> None:
        fallback_w, fallback_e = (
            dedupe_key.split(":", 1) if ":" in dedupe_key else (dedupe_key, dedupe_key)
        )
        resolved_watch_id = watch_id or fallback_w
        resolved_source_event_id = source_event_id or fallback_e
        payload = (
            outcome.candidate_event.model_dump(mode="json")
            if outcome.candidate_event is not None
            else None
        )
        self._conn.execute(
            """
            INSERT INTO app.v4_recurrence_candidates (
                dedupe_key, watch_id, source_event_id, candidate_grievance_id,
                classification, candidate_payload, recorded_at
            )
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, now())
            ON CONFLICT (dedupe_key) DO NOTHING
            """,
            (
                dedupe_key,
                resolved_watch_id,
                resolved_source_event_id,
                candidate_grievance_id,
                outcome.classification,
                json.dumps(payload) if payload is not None else None,
            ),
        )

    def get_match(self, dedupe_key: str) -> RecurrenceMatchOutcome | None:
        row = self._conn.execute(
            """
            SELECT classification, candidate_payload
            FROM app.v4_recurrence_candidates
            WHERE dedupe_key = %s
            """,
            (dedupe_key,),
        ).fetchone()
        if row is None:
            return None
        raw_payload = row[1]
        candidate = (
            C6RecurrenceOrDisputeEvent.model_validate(raw_payload)
            if isinstance(raw_payload, dict)
            else None
        )
        return RecurrenceMatchOutcome(
            classification=row[0],
            candidate_event=candidate,
        )

    def list_candidates_for_watch(self, watch_id: str) -> list[RecurrenceMatchOutcome]:
        rows = self._conn.execute(
            """
            SELECT classification, candidate_payload
            FROM app.v4_recurrence_candidates
            WHERE watch_id = %s
            ORDER BY recorded_at DESC
            """,
            (watch_id,),
        ).fetchall()
        results: list[RecurrenceMatchOutcome] = []
        for row in rows:
            raw_payload = row[1]
            candidate = (
                C6RecurrenceOrDisputeEvent.model_validate(raw_payload)
                if isinstance(raw_payload, dict)
                else None
            )
            results.append(
                RecurrenceMatchOutcome(classification=row[0], candidate_event=candidate)
            )
        return results
