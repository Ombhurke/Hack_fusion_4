"""Durable Stage 7 voice bridge storage (WAL SQLite default + Postgres schema-parity backend).

Replaces `InMemoryVoiceBridgeStore` as the default integrated store so suggestions, pending
drafts, scoped sessions, submissions, coexisting channel provenance, callbacks, unified
reservations, and audit events survive restarts and fail closed if storage is unavailable.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from fastapi import HTTPException, status

from app.core.config import Settings

# ONE authoritative SQLite ledger shared with standalone `loksuno-voice/start.py`.
DEFAULT_VOICE_BRIDGE_DB = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "LokSunoVoice" / "calls.sqlite3"
from app.core.paths import resolve_repo_root

_LOKSUNO_VOICE_DIR = resolve_repo_root() / "loksuno-voice"


def _load_planner_module() -> Any:
    if str(_LOKSUNO_VOICE_DIR) not in sys.path:
        sys.path.insert(0, str(_LOKSUNO_VOICE_DIR))
    import planner as voice_planner  # type: ignore[import-not-found]

    return voice_planner


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _day_start_epoch(now_ts: float) -> float:
    dt = datetime.fromtimestamp(now_ts, tz=UTC)
    return dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


class VoiceBridgeStore(Protocol):
    def save_session(self, rec: dict[str, Any]) -> None: ...
    def get_session_by_id(self, session_id: str) -> dict[str, Any] | None: ...
    def get_session_by_cap_hash(self, cap_hash: str) -> dict[str, Any] | None: ...
    def get_session_by_conversation_id(self, conversation_id: str) -> dict[str, Any] | None: ...
    def bind_session_conversation(self, session_id: str, conversation_id: str) -> dict[str, Any] | None: ...
    def end_session(self, session_id: str) -> dict[str, Any] | None: ...
    def mark_session_consent(self, session_id: str, confirmed: bool) -> dict[str, Any] | None: ...

    def reserve_slot(
        self,
        *,
        reservation_id: str,
        actor_key: str,
        case_ref: str | None,
        transport: str,
        daily_cap: int,
        cooldown_seconds: int,
        now_ts: float | None = None,
    ) -> None: ...
    def finish_reservation(self, reservation_id: str, final_status: str) -> None: ...
    def get_budget_snapshot(self, *, daily_cap: int, now_ts: float | None = None) -> dict[str, Any]: ...

    def save_draft(self, rec: dict[str, Any]) -> dict[str, Any]: ...
    def get_draft(self, draft_id: str) -> dict[str, Any] | None: ...
    def update_draft_submitted(self, draft_id: str, case_ref: str) -> None: ...

    def upsert_suggestion(self, rec: dict[str, Any]) -> tuple[dict[str, Any], bool]: ...
    def get_suggestion(self, suggestion_id: str) -> dict[str, Any] | None: ...
    def update_suggestion_decision(self, suggestion_id: str, *, status_val: str, note: str | None, schedule_state: str, decided_by: str | None = None) -> dict[str, Any]: ...
    def list_suggestions_for_case(self, case_ref: str) -> list[dict[str, Any]]: ...
    def list_suggestions(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]: ...

    def save_submission(self, rec: dict[str, Any]) -> bool: ...
    def list_submissions(self, case_ref: str, kind: str) -> list[dict[str, Any]]: ...

    def add_provenance(self, case_ref: str, entry: dict[str, Any]) -> None: ...
    def list_provenance(self, case_ref: str) -> list[dict[str, Any]]: ...

    def get_callback(self, dedup_key: str) -> dict[str, Any] | None: ...
    def save_callback(self, dedup_key: str, rec: dict[str, Any]) -> None: ...
    def list_callbacks(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]: ...

    def record_event(self, ev: dict[str, Any]) -> None: ...
    def list_events(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]: ...


class SqliteVoiceBridgeStore:
    """Durable WAL-mode SQLite bridge store with atomic cross-channel voice reservations."""

    def __init__(self, db_path: str | Path | None = None, *, daily_cap: int = 3, cooldown_seconds: int = 60) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_VOICE_BRIDGE_DB
        self._lock = threading.RLock()
        self._daily_cap = daily_cap
        self._cooldown_seconds = cooldown_seconds
        planner_mod = _load_planner_module()
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            # Reuse the single authoritative CallPlannerStore on the SAME SQLite file
            # so standalone console calls, inbound PSTN, and portal browser voice share
            # ONE unified reservation ledger & call-intent queue.
            self.planner = planner_mod.CallPlannerStore(
                self.db_path,
                budget_policy=planner_mod.UnifiedBudgetPolicy(
                    daily_cap=daily_cap,
                    max_concurrent=1,
                    recipient_cooldown_seconds=cooldown_seconds,
                    case_cooldown_seconds=cooldown_seconds,
                ),
            )
            init_conn = sqlite3.connect(str(self.db_path), timeout=5.0)
            try:
                init_conn.execute("PRAGMA journal_mode=WAL;")
                init_conn.execute("PRAGMA busy_timeout=5000;")
                init_conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS voice_scoped_sessions (
                        session_id TEXT PRIMARY KEY,
                        cap_hash TEXT NOT NULL UNIQUE,
                        actor_user_id TEXT,
                        actor_role TEXT NOT NULL,
                        transport TEXT NOT NULL,
                        department_id TEXT,
                        objective_type TEXT NOT NULL,
                        case_ref TEXT,
                        case_version INTEGER,
                        cycle_id TEXT,
                        conversation_id TEXT UNIQUE,
                        language TEXT NOT NULL DEFAULT 'en',
                        consent_confirmed INTEGER NOT NULL DEFAULT 0,
                        identity_verified INTEGER NOT NULL DEFAULT 0,
                        reservation_id TEXT,
                        expires_at TEXT NOT NULL,
                        consumed INTEGER NOT NULL DEFAULT 0,
                        revoked INTEGER NOT NULL DEFAULT 0,
                        ended_at TEXT,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS voice_unified_reservations (
                        reservation_id TEXT PRIMARY KEY,
                        actor_hash TEXT NOT NULL,
                        case_ref TEXT,
                        department_id TEXT,
                        transport TEXT NOT NULL,
                        status TEXT NOT NULL,
                        created_epoch REAL NOT NULL,
                        released_epoch REAL
                    );

                    CREATE TABLE IF NOT EXISTS voice_pending_drafts (
                        draft_id TEXT PRIMARY KEY,
                        owner_user_id TEXT NOT NULL,
                        conversation_id TEXT NOT NULL,
                        category_id TEXT NOT NULL,
                        subcategory TEXT NOT NULL,
                        department_id TEXT,
                        title TEXT NOT NULL,
                        description TEXT NOT NULL,
                        taluka TEXT NOT NULL,
                        jurisdiction_id TEXT,
                        locality TEXT NOT NULL,
                        desired_outcome TEXT,
                        language TEXT NOT NULL DEFAULT 'en',
                        explicitly_confirmed INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL,
                        case_ref TEXT,
                        idempotency_key TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS voice_call_suggestions (
                        suggestion_id TEXT PRIMARY KEY,
                        idemp_key TEXT NOT NULL UNIQUE,
                        case_ref TEXT NOT NULL,
                        case_version INTEGER NOT NULL,
                        department_id TEXT,
                        objective_type TEXT NOT NULL,
                        cycle_id TEXT,
                        reason_code TEXT NOT NULL,
                        reason_summary TEXT NOT NULL,
                        questions_json TEXT NOT NULL DEFAULT '[]',
                        missing_fields_json TEXT NOT NULL DEFAULT '[]',
                        authorized_contact_hint TEXT,
                        deadline_at TEXT,
                        source_event_kind TEXT NOT NULL DEFAULT 'ai_employee',
                        schedule_state TEXT NOT NULL DEFAULT 'pending_officer_review',
                        sensitive_or_identity_hiding INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL,
                        decision_note TEXT,
                        decided_by_user_id TEXT,
                        live_call_dispatched INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS voice_case_submissions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        submission_id TEXT NOT NULL,
                        conversation_id TEXT NOT NULL,
                        case_ref TEXT NOT NULL,
                        case_version INTEGER NOT NULL,
                        cycle_id TEXT,
                        kind TEXT NOT NULL,
                        source_transport TEXT NOT NULL,
                        explicitly_confirmed INTEGER NOT NULL DEFAULT 0,
                        payload_json TEXT NOT NULL,
                        review_status TEXT NOT NULL,
                        ai_employee_next_action TEXT,
                        disagreement_detected INTEGER NOT NULL DEFAULT 0,
                        is_late INTEGER NOT NULL DEFAULT 0,
                        recorded_at TEXT NOT NULL,
                        UNIQUE (case_ref, conversation_id, kind, submission_id)
                    );

                    CREATE TABLE IF NOT EXISTS voice_channel_provenance (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        case_ref TEXT NOT NULL,
                        channel TEXT NOT NULL,
                        transport TEXT,
                        conversation_id TEXT,
                        outcome TEXT NOT NULL,
                        explicitly_confirmed INTEGER NOT NULL DEFAULT 0,
                        is_late INTEGER NOT NULL DEFAULT 0,
                        recorded_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS voice_provider_callbacks (
                        dedup_key TEXT PRIMARY KEY,
                        conversation_id TEXT NOT NULL,
                        session_id TEXT,
                        case_ref TEXT,
                        department_id TEXT,
                        kind TEXT NOT NULL,
                        call_outcome TEXT,
                        summary_redacted TEXT,
                        received_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS voice_audit_events (
                        event_id TEXT PRIMARY KEY,
                        case_ref TEXT,
                        department_id TEXT,
                        kind TEXT NOT NULL,
                        outcome TEXT NOT NULL,
                        detail TEXT,
                        created_at TEXT NOT NULL
                    );
                    """
                )
            finally:
                init_conn.close()
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Durable voice storage unavailable: {exc}",
            ) from exc

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA busy_timeout=5000;")
                conn.execute("BEGIN IMMEDIATE;")
                yield conn
                if conn.in_transaction:
                    conn.execute("COMMIT;")
            except HTTPException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            except Exception as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Durable voice storage transaction failed.",
                ) from exc
            finally:
                conn.close()

    def _row_to_session(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["consent_confirmed"] = bool(d["consent_confirmed"])
        d["identity_verified"] = bool(d["identity_verified"])
        d["consumed"] = bool(d["consumed"])
        d["revoked"] = bool(d["revoked"])
        return d

    def save_session(self, rec: dict[str, Any]) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO voice_scoped_sessions (
                    session_id, cap_hash, actor_user_id, actor_role, transport,
                    department_id, objective_type, case_ref, case_version, cycle_id,
                    conversation_id, language, consent_confirmed, identity_verified,
                    reservation_id, expires_at, consumed, revoked, ended_at, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    rec["session_id"],
                    rec["cap_hash"],
                    rec.get("actor_user_id"),
                    rec["actor_role"],
                    rec.get("transport", "browser_voice"),
                    rec.get("department_id"),
                    rec["objective_type"],
                    rec.get("case_ref"),
                    rec.get("case_version"),
                    rec.get("cycle_id"),
                    rec.get("conversation_id"),
                    rec.get("language", "en"),
                    int(bool(rec.get("consent_confirmed", False))),
                    int(bool(rec.get("identity_verified", False))),
                    rec.get("reservation_id"),
                    rec["expires_at"],
                    int(bool(rec.get("consumed", False))),
                    int(bool(rec.get("revoked", False))),
                    rec.get("ended_at"),
                    rec.get("created_at") or _now_iso(),
                ),
            )

    def get_session_by_id(self, session_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM voice_scoped_sessions WHERE session_id = ?", (session_id,)).fetchone()
            return self._row_to_session(row)

    def get_session_by_cap_hash(self, cap_hash: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM voice_scoped_sessions WHERE cap_hash = ?", (cap_hash,)).fetchone()
            return self._row_to_session(row)

    def get_session_by_conversation_id(self, conversation_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM voice_scoped_sessions WHERE conversation_id = ?", (conversation_id,)).fetchone()
            return self._row_to_session(row)

    def bind_session_conversation(self, session_id: str, conversation_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM voice_scoped_sessions WHERE session_id = ?", (session_id,)).fetchone()
            if row is None:
                return None
            if row["conversation_id"] and row["conversation_id"] != conversation_id:
                raise HTTPException(status_code=409, detail="Session is already bound to a different conversation_id.")
            conn.execute("UPDATE voice_scoped_sessions SET conversation_id = ? WHERE session_id = ?", (conversation_id, session_id))
            updated = conn.execute("SELECT * FROM voice_scoped_sessions WHERE session_id = ?", (session_id,)).fetchone()
            return self._row_to_session(updated)

    def mark_session_consent(self, session_id: str, confirmed: bool) -> dict[str, Any] | None:
        with self._tx() as conn:
            conn.execute("UPDATE voice_scoped_sessions SET consent_confirmed = ? WHERE session_id = ?", (int(bool(confirmed)), session_id))
            row = conn.execute("SELECT * FROM voice_scoped_sessions WHERE session_id = ?", (session_id,)).fetchone()
            return self._row_to_session(row)

    def end_session(self, session_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE voice_scoped_sessions SET revoked = 1, ended_at = COALESCE(ended_at, ?) WHERE session_id = ?",
                (_now_iso(), session_id),
            )
            row = conn.execute("SELECT * FROM voice_scoped_sessions WHERE session_id = ?", (session_id,)).fetchone()
            return self._row_to_session(row)

    # ---- Atomic unified reservation ledger delegated to loksuno-voice CallPlannerStore ----

    def _sync_planner_budget(self, *, daily_cap: int, cooldown_seconds: int) -> None:
        planner_mod = _load_planner_module()
        if (
            self.planner.budget.daily_cap != daily_cap
            or self.planner.budget.recipient_cooldown_seconds != cooldown_seconds
            or self.planner.budget.case_cooldown_seconds != cooldown_seconds
        ):
            self.planner.budget = planner_mod.UnifiedBudgetPolicy(
                daily_cap=daily_cap,
                max_concurrent=1,
                recipient_cooldown_seconds=cooldown_seconds,
                case_cooldown_seconds=cooldown_seconds,
            )

    def reserve_slot(
        self,
        *,
        reservation_id: str,
        actor_key: str,
        case_ref: str | None,
        transport: str,
        daily_cap: int,
        cooldown_seconds: int,
        department_id: str | None = None,
        now_ts: float | None = None,
    ) -> str:
        _ = (actor_key, department_id)
        with self._lock:
            self._sync_planner_budget(daily_cap=daily_cap, cooldown_seconds=cooldown_seconds)
            res = self.planner.reserve_voice_slot(
                source=transport,
                session_ref=reservation_id,
                case_ref=case_ref,
                now_ts=now_ts,
            )
            return str(res["reservation_id"])

    def finish_reservation(self, reservation_id: str, final_status: str) -> None:
        mapped = (
            "released"
            if final_status == "released"
            else "unknown_pending_reconcile"
            if final_status in ("unknown", "unknown_pending_reconcile")
            else "completed"
        )
        with self._lock:
            # Support both planner reservation_id and session_ref (legacy bridge IDs).
            self.planner.finish_reservation(reservation_id=reservation_id, status=mapped)
            self.planner.finish_reservation(session_ref=reservation_id, status=mapped)

    def enqueue_and_optionally_approve_intent(
        self,
        *,
        case_ref: str,
        case_version: int,
        event_kind: str,
        cycle_id: str | None,
        authorized_phone: str | None,
        consent_active: bool,
        opted_out: bool,
        declined_before: bool,
        already_answered: bool,
        case_status: str,
        deadline_epoch: int | None,
        high_risk_or_sensitive: bool,
        summary: str,
        approve: bool,
    ) -> dict[str, Any]:
        planner_mod = _load_planner_module()
        sig = planner_mod.CaseSignal(
            case_ref=case_ref,
            case_version=case_version,
            event_kind=event_kind if event_kind in planner_mod.ALLOWED_EVENT_KINDS else "other",
            authorized_phone=authorized_phone,
            cycle_id=cycle_id,
            phone_verified=bool(authorized_phone),
            consent_active=consent_active,
            opted_out=opted_out,
            declined_before=declined_before,
            already_answered=already_answered,
            case_status=case_status,
            deadline_epoch=deadline_epoch,
            high_risk_or_sensitive=high_risk_or_sensitive,
            summary=summary,
        )
        enq = self.planner.plan_and_enqueue(sig)
        if approve and consent_active and enq.get("status") in ("pending_approval", "requires_officer_review"):
            return self.planner.approve_intent(str(enq["intent_id"]))
        return enq

    def get_budget_snapshot(self, *, daily_cap: int, now_ts: float | None = None) -> dict[str, Any]:
        now = time.time() if now_ts is None else now_ts
        day_start = _day_start_epoch(now)
        with self._tx() as conn:
            used_today = conn.execute(
                "SELECT COUNT(*) FROM unified_voice_reservations WHERE created_at >= ? AND status NOT IN ('released', 'stale_recovered')",
                (day_start,),
            ).fetchone()[0]
            # Also count legacy standalone `calls` rows if present in the shared ledger.
            has_calls = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='calls'"
            ).fetchone()
            calls_active = 0
            calls_unknown = 0
            if has_calls:
                calls_active = conn.execute(
                    "SELECT COUNT(*) FROM calls WHERE state IN ('initiating','initiated','ringing','in-progress')"
                ).fetchone()[0]
                calls_unknown = conn.execute(
                    "SELECT COUNT(*) FROM calls WHERE state = 'unknown'"
                ).fetchone()[0]
            active_count = (
                conn.execute("SELECT COUNT(*) FROM unified_voice_reservations WHERE status = 'reserved'").fetchone()[0]
                + calls_active
            )
            unknown_count = (
                conn.execute("SELECT COUNT(*) FROM unified_voice_reservations WHERE status = 'unknown_pending_reconcile'").fetchone()[0]
                + calls_unknown
            )
            return {
                "daily_cap": int(daily_cap),
                "used_today": int(used_today),
                "remaining_today": max(0, int(daily_cap) - int(used_today)),
                "active_sessions": int(active_count),
                "unknown_blocked": int(unknown_count),
            }

    # ---- Pending confirmed Sahayak voice drafts ----

    def save_draft(self, rec: dict[str, Any]) -> dict[str, Any]:
        with self._tx() as conn:
            existing = conn.execute(
                "SELECT * FROM voice_pending_drafts WHERE idempotency_key = ?",
                (rec["idempotency_key"],),
            ).fetchone()
            if existing is not None:
                d = dict(existing)
                d["explicitly_confirmed"] = bool(d["explicitly_confirmed"])
                return d
            conn.execute(
                """
                INSERT INTO voice_pending_drafts (
                    draft_id, owner_user_id, conversation_id, category_id, subcategory,
                    department_id, title, description, taluka, jurisdiction_id, locality,
                    desired_outcome, language, explicitly_confirmed, status, case_ref,
                    idempotency_key, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    rec["draft_id"],
                    rec["owner_user_id"],
                    rec["conversation_id"],
                    rec["category_id"],
                    rec.get("subcategory", "General"),
                    rec.get("department_id"),
                    rec["title"],
                    rec["description"],
                    rec["taluka"],
                    rec.get("jurisdiction_id"),
                    rec["locality"],
                    rec.get("desired_outcome"),
                    rec.get("language", "en"),
                    int(bool(rec.get("explicitly_confirmed", False))),
                    rec["status"],
                    rec.get("case_ref"),
                    rec["idempotency_key"],
                    rec.get("created_at") or _now_iso(),
                ),
            )
            return dict(rec)

    def get_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM voice_pending_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["explicitly_confirmed"] = bool(d["explicitly_confirmed"])
            return d

    def update_draft_submitted(self, draft_id: str, case_ref: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE voice_pending_drafts SET status = 'submitted', case_ref = ? WHERE draft_id = ?",
                (case_ref, draft_id),
            )

    # ---- Idempotent AI Employee suggestions ----

    def _row_to_suggestion(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "suggestion_id": row["suggestion_id"],
            "case_ref": row["case_ref"],
            "case_version": int(row["case_version"]),
            "department_id": row["department_id"],
            "objective_type": row["objective_type"],
            "cycle_id": row["cycle_id"],
            "reason_code": row["reason_code"],
            "reason_summary": row["reason_summary"],
            "questions": json.loads(row["questions_json"] or "[]"),
            "missing_fields": json.loads(row["missing_fields_json"] or "[]"),
            "authorized_contact_hint": row["authorized_contact_hint"],
            "deadline_at": row["deadline_at"],
            "source_event_kind": row["source_event_kind"],
            "schedule_state": row["schedule_state"],
            "sensitive_or_identity_hiding": bool(row["sensitive_or_identity_hiding"]),
            "status": row["status"],
            "decision_note": row["decision_note"],
            "live_call_dispatched": bool(row["live_call_dispatched"]),
            "created_at": row["created_at"],
        }

    def upsert_suggestion(self, rec: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        idemp_key = f"{rec['case_ref']}|{rec['case_version']}|{rec['objective_type']}|{rec.get('cycle_id') or ''}|{rec['reason_code']}"
        now = rec.get("created_at") or _now_iso()
        with self._tx() as conn:
            existing = conn.execute("SELECT * FROM voice_call_suggestions WHERE idemp_key = ?", (idemp_key,)).fetchone()
            if existing is not None:
                return self._row_to_suggestion(existing), False
            conn.execute(
                """
                INSERT INTO voice_call_suggestions (
                    suggestion_id, idemp_key, case_ref, case_version, department_id,
                    objective_type, cycle_id, reason_code, reason_summary, questions_json,
                    missing_fields_json, authorized_contact_hint, deadline_at,
                    source_event_kind, schedule_state, sensitive_or_identity_hiding,
                    status, decision_note, live_call_dispatched, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    rec["suggestion_id"],
                    idemp_key,
                    rec["case_ref"],
                    int(rec["case_version"]),
                    rec.get("department_id"),
                    rec["objective_type"],
                    rec.get("cycle_id"),
                    rec["reason_code"],
                    rec["reason_summary"],
                    json.dumps(rec.get("questions") or []),
                    json.dumps(rec.get("missing_fields") or []),
                    rec.get("authorized_contact_hint"),
                    rec.get("deadline_at"),
                    rec.get("source_event_kind", "ai_employee"),
                    rec.get("schedule_state", "pending_officer_review"),
                    int(bool(rec.get("sensitive_or_identity_hiding", False))),
                    rec["status"],
                    rec.get("decision_note"),
                    int(bool(rec.get("live_call_dispatched", False))),
                    now,
                    now,
                ),
            )
            inserted = conn.execute("SELECT * FROM voice_call_suggestions WHERE suggestion_id = ?", (rec["suggestion_id"],)).fetchone()
            return self._row_to_suggestion(inserted), True

    def get_suggestion(self, suggestion_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM voice_call_suggestions WHERE suggestion_id = ?", (suggestion_id,)).fetchone()
            return self._row_to_suggestion(row) if row else None

    def update_suggestion_decision(
        self,
        suggestion_id: str,
        *,
        status_val: str,
        note: str | None,
        schedule_state: str,
        decided_by: str | None = None,
    ) -> dict[str, Any]:
        with self._tx() as conn:
            conn.execute(
                """
                UPDATE voice_call_suggestions
                SET status = ?, decision_note = ?, schedule_state = ?, decided_by_user_id = ?, updated_at = ?
                WHERE suggestion_id = ?
                """,
                (status_val, note, schedule_state, decided_by, _now_iso(), suggestion_id),
            )
            row = conn.execute("SELECT * FROM voice_call_suggestions WHERE suggestion_id = ?", (suggestion_id,)).fetchone()
            return self._row_to_suggestion(row)

    def list_suggestions_for_case(self, case_ref: str) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM voice_call_suggestions WHERE case_ref = ? ORDER BY created_at DESC",
                (case_ref,),
            ).fetchall()
            return [self._row_to_suggestion(r) for r in rows]

    def list_suggestions(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(limit, 100))
        with self._tx() as conn:
            if department_id:
                rows = conn.execute(
                    "SELECT * FROM voice_call_suggestions WHERE department_id = ? ORDER BY created_at DESC LIMIT ?",
                    (department_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM voice_call_suggestions ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            return [self._row_to_suggestion(r) for r in rows]

    # ---- Submissions & coexisting provenance ----

    def save_submission(self, rec: dict[str, Any]) -> bool:
        with self._tx() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO voice_case_submissions (
                    submission_id, conversation_id, case_ref, case_version, cycle_id,
                    kind, source_transport, explicitly_confirmed, payload_json,
                    review_status, ai_employee_next_action, disagreement_detected, is_late, recorded_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    rec["submission_id"],
                    rec["conversation_id"],
                    rec["case_ref"],
                    int(rec["case_version"]),
                    rec.get("cycle_id"),
                    rec["kind"],
                    rec.get("source_transport", "browser_voice"),
                    int(bool(rec.get("explicitly_confirmed", False))),
                    json.dumps(rec),
                    rec["review_status"],
                    rec.get("ai_employee_next_action"),
                    int(bool(rec.get("disagreement_detected", False))),
                    int(bool(rec.get("is_late", False))),
                    rec.get("recorded_at") or _now_iso(),
                ),
            )
            return cur.rowcount > 0

    def list_submissions(self, case_ref: str, kind: str) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM voice_case_submissions WHERE case_ref = ? AND kind = ? ORDER BY id ASC",
                (case_ref, kind),
            ).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def add_provenance(self, case_ref: str, entry: dict[str, Any]) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO voice_channel_provenance (
                    case_ref, channel, transport, conversation_id, outcome,
                    explicitly_confirmed, is_late, recorded_at
                ) VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    case_ref,
                    entry["channel"],
                    entry.get("transport"),
                    entry.get("conversation_id"),
                    entry["outcome"],
                    int(bool(entry.get("explicitly_confirmed", False))),
                    int(bool(entry.get("is_late", False))),
                    entry.get("recorded_at") or _now_iso(),
                ),
            )

    def list_provenance(self, case_ref: str) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT channel, transport, conversation_id, outcome, explicitly_confirmed, is_late, recorded_at FROM voice_channel_provenance WHERE case_ref = ? ORDER BY id ASC",
                (case_ref,),
            ).fetchall()
            return [
                {
                    "channel": r["channel"],
                    "transport": r["transport"],
                    "conversation_id": r["conversation_id"],
                    "outcome": r["outcome"],
                    "explicitly_confirmed": bool(r["explicitly_confirmed"]),
                    "is_late": bool(r["is_late"]),
                    "recorded_at": r["recorded_at"],
                }
                for r in rows
            ]

    # ---- Callbacks & sanitized audit events ----

    def get_callback(self, dedup_key: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM voice_provider_callbacks WHERE dedup_key = ?", (dedup_key,)).fetchone()
            return dict(row) if row else None

    def save_callback(self, dedup_key: str, rec: dict[str, Any]) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO voice_provider_callbacks (
                    dedup_key, conversation_id, session_id, case_ref, department_id,
                    kind, call_outcome, summary_redacted, received_at
                ) VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    dedup_key,
                    rec["conversation_id"],
                    rec.get("session_id"),
                    rec.get("case_ref"),
                    rec.get("department_id"),
                    rec["kind"],
                    rec.get("call_outcome"),
                    rec.get("summary"),
                    rec.get("received_at") or _now_iso(),
                ),
            )

    def list_callbacks(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(limit, 100))
        with self._tx() as conn:
            if department_id:
                rows = conn.execute(
                    "SELECT * FROM voice_provider_callbacks WHERE department_id = ? ORDER BY received_at DESC LIMIT ?",
                    (department_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM voice_provider_callbacks ORDER BY received_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            return [dict(r) for r in rows]

    def record_event(self, ev: dict[str, Any]) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO voice_audit_events (
                    event_id, case_ref, department_id, kind, outcome, detail, created_at
                ) VALUES (?,?,?,?,?,?,?)
                """,
                (
                    ev["event_id"],
                    ev.get("case_ref"),
                    ev.get("department_id"),
                    ev["kind"],
                    ev["outcome"],
                    ev.get("detail") or "",
                    ev.get("created_at") or _now_iso(),
                ),
            )

    def list_events(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(limit, 100))
        with self._tx() as conn:
            if department_id:
                rows = conn.execute(
                    "SELECT event_id, case_ref, department_id, kind, outcome, detail, created_at FROM voice_audit_events WHERE department_id = ? ORDER BY created_at DESC LIMIT ?",
                    (department_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT event_id, case_ref, department_id, kind, outcome, detail, created_at FROM voice_audit_events ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            return [dict(r) for r in rows]


class PostgresVoiceBridgeStore:
    """Postgres adapter matching `supabase/migrations_proposed/20261229_voice_integration_additive.sql`.

    Activated ONLY when `VOICE_BRIDGE_STORE_BACKEND=postgres` after the migration is approved
    and applied. Fails closed (503) if the proposed tables are not deployed yet.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @contextmanager
    def _tx(self) -> Iterator[Any]:
        from app.core.database import open_backend_service_transaction

        try:
            with open_backend_service_transaction(self._settings) as conn:
                yield conn
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Postgres voice bridge storage unavailable (apply approved additive migration first).",
            ) from exc

    def _not_ready(self) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Postgres voice bridge tables are not deployed yet; keep VOICE_BRIDGE_STORE_BACKEND=sqlite until migration is approved.",
        )

    def save_session(self, rec: dict[str, Any]) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO app.voice_scoped_sessions (
                    session_id, cap_hash, actor_user_id, actor_role, transport,
                    department_id, objective_type, case_ref, case_version, cycle_id,
                    language, consent_confirmed, identity_verified, expires_at
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    rec["session_id"],
                    rec["cap_hash"],
                    rec.get("actor_user_id"),
                    rec["actor_role"],
                    rec.get("transport", "browser_voice"),
                    rec.get("department_id"),
                    rec["objective_type"],
                    rec.get("case_ref"),
                    rec.get("case_version"),
                    rec.get("cycle_id"),
                    rec.get("language", "en"),
                    bool(rec.get("consent_confirmed", False)),
                    bool(rec.get("identity_verified", False)),
                    rec["expires_at"],
                ),
            )

    def list_events(self, *, department_id: str | None = None, limit: int = 40) -> list[dict[str, Any]]:
        lim = max(1, min(limit, 100))
        with self._tx() as conn:
            if department_id:
                rows = conn.execute(
                    "SELECT event_id, case_ref, department_id, kind, outcome, detail, created_at FROM app.voice_audit_events WHERE department_id = %s ORDER BY created_at DESC LIMIT %s",
                    (department_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT event_id, case_ref, department_id, kind, outcome, detail, created_at FROM app.voice_audit_events ORDER BY created_at DESC LIMIT %s",
                    (lim,),
                ).fetchall()
            return [
                {
                    "event_id": r[0],
                    "case_ref": r[1],
                    "department_id": r[2],
                    "kind": r[3],
                    "outcome": r[4],
                    "detail": r[5] or "",
                    "created_at": r[6].isoformat() if hasattr(r[6], "isoformat") else str(r[6]),
                }
                for r in rows
            ]

    def record_event(self, ev: dict[str, Any]) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO app.voice_audit_events (event_id, case_ref, department_id, kind, outcome, detail)
                VALUES (%s,%s,%s,%s,%s,%s)
                """,
                (ev["event_id"], ev.get("case_ref"), ev.get("department_id"), ev["kind"], ev["outcome"], ev.get("detail") or ""),
            )

    def __getattr__(self, _name: str) -> Any:
        def _fail(*_args: Any, **_kwargs: Any) -> Any:
            raise self._not_ready()

        return _fail


def create_default_voice_store(settings: Settings) -> SqliteVoiceBridgeStore | PostgresVoiceBridgeStore:
    if settings.voice_bridge_store_backend == "postgres":
        return PostgresVoiceBridgeStore(settings)
    return SqliteVoiceBridgeStore(settings.voice_bridge_db_path or DEFAULT_VOICE_BRIDGE_DB)
