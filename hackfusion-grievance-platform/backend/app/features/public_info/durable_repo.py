"""Durable SQLite-backed repository for Policy Monitor & Olostep discovery.

Reuses `InMemoryPolicyMonitorRepository` contracts with atomic persistence so discovered
notices, source URLs, retrieval times, content hashes, normalized snapshots, evidence/diffs,
proposed changes, deduplication keys, and human reviewer decisions survive restarts.

HackFusion contest datasets remain authoritative: discovered web items enter human review
and can NEVER silently override active policy snapshots without explicit Admin approval.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.features.public_info.policy_monitor import InMemoryPolicyMonitorRepository
from app.features.public_info.schemas import (
    NotificationQueueEntry,
    PolicyReviewItemRecord,
    PolicySourceRecord,
    PublishedPolicyKnowledgeVersion,
)


class DurablePolicyMonitorRepository(InMemoryPolicyMonitorRepository):
    """Persistent wrapper over `InMemoryPolicyMonitorRepository` backed by SQLite."""

    def __init__(
        self,
        db_path: str | Path = "data/policy_monitor.sqlite3",
        *,
        initial_sources: list[PolicySourceRecord] | None = None,
    ) -> None:
        super().__init__(initial_sources=initial_sources)
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._load_all()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS policy_monitor_sources (
                    source_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE IF NOT EXISTS policy_monitor_reviews (
                    review_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    normalized_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE (source_id, normalized_hash)
                );
                CREATE TABLE IF NOT EXISTS policy_monitor_snapshots (
                    source_id TEXT PRIMARY KEY,
                    normalized_text TEXT NOT NULL,
                    previous_pdf_url TEXT
                );
                CREATE TABLE IF NOT EXISTS policy_monitor_published (
                    knowledge_version INTEGER PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS policy_monitor_notifications (
                    dedup_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS olostep_credit_usage (
                    day_utc TEXT PRIMARY KEY,
                    credits_used INTEGER NOT NULL DEFAULT 0 CHECK (credits_used >= 0),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE IF NOT EXISTS olostep_search_cache (
                    cache_key TEXT PRIMARY KEY,
                    query_text TEXT NOT NULL,
                    host TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )

    def _load_all(self) -> None:
        with self._connect() as conn:
            for (payload,) in conn.execute("SELECT payload_json FROM policy_monitor_sources"):
                src = PolicySourceRecord.model_validate(json.loads(payload))
                self.sources[src.source_id] = src
            for (payload,) in conn.execute("SELECT payload_json FROM policy_monitor_reviews"):
                item = PolicyReviewItemRecord.model_validate(json.loads(payload))
                self.reviews[item.review_id] = item
                self.dedup_index[(item.source_id, item.normalized_hash)] = item.review_id
            for sid, norm_text, pdf_url in conn.execute(
                "SELECT source_id, normalized_text, previous_pdf_url FROM policy_monitor_snapshots"
            ):
                self.normalized_snapshots[str(sid)] = str(norm_text)
                self.previous_pdf_urls[str(sid)] = str(pdf_url) if pdf_url is not None else None
            self.published_versions = [
                PublishedPolicyKnowledgeVersion.model_validate(json.loads(payload))
                for (payload,) in conn.execute(
                    "SELECT payload_json FROM policy_monitor_published ORDER BY knowledge_version ASC"
                )
            ]
            self.notifications = [
                NotificationQueueEntry.model_validate(json.loads(payload))
                for (payload,) in conn.execute("SELECT payload_json FROM policy_monitor_notifications")
            ]

    def upsert_source(self, source: PolicySourceRecord) -> PolicySourceRecord:
        saved = super().upsert_source(source)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO policy_monitor_sources (source_id, payload_json, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT (source_id) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = datetime('now')
                """,
                (saved.source_id, saved.model_dump_json()),
            )
        return saved

    def save_review(self, item: PolicyReviewItemRecord) -> PolicyReviewItemRecord:
        # Preserve canonical dedup key across restarts: update existing review_id if same (source, hash).
        existing = self.find_by_dedup_key(item.source_id, item.normalized_hash)
        if existing is not None and existing.review_id != item.review_id:
            return existing
        saved = super().save_review(item)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO policy_monitor_reviews (
                    review_id, source_id, normalized_hash, status, payload_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT (review_id) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json,
                    updated_at = datetime('now')
                """,
                (
                    saved.review_id,
                    saved.source_id,
                    saved.normalized_hash,
                    saved.status,
                    saved.model_dump_json(),
                ),
            )
        return saved

    def save_snapshot(self, source_id: str, normalized_text: str, previous_pdf_url: str | None) -> None:
        self.normalized_snapshots[source_id] = normalized_text
        self.previous_pdf_urls[source_id] = previous_pdf_url
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO policy_monitor_snapshots (source_id, normalized_text, previous_pdf_url)
                VALUES (?, ?, ?)
                ON CONFLICT (source_id) DO UPDATE SET
                    normalized_text = excluded.normalized_text,
                    previous_pdf_url = excluded.previous_pdf_url
                """,
                (source_id, normalized_text, previous_pdf_url),
            )

    def persist_published_version(self, version: PublishedPolicyKnowledgeVersion) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO policy_monitor_published (knowledge_version, source_id, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT (knowledge_version) DO UPDATE SET
                    payload_json = excluded.payload_json
                """,
                (version.knowledge_version, version.source_id, version.model_dump_json()),
            )

    def persist_notification(self, dedup_key: str, entry: NotificationQueueEntry) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO policy_monitor_notifications (dedup_key, payload_json)
                VALUES (?, ?)
                """,
                (dedup_key, entry.model_dump_json()),
            )

    def delete_source(self, source_id: str) -> None:
        self.sources.pop(source_id, None)
        with self._connect() as conn:
            conn.execute("DELETE FROM policy_monitor_sources WHERE source_id = ?", (source_id,))

    def get_credits_used(self, day_utc: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT credits_used FROM olostep_credit_usage WHERE day_utc = ?",
                (day_utc,),
            ).fetchone()
            return int(row[0]) if row else 0

    def reserve_credits(self, day_utc: str, amount: int, daily_limit: int) -> bool:
        """Atomically reserve credits across concurrent workers/processes (BEGIN IMMEDIATE)."""
        if amount < 0:
            return False
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT credits_used FROM olostep_credit_usage WHERE day_utc = ?",
                (day_utc,),
            ).fetchone()
            used = int(row[0]) if row else 0
            if used + amount > daily_limit:
                conn.rollback()
                return False
            conn.execute(
                """
                INSERT INTO olostep_credit_usage (day_utc, credits_used, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT (day_utc) DO UPDATE SET
                    credits_used = excluded.credits_used,
                    updated_at = datetime('now')
                """,
                (day_utc, used + amount),
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def adjust_credits(self, day_utc: str, delta: int) -> int:
        """Adjust daily credits after provider returns exact usage (clamped >= 0)."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT credits_used FROM olostep_credit_usage WHERE day_utc = ?",
                (day_utc,),
            ).fetchone()
            used = int(row[0]) if row else 0
            new_used = max(0, used + delta)
            conn.execute(
                """
                INSERT INTO olostep_credit_usage (day_utc, credits_used, updated_at)
                VALUES (?, ?, datetime('now'))
                ON CONFLICT (day_utc) DO UPDATE SET
                    credits_used = excluded.credits_used,
                    updated_at = datetime('now')
                """,
                (day_utc, new_used),
            )
            conn.commit()
            return new_used
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_cached_search(self, cache_key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT response_json FROM olostep_search_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            return str(row[0]) if row else None

    def put_cached_search(
        self, cache_key: str, *, query_text: str, host: str, response_json: str
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO olostep_search_cache (
                    cache_key, query_text, host, response_json, created_at
                )
                VALUES (?, ?, ?, ?, datetime('now'))
                ON CONFLICT (cache_key) DO UPDATE SET
                    response_json = excluded.response_json,
                    created_at = datetime('now')
                """,
                (cache_key, query_text, host, response_json),
            )

    def stats(self) -> dict[str, Any]:
        return {
            "sources": len(self.sources),
            "reviews": len(self.reviews),
            "published_versions": len(self.published_versions),
            "db_path": str(self._db_path),
        }
