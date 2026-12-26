"""B07 PostgreSQL repository adapter implementing ReviewDeskRepositoryPort.

Operates inside caller-owned `psycopg.Connection` transaction (no internal commit).
Targets `docs/v4/B07/draft_migration.sql`.

Fixes preserved:
- Persists the full canonical `C5DecisionPacket` in `packet_payload` JSONB so round-trips
  never hardcode `rule_id` or `requires_independent_review`.
- Uses `ON CONFLICT (packet_id, packet_version, reviewer_id, matching_digest) DO NOTHING`
  so repeated `save_entry` calls never create duplicate receipts.
- Never resurrects invalidated receipts when entry status is `STALE`.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg

from app.features.v4_review.service import ReviewQueueEntry
from contracts.v4 import C5DecisionPacket, C5ReviewDecisionReceipt


class PostgresReviewDeskRepository:
    """Durable psycopg repository for independent review queue entries and receipts."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def save_entry(self, entry: ReviewQueueEntry) -> None:
        pkt = entry.packet
        self._conn.execute(
            """
            INSERT INTO app.v4_independent_review_entries (
                packet_id, packet_version, grievance_id, epoch, packet_digest,
                packet_payload, prior_owner_ids, eligible_reviewer_ids,
                prior_failed_repairs, status, due_supervisor_action,
                formal_adjudication_required, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (packet_id) DO UPDATE SET
                packet_version = EXCLUDED.packet_version,
                packet_digest = EXCLUDED.packet_digest,
                packet_payload = EXCLUDED.packet_payload,
                prior_owner_ids = EXCLUDED.prior_owner_ids,
                eligible_reviewer_ids = EXCLUDED.eligible_reviewer_ids,
                prior_failed_repairs = EXCLUDED.prior_failed_repairs,
                status = EXCLUDED.status,
                due_supervisor_action = EXCLUDED.due_supervisor_action,
                formal_adjudication_required = EXCLUDED.formal_adjudication_required,
                updated_at = now()
            """,
            (
                pkt.packet_id,
                pkt.version,
                pkt.case_id,
                pkt.epoch,
                pkt.digest,
                json.dumps(pkt.model_dump(mode="json")),
                sorted(entry.prior_owner_ids),
                sorted(entry.eligible_reviewer_ids),
                entry.prior_failed_repairs,
                entry.status,
                entry.due_supervisor_action,
                entry.formal_adjudication_required,
            ),
        )
        if entry.latest_receipt is not None and entry.status != "STALE":
            r = entry.latest_receipt
            self._conn.execute(
                """
                INSERT INTO app.v4_independent_review_receipts (
                    packet_id, packet_version, reviewer_id, reviewer_role,
                    decision, matching_digest, rationale, blocker_codes,
                    decided_at, expires_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (packet_id, packet_version, reviewer_id, matching_digest) DO NOTHING
                """,
                (
                    r.packet_id,
                    r.version,
                    r.reviewer_id,
                    r.reviewer_role,
                    r.decision,
                    r.matching_digest,
                    r.rationale,
                    list(r.blocker_codes),
                    r.decided_at,
                    r.expires_at,
                ),
            )

    def _hydrate_entry(self, row: tuple[Any, ...]) -> ReviewQueueEntry:
        packet_id = row[0]
        entry_status = row[9]
        raw_payload = row[5]
        if isinstance(raw_payload, str):
            raw_payload = json.loads(raw_payload)
        if isinstance(raw_payload, dict) and raw_payload.get("packet_id"):
            pkt = C5DecisionPacket.model_validate(raw_payload)
        else:
            raise ValueError(
                f"Persisted review entry {packet_id} is missing canonical packet_payload JSON."
            )

        latest_receipt: C5ReviewDecisionReceipt | None = None
        if entry_status != "STALE":
            r_row = self._conn.execute(
                """
                SELECT packet_id, packet_version, reviewer_id::text, reviewer_role,
                       decision, matching_digest, rationale, blocker_codes,
                       decided_at, expires_at
                FROM app.v4_independent_review_receipts
                WHERE packet_id = %s AND packet_version = %s
                ORDER BY decided_at DESC
                LIMIT 1
                """,
                (packet_id, pkt.version),
            ).fetchone()
            if r_row:
                latest_receipt = C5ReviewDecisionReceipt(
                    packet_id=r_row[0],
                    version=int(r_row[1]),
                    reviewer_id=r_row[2],
                    reviewer_role=r_row[3],
                    decision=r_row[4],
                    matching_digest=r_row[5],
                    rationale=r_row[6],
                    blocker_codes=list(r_row[7] or []),
                    decided_at=r_row[8],
                    expires_at=r_row[9],
                )

        return ReviewQueueEntry(
            packet=pkt,
            prior_owner_ids=set(row[6] or ()),
            eligible_reviewer_ids=set(row[7] or ()),
            prior_failed_repairs=int(row[8]),
            status=entry_status,
            due_supervisor_action=bool(row[10]),
            formal_adjudication_required=bool(row[11]),
            latest_receipt=latest_receipt,
            can_close_physical_alone=False,
        )

    _COLS = """
        packet_id, packet_version, grievance_id::text, epoch, packet_digest,
        packet_payload, prior_owner_ids, eligible_reviewer_ids,
        prior_failed_repairs, status, due_supervisor_action,
        formal_adjudication_required
    """

    def get_entry(self, packet_id: str) -> ReviewQueueEntry | None:
        row = self._conn.execute(
            f"SELECT {self._COLS} FROM app.v4_independent_review_entries "
            "WHERE packet_id = %s",
            (packet_id,),
        ).fetchone()
        return self._hydrate_entry(row) if row else None

    def list_entries_for_case(self, case_id: str) -> list[ReviewQueueEntry]:
        rows = self._conn.execute(
            f"SELECT {self._COLS} FROM app.v4_independent_review_entries "
            "WHERE grievance_id = %s ORDER BY updated_at DESC",
            (case_id,),
        ).fetchall()
        return [self._hydrate_entry(r) for r in rows]

    def list_queue_entries(self, *, status: str | None = None) -> list[ReviewQueueEntry]:
        if status is not None:
            rows = self._conn.execute(
                f"SELECT {self._COLS} FROM app.v4_independent_review_entries "
                "WHERE status = %s ORDER BY due_supervisor_action DESC, updated_at DESC",
                (status,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                f"SELECT {self._COLS} FROM app.v4_independent_review_entries "
                "ORDER BY due_supervisor_action DESC, updated_at DESC"
            ).fetchall()
        return [self._hydrate_entry(r) for r in rows]
