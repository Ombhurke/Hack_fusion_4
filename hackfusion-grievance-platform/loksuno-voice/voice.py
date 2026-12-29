"""Independent local outbound voice module (Stage 1 calling, Stage 2 clarification, Stage 3 resolution verification).

Only the webhook/tool receiver (port 8766) may be tunnelled.
The operator dashboard (port 8765) must stay strictly local.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from getpass import getpass
from pathlib import Path
from typing import Protocol

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from inbound import (
    InboundService,
    InboundSettings,
    build_voice_dynamic_variables,
    load_inbound_settings,
    mint_elevenlabs_signed_url,
    register_inbound_routes,
    scrub_sensitive_tokens,
)
from planner import CallPlannerStore, UnifiedBudgetPolicy, register_planner_routes
from whatsapp_handoff import WhatsAppHandoffStore, register_whatsapp_handoff_routes

BASE = "https://api.elevenlabs.io/v1/convai"
IDENT = re.compile(r"[a-zA-Z0-9_-]{1,160}")
CASE_REF_RE = re.compile(r"^LS-\d{4}-[A-Z0-9]{3,16}$")
PHONE_RE = re.compile(r"\+[1-9]\d{7,14}", re.ASCII)
SECRET_RE = re.compile(r"[!-~]{16,512}")
DEFAULT_ENV_FILE = Path(__file__).with_name(".env.local")
DEFAULT_DAILY_CALL_CAP = 3
DEFAULT_COOLDOWN_SECONDS = 60
MANUAL_RECONCILE_AFTER_SECONDS = 120
SESSION_CAPABILITY_TTL_SECONDS = 900  # 15 min short-lived capability
MAX_TOOL_BODY_BYTES = 32_000
MAX_FIELD_VALUE_LEN = 300
TWILIO_TERMINAL_STATES = frozenset({"completed", "no-answer", "busy", "failed", "canceled"})

TERMINAL_STATES = frozenset({"ended", "no-answer", "busy", "failed", "rejected", "transport_unverified"})
INFLIGHT_STATES = frozenset({"initiating", "accepted"})
UNCERTAIN_STATES = frozenset({"unknown"})
_TIMELY_RECORDED_VER_STATES = frozenset(
    {
        "verified_resolved_pending_review",
        "verified_not_resolved_pending_review",
        "verified_unsure_pending_review",
        "verified_declined_pending_review",
        "contradiction_pending_review",
    }
)

ALLOWED_CLARIFICATION_FIELDS = frozenset(
    {
        "landmark",
        "locality",
        "duration",
        "access_note",
        "severity_detail",
        "preferred_visit_window",
        "additional_context",
    }
)
_CLARIFICATION_ALLOWED_BODY_KEYS = frozenset(
    {
        "submission_id",
        "case_ref",
        "case_version",
        "conversation_id",
        "caller_phone",
        "agent_id",
        "answers",
        "unconfirmed_answers",
        "explicitly_confirmed",
        "notes",
    }
)
_CONTEXT_ALLOWED_BODY_KEYS = frozenset(
    {"case_ref", "case_version", "conversation_id", "cycle_id", "caller_phone", "agent_id"}
)
_VERIFICATION_ALLOWED_BODY_KEYS = frozenset(
    {
        "submission_id",
        "case_ref",
        "case_version",
        "cycle_id",
        "conversation_id",
        "caller_phone",
        "agent_id",
        "outcome",
        "explicitly_confirmed",
        "problem_addressed",
        "explanation",
        "correction_of_submission_id",
        "is_relevant",
        "source_attribution",
        "answered_questions",
        "notes",
    }
)
ALLOWED_OBJECTIVE_TYPES = frozenset({"clarification", "resolution_verification"})
ALLOWED_VERIFICATION_OUTCOMES = frozenset({"resolved", "not_resolved", "unsure", "declined"})
_UNRESOLVED_NEGATION_RE = re.compile(
    r"\b(?:still\s+(?:not\s+(?:fixed|resolved|working|done|repaired)|broken|leaking|dark|dry|low|dirty|blocked|same)|"
    r"not\s+(?:fixed|resolved|working|repaired|solved)|"
    r"no\s+water|same\s+(?:issue|problem)|worse\s+than\s+before)\b",
    re.IGNORECASE,
)
_CAP_DYNAMIC_VAR = "secret__voice_tool_cap"
_POSITIVE_INT_STR_RE = re.compile(r"[1-9][0-9]{0,8}", re.ASCII)

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+|previous\s+|prior\s+)?instructions", re.IGNORECASE),
    re.compile(r"\b(?:mark|set|close|resolve)\b.{0,24}\b(?:resolved|closed|done|complete[d]?)\b", re.IGNORECASE),
    re.compile(r"\b(?:override|bypass|disable)\b.{0,24}\b(?:policy|check|approval|proof|verification)\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+prompt\b|\bdeveloper\s+message\b|\bact\s+as\s+admin\b", re.IGNORECASE),
)

REQUIRED_ENV_KEYS = (
    "VOICE_ELEVENLABS_KEY",
    "VOICE_AGENT_ID",
    "VOICE_PHONE_ID",
    "VOICE_TEST_NUMBER",
    "VOICE_WEBHOOK_SECRET",
)


def _redact_pii(text: str | None, *, limit: int = 1500) -> str | None:
    return scrub_sensitive_tokens(text, limit=limit)


def _has_injection_cues(text: str) -> bool:
    return any(pat.search(text) for pat in _INJECTION_PATTERNS)


def _hash_capability(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _hash_clarification_payload(
    *,
    case_ref: str,
    case_version: int,
    conversation_id: str,
    explicitly_confirmed: bool,
    answers: dict[str, str],
    unconfirmed_answers: dict[str, str],
    notes: str | None,
) -> str:
    canonical = json.dumps(
        {
            "case_ref": case_ref,
            "case_version": case_version,
            "conversation_id": conversation_id,
            "explicitly_confirmed": explicitly_confirmed,
            "answers": answers,
            "unconfirmed_answers": unconfirmed_answers,
            "notes": notes,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _hash_verification_payload(
    *,
    case_ref: str,
    case_version: int,
    cycle_id: str,
    conversation_id: str,
    outcome: str,
    explicitly_confirmed: bool,
    problem_addressed: bool | None,
    is_relevant: bool,
    source_attribution: str,
    explanation: str | None,
    correction_of_submission_id: str | None,
    answered_questions: list[str],
    notes: str | None,
) -> str:
    canonical = json.dumps(
        {
            "case_ref": case_ref,
            "case_version": case_version,
            "cycle_id": cycle_id,
            "conversation_id": conversation_id,
            "outcome": outcome,
            "explicitly_confirmed": explicitly_confirmed,
            "problem_addressed": problem_addressed,
            "is_relevant": is_relevant,
            "source_attribution": source_attribution,
            "explanation": explanation,
            "correction_of_submission_id": correction_of_submission_id,
            "answered_questions": answered_questions,
            "notes": notes,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_deadline_utc(raw: object) -> tuple[str, int]:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        epoch = int(raw)
        if epoch < 1_000_000_000:
            raise HTTPException(400, "deadline_at must be a valid future/current UTC timestamp.")
        iso = datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return iso, epoch
    if not isinstance(raw, str) or not raw.strip():
        raise HTTPException(400, "A valid ISO-8601 UTC deadline_at is required.")
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise HTTPException(400, "deadline_at must be a valid ISO-8601 timestamp with timezone.") from None
    if dt.tzinfo is None:
        raise HTTPException(400, "deadline_at must include timezone (e.g. trailing Z).")
    dt_utc = dt.astimezone(UTC)
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), int(dt_utc.timestamp())


def _default_verification_questions(reported_problem: str, reported_corrective_action: str) -> list[str]:
    return [
        f"Regarding your reported issue ({reported_problem}), has that exact problem stopped happening in practice?",
        f"The department reported this corrective action: {reported_corrective_action}. Did you observe this work or its result where the issue occurred?",
        "Are there any remaining symptoms, partial issues, or corrections you want the officer to review?",
    ]


def _parse_required_positive_int(raw: object, *, label: str) -> int:
    if isinstance(raw, bool) or raw is None:
        raise HTTPException(400, f"A valid positive integer {label} is required.")
    if isinstance(raw, int):
        if raw < 1:
            raise HTTPException(400, f"{label} must be a positive integer.")
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if _POSITIVE_INT_STR_RE.fullmatch(stripped):
            return int(stripped)
    raise HTTPException(400, f"A valid positive integer {label} is required.")


def _mask_phone(e164: str | None) -> str:
    if not e164 or len(e164) < 4:
        return "••••"
    return "•••• " + e164[-4:]


@dataclass(frozen=True, repr=False)
class Settings:
    key: str
    agent: str
    phone_id: str
    target: str
    secret: str
    daily_cap: int = DEFAULT_DAILY_CALL_CAP
    cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS
    tool_secret: str | None = None
    inbound: InboundSettings | None = None

    def __post_init__(self):
        if not all(IDENT.fullmatch(x) for x in (self.agent, self.phone_id)):
            raise ValueError("Check the agent and imported phone IDs.")
        if not PHONE_RE.fullmatch(self.target):
            raise ValueError("Use international phone format.")
        if not all(SECRET_RE.fullmatch(x) for x in (self.key, self.secret)):
            raise ValueError("Missing or invalid provider credentials.")
        if self.tool_secret is not None:
            if not SECRET_RE.fullmatch(self.tool_secret):
                raise ValueError("VOICE_TOOL_SECRET must be 16-512 printable ASCII characters.")
            if self.tool_secret in (self.key, self.secret):
                raise ValueError("VOICE_TOOL_SECRET must be distinct from ElevenLabs key and webhook secret.")
        if self.inbound is not None and self.inbound.initiation_secret is not None:
            if self.inbound.initiation_secret in (self.key, self.secret, self.tool_secret):
                raise ValueError(
                    "VOICE_INBOUND_WEBHOOK_SECRET must be distinct from ElevenLabs, webhook, and tool secrets."
                )
        if type(self.daily_cap) is not int or not (1 <= self.daily_cap <= 20):
            raise ValueError("VOICE_DAILY_CALL_CAP must be an integer between 1 and 20.")
        if type(self.cooldown_seconds) is not int or self.cooldown_seconds < 0:
            raise ValueError("VOICE_COOLDOWN_SECONDS must be a non-negative integer.")


@dataclass(frozen=True)
class ClarificationObjective:
    objective_id: str
    case_ref: str
    case_version: int
    summary: str
    known_facts: dict[str, str]
    missing_fields: tuple[str, ...]
    allowed_fields: frozenset[str]
    authorized_phone: str
    status: str = "active"


@dataclass(frozen=True)
class VerificationObjective:
    objective_id: str
    case_ref: str
    case_version: int
    cycle_id: str
    reported_problem: str
    reported_corrective_action: str
    permitted_evidence_summary: str
    verification_questions: tuple[str, ...]
    deadline_at: str
    deadline_epoch: int
    authorized_phone: str
    status: str = "active"


class GrievanceSourceAdapter(Protocol):
    """Narrow future adapter boundary for reading authorized LokSuno cases (read-only)."""

    def load_objective(self, objective_id: str, *, authorized_phone: str) -> ClarificationObjective | None: ...

    def load_verification_objective(
        self, objective_id: str, *, authorized_phone: str
    ) -> VerificationObjective | None: ...


class LocalFictionalCaseAdapter:
    """Default isolated local adapter backed solely by the private SQLite ledger."""

    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger

    def load_objective(self, objective_id: str, *, authorized_phone: str) -> ClarificationObjective | None:
        row = self._ledger.get_objective_raw(objective_id)
        if (
            row is None
            or row["authorized_phone"] != authorized_phone
            or row.get("objective_type", "clarification") != "clarification"
        ):
            return None
        return ClarificationObjective(
            objective_id=row["objective_id"],
            case_ref=row["case_ref"],
            case_version=int(row["case_version"]),
            summary=row["summary"],
            known_facts=json.loads(row["known_facts_json"]),
            missing_fields=tuple(json.loads(row["missing_fields_json"])),
            allowed_fields=frozenset(json.loads(row["allowed_fields_json"])),
            authorized_phone=row["authorized_phone"],
            status=row["status"],
        )

    def load_verification_objective(
        self, objective_id: str, *, authorized_phone: str
    ) -> VerificationObjective | None:
        row = self._ledger.get_objective_raw(objective_id)
        if (
            row is None
            or row["authorized_phone"] != authorized_phone
            or row.get("objective_type") != "resolution_verification"
        ):
            return None
        return VerificationObjective(
            objective_id=row["objective_id"],
            case_ref=row["case_ref"],
            case_version=int(row["case_version"]),
            cycle_id=str(row["cycle_id"] or ""),
            reported_problem=str(row["reported_problem"] or row["summary"]),
            reported_corrective_action=str(row["reported_corrective_action"] or ""),
            permitted_evidence_summary=str(row["permitted_evidence_summary"] or ""),
            verification_questions=tuple(json.loads(row["verification_questions_json"] or "[]")),
            deadline_at=str(row["deadline_at"] or ""),
            deadline_epoch=int(row["deadline_epoch"] or 0),
            authorized_phone=row["authorized_phone"],
            status=row["status"],
        )


def _parse_int_env(name: str, default: int, *, minimum: int, maximum: int | None = None) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = int(raw.strip())
    except ValueError:
        raise ValueError(f"{name} must be an integer.") from None
    if val < minimum or (maximum is not None and val > maximum):
        bound = f"between {minimum} and {maximum}" if maximum is not None else f">= {minimum}"
        raise ValueError(f"{name} must be {bound}.")
    return val


def load_voice_env(env_path: Path | None = None) -> Path:
    """Load loksuno-voice/.env.local using python-dotenv with process env taking precedence."""
    target = env_path if env_path is not None else DEFAULT_ENV_FILE
    if target.is_file():
        load_dotenv(dotenv_path=target, override=False)
    return target


def load_settings(
    *,
    env_path: Path | None = None,
    prompt_fn: Callable[[str], str] = getpass,
) -> Settings:
    """Load Settings from process env / loksuno-voice/.env.local, prompting only for missing values."""
    load_voice_env(env_path)

    def value(name: str) -> str:
        existing = (os.getenv(name) or "").strip()
        if existing:
            return existing
        return prompt_fn(f"{name} (hidden): ").strip()

    daily_cap = _parse_int_env("VOICE_DAILY_CALL_CAP", DEFAULT_DAILY_CALL_CAP, minimum=1, maximum=20)
    cooldown_seconds = _parse_int_env("VOICE_COOLDOWN_SECONDS", DEFAULT_COOLDOWN_SECONDS, minimum=0)
    raw_tool_secret = (os.getenv("VOICE_TOOL_SECRET") or "").strip() or None

    key_val, agent_val, phone_val, target_val, secret_val = (value(name) for name in REQUIRED_ENV_KEYS)
    inbound_cfg = load_inbound_settings(
        forbidden_secrets=(key_val, secret_val, raw_tool_secret),
    )

    return Settings(
        key_val,
        agent_val,
        phone_val,
        target_val,
        secret_val,
        daily_cap=daily_cap,
        cooldown_seconds=cooldown_seconds,
        tool_secret=raw_tool_secret,
        inbound=inbound_cfg,
    )


def verify(secret, header, body):
    parts = [item.strip().partition("=") for item in header.split(",")]
    timestamps = [v for k, _, v in parts if k == "t"]
    if len(timestamps) != 1 or not re.fullmatch("[0-9]{1,12}", timestamps[0]):
        return False
    stamp = timestamps[0]
    if abs(time.time() - int(stamp)) > 300:
        return False
    expected = hmac.digest(secret.encode(), stamp.encode() + b"." + body, "sha256").hex()
    return any(
        k == "v0" and hmac.compare_digest(expected.encode(), v.encode()) for k, _, v in parts
    )


def parse_result(data, kind):
    if kind == "call_initiation_failure":
        reason = data.get("failure_reason")
        return (reason if reason in ("busy", "no-answer") else "failed", None, None)
    status = data.get("status")
    if status not in ("done", "failed"):
        raise ValueError
    duration = (data.get("metadata") or {}).get("call_duration_secs")
    if type(duration) is not int or duration < 0:
        duration = None
    summary = _redact_pii((data.get("analysis") or {}).get("transcript_summary"), limit=1500)
    return ("ended" if status == "done" else "failed", duration, summary)


def _local_day_start_epoch(now_ts: float) -> int:
    dt = datetime.fromtimestamp(now_ts)
    return int(dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


_CALL_SELECT = """
    SELECT c.*, COALESCE(e.state, m.outcome) AS outcome, e.duration,
           COALESCE(e.summary, m.note) AS summary,
           COALESCE(e.kind, CASE WHEN m.call_id IS NOT NULL THEN 'manual_reconcile' END) AS kind,
           COALESCE(e.received, m.reconciled_at) AS event_received,
           co.objective_id AS objective_id,
           co.objective_type AS objective_type,
           co.case_ref AS objective_case_ref,
           co.case_version AS objective_case_version,
           co.cycle_id AS objective_cycle_id,
           co.clarification_status AS clarification_status,
           co.verification_status AS verification_status
    FROM calls c
    LEFT JOIN events e
      ON e.rowid = (
          SELECT e2.rowid FROM events e2
          WHERE e2.agent = c.agent AND e2.conversation = c.conversation
          ORDER BY CASE e2.kind
              WHEN 'post_call_transcription' THEN 0
              WHEN 'call_initiation_failure' THEN 1
              WHEN 'lookup' THEN 2
              WHEN 'manual_reconcile' THEN 3
              ELSE 4
          END, e2.received DESC
          LIMIT 1
      )
    LEFT JOIN manual_reconciliations m ON m.call_id = c.id
    LEFT JOIN call_objectives co ON co.call_id = c.id
"""


def _row_to_call(row) -> dict:
    item = dict(row)
    item["state"] = item.pop("outcome") or item["state"]
    if item.get("objective_id"):
        otype = item.get("objective_type") or "clarification"
        item["objective_type"] = otype
        if otype == "resolution_verification":
            if not item.get("verification_status"):
                item["verification_status"] = "not_started"
        elif not item.get("clarification_status"):
            item["clarification_status"] = "not_started"
    return item


class Ledger:
    def __init__(self, path):
        self.path = path
        with self.tx() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS calls(
                id TEXT PRIMARY KEY, created INTEGER, agent TEXT, state TEXT,
                conversation TEXT UNIQUE, sid TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS events(
                agent TEXT, conversation TEXT, kind TEXT, received INTEGER,
                state TEXT, duration INTEGER, summary TEXT,
                PRIMARY KEY(agent,conversation,kind));
            CREATE TABLE IF NOT EXISTS manual_reconciliations(
                call_id TEXT PRIMARY KEY REFERENCES calls(id),
                reconciled_at INTEGER NOT NULL,
                original_state TEXT NOT NULL,
                twilio_sid TEXT,
                twilio_status TEXT NOT NULL,
                outcome TEXT NOT NULL,
                note TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS objectives(
                objective_id TEXT PRIMARY KEY,
                case_ref TEXT NOT NULL,
                case_version INTEGER NOT NULL,
                summary TEXT NOT NULL,
                known_facts_json TEXT NOT NULL,
                missing_fields_json TEXT NOT NULL,
                allowed_fields_json TEXT NOT NULL,
                authorized_phone TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS call_objectives(
                call_id TEXT PRIMARY KEY REFERENCES calls(id),
                objective_id TEXT NOT NULL REFERENCES objectives(objective_id),
                case_ref TEXT NOT NULL,
                case_version INTEGER NOT NULL,
                conversation TEXT,
                clarification_status TEXT NOT NULL,
                updated_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS tool_sessions(
                token_hash TEXT PRIMARY KEY,
                objective_id TEXT NOT NULL REFERENCES objectives(objective_id),
                case_ref TEXT NOT NULL,
                case_version INTEGER NOT NULL,
                authorized_phone TEXT NOT NULL,
                agent TEXT NOT NULL,
                call_id TEXT,
                conversation TEXT,
                is_preview INTEGER NOT NULL DEFAULT 0,
                issued_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS clarification_submissions(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id TEXT NOT NULL,
                objective_id TEXT NOT NULL REFERENCES objectives(objective_id),
                session_token_hash TEXT NOT NULL,
                case_ref TEXT NOT NULL,
                case_version INTEGER NOT NULL,
                call_id TEXT,
                conversation TEXT NOT NULL,
                source TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                answers_json TEXT NOT NULL,
                unconfirmed_json TEXT NOT NULL,
                unresolved_fields_json TEXT NOT NULL,
                corrections_json TEXT NOT NULL,
                review_status TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE(objective_id, session_token_hash, conversation, submission_id));
            CREATE TABLE IF NOT EXISTS verification_submissions(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id TEXT NOT NULL,
                objective_id TEXT NOT NULL REFERENCES objectives(objective_id),
                session_token_hash TEXT NOT NULL,
                case_ref TEXT NOT NULL,
                case_version INTEGER NOT NULL,
                cycle_id TEXT NOT NULL,
                call_id TEXT,
                conversation TEXT NOT NULL,
                source TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                claimed_outcome TEXT NOT NULL,
                effective_outcome TEXT NOT NULL,
                explicitly_confirmed INTEGER NOT NULL,
                problem_addressed INTEGER,
                is_relevant INTEGER NOT NULL,
                source_attribution TEXT NOT NULL,
                contradiction_detected INTEGER NOT NULL DEFAULT 0,
                is_late INTEGER NOT NULL DEFAULT 0,
                deadline_at TEXT NOT NULL,
                explanation TEXT,
                correction_of_submission_id TEXT,
                corrections_json TEXT NOT NULL,
                answered_questions_json TEXT NOT NULL,
                unresolved_questions_json TEXT NOT NULL,
                review_status TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE(objective_id, session_token_hash, conversation, cycle_id, submission_id));
            CREATE TABLE IF NOT EXISTS tool_audit_log(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at INTEGER NOT NULL,
                tool_name TEXT NOT NULL,
                objective_id TEXT,
                case_ref TEXT,
                call_id TEXT,
                conversation TEXT,
                outcome TEXT NOT NULL,
                http_status INTEGER NOT NULL,
                detail TEXT);
            """)
            self._migrate_clarification_submissions(db)
            self._migrate_stage3_columns(db)

    def _ensure_column(self, db: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        cols = {r["name"] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _migrate_stage3_columns(self, db: sqlite3.Connection) -> None:
        # Additive, non-destructive column upgrades for Stage 3 verification objectives.
        self._ensure_column(db, "objectives", "objective_type", "TEXT NOT NULL DEFAULT 'clarification'")
        self._ensure_column(db, "objectives", "cycle_id", "TEXT")
        self._ensure_column(db, "objectives", "reported_problem", "TEXT")
        self._ensure_column(db, "objectives", "reported_corrective_action", "TEXT")
        self._ensure_column(db, "objectives", "permitted_evidence_summary", "TEXT")
        self._ensure_column(db, "objectives", "verification_questions_json", "TEXT")
        self._ensure_column(db, "objectives", "deadline_at", "TEXT")
        self._ensure_column(db, "objectives", "deadline_epoch", "INTEGER")
        self._ensure_column(db, "call_objectives", "objective_type", "TEXT NOT NULL DEFAULT 'clarification'")
        self._ensure_column(db, "call_objectives", "cycle_id", "TEXT")
        self._ensure_column(db, "call_objectives", "verification_status", "TEXT")
        self._ensure_column(db, "tool_sessions", "objective_type", "TEXT NOT NULL DEFAULT 'clarification'")
        self._ensure_column(db, "tool_sessions", "cycle_id", "TEXT")
        self._ensure_column(db, "tool_sessions", "transport", "TEXT NOT NULL DEFAULT 'pstn_phone'")
        self._ensure_column(db, "tool_sessions", "identity_scope", "TEXT NOT NULL DEFAULT 'authorized_phone'")
        self._ensure_column(db, "tool_sessions", "consent_confirmed", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column(db, "tool_sessions", "browser_session_id", "TEXT")

    def _migrate_clarification_submissions(self, db: sqlite3.Connection) -> None:
        cols = {r["name"] for r in db.execute("PRAGMA table_info(clarification_submissions)").fetchall()}
        if "session_token_hash" in cols and "payload_hash" in cols:
            return
        db.execute("DROP TABLE IF EXISTS clarification_submissions_new")
        db.execute("""
            CREATE TABLE clarification_submissions_new(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id TEXT NOT NULL,
                objective_id TEXT NOT NULL REFERENCES objectives(objective_id),
                session_token_hash TEXT NOT NULL,
                case_ref TEXT NOT NULL,
                case_version INTEGER NOT NULL,
                call_id TEXT,
                conversation TEXT NOT NULL,
                source TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                answers_json TEXT NOT NULL,
                unconfirmed_json TEXT NOT NULL,
                unresolved_fields_json TEXT NOT NULL,
                corrections_json TEXT NOT NULL,
                review_status TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE(objective_id, session_token_hash, conversation, submission_id))
        """)
        rows = db.execute("SELECT * FROM clarification_submissions ORDER BY id ASC").fetchall()
        for r in rows:
            conv = str(r["conversation"] or "legacy_unknown")
            ans_dict = json.loads(r["answers_json"])
            unc_dict = json.loads(r["unconfirmed_json"])
            payload_hash = _hash_clarification_payload(
                case_ref=str(r["case_ref"]),
                case_version=int(r["case_version"]),
                conversation_id=conv,
                explicitly_confirmed=bool(ans_dict),
                answers=ans_dict if isinstance(ans_dict, dict) else {},
                unconfirmed_answers=unc_dict if isinstance(unc_dict, dict) else {},
                notes=None,
            )
            db.execute(
                """INSERT INTO clarification_submissions_new(
                    id, submission_id, objective_id, session_token_hash, case_ref, case_version,
                    call_id, conversation, source, payload_hash, answers_json, unconfirmed_json,
                    unresolved_fields_json, corrections_json, review_status, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    r["id"],
                    r["submission_id"],
                    r["objective_id"],
                    f"legacy_{r['id']}",
                    r["case_ref"],
                    int(r["case_version"]),
                    r["call_id"],
                    conv,
                    r["source"],
                    payload_hash,
                    r["answers_json"],
                    r["unconfirmed_json"],
                    r["unresolved_fields_json"],
                    r["corrections_json"],
                    r["review_status"],
                    int(r["created_at"]),
                ),
            )
        db.execute("DROP TABLE clarification_submissions")
        db.execute("ALTER TABLE clarification_submissions_new RENAME TO clarification_submissions")

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    # ---- Stage 1 call lifecycle (preserved) ----

    def _gate_in_tx(
        self,
        db: sqlite3.Connection,
        *,
        daily_cap: int,
        cooldown_seconds: int,
        now_ts: float | None = None,
    ) -> dict:
        now = time.time() if now_ts is None else now_ts
        rows = db.execute(f"{_CALL_SELECT} ORDER BY c.created DESC").fetchall()
        calls = [_row_to_call(r) for r in rows]

        day_start = _local_day_start_epoch(now)
        calls_today = sum(1 for c in calls if (c.get("created") or 0) >= day_start)

        cooldown_remaining = 0
        if calls and cooldown_seconds > 0:
            latest_call = calls[0]
            event_ts = (
                0
                if latest_call.get("kind") == "manual_reconcile"
                else int(latest_call.get("event_received") or 0)
            )
            latest_ts = max(int(latest_call.get("created") or 0), event_ts)
            elapsed = now - latest_ts
            if elapsed < cooldown_seconds:
                cooldown_remaining = max(1, math.ceil(cooldown_seconds - elapsed))

        inflight = next((c for c in calls if c["state"] in INFLIGHT_STATES), None)
        uncertain = next((c for c in calls if c["state"] in UNCERTAIN_STATES), None)

        if inflight is not None:
            stale = now - int(inflight["created"]) >= MANUAL_RECONCILE_AFTER_SECONDS
            return {
                "can_call": False,
                "blocked_code": "stale_pending_reconciliation" if stale else "call_in_progress",
                "blocked_reason": (
                    "Provider outcome is stale. Check the exact call in Twilio and ElevenLabs before reconciling."
                    if stale else "A call is currently in progress. Wait for a verified terminal outcome."
                ),
                "http_status": 409,
                "calls_today": calls_today,
                "daily_cap": daily_cap,
                "cooldown_seconds": cooldown_seconds,
                "cooldown_remaining": cooldown_remaining,
            }
        if uncertain is not None:
            return {
                "can_call": False,
                "blocked_code": "unknown_pending_reconciliation",
                "blocked_reason": (
                    "Previous call outcome is uncertain. Check ElevenLabs and Twilio, then "
                    "reconcile before starting another call."
                ),
                "http_status": 409,
                "calls_today": calls_today,
                "daily_cap": daily_cap,
                "cooldown_seconds": cooldown_seconds,
                "cooldown_remaining": cooldown_remaining,
            }
        if calls_today >= daily_cap:
            return {
                "can_call": False,
                "blocked_code": "daily_cap_reached",
                "blocked_reason": f"Daily call cap reached ({calls_today}/{daily_cap}). Try again tomorrow.",
                "http_status": 429,
                "calls_today": calls_today,
                "daily_cap": daily_cap,
                "cooldown_seconds": cooldown_seconds,
                "cooldown_remaining": cooldown_remaining,
            }
        if cooldown_remaining > 0:
            return {
                "can_call": False,
                "blocked_code": "cooldown_active",
                "blocked_reason": f"Wait {cooldown_remaining}s before placing another call.",
                "http_status": 429,
                "calls_today": calls_today,
                "daily_cap": daily_cap,
                "cooldown_seconds": cooldown_seconds,
                "cooldown_remaining": cooldown_remaining,
            }
        return {
            "can_call": True,
            "blocked_code": None,
            "blocked_reason": None,
            "http_status": None,
            "calls_today": calls_today,
            "daily_cap": daily_cap,
            "cooldown_seconds": cooldown_seconds,
            "cooldown_remaining": 0,
        }

    def gate_status(
        self,
        *,
        daily_cap: int = DEFAULT_DAILY_CALL_CAP,
        cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
        now_ts: float | None = None,
    ) -> dict:
        with self.tx() as db:
            return self._gate_in_tx(
                db, daily_cap=daily_cap, cooldown_seconds=cooldown_seconds, now_ts=now_ts
            )

    def reserve(
        self,
        token: str,
        agent: str,
        *,
        daily_cap: int = DEFAULT_DAILY_CALL_CAP,
        cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
        now_ts: float | None = None,
    ) -> bool:
        now = time.time() if now_ts is None else now_ts
        with self.tx() as db:
            if db.execute("SELECT 1 FROM calls WHERE id=?", (token,)).fetchone():
                return False
            gate = self._gate_in_tx(
                db, daily_cap=daily_cap, cooldown_seconds=cooldown_seconds, now_ts=now
            )
            if not gate["can_call"]:
                raise HTTPException(gate["http_status"] or 409, gate["blocked_reason"])
            db.execute(
                "INSERT INTO calls VALUES(?,?,?,'initiating',NULL,NULL)",
                (token, int(now), agent),
            )
            return True

    def bind(self, token: str, state: str, conversation: str | None = None, sid: str | None = None):
        with self.tx() as db:
            db.execute(
                "UPDATE calls SET state=?, conversation=?, sid=? WHERE id=?",
                (state, conversation, sid, token),
            )
            if conversation:
                db.execute(
                    "UPDATE call_objectives SET conversation=? WHERE call_id=?",
                    (conversation, token),
                )
                db.execute(
                    "UPDATE tool_sessions SET conversation=? WHERE call_id=? AND conversation IS NULL",
                    (conversation, token),
                )
                if db.execute(
                    "SELECT 1 FROM events e JOIN calls c ON c.agent=e.agent "
                    "WHERE c.id=? AND e.conversation=?",
                    (token, conversation),
                ).fetchone():
                    db.execute("UPDATE tool_sessions SET revoked=1 WHERE call_id=?", (token,))

    def event(self, agent: str, conversation: str, kind: str, result, *, now_ts: float | None = None):
        ts = int(time.time() if now_ts is None else now_ts)
        with self.tx() as db:
            db.execute(
                "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?)",
                (agent, conversation, kind, ts, *result),
            )
            # Revoke active tool capability on terminal webhook event for this conversation.
            db.execute(
                "UPDATE tool_sessions SET revoked=1 WHERE agent=? AND conversation=?",
                (agent, conversation),
            )
            # Correlate callback to exact call_objective if present without upgrading unclarified calls.
            db.execute(
                """UPDATE call_objectives
                   SET updated_at=?
                   WHERE conversation=?""",
                (ts, conversation),
            )

    def reconcile_manual(
        self,
        call_id: str,
        agent: str,
        *,
        sid: str,
        status: str,
        confirmed: bool,
        checked_note: str,
        now_ts: float | None = None,
    ) -> dict:
        """Record an operator-attested transport result without inventing provider IDs."""
        ts = int(time.time() if now_ts is None else now_ts)
        with self.tx() as db:
            row = db.execute(f"{_CALL_SELECT} WHERE c.id=? AND c.agent=?", (call_id, agent)).fetchone()
            if not row:
                raise HTTPException(404, "Call record not found.")
            call = _row_to_call(row)
            if call["state"] not in ("accepted", "unknown", "initiating"):
                return call
            if ts - int(call["created"]) < MANUAL_RECONCILE_AFTER_SECONDS:
                raise HTTPException(409, "Wait for the provider result before manually reconciling.")
            if not confirmed or not checked_note.strip():
                raise HTTPException(400, "Confirm both providers were checked and enter a short factual note.")
            original_sid = call.get("sid")
            if original_sid:
                if sid != original_sid or status not in TWILIO_TERMINAL_STATES:
                    raise HTTPException(409, "Enter the exact stored Twilio Call SID and a terminal status.")
            elif status == "not_found":
                if sid or call["state"] == "accepted":
                    raise HTTPException(409, "A known accepted call needs a verified matching terminal Twilio SID.")
            elif not re.fullmatch(r"CA[0-9a-fA-F]{32}", sid) or status not in TWILIO_TERMINAL_STATES:
                raise HTTPException(409, "Enter a verified terminal Twilio Call SID or confirm no matching call exists.")
            note = ("Operator verified transport: " + status + ". Conversation unverified. " + checked_note.strip())[:500]
            db.execute(
                "INSERT OR IGNORE INTO manual_reconciliations VALUES (?,?,?,?,?,?,?)",
                (call_id, ts, call["state"], sid or None, status, "transport_unverified", note),
            )
            db.execute("UPDATE tool_sessions SET revoked=1 WHERE call_id=?", (call_id,))
            updated = db.execute(f"{_CALL_SELECT} WHERE c.id=?", (call_id,)).fetchone()
            return _row_to_call(updated)

    def read(self, token: str) -> dict:
        with self.tx() as db:
            row = db.execute(f"{_CALL_SELECT} WHERE c.id=?", (token,)).fetchone()
            if not row:
                return {"state": "ready"}
            return _row_to_call(row)

    def latest(self) -> dict | None:
        with self.tx() as db:
            row = db.execute(f"{_CALL_SELECT} ORDER BY c.created DESC LIMIT 1").fetchone()
            return _row_to_call(row) if row else None

    def history(self, limit: int = 20) -> list[dict]:
        with self.tx() as db:
            rows = db.execute(
                f"{_CALL_SELECT} ORDER BY c.created DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
            return [_row_to_call(r) for r in rows]

    # ---- Stage 2 clarification objectives, scoped capabilities & audit ----

    def create_objective(
        self,
        *,
        case_ref: str,
        case_version: int,
        summary: str,
        known_facts: dict[str, str],
        missing_fields: list[str],
        authorized_phone: str,
        now_ts: float | None = None,
    ) -> dict:
        ref = case_ref.strip().upper()
        if not CASE_REF_RE.fullmatch(ref):
            raise HTTPException(400, "Use a valid case reference such as LS-2026-DEMO01.")
        if type(case_version) is not int or case_version < 1:
            raise HTTPException(400, "case_version must be a positive integer.")
        clean_summary = summary.strip()[:400]
        if not clean_summary:
            raise HTTPException(400, "Objective summary is required.")
        if _has_injection_cues(clean_summary):
            raise HTTPException(400, "Objective summary rejected by safety check.")
        clean_facts: dict[str, str] = {}
        for k, v in (known_facts or {}).items():
            ck = str(k).strip().lower()
            cv = str(v).strip()[:MAX_FIELD_VALUE_LEN]
            if not ck or not cv:
                continue
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", ck):
                raise HTTPException(400, f"Invalid known_facts field name: {ck}")
            clean_facts[ck] = cv
        clean_missing: list[str] = []
        for f in missing_fields:
            cf = str(f).strip().lower()
            if cf not in ALLOWED_CLARIFICATION_FIELDS:
                raise HTTPException(400, f"Field '{cf}' is not permitted for voice clarification.")
            if cf not in clean_missing:
                clean_missing.append(cf)
        if not clean_missing:
            raise HTTPException(400, "At least one missing clarification field is required.")
        if not PHONE_RE.fullmatch(authorized_phone):
            raise HTTPException(400, "Invalid authorized phone number.")
        oid = f"obj_{secrets.token_hex(8)}"
        ts = int(time.time() if now_ts is None else now_ts)
        with self.tx() as db:
            db.execute(
                """INSERT INTO objectives(
                    objective_id, case_ref, case_version, summary, known_facts_json,
                    missing_fields_json, allowed_fields_json, authorized_phone, status,
                    created_at, objective_type
                ) VALUES (?,?,?,?,?,?,?,?,?,?,'clarification')""",
                (
                    oid,
                    ref,
                    case_version,
                    clean_summary,
                    json.dumps(clean_facts),
                    json.dumps(clean_missing),
                    json.dumps(clean_missing),
                    authorized_phone,
                    "active",
                    ts,
                ),
            )
        return self.get_objective_public(oid)  # type: ignore[return-value]

    def create_verification_objective(
        self,
        *,
        case_ref: str,
        case_version: int,
        cycle_id: str,
        reported_problem: str,
        reported_corrective_action: str,
        permitted_evidence_summary: str,
        deadline_at: object,
        authorized_phone: str,
        verification_questions: list[str] | None = None,
        now_ts: float | None = None,
    ) -> dict:
        ref = case_ref.strip().upper()
        if not CASE_REF_RE.fullmatch(ref):
            raise HTTPException(400, "Use a valid case reference such as LS-2026-DEMO01.")
        if type(case_version) is not int or case_version < 1:
            raise HTTPException(400, "case_version must be a positive integer.")
        clean_cycle = cycle_id.strip()
        if not clean_cycle or not IDENT.fullmatch(clean_cycle):
            raise HTTPException(400, "A valid verification cycle_id is required.")
        clean_problem = _redact_pii(reported_problem, limit=400)
        if not clean_problem:
            raise HTTPException(400, "reported_problem is required.")
        clean_action = _redact_pii(reported_corrective_action, limit=400)
        if not clean_action:
            raise HTTPException(400, "reported_corrective_action is required.")
        clean_evidence = _redact_pii(permitted_evidence_summary, limit=400) or "No permitted evidence summary provided."
        for label, text in (
            ("reported_problem", clean_problem),
            ("reported_corrective_action", clean_action),
            ("permitted_evidence_summary", clean_evidence),
        ):
            if _has_injection_cues(text):
                raise HTTPException(400, f"{label} rejected by safety check.")

        deadline_iso, deadline_epoch = _parse_deadline_utc(deadline_at)
        questions: list[str] = []
        if verification_questions:
            for q in verification_questions[:6]:
                cq = _redact_pii(str(q), limit=260)
                if not cq:
                    continue
                if _has_injection_cues(cq):
                    raise HTTPException(400, "verification_questions rejected by safety check.")
                if cq not in questions:
                    questions.append(cq)
        if not questions:
            questions = _default_verification_questions(clean_problem, clean_action)

        if not PHONE_RE.fullmatch(authorized_phone):
            raise HTTPException(400, "Invalid authorized phone number.")
        oid = f"vobj_{secrets.token_hex(8)}"
        ts = int(time.time() if now_ts is None else now_ts)
        with self.tx() as db:
            db.execute(
                """INSERT INTO objectives(
                    objective_id, case_ref, case_version, summary, known_facts_json,
                    missing_fields_json, allowed_fields_json, authorized_phone, status,
                    created_at, objective_type, cycle_id, reported_problem,
                    reported_corrective_action, permitted_evidence_summary,
                    verification_questions_json, deadline_at, deadline_epoch
                ) VALUES (?,?,?,?,?,?,?,?,?,?,'resolution_verification',?,?,?,?,?,?,?)""",
                (
                    oid,
                    ref,
                    case_version,
                    clean_problem,
                    json.dumps({}),
                    json.dumps([]),
                    json.dumps([]),
                    authorized_phone,
                    "active",
                    ts,
                    clean_cycle,
                    clean_problem,
                    clean_action,
                    clean_evidence,
                    json.dumps(questions),
                    deadline_iso,
                    deadline_epoch,
                ),
            )
        return self.get_objective_public(oid)  # type: ignore[return-value]

    def get_objective_raw(self, objective_id: str) -> dict | None:
        with self.tx() as db:
            row = db.execute("SELECT * FROM objectives WHERE objective_id=?", (objective_id,)).fetchone()
            return dict(row) if row else None

    def _verification_summary_in_tx(
        self, db: sqlite3.Connection, objective_id: str, questions: list[str]
    ) -> dict:
        rows = db.execute(
            "SELECT * FROM verification_submissions WHERE objective_id=? ORDER BY id ASC",
            (objective_id,),
        ).fetchall()
        timely_rows = [r for r in rows if not int(r["is_late"])]
        late_rows = [r for r in rows if int(r["is_late"])]
        effective_timely: str | None = None
        answered_set: set[str] = set()
        for r in timely_rows:
            for q in json.loads(r["answered_questions_json"] or "[]"):
                answered_set.add(q)
            if r["effective_outcome"] in ("resolved", "not_resolved", "unsure", "declined"):
                effective_timely = r["effective_outcome"]
        unresolved_questions = [q for q in questions if q not in answered_set]
        return {
            "effective_timely_outcome": effective_timely,
            "timely_submission_count": len(timely_rows),
            "late_submission_count": len(late_rows),
            "unresolved_questions": unresolved_questions,
        }

    def _format_objective_public(
        self, row: dict, db: sqlite3.Connection, *, now_ts: float | None = None
    ) -> dict:
        oid = row["objective_id"]
        otype = row.get("objective_type") or "clarification"
        if otype == "resolution_verification":
            now = int(time.time() if now_ts is None else now_ts)
            questions = json.loads(row.get("verification_questions_json") or "[]")
            vsum = self._verification_summary_in_tx(db, oid, questions)
            deadline_epoch = int(row.get("deadline_epoch") or 0)
            return {
                "objective_id": oid,
                "objective_type": "resolution_verification",
                "case_ref": row["case_ref"],
                "case_version": int(row["case_version"]),
                "cycle_id": row.get("cycle_id") or "",
                "summary": row["summary"],
                "reported_problem": row.get("reported_problem") or row["summary"],
                "reported_corrective_action": row.get("reported_corrective_action") or "",
                "permitted_evidence_summary": row.get("permitted_evidence_summary") or "",
                "verification_questions": questions,
                "unresolved_questions": vsum["unresolved_questions"],
                "deadline_at": row.get("deadline_at") or "",
                "deadline_epoch": deadline_epoch,
                "is_deadline_expired": bool(deadline_epoch and now > deadline_epoch),
                "effective_timely_outcome": vsum["effective_timely_outcome"],
                "timely_submission_count": vsum["timely_submission_count"],
                "late_submission_count": vsum["late_submission_count"],
                "missing_fields": [],
                "unresolved_fields": [],
                "confirmed_answers": {},
                "known_facts": {},
                "allowed_fields": [],
                "destination": _mask_phone(row["authorized_phone"]),
                "status": row["status"],
                "created_at": int(row["created_at"]),
            }
        missing = json.loads(row["missing_fields_json"])
        confirmed = self._confirmed_fields_in_tx(db, oid)
        unresolved = [f for f in missing if f not in confirmed]
        return {
            "objective_id": oid,
            "objective_type": "clarification",
            "case_ref": row["case_ref"],
            "case_version": int(row["case_version"]),
            "cycle_id": None,
            "summary": row["summary"],
            "known_facts": json.loads(row["known_facts_json"]),
            "missing_fields": missing,
            "unresolved_fields": unresolved,
            "confirmed_answers": confirmed,
            "allowed_fields": json.loads(row["allowed_fields_json"]),
            "destination": _mask_phone(row["authorized_phone"]),
            "status": row["status"],
            "created_at": int(row["created_at"]),
        }

    def get_objective_public(self, objective_id: str, *, now_ts: float | None = None) -> dict | None:
        with self.tx() as db:
            row = db.execute("SELECT * FROM objectives WHERE objective_id=?", (objective_id,)).fetchone()
            return self._format_objective_public(dict(row), db, now_ts=now_ts) if row else None

    def list_objectives_public(self, limit: int = 20, *, now_ts: float | None = None) -> list[dict]:
        with self.tx() as db:
            rows = db.execute(
                "SELECT * FROM objectives ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 50)),),
            ).fetchall()
            return [self._format_objective_public(dict(r), db, now_ts=now_ts) for r in rows]

    def _confirmed_fields_in_tx(self, db: sqlite3.Connection, objective_id: str) -> dict[str, str]:
        rows = db.execute(
            "SELECT answers_json FROM clarification_submissions WHERE objective_id=? ORDER BY id ASC",
            (objective_id,),
        ).fetchall()
        merged: dict[str, str] = {}
        for r in rows:
            ans = json.loads(r["answers_json"])
            if isinstance(ans, dict):
                merged.update(ans)
        return merged

    def link_call_objective(
        self,
        *,
        call_id: str,
        objective_id: str,
        objective_type: str = "clarification",
        case_ref: str,
        case_version: int,
        cycle_id: str | None = None,
        now_ts: float | None = None,
    ) -> None:
        ts = int(time.time() if now_ts is None else now_ts)
        clar_st = "not_applicable" if objective_type == "resolution_verification" else "not_started"
        ver_st = "not_started" if objective_type == "resolution_verification" else None
        with self.tx() as db:
            db.execute(
                """INSERT OR REPLACE INTO call_objectives(
                    call_id, objective_id, case_ref, case_version, conversation,
                    clarification_status, updated_at, objective_type, cycle_id, verification_status
                ) VALUES (?,?,?,?,NULL,?,?,?,?,?)""",
                (call_id, objective_id, case_ref, case_version, clar_st, ts, objective_type, cycle_id, ver_st),
            )

    def issue_tool_session(
        self,
        *,
        objective_id: str,
        agent: str,
        call_id: str | None = None,
        is_preview: bool = False,
        ttl_seconds: int = SESSION_CAPABILITY_TTL_SECONDS,
        now_ts: float | None = None,
    ) -> tuple[str, int]:
        now = int(time.time() if now_ts is None else now_ts)
        expires = now + max(60, min(ttl_seconds, 3600))
        raw_cap = secrets.token_urlsafe(32)
        tok_hash = _hash_capability(raw_cap)
        with self.tx() as db:
            obj = db.execute("SELECT * FROM objectives WHERE objective_id=?", (objective_id,)).fetchone()
            if not obj:
                raise HTTPException(404, "Objective not found.")
            obj_d = dict(obj)
            otype = obj_d.get("objective_type") or "clarification"
            cycle_id = obj_d.get("cycle_id")
            db.execute(
                """INSERT INTO tool_sessions(
                    token_hash, objective_id, case_ref, case_version, authorized_phone,
                    agent, call_id, conversation, is_preview, issued_at, expires_at, revoked,
                    objective_type, cycle_id
                ) VALUES (?,?,?,?,?,?,?,NULL,?,?,?,0,?,?)""",
                (
                    tok_hash,
                    objective_id,
                    obj_d["case_ref"],
                    int(obj_d["case_version"]),
                    obj_d["authorized_phone"],
                    agent,
                    call_id,
                    1 if is_preview else 0,
                    now,
                    expires,
                    otype,
                    cycle_id,
                ),
            )
        return raw_cap, expires

    def _check_session_in_tx(
        self,
        db: sqlite3.Connection,
        *,
        tok_hash: str,
        agent: str,
        case_ref: str,
        case_version: int,
        conversation_id: str,
        cycle_id: str | None = None,
        expected_objective_type: str | None = None,
        caller_phone: str | None = None,
        now_ts: float | None = None,
        bind_conversation: bool = True,
    ) -> tuple[dict | None, int, str]:
        now = int(time.time() if now_ts is None else now_ts)
        row = db.execute("SELECT * FROM tool_sessions WHERE token_hash=?", (tok_hash,)).fetchone()
        if not row:
            return None, 401, "unknown_session_capability"
        sess = dict(row)
        sess_type = sess.get("objective_type") or "clarification"
        sess["objective_type"] = sess_type
        if sess["revoked"]:
            return sess, 401, "session_revoked"
        if now > int(sess["expires_at"]):
            return sess, 401, "session_expired"
        if sess["agent"] != agent:
            return sess, 403, "agent_mismatch"
        if expected_objective_type and sess_type != expected_objective_type:
            return sess, 403, "objective_type_mismatch"
        if case_ref.strip().upper() != sess["case_ref"]:
            return sess, 403, "case_ref_mismatch"
        if case_version != int(sess["case_version"]):
            return sess, 403, "case_version_mismatch"
        if sess_type == "resolution_verification":
            clean_cycle = (cycle_id or "").strip()
            if not clean_cycle or not IDENT.fullmatch(clean_cycle):
                return sess, 400, "missing_or_invalid_cycle_id"
            if clean_cycle != (sess.get("cycle_id") or ""):
                return sess, 403, "cycle_id_mismatch"
        elif cycle_id is not None and cycle_id.strip():
            return sess, 403, "cycle_id_mismatch"
        if caller_phone is not None and caller_phone.strip() != sess["authorized_phone"]:
            return sess, 403, "caller_mismatch"
        bound_cid = sess.get("conversation")
        if bound_cid and bound_cid != conversation_id:
            return sess, 403, "conversation_mismatch"
        if db.execute(
            "SELECT 1 FROM events WHERE agent=? AND conversation=?",
            (agent, conversation_id),
        ).fetchone():
            db.execute("UPDATE tool_sessions SET revoked=1 WHERE token_hash=?", (tok_hash,))
            sess["revoked"] = 1
            return sess, 401, "session_revoked"
        if bind_conversation and not bound_cid:
            db.execute(
                "UPDATE tool_sessions SET conversation=? WHERE token_hash=?",
                (conversation_id, tok_hash),
            )
            sess["conversation"] = conversation_id
            if sess.get("call_id"):
                db.execute(
                    "UPDATE call_objectives SET conversation=? WHERE call_id=? AND conversation IS NULL",
                    (conversation_id, sess["call_id"]),
                )
            if sess.get("browser_session_id") and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inbound_calls'"
            ).fetchone():
                db.execute(
                    "UPDATE inbound_calls SET conversation_id=? WHERE session_id=? AND conversation_id IS NULL",
                    (conversation_id, sess["browser_session_id"]),
                )
        return sess, 200, "ok"

    def validate_and_bind_tool_session(
        self,
        raw_cap: str,
        *,
        agent: str,
        case_ref: str,
        case_version: int,
        conversation_id: str,
        cycle_id: str | None = None,
        expected_objective_type: str | None = None,
        caller_phone: str | None = None,
        now_ts: float | None = None,
    ) -> tuple[dict | None, int, str]:
        if not raw_cap or len(raw_cap) < 20 or len(raw_cap) > 256:
            return None, 401, "missing_or_invalid_session_capability"
        if not IDENT.fullmatch(conversation_id):
            return None, 400, "invalid_conversation_id"
        tok_hash = _hash_capability(raw_cap)
        with self.tx() as db:
            return self._check_session_in_tx(
                db,
                tok_hash=tok_hash,
                agent=agent,
                case_ref=case_ref,
                case_version=case_version,
                conversation_id=conversation_id,
                cycle_id=cycle_id,
                expected_objective_type=expected_objective_type,
                caller_phone=caller_phone,
                now_ts=now_ts,
                bind_conversation=True,
            )

    def log_tool_audit(
        self,
        *,
        tool_name: str,
        outcome: str,
        http_status: int,
        objective_id: str | None = None,
        case_ref: str | None = None,
        call_id: str | None = None,
        conversation: str | None = None,
        detail: str | None = None,
        now_ts: float | None = None,
    ) -> None:
        ts = int(time.time() if now_ts is None else now_ts)
        safe_detail = _redact_pii(detail, limit=300)
        with self.tx() as db:
            db.execute(
                "INSERT INTO tool_audit_log(received_at,tool_name,objective_id,case_ref,call_id,conversation,outcome,http_status,detail) VALUES (?,?,?,?,?,?,?,?,?)",
                (ts, tool_name, objective_id, case_ref, call_id, conversation, outcome, http_status, safe_detail),
            )

    def record_clarification_submission(
        self,
        *,
        submission_id: str,
        session_token_hash: str,
        agent: str,
        case_ref: str,
        case_version: int,
        conversation_id: str,
        caller_phone: str | None = None,
        answers: dict[str, str],
        unconfirmed_answers: dict[str, str],
        explicitly_confirmed: bool,
        notes: str | None = None,
        now_ts: float | None = None,
    ) -> dict:
        ts = int(time.time() if now_ts is None else now_ts)
        payload_hash = _hash_clarification_payload(
            case_ref=case_ref,
            case_version=case_version,
            conversation_id=conversation_id,
            explicitly_confirmed=explicitly_confirmed,
            answers=answers,
            unconfirmed_answers=unconfirmed_answers,
            notes=notes,
        )
        with self.tx() as db:
            # Recheck revocation, expiry, and exact bindings atomically inside the save transaction.
            live_sess, code, reason = self._check_session_in_tx(
                db,
                tok_hash=session_token_hash,
                agent=agent,
                case_ref=case_ref,
                case_version=case_version,
                conversation_id=conversation_id,
                expected_objective_type="clarification",
                caller_phone=caller_phone,
                now_ts=ts,
                bind_conversation=True,
            )
            if code != 200 or live_sess is None:
                err = HTTPException(code, f"Session denied: {reason}.")
                err.audit_outcome = reason  # type: ignore[attr-defined]
                raise err

            oid = live_sess["objective_id"]
            obj = db.execute("SELECT * FROM objectives WHERE objective_id=?", (oid,)).fetchone()
            obj_d = dict(obj) if obj else None
            if (
                not obj_d
                or obj_d["status"] != "active"
                or (obj_d.get("objective_type") or "clarification") != "clarification"
                or obj_d["case_ref"] != case_ref
                or int(obj_d["case_version"]) != case_version
                or obj_d["authorized_phone"] != live_sess["authorized_phone"]
            ):
                err = HTTPException(403, "Objective binding mismatch or inactive.")
                err.audit_outcome = "objective_binding_mismatch"  # type: ignore[attr-defined]
                raise err

            dup = db.execute(
                """SELECT * FROM clarification_submissions
                   WHERE objective_id=? AND session_token_hash=? AND conversation=? AND submission_id=?""",
                (oid, session_token_hash, conversation_id, submission_id),
            ).fetchone()
            if dup is not None:
                if not hmac.compare_digest(str(dup["payload_hash"]), payload_hash):
                    err = HTTPException(
                        409,
                        "submission_id was already used in this session with a different payload.",
                    )
                    err.audit_outcome = "submission_id_payload_mismatch"  # type: ignore[attr-defined]
                    raise err
                return {
                    "accepted": True,
                    "duplicate": True,
                    "submission_id": submission_id,
                    "case_ref": dup["case_ref"],
                    "case_version": int(dup["case_version"]),
                    "conversation_id": dup["conversation"],
                    "review_status": dup["review_status"],
                    "confirmed_fields": sorted(json.loads(dup["answers_json"]).keys()),
                    "unconfirmed_fields": sorted(json.loads(dup["unconfirmed_json"]).keys()),
                    "unresolved_fields": json.loads(dup["unresolved_fields_json"]),
                    "corrections": json.loads(dup["corrections_json"]),
                    "canonical_grievance_modified": False,
                }

            missing_fields = json.loads(obj["missing_fields_json"])
            prior_confirmed = self._confirmed_fields_in_tx(db, oid)

            confirmed_to_save: dict[str, str] = {}
            unconfirmed_to_save: dict[str, str] = dict(unconfirmed_answers)
            corrections: list[dict[str, str]] = []

            if explicitly_confirmed:
                for field, val in answers.items():
                    if field in prior_confirmed and prior_confirmed[field] != val:
                        corrections.append(
                            {
                                "field": field,
                                "previous": prior_confirmed[field],
                                "new": val,
                            }
                        )
                    confirmed_to_save[field] = val
            else:
                # Never promote unconfirmed answers into confirmed answers!
                unconfirmed_to_save.update(answers)

            effective_confirmed = {**prior_confirmed, **confirmed_to_save}
            unresolved = [f for f in missing_fields if f not in effective_confirmed]

            if confirmed_to_save:
                review_status = "pending_review"
                clar_status = "clarified_pending_review" if not unresolved else "partial_pending_review"
            elif unconfirmed_to_save:
                review_status = "needs_confirmation"
                clar_status = "unconfirmed_pending_review"
            else:
                review_status = "no_answers"
                clar_status = "no_clarification"

            source = "preview" if live_sess.get("is_preview") else "call"
            db.execute(
                """INSERT INTO clarification_submissions(
                    submission_id, objective_id, session_token_hash, case_ref, case_version,
                    call_id, conversation, source, payload_hash, answers_json, unconfirmed_json,
                    unresolved_fields_json, corrections_json, review_status, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    submission_id,
                    oid,
                    session_token_hash,
                    case_ref,
                    case_version,
                    live_sess.get("call_id"),
                    conversation_id,
                    source,
                    payload_hash,
                    json.dumps(confirmed_to_save),
                    json.dumps(unconfirmed_to_save),
                    json.dumps(unresolved),
                    json.dumps(corrections),
                    review_status,
                    ts,
                ),
            )
            if live_sess.get("call_id"):
                db.execute(
                    """UPDATE call_objectives
                       SET clarification_status=?, conversation=COALESCE(conversation, ?), updated_at=?
                       WHERE call_id=?""",
                    (clar_status, conversation_id, ts, live_sess["call_id"]),
                )

            return {
                "accepted": True,
                "duplicate": False,
                "submission_id": submission_id,
                "case_ref": case_ref,
                "case_version": case_version,
                "conversation_id": conversation_id,
                "review_status": review_status,
                "clarification_status": clar_status,
                "confirmed_fields": sorted(confirmed_to_save.keys()),
                "unconfirmed_fields": sorted(unconfirmed_to_save.keys()),
                "unresolved_fields": unresolved,
                "corrections": corrections,
                "canonical_grievance_modified": False,
            }

    def record_verification_submission(
        self,
        *,
        submission_id: str,
        session_token_hash: str,
        agent: str,
        case_ref: str,
        case_version: int,
        cycle_id: str,
        conversation_id: str,
        caller_phone: str | None = None,
        outcome: str,
        explicitly_confirmed: bool,
        problem_addressed: bool | None,
        is_relevant: bool,
        source_attribution: str,
        explanation: str | None,
        correction_of_submission_id: str | None,
        answered_questions: list[str],
        notes: str | None,
        now_ts: float | None = None,
    ) -> dict:
        ts = int(time.time() if now_ts is None else now_ts)
        payload_hash = _hash_verification_payload(
            case_ref=case_ref,
            case_version=case_version,
            cycle_id=cycle_id,
            conversation_id=conversation_id,
            outcome=outcome,
            explicitly_confirmed=explicitly_confirmed,
            problem_addressed=problem_addressed,
            is_relevant=is_relevant,
            source_attribution=source_attribution,
            explanation=explanation,
            correction_of_submission_id=correction_of_submission_id,
            answered_questions=answered_questions,
            notes=notes,
        )
        with self.tx() as db:
            # Recheck revocation, expiry, and exact cycle/version/caller bindings atomically.
            live_sess, code, reason = self._check_session_in_tx(
                db,
                tok_hash=session_token_hash,
                agent=agent,
                case_ref=case_ref,
                case_version=case_version,
                conversation_id=conversation_id,
                cycle_id=cycle_id,
                expected_objective_type="resolution_verification",
                caller_phone=caller_phone,
                now_ts=ts,
                bind_conversation=True,
            )
            if code != 200 or live_sess is None:
                err = HTTPException(code, f"Session denied: {reason}.")
                err.audit_outcome = reason  # type: ignore[attr-defined]
                raise err

            oid = live_sess["objective_id"]
            obj_row = db.execute("SELECT * FROM objectives WHERE objective_id=?", (oid,)).fetchone()
            obj_d = dict(obj_row) if obj_row else None
            if (
                not obj_d
                or obj_d["status"] != "active"
                or obj_d.get("objective_type") != "resolution_verification"
                or obj_d["case_ref"] != case_ref
                or int(obj_d["case_version"]) != case_version
                or (obj_d.get("cycle_id") or "") != cycle_id
                or obj_d["authorized_phone"] != live_sess["authorized_phone"]
            ):
                err = HTTPException(403, "Verification objective binding mismatch or inactive.")
                err.audit_outcome = "objective_binding_mismatch"  # type: ignore[attr-defined]
                raise err

            dup = db.execute(
                """SELECT * FROM verification_submissions
                   WHERE objective_id=? AND session_token_hash=? AND conversation=? AND cycle_id=? AND submission_id=?""",
                (oid, session_token_hash, conversation_id, cycle_id, submission_id),
            ).fetchone()
            if dup is not None:
                if not hmac.compare_digest(str(dup["payload_hash"]), payload_hash):
                    err = HTTPException(
                        409,
                        "submission_id was already used in this session/cycle with a different payload.",
                    )
                    err.audit_outcome = "submission_id_payload_mismatch"  # type: ignore[attr-defined]
                    raise err
                return {
                    "accepted": True,
                    "duplicate": True,
                    "submission_id": submission_id,
                    "case_ref": dup["case_ref"],
                    "case_version": int(dup["case_version"]),
                    "cycle_id": dup["cycle_id"],
                    "conversation_id": dup["conversation"],
                    "claimed_outcome": dup["claimed_outcome"],
                    "effective_outcome": dup["effective_outcome"],
                    "contradiction_detected": bool(dup["contradiction_detected"]),
                    "is_late": bool(dup["is_late"]),
                    "review_status": dup["review_status"],
                    "corrections": json.loads(dup["corrections_json"]),
                    "unresolved_questions": json.loads(dup["unresolved_questions_json"]),
                    "canonical_grievance_modified": False,
                    "external_channels_overridden": False,
                    "review_required": True,
                    "saved_for": "officer_review",
                }

            explicit_prior = None
            if correction_of_submission_id:
                explicit_prior = db.execute(
                    """SELECT * FROM verification_submissions
                       WHERE objective_id=? AND cycle_id=? AND submission_id=?
                       ORDER BY id DESC LIMIT 1""",
                    (oid, cycle_id, correction_of_submission_id),
                ).fetchone()
                if explicit_prior is None:
                    err = HTTPException(404, "Referenced submission to correct was not found in this cycle.")
                    err.audit_outcome = "correction_target_not_found"  # type: ignore[attr-defined]
                    raise err

            deadline_epoch = int(obj_d.get("deadline_epoch") or 0)
            deadline_at = str(obj_d.get("deadline_at") or "")
            is_late = bool(deadline_epoch and ts > deadline_epoch)
            questions = json.loads(obj_d.get("verification_questions_json") or "[]")

            contradiction = False
            if not is_relevant:
                effective_outcome = "no_valid_response"
                review_status = "late_irrelevant_pending_review" if is_late else "irrelevant_pending_review"
                ver_status = "late_reply_pending_review" if is_late else "irrelevant_pending_review"
            elif not explicitly_confirmed:
                effective_outcome = "unconfirmed"
                review_status = "late_needs_confirmation" if is_late else "needs_confirmation"
                ver_status = "late_reply_pending_review" if is_late else "needs_confirmation"
            else:
                if outcome == "resolved" and (
                    problem_addressed is False
                    or (explanation and _UNRESOLVED_NEGATION_RE.search(explanation))
                ):
                    contradiction = True
                elif outcome == "not_resolved" and problem_addressed is True:
                    contradiction = True

                if contradiction:
                    effective_outcome = "unsure"
                    review_status = "late_contradiction_pending_review" if is_late else "contradiction_pending_review"
                    ver_status = "late_reply_pending_review" if is_late else "contradiction_pending_review"
                elif outcome == "declined":
                    effective_outcome = "declined"
                    review_status = "late_declined_pending_review" if is_late else "declined_pending_review"
                    ver_status = "late_reply_pending_review" if is_late else "verified_declined_pending_review"
                elif outcome == "unsure":
                    effective_outcome = "unsure"
                    review_status = "late_unsure_pending_review" if is_late else "unsure_pending_review"
                    ver_status = "late_reply_pending_review" if is_late else "verified_unsure_pending_review"
                else:
                    effective_outcome = outcome
                    review_status = "late_pending_review" if is_late else "pending_review"
                    ver_status = (
                        "late_reply_pending_review"
                        if is_late
                        else f"verified_{outcome}_pending_review"
                    )

            # Track corrections only against timely confirmed verdicts; keep late replies separate!
            corrections: list[dict[str, str | None]] = []
            if not is_late and effective_outcome in ("resolved", "not_resolved", "unsure", "declined"):
                prior_target = explicit_prior
                if prior_target is None:
                    prior_target = db.execute(
                        """SELECT * FROM verification_submissions
                           WHERE objective_id=? AND cycle_id=? AND is_late=0
                             AND effective_outcome IN ('resolved','not_resolved','unsure','declined')
                           ORDER BY id DESC LIMIT 1""",
                        (oid, cycle_id),
                    ).fetchone()
                if prior_target is not None and not int(prior_target["is_late"]):
                    if (
                        prior_target["effective_outcome"] != effective_outcome
                        or explicit_prior is not None
                    ):
                        corrections.append(
                            {
                                "previous_submission_id": str(prior_target["submission_id"]),
                                "previous_outcome": str(prior_target["effective_outcome"]),
                                "new_outcome": effective_outcome,
                                "previous_explanation": prior_target["explanation"],
                                "new_explanation": explanation,
                            }
                        )

            prior_answered: set[str] = set()
            if not is_late:
                for pr in db.execute(
                    "SELECT answered_questions_json FROM verification_submissions WHERE objective_id=? AND is_late=0",
                    (oid,),
                ).fetchall():
                    for q in json.loads(pr["answered_questions_json"] or "[]"):
                        prior_answered.add(q)
            effective_answered = sorted(
                prior_answered
                | (
                    set(answered_questions)
                    if (is_relevant and explicitly_confirmed and not is_late)
                    else set()
                )
            )
            unresolved_questions = [q for q in questions if q not in effective_answered]

            source = "preview" if live_sess.get("is_preview") else "call"
            db.execute(
                """INSERT INTO verification_submissions(
                    submission_id, objective_id, session_token_hash, case_ref, case_version,
                    cycle_id, call_id, conversation, source, payload_hash, claimed_outcome,
                    effective_outcome, explicitly_confirmed, problem_addressed, is_relevant,
                    source_attribution, contradiction_detected, is_late, deadline_at,
                    explanation, correction_of_submission_id, corrections_json,
                    answered_questions_json, unresolved_questions_json, review_status, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    submission_id,
                    oid,
                    session_token_hash,
                    case_ref,
                    case_version,
                    cycle_id,
                    live_sess.get("call_id"),
                    conversation_id,
                    source,
                    payload_hash,
                    outcome,
                    effective_outcome,
                    1 if explicitly_confirmed else 0,
                    None if problem_addressed is None else (1 if problem_addressed else 0),
                    1 if is_relevant else 0,
                    source_attribution,
                    1 if contradiction else 0,
                    1 if is_late else 0,
                    deadline_at,
                    explanation,
                    correction_of_submission_id,
                    json.dumps(corrections),
                    json.dumps(answered_questions if is_relevant and explicitly_confirmed else []),
                    json.dumps(unresolved_questions),
                    review_status,
                    ts,
                ),
            )
            if live_sess.get("call_id"):
                # Never overwrite a recorded timely call verdict (including contradiction_pending_review)
                # with a late, irrelevant, or unconfirmed reply. Both histories stay preserved.
                existing_co = db.execute(
                    "SELECT verification_status FROM call_objectives WHERE call_id=?",
                    (live_sess["call_id"],),
                ).fetchone()
                cur_st = existing_co["verification_status"] if existing_co else None
                should_update = not (
                    cur_st in _TIMELY_RECORDED_VER_STATES
                    and (is_late or not is_relevant or not explicitly_confirmed)
                )
                if should_update:
                    db.execute(
                        """UPDATE call_objectives
                           SET verification_status=?, conversation=COALESCE(conversation, ?), updated_at=?
                           WHERE call_id=?""",
                        (ver_status, conversation_id, ts, live_sess["call_id"]),
                    )

            return {
                "accepted": True,
                "duplicate": False,
                "submission_id": submission_id,
                "case_ref": case_ref,
                "case_version": case_version,
                "cycle_id": cycle_id,
                "conversation_id": conversation_id,
                "claimed_outcome": outcome,
                "effective_outcome": effective_outcome,
                "explicitly_confirmed": explicitly_confirmed,
                "contradiction_detected": contradiction,
                "is_late": is_late,
                "deadline_at": deadline_at,
                "review_status": review_status,
                "verification_status": ver_status,
                "corrections": corrections,
                "unresolved_questions": unresolved_questions,
                "canonical_grievance_modified": False,
                "external_channels_overridden": False,
                "review_required": True,
                "saved_for": "officer_review",
            }

    def list_verifications(self, limit: int = 30) -> list[dict]:
        with self.tx() as db:
            rows = db.execute(
                "SELECT * FROM verification_submissions ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
            out = []
            for r in rows:
                out.append(
                    {
                        "submission_id": r["submission_id"],
                        "objective_id": r["objective_id"],
                        "case_ref": r["case_ref"],
                        "case_version": int(r["case_version"]),
                        "cycle_id": r["cycle_id"],
                        "call_id": r["call_id"],
                        "conversation": r["conversation"],
                        "source": r["source"],
                        "claimed_outcome": r["claimed_outcome"],
                        "effective_outcome": r["effective_outcome"],
                        "explicitly_confirmed": bool(r["explicitly_confirmed"]),
                        "problem_addressed": None if r["problem_addressed"] is None else bool(r["problem_addressed"]),
                        "is_relevant": bool(r["is_relevant"]),
                        "source_attribution": r["source_attribution"],
                        "contradiction_detected": bool(r["contradiction_detected"]),
                        "is_late": bool(r["is_late"]),
                        "deadline_at": r["deadline_at"],
                        "explanation": r["explanation"],
                        "correction_of_submission_id": r["correction_of_submission_id"],
                        "corrections": json.loads(r["corrections_json"]),
                        "answered_questions": json.loads(r["answered_questions_json"]),
                        "unresolved_questions": json.loads(r["unresolved_questions_json"]),
                        "review_status": r["review_status"],
                        "created_at": int(r["created_at"]),
                    }
                )
            return out

    def list_clarifications(self, limit: int = 30) -> list[dict]:
        with self.tx() as db:
            rows = db.execute(
                "SELECT * FROM clarification_submissions ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
            out = []
            for r in rows:
                out.append(
                    {
                        "submission_id": r["submission_id"],
                        "objective_id": r["objective_id"],
                        "case_ref": r["case_ref"],
                        "case_version": int(r["case_version"]),
                        "call_id": r["call_id"],
                        "conversation": r["conversation"],
                        "source": r["source"],
                        "answers": json.loads(r["answers_json"]),
                        "unconfirmed": json.loads(r["unconfirmed_json"]),
                        "unresolved_fields": json.loads(r["unresolved_fields_json"]),
                        "corrections": json.loads(r["corrections_json"]),
                        "review_status": r["review_status"],
                        "created_at": int(r["created_at"]),
                    }
                )
            return out

    def list_tool_audit(self, limit: int = 40) -> list[dict]:
        with self.tx() as db:
            rows = db.execute(
                "SELECT * FROM tool_audit_log ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "received_at": int(r["received_at"]),
                    "tool_name": r["tool_name"],
                    "objective_id": r["objective_id"],
                    "case_ref": r["case_ref"],
                    "call_id": r["call_id"],
                    "conversation": r["conversation"],
                    "outcome": r["outcome"],
                    "http_status": int(r["http_status"]),
                    "detail": r["detail"],
                }
                for r in rows
            ]


def _validate_field_map(
    raw_map: object,
    *,
    allowed_fields: frozenset[str],
    label: str,
) -> dict[str, str]:
    if raw_map is None:
        return {}
    if not isinstance(raw_map, dict):
        raise HTTPException(400, f"{label} must be an object mapping field names to string answers.")
    out: dict[str, str] = {}
    for k, v in raw_map.items():
        fk = str(k).strip().lower()
        if fk not in allowed_fields:
            raise HTTPException(400, f"Field '{fk}' is not allowed for this clarification objective.")
        if not isinstance(v, str):
            raise HTTPException(400, f"Value for '{fk}' must be text.")
        cv = v.strip()[:MAX_FIELD_VALUE_LEN]
        if not cv:
            continue
        if _has_injection_cues(cv):
            raise HTTPException(400, f"Answer for '{fk}' blocked by prompt-injection safety check.")
        out[fk] = _redact_pii(cv, limit=MAX_FIELD_VALUE_LEN) or ""
    return {k: v for k, v in out.items() if v}


async def _read_json_bounded(request: Request, *, max_bytes: int = MAX_TOOL_BODY_BYTES) -> dict:
    body = bytearray()
    try:
        async with asyncio.timeout(8):
            async for chunk in request.stream():
                if len(body) + len(chunk) > max_bytes:
                    raise HTTPException(413, "Tool request payload too large.")
                body.extend(chunk)
    except TimeoutError:
        raise HTTPException(408, "Tool request timed out.") from None
    try:
        parsed = json.loads(body or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid JSON payload.") from None
    if not isinstance(parsed, dict):
        raise HTTPException(400, "JSON body must be an object.")
    return parsed


def apps(
    cfg: Settings,
    ledger: Ledger,
    transport=None,
    *,
    clock: Callable[[], float] = time.time,
    case_adapter: GrievanceSourceAdapter | None = None,
    inbound_service: InboundService | None = None,
    planner_store: CallPlannerStore | None = None,
):
    console, receiver = (FastAPI(openapi_url=None) for _ in range(2))
    adapter = case_adapter or LocalFictionalCaseAdapter(ledger)
    inb_daily = (cfg.inbound.daily_cap if cfg.inbound else cfg.daily_cap)
    eff_cooldown = (cfg.inbound.cooldown_seconds if cfg.inbound else cfg.cooldown_seconds)
    planner = planner_store or CallPlannerStore(
        ledger.path,
        budget_policy=UnifiedBudgetPolicy(
            daily_cap=min(cfg.daily_cap, inb_daily),
            max_concurrent=1,
            recipient_cooldown_seconds=eff_cooldown,
            case_cooldown_seconds=eff_cooldown,
        ),
    )
    inbound = inbound_service or InboundService(
        ledger.path,
        cfg.inbound or InboundSettings(),
        agent_id=cfg.agent,
        planner_store=planner,
    )
    password = secrets.token_urlsafe(32)
    headers = {"xi-api-key": cfg.key}
    import threading

    dial_guard = threading.Lock()
    state_box: dict[str, str | None] = {
        "next_token": secrets.token_hex(16),
        "active_objective_id": None,
    }

    def _current_session_token() -> str:
        existing = ledger.read(state_box["next_token"] or "")
        if existing["state"] == "ready":
            return state_box["next_token"]  # type: ignore[return-value]
        if existing["state"] in TERMINAL_STATES:
            fresh = secrets.token_hex(16)
            state_box["next_token"] = fresh
            return fresh
        return state_box["next_token"]  # type: ignore[return-value]

    def _build_readiness_payload(focus_token: str | None = None) -> dict:
        now_ts = clock()
        session_token = _current_session_token()
        gate = ledger.gate_status(
            daily_cap=cfg.daily_cap, cooldown_seconds=cfg.cooldown_seconds, now_ts=now_ts
        )
        history = ledger.history(20)
        latest = ledger.read(focus_token) if focus_token else (history[0] if history else {"state": "ready"})
        if latest.get("state") == "ready" and history:
            latest = history[0]
        return {
            "destination": _mask_phone(cfg.target),
            "session": session_token,
            **latest,
            "state": latest.get("state", "ready"),
            "can_call": gate["can_call"],
            "blocked_code": gate["blocked_code"],
            "blocked_reason": gate["blocked_reason"],
            "calls_today": gate["calls_today"],
            "daily_cap": gate["daily_cap"],
            "cooldown_seconds": gate["cooldown_seconds"],
            "cooldown_remaining": gate["cooldown_remaining"],
            "history": history,
            "manual_reconcile_available": (
                latest.get("state") in ("accepted", "unknown", "initiating")
                and now_ts - (latest.get("created") or now_ts) >= MANUAL_RECONCILE_AFTER_SECONDS
            ),
            "tool_configured": bool(cfg.tool_secret),
            "active_objective_id": state_box["active_objective_id"],
            "objectives": ledger.list_objectives_public(20, now_ts=now_ts),
            "clarifications": ledger.list_clarifications(25),
            "verifications": ledger.list_verifications(30),
            "tool_audit": ledger.list_tool_audit(30),
        }

    @console.middleware("http")
    async def local_only(request, call_next):
        if request.headers.get("host") != "127.0.0.1:8765":
            return JSONResponse({}, 403)
        if request.url.path != "/" and not hmac.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {password}".encode()
        ):
            return JSONResponse({}, 401)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @console.get("/")
    def index():
        return HTMLResponse(Path(__file__).with_name("index.html").read_text("utf-8-sig"))

    @console.get("/browser-voice.js")
    def browser_voice_js():
        from fastapi.responses import Response

        js = Path(__file__).with_name("browser-voice.js").read_text("utf-8-sig")
        return Response(content=js, media_type="text/javascript; charset=utf-8")

    @console.get("/voice/readiness")
    def readiness():
        return _build_readiness_payload()

    @console.post("/voice/objectives")
    async def create_objective(request: Request):
        payload = await _read_json_bounded(request)
        raw_type = str(payload.get("objective_type") or "clarification").strip().lower()
        if raw_type not in ALLOWED_OBJECTIVE_TYPES:
            raise HTTPException(400, "objective_type must be clarification or resolution_verification.")
        raw_version = payload.get("case_version", 1)
        if isinstance(raw_version, bool):
            raise HTTPException(400, "case_version must be a positive integer.")
        try:
            case_version = int(raw_version)
        except (TypeError, ValueError):
            raise HTTPException(400, "case_version must be a positive integer.") from None

        if raw_type == "resolution_verification":
            raw_qs = payload.get("verification_questions")
            q_list = [str(x) for x in raw_qs] if isinstance(raw_qs, list) else None
            obj = ledger.create_verification_objective(
                case_ref=str(payload.get("case_ref") or ""),
                case_version=case_version,
                cycle_id=str(payload.get("cycle_id") or ""),
                reported_problem=str(payload.get("reported_problem") or ""),
                reported_corrective_action=str(payload.get("reported_corrective_action") or ""),
                permitted_evidence_summary=str(payload.get("permitted_evidence_summary") or ""),
                deadline_at=payload.get("deadline_at"),
                authorized_phone=cfg.target,
                verification_questions=q_list,
                now_ts=clock(),
            )
        else:
            missing_raw = payload.get("missing_fields")
            if not isinstance(missing_raw, list):
                raise HTTPException(400, "missing_fields must be a list of allowed field names.")
            obj = ledger.create_objective(
                case_ref=str(payload.get("case_ref") or ""),
                case_version=case_version,
                summary=str(payload.get("summary") or ""),
                known_facts=payload.get("known_facts") if isinstance(payload.get("known_facts"), dict) else {},
                missing_fields=[str(x) for x in missing_raw],
                authorized_phone=cfg.target,
                now_ts=clock(),
            )
        state_box["active_objective_id"] = obj["objective_id"]
        return _build_readiness_payload()

    @console.post("/voice/objectives/{objective_id}/select")
    def select_objective(objective_id: str):
        obj = ledger.get_objective_public(objective_id)
        if not obj:
            raise HTTPException(404, "Objective not found.")
        state_box["active_objective_id"] = objective_id
        return _build_readiness_payload()

    @console.post("/voice/objectives/{objective_id}/preview-session")
    def create_preview_session(objective_id: str):
        """Mint a short-lived scoped capability for ElevenLabs browser-preview testing (no Twilio call)."""
        if not cfg.tool_secret:
            raise HTTPException(503, "Set VOICE_TOOL_SECRET in loksuno-voice/.env.local first.")
        obj = ledger.get_objective_public(objective_id, now_ts=clock())
        if not obj:
            raise HTTPException(404, "Objective not found.")
        raw_cap, expires_at = ledger.issue_tool_session(
            objective_id=objective_id,
            agent=cfg.agent,
            call_id=None,
            is_preview=True,
            now_ts=clock(),
        )
        return {
            "objective_id": objective_id,
            "objective_type": obj["objective_type"],
            "case_ref": obj["case_ref"],
            "case_version": int(obj["case_version"]),
            "cycle_id": obj.get("cycle_id") or "",
            _CAP_DYNAMIC_VAR: raw_cap,
            "expires_at": expires_at,
            "destination": _mask_phone(cfg.target),
            "note": (
                "Paste secret__voice_tool_cap into ElevenLabs browser preview secret dynamic "
                "variables (header only — never in prompt or logs). Expires in 15 minutes."
            ),
        }

    @console.post("/voice/calls")
    def dial(request: Request):
        call_token = (request.headers.get("x-confirm-call") or "").strip()
        if not call_token or not re.fullmatch(r"[0-9a-f]{32}", call_token):
            raise HTTPException(409, "Confirm this session first.")
        if (request.headers.get("x-consent-checked") or "").strip().lower() != "true":
            raise HTTPException(400, "Fresh consent is required before placing a call.")

        active_oid = state_box["active_objective_id"]
        pre_case_ref = None
        if active_oid:
            pre_obj = ledger.get_objective_public(active_oid, now_ts=clock())
            if pre_obj:
                pre_case_ref = pre_obj["case_ref"]

        with dial_guard:
            existing = ledger.read(call_token)
            if existing["state"] != "ready":
                return _build_readiness_payload(focus_token=call_token)
            active_token = _current_session_token()
            if call_token != active_token:
                raise HTTPException(409, "Confirm a fresh call token first.")
            # Reserve atomically in the SINGLE unified voice ledger BEFORE inserting into calls!
            res_out = planner.reserve_voice_slot(
                source="outbound_pstn",
                session_ref=call_token,
                case_ref=pre_case_ref,
                recipient_phone=cfg.target,
                now_ts=clock(),
            )
            try:
                reserved = ledger.reserve(
                    call_token,
                    cfg.agent,
                    daily_cap=cfg.daily_cap,
                    cooldown_seconds=cfg.cooldown_seconds,
                    now_ts=clock(),
                )
            except Exception:
                planner.finish_reservation(reservation_id=res_out["reservation_id"], status="released", now_ts=clock())
                raise
            if not reserved:
                planner.finish_reservation(reservation_id=res_out["reservation_id"], status="released", now_ts=clock())

        if reserved:
            active_oid = state_box["active_objective_id"]
            otype = ""
            case_ref = ""
            case_version: int | str = ""
            cycle_id = ""
            tool_cap = ""
            if active_oid:
                obj = ledger.get_objective_public(active_oid, now_ts=clock())
                if obj:
                    otype = obj.get("objective_type") or "clarification"
                    case_ref = obj["case_ref"]
                    case_version = int(obj["case_version"])
                    cycle_id = obj.get("cycle_id") or ""
                    ledger.link_call_objective(
                        call_id=call_token,
                        objective_id=active_oid,
                        objective_type=otype,
                        case_ref=case_ref,
                        case_version=case_version,
                        cycle_id=cycle_id or None,
                        now_ts=clock(),
                    )
                    if cfg.tool_secret:
                        tool_cap, _ = ledger.issue_tool_session(
                            objective_id=active_oid,
                            agent=cfg.agent,
                            call_id=call_token,
                            is_preview=False,
                            now_ts=clock(),
                        )
            dyn_vars = build_voice_dynamic_variables(
                direction="outbound",
                transport="pstn_phone",
                objective_type=otype,
                request_id=call_token,
                case_ref=case_ref,
                case_version=case_version,
                cycle_id=cycle_id,
                consent_confirmed=True,
                tool_cap=tool_cap,
            )
            body = {
                "agent_id": cfg.agent,
                "agent_phone_number_id": cfg.phone_id,
                "to_number": cfg.target,
                "record": False,
                "conversation_initiation_client_data": {"dynamic_variables": dyn_vars},
            }
            try:
                with httpx.Client(transport=transport, timeout=15, trust_env=False) as client:
                    r = client.post(BASE + "/twilio/outbound-call", headers=headers, json=body)
                if r.status_code in (400, 401, 403, 404, 422, 429):
                    ledger.bind(call_token, "rejected")
                    planner.finish_reservation(reservation_id=res_out["reservation_id"], status="released", now_ts=clock())
                else:
                    r.raise_for_status()
                    result = r.json()
                    cid = result.get("conversation_id")
                    sid = result.get("callSid")
                    if result.get("success") is not True or not (
                        isinstance(cid, str) and IDENT.fullmatch(cid)
                    ):
                        ledger.bind(call_token, "unknown")
                        planner.finish_reservation(reservation_id=res_out["reservation_id"], status="unknown_pending_reconcile", now_ts=clock())
                    else:
                        ledger.bind(
                            call_token,
                            "accepted",
                            cid,
                            sid if isinstance(sid, str) and IDENT.fullmatch(sid) else None,
                        )
                        with ledger.tx() as db:
                            already_done = db.execute(
                                "SELECT 1 FROM events WHERE agent=? AND conversation=?",
                                (cfg.agent, cid),
                            ).fetchone()
                        if already_done is not None:
                            planner.finish_reservation(reservation_id=res_out["reservation_id"], status="completed", now_ts=clock())
            except (httpx.HTTPError, ValueError, AttributeError, sqlite3.IntegrityError):
                ledger.bind(call_token, "unknown")
                planner.finish_reservation(reservation_id=res_out["reservation_id"], status="unknown_pending_reconcile", now_ts=clock())
        return _build_readiness_payload(focus_token=call_token)

    @console.post("/voice/reconcile")
    def reconcile():
        call = ledger.latest()
        if not call:
            return _build_readiness_payload()
        if call["state"] not in ("accepted", "unknown") or not call.get("conversation"):
            return _build_readiness_payload(focus_token=call["id"])
        cid = call["conversation"]
        try:
            with httpx.Client(transport=transport, timeout=10, trust_env=False) as client:
                data = (
                    client.get(BASE + "/conversations/" + cid, headers=headers)
                    .raise_for_status()
                    .json()
                )
            if data.get("conversation_id") != cid or data.get("agent_id") != cfg.agent:
                raise ValueError
            if data.get("status") in ("done", "failed"):
                ledger.event(cfg.agent, cid, "lookup", parse_result(data, "lookup"), now_ts=clock())
        except (httpx.HTTPError, ValueError, AttributeError):
            raise HTTPException(502, "Provider lookup unavailable.") from None
        return _build_readiness_payload(focus_token=call["id"])

    @console.post("/voice/reconcile-unknown")
    def reconcile_unknown(request: Request):
        call = ledger.latest()
        if not call:
            return _build_readiness_payload()
        confirm_id = (request.headers.get("x-confirm-reconcile") or "").strip()
        if confirm_id != call["id"]:
            raise HTTPException(409, "Confirm the exact call ID to reconcile.")
        ledger.reconcile_manual(
            call["id"],
            cfg.agent,
            sid=(request.headers.get("x-twilio-sid") or "").strip(),
            status=(request.headers.get("x-twilio-status") or "").strip().lower(),
            confirmed=request.headers.get("x-provider-checked") == "true",
            checked_note=(request.headers.get("x-reconcile-note") or "").strip(),
            now_ts=clock(),
        )
        planner.finish_reservation(session_ref=call["id"], status="completed", now_ts=clock())
        return _build_readiness_payload(focus_token=call["id"])

    # ---- Receiver port 8766 (only tunnelled surface) ----

    def _require_tool_auth(request: Request, *, tool_name: str) -> None:
        if not cfg.tool_secret:
            ledger.log_tool_audit(
                tool_name=tool_name,
                outcome="tool_secret_unconfigured",
                http_status=503,
                detail="VOICE_TOOL_SECRET is not configured.",
                now_ts=clock(),
            )
            raise HTTPException(503, "Voice tool endpoint is not configured.")
        provided = (request.headers.get("x-voice-tool-key") or "").strip()
        if not provided or not hmac.compare_digest(provided.encode(), cfg.tool_secret.encode()):
            ledger.log_tool_audit(
                tool_name=tool_name,
                outcome="unauthorized_tool_key",
                http_status=401,
                detail="Invalid or missing X-Voice-Tool-Key.",
                now_ts=clock(),
            )
            raise HTTPException(401, "Unauthorized tool request.")

    @receiver.get("/voice/health")
    def health():
        return {"receiver": "online", "tools_configured": bool(cfg.tool_secret)}

    def _parse_required_bindings(payload: dict, *, tool_name: str) -> tuple[str, int, str, str | None]:
        raw_ref = payload.get("case_ref")
        case_ref = str(raw_ref).strip().upper() if isinstance(raw_ref, str) else ""
        if not case_ref or not CASE_REF_RE.fullmatch(case_ref):
            ledger.log_tool_audit(
                tool_name=tool_name,
                outcome="missing_or_invalid_case_ref",
                http_status=400,
                now_ts=clock(),
            )
            raise HTTPException(400, "A valid case_ref is required.")

        try:
            case_version = _parse_required_positive_int(payload.get("case_version"), label="case_version")
        except HTTPException:
            ledger.log_tool_audit(
                tool_name=tool_name,
                outcome="missing_or_invalid_case_version",
                http_status=400,
                case_ref=case_ref,
                now_ts=clock(),
            )
            raise

        raw_cid = payload.get("conversation_id")
        conversation_id = raw_cid.strip() if isinstance(raw_cid, str) else ""
        if not conversation_id or not IDENT.fullmatch(conversation_id):
            ledger.log_tool_audit(
                tool_name=tool_name,
                outcome="missing_or_invalid_conversation_id",
                http_status=400,
                case_ref=case_ref,
                now_ts=clock(),
            )
            raise HTTPException(400, "A valid conversation_id is required.")

        caller_phone = str(payload["caller_phone"]).strip() if payload.get("caller_phone") is not None else None
        return case_ref, case_version, conversation_id, caller_phone

    @receiver.post("/voice/tools/context")
    async def tool_context(request: Request):
        _require_tool_auth(request, tool_name="context")
        payload = await _read_json_bounded(request)
        unknown_keys = set(payload.keys()) - _CONTEXT_ALLOWED_BODY_KEYS
        if unknown_keys:
            ledger.log_tool_audit(
                tool_name="context",
                outcome="unexpected_parameters",
                http_status=400,
                detail=f"Disallowed keys: {sorted(unknown_keys)}",
                now_ts=clock(),
            )
            raise HTTPException(400, "Unexpected parameters in context request.")
        if payload.get("agent_id") is not None and str(payload["agent_id"]) != cfg.agent:
            ledger.log_tool_audit(
                tool_name="context",
                outcome="agent_mismatch",
                http_status=403,
                now_ts=clock(),
            )
            raise HTTPException(403, "Agent mismatch.")

        case_ref, case_version, conversation_id, caller_phone = _parse_required_bindings(
            payload, tool_name="context"
        )
        raw_cycle = payload.get("cycle_id")
        cycle_id = raw_cycle.strip() if isinstance(raw_cycle, str) else None
        if cycle_id == "":
            cycle_id = None
        raw_cap = (request.headers.get("x-voice-session-cap") or "").strip()
        sess, code, reason = ledger.validate_and_bind_tool_session(
            raw_cap,
            agent=cfg.agent,
            case_ref=case_ref,
            case_version=case_version,
            conversation_id=conversation_id,
            cycle_id=cycle_id,
            caller_phone=caller_phone,
            now_ts=clock(),
        )
        if code != 200 or sess is None:
            ledger.log_tool_audit(
                tool_name="context",
                outcome=reason,
                http_status=code,
                objective_id=sess.get("objective_id") if sess else None,
                case_ref=sess.get("case_ref") if sess else case_ref,
                call_id=sess.get("call_id") if sess else None,
                conversation=sess.get("conversation") if sess else conversation_id,
                now_ts=clock(),
            )
            raise HTTPException(code, f"Session denied: {reason}.")

        if (sess.get("objective_type") or "clarification") == "resolution_verification":
            vobj = adapter.load_verification_objective(
                sess["objective_id"], authorized_phone=sess["authorized_phone"]
            )
            if (
                vobj is None
                or vobj.case_ref != case_ref
                or vobj.case_version != case_version
                or vobj.cycle_id != (cycle_id or "")
            ):
                ledger.log_tool_audit(
                    tool_name="context",
                    outcome="objective_unavailable",
                    http_status=404,
                    objective_id=sess["objective_id"],
                    case_ref=case_ref,
                    call_id=sess.get("call_id"),
                    conversation=conversation_id,
                    now_ts=clock(),
                )
                raise HTTPException(404, "Authorized verification objective unavailable.")
            now_ts = int(clock())
            pub = ledger.get_objective_public(vobj.objective_id, now_ts=now_ts)
            unresolved_qs = pub["unresolved_questions"] if pub else list(vobj.verification_questions)
            is_late = bool(vobj.deadline_epoch and now_ts > vobj.deadline_epoch)
            ledger.log_tool_audit(
                tool_name="context",
                outcome="ok_verification",
                http_status=200,
                objective_id=vobj.objective_id,
                case_ref=vobj.case_ref,
                call_id=sess.get("call_id"),
                conversation=conversation_id,
                detail=f"cycle={vobj.cycle_id} late={is_late} unresolved_q={len(unresolved_qs)}",
                now_ts=now_ts,
            )
            return {
                "objective_id": vobj.objective_id,
                "objective_type": "resolution_verification",
                "case_ref": vobj.case_ref,
                "case_version": vobj.case_version,
                "cycle_id": vobj.cycle_id,
                "reported_problem": vobj.reported_problem,
                "reported_corrective_action": vobj.reported_corrective_action,
                "permitted_evidence_summary": vobj.permitted_evidence_summary,
                "verification_questions": unresolved_qs,
                "deadline_at": vobj.deadline_at,
                "is_deadline_expired": is_late,
                "allowed_outcomes": sorted(ALLOWED_VERIFICATION_OUTCOMES),
                "instructions": (
                    "Ask specifically about reported_problem and reported_corrective_action — never a generic yes/no. "
                    "Repeat the citizen's answer and obtain explicit confirmation before calling save_resolution_verification "
                    "with explicitly_confirmed=true. Never interpret silence, ambiguous speech, unrelated responses, "
                    "or contractor claims as confirmation. Never claim to close the grievance or override email/WhatsApp."
                ),
            }

        obj = adapter.load_objective(sess["objective_id"], authorized_phone=sess["authorized_phone"])
        if obj is None or obj.case_ref != case_ref or obj.case_version != case_version:
            ledger.log_tool_audit(
                tool_name="context",
                outcome="objective_unavailable",
                http_status=404,
                objective_id=sess["objective_id"],
                case_ref=case_ref,
                call_id=sess.get("call_id"),
                conversation=conversation_id,
                now_ts=clock(),
            )
            raise HTTPException(404, "Authorized clarification objective unavailable.")

        pub = ledger.get_objective_public(obj.objective_id)
        unresolved = pub["unresolved_fields"] if pub else list(obj.missing_fields)
        ledger.log_tool_audit(
            tool_name="context",
            outcome="ok",
            http_status=200,
            objective_id=obj.objective_id,
            case_ref=obj.case_ref,
            call_id=sess.get("call_id"),
            conversation=conversation_id,
            detail=f"Returned {len(unresolved)} unresolved field(s).",
            now_ts=clock(),
        )
        return {
            "objective_id": obj.objective_id,
            "objective_type": "clarification",
            "case_ref": obj.case_ref,
            "case_version": obj.case_version,
            "summary": obj.summary,
            "known_facts": obj.known_facts,
            "missing_fields": unresolved,
            "allowed_fields": sorted(obj.allowed_fields),
            "instructions": (
                "Ask only for missing_fields. Confirm every answer explicitly with the caller "
                "before saving. Never claim to update or close the canonical grievance."
            ),
        }

    @receiver.post("/voice/tools/clarification")
    async def tool_clarification(request: Request):
        _require_tool_auth(request, tool_name="clarification")
        payload = await _read_json_bounded(request)
        unknown_keys = set(payload.keys()) - _CLARIFICATION_ALLOWED_BODY_KEYS
        if unknown_keys:
            ledger.log_tool_audit(
                tool_name="clarification",
                outcome="unexpected_parameters",
                http_status=400,
                detail=f"Disallowed keys: {sorted(unknown_keys)}",
                now_ts=clock(),
            )
            raise HTTPException(400, "Unexpected parameters in clarification submission.")
        if payload.get("agent_id") is not None and str(payload["agent_id"]) != cfg.agent:
            ledger.log_tool_audit(
                tool_name="clarification",
                outcome="agent_mismatch",
                http_status=403,
                now_ts=clock(),
            )
            raise HTTPException(403, "Agent mismatch.")

        raw_sub = payload.get("submission_id")
        sub_id = raw_sub.strip() if isinstance(raw_sub, str) else ""
        if not sub_id or not IDENT.fullmatch(sub_id):
            ledger.log_tool_audit(
                tool_name="clarification",
                outcome="invalid_submission_id",
                http_status=400,
                now_ts=clock(),
            )
            raise HTTPException(400, "A valid submission_id is required for idempotent saving.")

        case_ref, case_version, conversation_id, caller_phone = _parse_required_bindings(
            payload, tool_name="clarification"
        )
        raw_cap = (request.headers.get("x-voice-session-cap") or "").strip()
        sess, code, reason = ledger.validate_and_bind_tool_session(
            raw_cap,
            agent=cfg.agent,
            case_ref=case_ref,
            case_version=case_version,
            conversation_id=conversation_id,
            expected_objective_type="clarification",
            caller_phone=caller_phone,
            now_ts=clock(),
        )
        if code != 200 or sess is None:
            ledger.log_tool_audit(
                tool_name="clarification",
                outcome=reason,
                http_status=code,
                objective_id=sess.get("objective_id") if sess else None,
                case_ref=sess.get("case_ref") if sess else case_ref,
                call_id=sess.get("call_id") if sess else None,
                conversation=sess.get("conversation") if sess else conversation_id,
                now_ts=clock(),
            )
            raise HTTPException(code, f"Session denied: {reason}.")

        obj = adapter.load_objective(sess["objective_id"], authorized_phone=sess["authorized_phone"])
        if obj is None or obj.case_ref != case_ref or obj.case_version != case_version:
            raise HTTPException(404, "Authorized clarification objective unavailable.")

        notes_val = payload.get("notes")
        clean_notes: str | None = None
        if isinstance(notes_val, str):
            trimmed_notes = notes_val.strip()[:MAX_FIELD_VALUE_LEN]
            if trimmed_notes:
                if _has_injection_cues(trimmed_notes):
                    ledger.log_tool_audit(
                        tool_name="clarification",
                        outcome="prompt_injection_blocked",
                        http_status=400,
                        objective_id=obj.objective_id,
                        case_ref=obj.case_ref,
                        call_id=sess.get("call_id"),
                        conversation=conversation_id,
                        detail="Blocked unsafe instructions in notes.",
                        now_ts=clock(),
                    )
                    raise HTTPException(400, "Submission blocked by prompt-injection safety check.")
                clean_notes = _redact_pii(trimmed_notes, limit=MAX_FIELD_VALUE_LEN)

        try:
            clean_answers = _validate_field_map(
                payload.get("answers"),
                allowed_fields=obj.allowed_fields,
                label="answers",
            )
            clean_unconfirmed = _validate_field_map(
                payload.get("unconfirmed_answers"),
                allowed_fields=obj.allowed_fields,
                label="unconfirmed_answers",
            )
        except HTTPException as exc:
            ledger.log_tool_audit(
                tool_name="clarification",
                outcome="validation_rejected",
                http_status=exc.status_code,
                objective_id=obj.objective_id,
                case_ref=obj.case_ref,
                call_id=sess.get("call_id"),
                conversation=conversation_id,
                detail=str(exc.detail),
                now_ts=clock(),
            )
            raise

        explicitly_confirmed = payload.get("explicitly_confirmed") is True
        try:
            saved = ledger.record_clarification_submission(
                submission_id=sub_id,
                session_token_hash=sess["token_hash"],
                agent=cfg.agent,
                case_ref=case_ref,
                case_version=case_version,
                conversation_id=conversation_id,
                caller_phone=caller_phone,
                answers=clean_answers,
                unconfirmed_answers=clean_unconfirmed,
                explicitly_confirmed=explicitly_confirmed,
                notes=clean_notes,
                now_ts=clock(),
            )
        except HTTPException as exc:
            ledger.log_tool_audit(
                tool_name="clarification",
                outcome=getattr(exc, "audit_outcome", "submission_rejected"),
                http_status=exc.status_code,
                objective_id=obj.objective_id,
                case_ref=case_ref,
                call_id=sess.get("call_id"),
                conversation=conversation_id,
                detail=str(exc.detail),
                now_ts=clock(),
            )
            raise

        ledger.log_tool_audit(
            tool_name="clarification",
            outcome="duplicate_ignored" if saved["duplicate"] else saved["review_status"],
            http_status=200,
            objective_id=obj.objective_id,
            case_ref=obj.case_ref,
            call_id=sess.get("call_id"),
            conversation=conversation_id,
            detail=(
                f"confirmed={len(saved['confirmed_fields'])} "
                f"unconfirmed={len(saved['unconfirmed_fields'])} "
                f"unresolved={len(saved['unresolved_fields'])}"
            ),
            now_ts=clock(),
        )
        return saved

    @receiver.post("/voice/tools/verification")
    async def tool_verification(request: Request):
        _require_tool_auth(request, tool_name="verification")
        payload = await _read_json_bounded(request)
        unknown_keys = set(payload.keys()) - _VERIFICATION_ALLOWED_BODY_KEYS
        if unknown_keys:
            ledger.log_tool_audit(
                tool_name="verification",
                outcome="unexpected_parameters",
                http_status=400,
                detail=f"Disallowed keys: {sorted(unknown_keys)}",
                now_ts=clock(),
            )
            raise HTTPException(400, "Unexpected parameters in verification submission.")
        if payload.get("agent_id") is not None and str(payload["agent_id"]) != cfg.agent:
            ledger.log_tool_audit(
                tool_name="verification",
                outcome="agent_mismatch",
                http_status=403,
                now_ts=clock(),
            )
            raise HTTPException(403, "Agent mismatch.")

        raw_sub = payload.get("submission_id")
        sub_id = raw_sub.strip() if isinstance(raw_sub, str) else ""
        if not sub_id or not IDENT.fullmatch(sub_id):
            ledger.log_tool_audit(
                tool_name="verification",
                outcome="invalid_submission_id",
                http_status=400,
                now_ts=clock(),
            )
            raise HTTPException(400, "A valid submission_id is required for idempotent saving.")

        case_ref, case_version, conversation_id, caller_phone = _parse_required_bindings(
            payload, tool_name="verification"
        )
        raw_cycle = payload.get("cycle_id")
        cycle_id = raw_cycle.strip() if isinstance(raw_cycle, str) else ""
        if not cycle_id or not IDENT.fullmatch(cycle_id):
            ledger.log_tool_audit(
                tool_name="verification",
                outcome="missing_or_invalid_cycle_id",
                http_status=400,
                case_ref=case_ref,
                conversation=conversation_id,
                now_ts=clock(),
            )
            raise HTTPException(400, "A valid cycle_id is required for resolution verification.")

        raw_outcome = payload.get("outcome")
        outcome = raw_outcome.strip().lower() if isinstance(raw_outcome, str) else ""
        if outcome not in ALLOWED_VERIFICATION_OUTCOMES:
            ledger.log_tool_audit(
                tool_name="verification",
                outcome="invalid_outcome",
                http_status=400,
                case_ref=case_ref,
                conversation=conversation_id,
                now_ts=clock(),
            )
            raise HTTPException(400, "outcome must be one of: resolved, not_resolved, unsure, declined.")

        raw_source = payload.get("source_attribution", "citizen")
        source_attr = raw_source.strip().lower() if isinstance(raw_source, str) else ""
        if source_attr != "citizen":
            ledger.log_tool_audit(
                tool_name="verification",
                outcome="non_citizen_source_rejected",
                http_status=400,
                case_ref=case_ref,
                conversation=conversation_id,
                now_ts=clock(),
            )
            raise HTTPException(400, "Only citizen responses may be recorded as verification feedback.")

        raw_pa = payload.get("problem_addressed")
        if raw_pa is not None and not isinstance(raw_pa, bool):
            raise HTTPException(400, "problem_addressed must be a boolean when provided.")
        problem_addressed = raw_pa

        raw_rel = payload.get("is_relevant", True)
        if not isinstance(raw_rel, bool):
            raise HTTPException(400, "is_relevant must be a boolean when provided.")
        is_relevant = raw_rel

        raw_corr = payload.get("correction_of_submission_id")
        corr_id: str | None = None
        if raw_corr is not None and raw_corr != "":
            if not isinstance(raw_corr, str) or not IDENT.fullmatch(raw_corr.strip()):
                raise HTTPException(400, "Invalid correction_of_submission_id.")
            corr_id = raw_corr.strip()

        raw_cap = (request.headers.get("x-voice-session-cap") or "").strip()
        sess, code, reason = ledger.validate_and_bind_tool_session(
            raw_cap,
            agent=cfg.agent,
            case_ref=case_ref,
            case_version=case_version,
            conversation_id=conversation_id,
            cycle_id=cycle_id,
            expected_objective_type="resolution_verification",
            caller_phone=caller_phone,
            now_ts=clock(),
        )
        if code != 200 or sess is None:
            ledger.log_tool_audit(
                tool_name="verification",
                outcome=reason,
                http_status=code,
                objective_id=sess.get("objective_id") if sess else None,
                case_ref=sess.get("case_ref") if sess else case_ref,
                call_id=sess.get("call_id") if sess else None,
                conversation=sess.get("conversation") if sess else conversation_id,
                now_ts=clock(),
            )
            raise HTTPException(code, f"Session denied: {reason}.")

        vobj = adapter.load_verification_objective(
            sess["objective_id"], authorized_phone=sess["authorized_phone"]
        )
        if (
            vobj is None
            or vobj.case_ref != case_ref
            or vobj.case_version != case_version
            or vobj.cycle_id != cycle_id
        ):
            raise HTTPException(404, "Authorized verification objective unavailable.")

        def _sanitize_optional_text(raw_val: object, *, label: str, limit: int) -> str | None:
            if raw_val is None:
                return None
            if not isinstance(raw_val, str):
                raise HTTPException(400, f"{label} must be text.")
            trimmed = raw_val.strip()[:limit]
            if not trimmed:
                return None
            if _has_injection_cues(trimmed):
                ledger.log_tool_audit(
                    tool_name="verification",
                    outcome="prompt_injection_blocked",
                    http_status=400,
                    objective_id=vobj.objective_id,
                    case_ref=case_ref,
                    call_id=sess.get("call_id"),
                    conversation=conversation_id,
                    detail=f"Blocked unsafe instructions in {label}.",
                    now_ts=clock(),
                )
                raise HTTPException(400, "Submission blocked by prompt-injection safety check.")
            return _redact_pii(trimmed, limit=limit)

        explanation = _sanitize_optional_text(payload.get("explanation"), label="explanation", limit=400)
        clean_notes = _sanitize_optional_text(payload.get("notes"), label="notes", limit=MAX_FIELD_VALUE_LEN)

        answered_questions: list[str] = []
        raw_aq = payload.get("answered_questions")
        if raw_aq is not None:
            if not isinstance(raw_aq, list):
                raise HTTPException(400, "answered_questions must be a list of strings.")
            for q in raw_aq[:10]:
                cq = _redact_pii(str(q), limit=260)
                if cq and not _has_injection_cues(cq) and cq not in answered_questions:
                    answered_questions.append(cq)
            answered_questions.sort()

        explicitly_confirmed = payload.get("explicitly_confirmed") is True
        try:
            saved = ledger.record_verification_submission(
                submission_id=sub_id,
                session_token_hash=sess["token_hash"],
                agent=cfg.agent,
                case_ref=case_ref,
                case_version=case_version,
                cycle_id=cycle_id,
                conversation_id=conversation_id,
                caller_phone=caller_phone,
                outcome=outcome,
                explicitly_confirmed=explicitly_confirmed,
                problem_addressed=problem_addressed,
                is_relevant=is_relevant,
                source_attribution=source_attr,
                explanation=explanation,
                correction_of_submission_id=corr_id,
                answered_questions=answered_questions,
                notes=clean_notes,
                now_ts=clock(),
            )
        except HTTPException as exc:
            ledger.log_tool_audit(
                tool_name="verification",
                outcome=getattr(exc, "audit_outcome", "submission_rejected"),
                http_status=exc.status_code,
                objective_id=vobj.objective_id,
                case_ref=case_ref,
                call_id=sess.get("call_id"),
                conversation=conversation_id,
                detail=str(exc.detail),
                now_ts=clock(),
            )
            raise

        ledger.log_tool_audit(
            tool_name="verification",
            outcome="duplicate_ignored" if saved["duplicate"] else saved["review_status"],
            http_status=200,
            objective_id=vobj.objective_id,
            case_ref=case_ref,
            call_id=sess.get("call_id"),
            conversation=conversation_id,
            detail=(
                f"cycle={cycle_id} outcome={saved['effective_outcome']} "
                f"late={saved['is_late']} contradiction={saved['contradiction_detected']}"
            ),
            now_ts=clock(),
        )
        return saved

    @receiver.post("/voice/webhooks/elevenlabs")
    async def webhook(request: Request):
        body = bytearray()
        try:
            async with asyncio.timeout(8):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 2_000_000:
                        raise HTTPException(413)
                    body.extend(chunk)
        except TimeoutError:
            raise HTTPException(408) from None
        if not verify(cfg.secret, request.headers.get("elevenlabs-signature", ""), body):
            raise HTTPException(401)
        try:
            event = json.loads(body)
            kind = event["type"]
            if kind not in ("call_initiation_failure", "post_call_transcription"):
                return {"ignored": True}
            data = event["data"]
            if data["agent_id"] != cfg.agent:
                return {"ignored": True}
            cid = data["conversation_id"]
            if not IDENT.fullmatch(cid):
                raise ValueError
            result = parse_result(data, kind)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise HTTPException(400) from None
        await asyncio.to_thread(inbound.handle_webhook_event, cfg.agent, cid, kind, result, now_ts=clock())
        # Minimal retention: unconsented or refused inbound calls do not store summary in events either.
        if await asyncio.to_thread(inbound.is_unconsented_or_refused_conversation, cfg.agent, cid):
            event_result = (result[0], result[1], None)
        else:
            event_result = result
        await asyncio.to_thread(ledger.event, cfg.agent, cid, kind, event_result, now_ts=clock())
        # Release any unified voice reservation bound to this call/conversation!
        def _finish_unified():
            with ledger.tx() as db:
                row = db.execute("SELECT id FROM calls WHERE agent=? AND conversation=?", (cfg.agent, cid)).fetchone()
                inb_row = db.execute("SELECT session_id FROM inbound_calls WHERE agent_id=? AND conversation_id=?", (cfg.agent, cid)).fetchone()
            if row is not None:
                planner.finish_reservation(session_ref=row["id"], status="completed", now_ts=clock())
            if inb_row is not None:
                planner.finish_reservation(session_ref=inb_row["session_id"], status="completed", now_ts=clock())
        await asyncio.to_thread(_finish_unified)
        return {"received": True}

    def _create_objective_browser_session(
        *,
        objective_id: str,
        expected_type: str,
        now_ts: float,
    ) -> dict:
        if not cfg.tool_secret:
            raise HTTPException(503, "Set VOICE_TOOL_SECRET in loksuno-voice/.env.local first.")
        obj = ledger.get_objective_public(objective_id, now_ts=now_ts)
        if not obj or obj.get("objective_type") != expected_type:
            raise HTTPException(404, "Matching objective not found.")
        # Reserve atomically in the SINGLE unified ledger BEFORE calling ElevenLabs!
        brw_sid = f"brwobj_{secrets.token_hex(6)}"
        res_id = inbound.reserve_objective_browser_call(
            session_id=brw_sid,
            case_ref=obj["case_ref"],
            recipient_phone=cfg.target,
            now_ts=now_ts,
        )
        try:
            signed_url = mint_elevenlabs_signed_url(
                api_key=cfg.key,
                agent_id=cfg.agent,
                transport=transport,
            )
            inbound.register_objective_browser_call(
                session_id=brw_sid,
                intent=expected_type,
                now_ts=now_ts,
            )
            raw_cap, expires_at = ledger.issue_tool_session(
                objective_id=objective_id,
                agent=cfg.agent,
                call_id=None,
                is_preview=False,
                now_ts=now_ts,
            )
            with ledger.tx() as db:
                db.execute(
                    """UPDATE tool_sessions
                       SET transport='browser_voice', identity_scope='operator_local_test',
                           consent_confirmed=1, browser_session_id=?
                       WHERE token_hash=?""",
                    (brw_sid, _hash_capability(raw_cap)),
                )
        except Exception:
            if res_id:
                planner.finish_reservation(reservation_id=res_id, status="released", now_ts=now_ts)
            inbound.end_browser_session(brw_sid, now_ts=now_ts)
            raise
        inbound.log_audit(
            tool_name="browser_session",
            outcome=f"session_issued_{expected_type}",
            http_status=200,
            transport="browser_voice",
            detail=f"session={brw_sid} ref={obj['case_ref']} v={obj['case_version']}",
            now_ts=now_ts,
        )
        return {
            "session_id": brw_sid,
            "transport": "browser_voice",
            "direction": "outbound",
            "identity_scope": "operator_local_test",
            "consent_confirmed": True,
            "signed_url": signed_url,
            "expires_at": expires_at,
            "dynamic_variables": build_voice_dynamic_variables(
                direction="outbound",
                transport="browser_voice",
                objective_type=expected_type,
                case_ref=obj["case_ref"],
                case_version=int(obj["case_version"]),
                cycle_id=obj.get("cycle_id") or "",
                consent_confirmed=True,
                tool_cap=raw_cap,
            ),
            "note": (
                "Short-lived server-authorized browser session sharing the exact same Stage 2/3 tools. "
                "API keys are never exposed."
            ),
        }

    def _end_objective_browser_session(session_id: str, *, now_ts: float) -> dict:
        with ledger.tx() as db:
            cur = db.execute(
                "UPDATE tool_sessions SET revoked=1 WHERE browser_session_id=? AND transport='browser_voice'",
                (session_id,),
            )
            revoked = cur.rowcount > 0
        if revoked:
            planner.finish_reservation(session_ref=session_id, status="completed", now_ts=now_ts)
            inbound.log_audit(
                tool_name="browser_session",
                outcome="client_ended_objective_revoked",
                http_status=200,
                transport="browser_voice",
                detail=f"session={session_id}",
                now_ts=now_ts,
            )
        return {"session_id": session_id, "revoked": revoked, "provider_outcome_authoritative": True}

    def _resolve_any_voice_session(
        *,
        cap_hint: str = "legacy",
        raw_cap: str,
        conversation_id: str,
        call_sid: str | None,
        target_type: str,
        target_ref: str,
        case_version: int | None,
        cycle_id: str | None,
        now_ts: float,
    ) -> tuple[dict | None, int, str]:
        if cap_hint in ("inbound", "legacy"):
            inb_sess, inb_code, inb_reason = inbound.resolve_inbound_session_for_handoff(
                raw_cap=raw_cap,
                conversation_id=conversation_id,
                call_sid=call_sid,
                target_type=target_type,
                target_ref=target_ref,
                now_ts=now_ts,
            )
            if inb_code == 200 and inb_sess is not None:
                return inb_sess, 200, "ok"
            if cap_hint == "inbound" or inb_reason != "unknown_voice_session":
                return None, inb_code, inb_reason

        # Outbound/objective tool session (must match exact bound case/version/cycle!).
        if target_type != "case" or case_version is None:
            return None, 403, "unauthorized_target"
        obj_sess, obj_code, obj_reason = ledger.validate_and_bind_tool_session(
            raw_cap,
            agent=cfg.agent,
            case_ref=target_ref,
            case_version=case_version,
            conversation_id=conversation_id,
            cycle_id=cycle_id if cycle_id else None,
            now_ts=now_ts,
        )
        if obj_code != 200 or obj_sess is None:
            return None, obj_code, obj_reason
        deadline_epoch = None
        if obj_sess.get("objective_type") == "resolution_verification":
            pub_obj = ledger.get_objective_public(obj_sess["objective_id"], now_ts=now_ts)
            if pub_obj:
                deadline_epoch = pub_obj.get("deadline_epoch") or None
        return {
            "token_hash": obj_sess["token_hash"],
            "transport": obj_sess.get("transport") or "pstn_phone",
            "direction": "outbound",
            "conversation_id": obj_sess.get("conversation"),
            "call_sid": call_sid,
            "objective_type": obj_sess.get("objective_type") or "clarification",
            "case_ref": obj_sess["case_ref"],
            "case_version": int(obj_sess["case_version"]),
            "cycle_id": obj_sess.get("cycle_id"),
            "deadline_epoch": deadline_epoch,
        }, 200, "ok"

    wa_store = WhatsAppHandoffStore(ledger.path)

    register_inbound_routes(
        console,
        receiver,
        inbound,
        api_key=cfg.key,
        tool_secret=cfg.tool_secret,
        httpx_transport=transport,
        create_objective_browser_session=_create_objective_browser_session,
        end_objective_browser_session=_end_objective_browser_session,
        read_json_bounded=_read_json_bounded,
        clock=clock,
    )
    register_whatsapp_handoff_routes(
        console,
        receiver,
        wa_store,
        tool_secret=cfg.tool_secret,
        resolve_any_voice_session=_resolve_any_voice_session,
        audit_log=inbound.log_audit,
        read_json_bounded=_read_json_bounded,
        clock=clock,
    )
    register_planner_routes(
        console,
        planner,
        read_json_bounded=_read_json_bounded,
        clock=clock,
    )

    return console, receiver, password
