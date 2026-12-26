"""B04 PostgreSQL repository adapter implementing NoticeReceiptRepositoryPort.

Operates inside caller-owned `psycopg.Connection` transaction (no internal commit).
Targets `docs/v4/B04/draft_migration.sql`.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg

from contracts.v4 import C7NotificationReceipt


class PostgresNoticeReceiptRepository:
    """Durable psycopg repository for C7 milestone notification receipts."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def save_receipt(self, receipt: C7NotificationReceipt, *, frozen_template_rev: str) -> None:
        grievance_id = receipt.redacted_facts.get("case_id")
        self._conn.execute(
            """
            INSERT INTO app.v4_notification_receipts (
                action_id, logical_notice_id, grievance_id, channel,
                audience_key, visibility, receipt_status, redacted_facts,
                template_revision, error_class, recorded_at, delivered_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
            ON CONFLICT (logical_notice_id) DO UPDATE SET
                receipt_status = EXCLUDED.receipt_status,
                delivered_at = EXCLUDED.delivered_at,
                error_class = EXCLUDED.error_class,
                recorded_at = EXCLUDED.recorded_at
            """,
            (
                receipt.action_id,
                receipt.logical_notice_id,
                grievance_id,
                receipt.channel,
                receipt.audience_key,
                receipt.visibility,
                receipt.receipt_status,
                json.dumps(receipt.redacted_facts),
                frozen_template_rev,
                receipt.error_class,
                receipt.recorded_at,
                receipt.delivered_at,
            ),
        )

    def _row_to_receipt(self, row: tuple[Any, ...]) -> C7NotificationReceipt:
        facts = row[6] if isinstance(row[6], dict) else {}
        return C7NotificationReceipt(
            action_id=row[0],
            logical_notice_id=row[1],
            channel=row[2],
            audience_key=row[3],
            visibility=row[4],
            receipt_status=row[5],
            redacted_facts=facts,
            template_revision=row[7],
            error_class=row[8],
            recorded_at=row[9],
            delivered_at=row[10],
        )

    def get_receipt(self, logical_notice_id: str) -> C7NotificationReceipt | None:
        row = self._conn.execute(
            """
            SELECT action_id, logical_notice_id, channel, audience_key,
                   visibility, receipt_status, redacted_facts,
                   template_revision, error_class, recorded_at, delivered_at
            FROM app.v4_notification_receipts
            WHERE logical_notice_id = %s
            """,
            (logical_notice_id,),
        ).fetchone()
        return self._row_to_receipt(row) if row else None

    def get_frozen_template_rev(self, logical_notice_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT template_revision FROM app.v4_notification_receipts "
            "WHERE logical_notice_id = %s",
            (logical_notice_id,),
        ).fetchone()
        return str(row[0]) if row else None

    def list_receipts(self) -> list[C7NotificationReceipt]:
        rows = self._conn.execute(
            """
            SELECT action_id, logical_notice_id, channel, audience_key,
                   visibility, receipt_status, redacted_facts,
                   template_revision, error_class, recorded_at, delivered_at
            FROM app.v4_notification_receipts
            ORDER BY recorded_at ASC
            """
        ).fetchall()
        return [self._row_to_receipt(r) for r in rows]
