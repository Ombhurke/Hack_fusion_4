"""Postgres durable repositories for D1 Batch C tables (C-04).

Backed by additive migration `20261222000100_d1_agent_memory_and_feedback.sql`:
- `app.agent_memory_records`
- `app.agent_feedback_records`
- `app.proactive_scan_state`

Raises explicitly if the migration is not yet applied — NEVER silently falls back
to temporary in-memory persistence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets


class PostgresAgentMemoryRepository:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def insert_memory(
        self,
        *,
        department_id: UUID,
        source_department_code: str,
        category: str,
        trust_tier: str,
        content: str,
        source_ref: str,
        grievance_id: UUID | None = None,
        case_version: int | None = None,
        is_sensitive: bool = False,
        is_approved: bool = False,
        approved_by_user_id: UUID | None = None,
    ) -> dict[str, Any]:
        clean = redact_secrets(content).strip()[:4000]
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                INSERT INTO app.agent_memory_records (
                    department_id, source_department_code, grievance_id, case_version,
                    category, trust_tier, content, source_ref, is_sensitive, is_approved,
                    approved_by_user_id, approved_at
                )
                VALUES (
                    %s::uuid, %s, %s::uuid, %s,
                    %s, %s, %s, %s, %s, %s,
                    %s::uuid, CASE WHEN %s THEN now() ELSE NULL END
                )
                RETURNING id, category, trust_tier, source_ref, is_approved, created_at
                """,
                (
                    str(department_id),
                    source_department_code.strip().upper(),
                    str(grievance_id) if grievance_id else None,
                    case_version,
                    category,
                    trust_tier,
                    clean,
                    source_ref,
                    is_sensitive,
                    is_approved,
                    str(approved_by_user_id) if approved_by_user_id else None,
                    is_approved,
                ),
            ).fetchone()
            assert row is not None
            return {
                "id": str(row[0]),
                "category": row[1],
                "trust_tier": row[2],
                "source_ref": row[3],
                "is_approved": bool(row[4]),
                "created_at": row[5].isoformat() if row[5] else None,
            }

    def list_trusted_memory(
        self,
        *,
        department_id: UUID,
        grievance_id: UUID | None = None,
        include_sensitive: bool = False,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                """
                SELECT id, category, trust_tier, content, source_ref, is_sensitive, created_at
                FROM app.agent_memory_records
                WHERE department_id = %s::uuid
                  AND revoked_at IS NULL
                  AND (expires_at IS NULL OR expires_at > now())
                  AND trust_tier IN (
                      'authoritative_policy',
                      'approved_instruction',
                      'verified_fact',
                      'historical_example'
                  )
                  AND (trust_tier <> 'approved_instruction' OR is_approved = true)
                  AND (%s = true OR is_sensitive = false)
                  AND (%s::uuid IS NULL OR grievance_id IS NULL OR grievance_id = %s::uuid)
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (
                    str(department_id),
                    include_sensitive,
                    str(grievance_id) if grievance_id else None,
                    str(grievance_id) if grievance_id else None,
                    max(1, min(limit, 50)),
                ),
            ).fetchall()
        return [
            {
                "id": str(r[0]),
                "category": r[1],
                "trust_tier": r[2],
                "content": r[3],
                "source_ref": r[4],
                "is_sensitive": bool(r[5]),
                "created_at": r[6].isoformat() if r[6] else None,
            }
            for r in rows
        ]


class PostgresProactiveScanCursorRepository:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def load_cursor(self, scanner_key: str = "default") -> tuple[datetime | None, str | None]:
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT cursor_updated_at, cursor_grievance_id
                FROM app.proactive_scan_state
                WHERE scanner_key = %s
                """,
                (scanner_key,),
            ).fetchone()
        if row is None:
            return (None, None)
        return (row[0], str(row[1]) if row[1] else None)

    def save_cursor(
        self,
        *,
        scanner_key: str = "default",
        cursor_updated_at: datetime | None,
        cursor_grievance_id: str | None,
        scanned_count: int,
        dispatched_count: int,
    ) -> None:
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO app.proactive_scan_state (
                    scanner_key, cursor_updated_at, cursor_grievance_id,
                    last_scanned_at, last_scanned_count, last_dispatched_count, updated_at
                )
                VALUES (%s, %s, %s::uuid, now(), %s, %s, now())
                ON CONFLICT (scanner_key) DO UPDATE SET
                    cursor_updated_at = EXCLUDED.cursor_updated_at,
                    cursor_grievance_id = EXCLUDED.cursor_grievance_id,
                    last_scanned_at = now(),
                    last_scanned_count = EXCLUDED.last_scanned_count,
                    last_dispatched_count = EXCLUDED.last_dispatched_count,
                    updated_at = now()
                """,
                (
                    scanner_key,
                    cursor_updated_at,
                    cursor_grievance_id,
                    scanned_count,
                    dispatched_count,
                ),
            )
