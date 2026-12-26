"""B07 PostgreSQL repository adapter implementing ReviewDeskRepositoryPort.

Operates inside caller-owned `psycopg.Connection` transaction (no internal commit).
Targets `docs/v4/B07/draft_migration.sql`.
"""

from __future__ import annotations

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
                prior_owner_ids, eligible_reviewer_ids, prior_failed_repairs,
                status, due_supervisor_action, formal_adjudication_required,
                updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (packet_id) DO UPDATE SET
                packet_version = EXCLUDED.packet_version,
                packet_digest = EXCLUDED.packet_digest,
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
                sorted(entry.prior_owner_ids),
                sorted(entry.eligible_reviewer_ids),
                entry.prior_failed_repairs,
                entry.status,
                entry.due_supervisor_action,
                entry.formal_adjudication_required,
            ),
        )
        if entry.latest_receipt is not None:
            r = entry.latest_receipt
            self._conn.execute(
                """
                INSERT INTO app.v4_independent_review_receipts (
                    packet_id, packet_version, reviewer_id, reviewer_role,
                    decision, matching_digest, rationale, blocker_codes,
                    decided_at, expires_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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

    def get_entry(self, packet_id: str) -> ReviewQueueEntry | None:
        row = self._conn.execute(
            """
            SELECT packet_id, packet_version, grievance_id::text, epoch, packet_digest,
                   prior_owner_ids, eligible_reviewer_ids, prior_failed_repairs,
                   status, due_supervisor_action, formal_adjudication_required
            FROM app.v4_independent_review_entries
            WHERE packet_id = %s
            """,
            (packet_id,),
        ).fetchone()
        if row is None:
            return None
        r_row = self._conn.execute(
            """
            SELECT packet_id, packet_version, reviewer_id::text, reviewer_role,
                   decision, matching_digest, rationale, blocker_codes,
                   decided_at, expires_at
            FROM app.v4_independent_review_receipts
            WHERE packet_id = %s
            ORDER BY decided_at DESC
            LIMIT 1
            """,
            (packet_id,),
        ).fetchone()
        latest_receipt = (
            C5ReviewDecisionReceipt(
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
            if r_row
            else None
        )
        pkt = C5DecisionPacket(
            packet_id=row[0],
            version=int(row[1]),
            case_id=row[2],
            epoch=int(row[3]),
            rule_id="R06",
            digest=row[4],
            requires_independent_review=True,
        )
        return ReviewQueueEntry(
            packet=pkt,
            prior_owner_ids=set(row[5] or ()),
            eligible_reviewer_ids=set(row[6] or ()),
            prior_failed_repairs=int(row[7]),
            status=row[8],
            due_supervisor_action=bool(row[9]),
            formal_adjudication_required=bool(row[10]),
            latest_receipt=latest_receipt,
            can_close_physical_alone=False,
        )
