"""B05 PostgreSQL repository adapter implementing ConsultationRepositoryPort.

Operates inside caller-owned `psycopg.Connection` transaction (no internal commit).
Targets `docs/v4/B05/draft_migration.sql`.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg

from app.features.v4_consultation.service import (
    DEFAULT_REMINDER_DAYS,
    ConsultationCycleRecord,
    ConsultationReplyRecord,
)


class PostgresConsultationRepository:
    """Durable psycopg repository for 7-day citizen rounds and immutable replies."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def save_cycle(self, cycle: ConsultationCycleRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO app.v4_consultation_cycles (
                cycle_id, grievance_id, attempt_number, epoch, evidence_version,
                prior_cycle_id, eligible_case_ids, calendar_version,
                notice_verified_at, proof_accessible_at, official_sla_due_at,
                acknowledgement_due_at, committed_completion_at, citizen_due_at,
                status, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (cycle_id) DO UPDATE SET status = EXCLUDED.status
            """,
            (
                cycle.cycle_id,
                cycle.case_id,
                cycle.attempt_number,
                cycle.epoch,
                cycle.evidence_version,
                cycle.prior_cycle_id,
                list(cycle.eligible_case_ids),
                cycle.calendar_version,
                cycle.notice_verified_at,
                cycle.proof_accessible_at,
                cycle.official_sla_due_at,
                cycle.acknowledgement_due_at,
                cycle.committed_completion_at,
                cycle.citizen_due_at,
                cycle.status,
                cycle.created_at,
            ),
        )

    def get_cycle(self, cycle_id: str) -> ConsultationCycleRecord | None:
        row = self._conn.execute(
            """
            SELECT cycle_id, grievance_id::text, attempt_number, epoch, evidence_version,
                   prior_cycle_id, eligible_case_ids, calendar_version,
                   notice_verified_at, proof_accessible_at, official_sla_due_at,
                   acknowledgement_due_at, committed_completion_at, citizen_due_at,
                   status, created_at
            FROM app.v4_consultation_cycles
            WHERE cycle_id = %s
            """,
            (cycle_id,),
        ).fetchone()
        if row is None:
            return None
        anchor = max(row[8], row[9])
        reminders = tuple(anchor + timedelta(days=d) for d in DEFAULT_REMINDER_DAYS)
        return ConsultationCycleRecord(
            cycle_id=row[0],
            case_id=row[1],
            attempt_number=int(row[2]),
            epoch=int(row[3]),
            evidence_version=int(row[4]),
            prior_cycle_id=row[5],
            eligible_case_ids=tuple(row[6] or ()),
            calendar_version=row[7],
            notice_verified_at=row[8],
            proof_accessible_at=row[9],
            official_sla_due_at=row[10],
            acknowledgement_due_at=row[11],
            committed_completion_at=row[12],
            citizen_due_at=row[13],
            reminder_due_at=reminders,
            status=row[14],
            created_at=row[15],
        )

    def list_cycles_for_case(self, case_id: str) -> list[ConsultationCycleRecord]:
        rows = self._conn.execute(
            """
            SELECT cycle_id, grievance_id::text, attempt_number, epoch, evidence_version,
                   prior_cycle_id, eligible_case_ids, calendar_version,
                   notice_verified_at, proof_accessible_at, official_sla_due_at,
                   acknowledgement_due_at, committed_completion_at, citizen_due_at,
                   status, created_at
            FROM app.v4_consultation_cycles
            WHERE grievance_id = %s OR %s = ANY(eligible_case_ids)
            ORDER BY created_at DESC
            """,
            (case_id, case_id),
        ).fetchall()
        results: list[ConsultationCycleRecord] = []
        for row in rows:
            anchor = max(row[8], row[9])
            reminders = tuple(anchor + timedelta(days=d) for d in DEFAULT_REMINDER_DAYS)
            results.append(
                ConsultationCycleRecord(
                    cycle_id=row[0],
                    case_id=row[1],
                    attempt_number=int(row[2]),
                    epoch=int(row[3]),
                    evidence_version=int(row[4]),
                    prior_cycle_id=row[5],
                    eligible_case_ids=tuple(row[6] or ()),
                    calendar_version=row[7],
                    notice_verified_at=row[8],
                    proof_accessible_at=row[9],
                    official_sla_due_at=row[10],
                    acknowledgement_due_at=row[11],
                    committed_completion_at=row[12],
                    citizen_due_at=row[13],
                    reminder_due_at=reminders,
                    status=row[14],
                    created_at=row[15],
                )
            )
        return results

    def get_active_cycle_id(self, case_id: str, attempt_number: int) -> str | None:
        row = self._conn.execute(
            """
            SELECT cycle_id FROM app.v4_consultation_cycles
            WHERE grievance_id = %s AND attempt_number = %s AND status = 'ACTIVE'
            LIMIT 1
            """,
            (case_id, attempt_number),
        ).fetchone()
        return str(row[0]) if row else None

    def clear_active_cycle(self, case_id: str, attempt_number: int) -> None:
        self._conn.execute(
            """
            UPDATE app.v4_consultation_cycles
            SET status = 'REPLACED'
            WHERE grievance_id = %s AND attempt_number = %s AND status = 'ACTIVE'
            """,
            (case_id, attempt_number),
        )

    def save_reply(self, reply: ConsultationReplyRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO app.v4_consultation_replies (
                reply_id, cycle_id, grievance_id, owner_user_id, epoch,
                outcome, server_received_at, is_late, is_effective,
                counter_evidence_package_id, segment_hint, note
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (reply_id) DO UPDATE SET is_effective = EXCLUDED.is_effective
            """,
            (
                reply.reply_id,
                reply.cycle_id,
                reply.case_id,
                reply.owner_user_id,
                reply.epoch,
                reply.outcome,
                reply.server_received_at,
                reply.is_late,
                reply.is_effective,
                reply.counter_evidence_package_id,
                reply.segment_hint,
                reply.note,
            ),
        )

    def list_replies(self, cycle_id: str) -> list[ConsultationReplyRecord]:
        rows = self._conn.execute(
            """
            SELECT reply_id, cycle_id, grievance_id::text, owner_user_id::text, epoch,
                   outcome, server_received_at, is_late, is_effective,
                   counter_evidence_package_id, segment_hint, note
            FROM app.v4_consultation_replies
            WHERE cycle_id = %s
            ORDER BY server_received_at ASC
            """,
            (cycle_id,),
        ).fetchall()
        return [
            ConsultationReplyRecord(
                reply_id=r[0],
                cycle_id=r[1],
                case_id=r[2],
                owner_user_id=r[3],
                epoch=int(r[4]),
                outcome=r[5],
                server_received_at=r[6],
                is_late=bool(r[7]),
                is_effective=bool(r[8]),
                counter_evidence_package_id=r[9],
                segment_hint=r[10],
                note=r[11],
            )
            for r in rows
        ]

    def replace_replies(self, cycle_id: str, replies: list[ConsultationReplyRecord]) -> None:
        for r in replies:
            self._conn.execute(
                "UPDATE app.v4_consultation_replies SET is_effective = %s "
                "WHERE reply_id = %s AND cycle_id = %s",
                (r.is_effective, r.reply_id, cycle_id),
            )

    def mark_timeout_finalized(self, cycle_id: str) -> None:
        self._conn.execute(
            "UPDATE app.v4_consultation_cycles SET status = 'EXPIRED' "
            "WHERE cycle_id = %s AND status = 'ACTIVE'",
            (cycle_id,),
        )

    def is_timeout_finalized(self, cycle_id: str) -> bool:
        row = self._conn.execute(
            "SELECT status FROM app.v4_consultation_cycles WHERE cycle_id = %s",
            (cycle_id,),
        ).fetchone()
        return bool(row and row[0] == "EXPIRED")
