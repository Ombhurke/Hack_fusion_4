"""PostgreSQL-backed SupportSessionRepository for A01/A05 when schema is deployed."""

from __future__ import annotations

import json
import uuid

import psycopg

from app.core.config import Settings, get_settings
from app.features.ai_support.schemas import (
    CitationItem,
    ConversationState,
    SupportMessageRecord,
    SupportSessionRecord,
    ToolExecutionSummary,
)


def is_postgres_support_schema_ready(settings: Settings | None = None) -> bool:
    """Return True iff DATABASE_URL is configured and app.support_sessions exists."""
    cfg = settings or get_settings()
    if not cfg.database_url:
        return False
    try:
        with psycopg.connect(cfg.database_url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('app.support_sessions')")
                row = cur.fetchone()
                return bool(row and row[0] is not None)
    except Exception:
        return False


class PostgresSupportSessionRepository:
    """Real PostgreSQL repository matching A01_support_sessions_and_messages.sql."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def create(self, session: SupportSessionRecord) -> None:
        with psycopg.connect(self._database_url) as conn:
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO app.support_sessions (
                        session_id, owner_user_id, anon_token_hash, owner_type, status,
                        preferred_language, conversation_state, created_at, expires_at,
                        last_activity_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)
                    """,
                    (
                        str(session.session_id),
                        str(session.owner_user_id) if session.owner_user_id else None,
                        session.anon_token_hash,
                        session.owner_type,
                        session.status,
                        session.preferred_language,
                        session.conversation_state.model_dump_json(),
                        session.created_at,
                        session.expires_at,
                        session.last_activity_at,
                    ),
                )

    def get(self, session_id: uuid.UUID) -> SupportSessionRecord | None:
        with psycopg.connect(self._database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT session_id, owner_user_id, anon_token_hash, owner_type, status,
                           preferred_language, conversation_state, created_at, expires_at,
                           last_activity_at
                    FROM app.support_sessions
                    WHERE session_id = %s
                    """,
                    (str(session_id),),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                cur.execute(
                    """
                    SELECT message_id, session_id, turn_index, role, content, language,
                           intent, citations, tool_calls_summary, created_at
                    FROM app.support_messages
                    WHERE session_id = %s
                    ORDER BY turn_index ASC
                    """,
                    (str(session_id),),
                )
                msg_rows = cur.fetchall()

        messages = [
            SupportMessageRecord(
                message_id=uuid.UUID(str(m[0])),
                session_id=uuid.UUID(str(m[1])),
                turn_index=int(m[2]),
                role=m[3],
                content=m[4],
                language=m[5],
                intent=m[6],
                citations=[CitationItem.model_validate(c) for c in (m[7] or [])],
                tool_calls_summary=[ToolExecutionSummary.model_validate(t) for t in (m[8] or [])],
                created_at=m[9],
            )
            for m in msg_rows
        ]
        return SupportSessionRecord(
            session_id=uuid.UUID(str(row[0])),
            owner_user_id=uuid.UUID(str(row[1])) if row[1] else None,
            anon_token_hash=row[2],
            owner_type=row[3],
            status=row[4],
            preferred_language=row[5],
            conversation_state=ConversationState.model_validate(row[6] or {}),
            messages=messages,
            created_at=row[7],
            expires_at=row[8],
            last_activity_at=row[9],
        )

    def save(self, session: SupportSessionRecord) -> None:
        with psycopg.connect(self._database_url) as conn:
            with conn.transaction():
                conn.execute(
                    """
                    UPDATE app.support_sessions
                    SET status = %s,
                        preferred_language = %s,
                        conversation_state = %s::jsonb,
                        last_activity_at = %s
                    WHERE session_id = %s
                    """,
                    (
                        session.status,
                        session.preferred_language,
                        session.conversation_state.model_dump_json(),
                        session.last_activity_at,
                        str(session.session_id),
                    ),
                )
                for msg in session.messages:
                    conn.execute(
                        """
                        INSERT INTO app.support_messages (
                            message_id, session_id, turn_index, role, content, language,
                            intent, citations, tool_calls_summary, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)
                        ON CONFLICT (session_id, turn_index) DO NOTHING
                        """,
                        (
                            str(msg.message_id),
                            str(msg.session_id),
                            msg.turn_index,
                            msg.role,
                            msg.content,
                            msg.language,
                            msg.intent,
                            json.dumps([c.model_dump(mode="json") for c in msg.citations]),
                            json.dumps([t.model_dump(mode="json") for t in msg.tool_calls_summary]),
                            msg.created_at,
                        ),
                    )
