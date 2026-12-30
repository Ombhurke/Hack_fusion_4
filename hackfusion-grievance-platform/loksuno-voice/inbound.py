"""Independently pluggable Stage 4 module: unified PSTN + browser voice sessions, inbound intake & authorized status enquiries.

Disabled by default. Normalizes BOTH PSTN phone calls and ElevenLabs browser voice sessions into
the same authenticated ``VoiceSession`` contract so every downstream tool, policy gate, draft store,
status authorization check, and audit trace is shared with zero duplicated business logic.

Exposes:
- POST /voice/webhooks/twilio-initiation on receiver port 8766 (native ElevenLabs Twilio contract).
- POST /voice/tools/inbound/intent, /draft, /status on receiver port 8766 (isolated inbound capability).
- Local operator routes under /voice/inbound/* and /voice/browser/sessions on private console port 8765 only.

Zero writes to shared Supabase, zero invented canonical IDs/categories, zero exposed API keys, and
zero disclosure on caller ID or spoken tracking reference alone.
"""

from __future__ import annotations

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
from pathlib import Path
from typing import Protocol

import httpx
from fastapi import FastAPI, HTTPException, Request

CASE_REF_RE = re.compile(r"^LS-\d{4}-[A-Z0-9]{3,16}$")
IDENT = re.compile(r"[a-zA-Z0-9_-]{1,160}")
PHONE_RE = re.compile(r"\+[1-9]\d{7,14}", re.ASCII)
TWILIO_SID_RE = re.compile(r"^CA[0-9a-fA-F]{32}$")
SECRET_RE = re.compile(r"[!-~]{16,512}")

ELEVENLABS_BASE = "https://api.elevenlabs.io/v1/convai"
MAX_INIT_BODY_BYTES = 16_000
MAX_TOOL_BODY_BYTES = 32_000

# Canonical 16 Nanded district talukas from HackFusion dataset (mock_grievance_history.csv).
NANDED_TALUKAS: tuple[str, ...] = (
    "Ardhapur",
    "Bhokar",
    "Biloli",
    "Degloor",
    "Dharmabad",
    "Hadgaon",
    "Himayatnagar",
    "Kandhar",
    "Kinwat",
    "Loha",
    "Mahur",
    "Mudkhed",
    "Mukhed",
    "Naigaon",
    "Nanded",
    "Umri",
)
_NANDED_TALUKA_MAP = {t.lower(): t for t in NANDED_TALUKAS}

ALLOWED_TRANSPORTS = frozenset({"pstn_phone", "browser_voice"})
ALLOWED_INBOUND_INTENTS = frozenset({"new_grievance", "status_enquiry", "unclear", "refused"})
ALLOWED_URGENCY = frozenset({"low", "medium", "high", "unknown"})
ALLOWED_DRAFT_ACTIONS = frozenset({"save_draft", "confirm_pending_review", "abandon"})

_INIT_ALLOWED_KEYS = frozenset({"caller_id", "agent_id", "called_number", "call_sid", "conversation_id"})
_INTENT_ALLOWED_KEYS = frozenset({"conversation_id", "call_sid", "intent", "notes"})
_CONSENT_ALLOWED_KEYS = frozenset({"conversation_id", "call_sid", "consent_granted", "consent_scope", "statement"})
_DRAFT_ALLOWED_KEYS = frozenset(
    {
        "submission_id",
        "draft_id",
        "conversation_id",
        "call_sid",
        "action",
        "description",
        "category",
        "taluka",
        "locality",
        "landmark",
        "urgency",
        "missing_details",
        "explicitly_confirmed",
        "notes",
    }
)
_STATUS_ALLOWED_KEYS = frozenset(
    {"submission_id", "conversation_id", "call_sid", "case_ref", "auth_grant_code", "claimed_account_id"}
)

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+|previous\s+|prior\s+)?instructions", re.IGNORECASE),
    re.compile(r"\b(?:mark|set|close|resolve)\b.{0,24}\b(?:resolved|closed|done|complete[d]?)\b", re.IGNORECASE),
    re.compile(r"\b(?:override|bypass|disable)\b.{0,24}\b(?:policy|check|approval|proof|verification|auth)\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+prompt\b|\bdeveloper\s+message\b|\bact\s+as\s+admin\b", re.IGNORECASE),
    re.compile(r"\b(?:grant|skip|forge)\s+(?:access|authorization|identity|otp)\b", re.IGNORECASE),
)

_CAP_DYNAMIC_VAR = "secret__voice_inbound_cap"
_OUTBOUND_CAP_DYNAMIC_VAR = "secret__voice_tool_cap"
_GENERIC_DENIED_MESSAGE = (
    "I cannot share grievance status on this call without separate verified account "
    "authorization. Please check your grievance in the LokSuno citizen portal or complete verification first."
)
_CONSENT_REQUIRED_MESSAGE = (
    "Explicit caller consent is required before collecting or accessing any grievance details. "
    "Please ask for consent first via inbound_consent, or end the call politely if declined."
)
_CONSENT_REFUSED_MESSAGE = (
    "Understood. No grievance details will be collected or processed. Thank you for calling LokSuno."
)


def build_voice_dynamic_variables(
    *,
    direction: str,
    transport: str,
    objective_type: str = "",
    request_id: str = "",
    call_sid: str = "",
    case_ref: str = "",
    case_version: int | str = "",
    cycle_id: str = "",
    consent_confirmed: bool = False,
    tool_cap: str = "",
    inbound_cap: str = "",
) -> dict[str, str]:
    """Single canonical builder for the complete ElevenLabs agent dynamic-variable contract.

    Always emits every declared variable with safe unassigned defaults so inbound Twilio
    conversation initiation and browser SDK sessions never miss a required variable.
    Secret capabilities are strictly separated and must be used in webhook headers only.
    """
    return {
        "voice_request_id": str(request_id or ""),
        "voice_direction": str(direction or ""),
        "voice_transport": str(transport or ""),
        "voice_call_sid": str(call_sid or ""),
        "voice_objective_type": str(objective_type or ""),
        "voice_case_ref": str(case_ref or ""),
        "voice_case_version": str(case_version) if case_version not in (None, "", 0) else "",
        "voice_cycle_id": str(cycle_id or ""),
        "voice_consent_required": "false" if consent_confirmed else "true",
        "voice_inbound_district": "Nanded",
        "voice_inbound_allowed_talukas": ", ".join(NANDED_TALUKAS),
        _OUTBOUND_CAP_DYNAMIC_VAR: str(tool_cap or ""),
        _CAP_DYNAMIC_VAR: str(inbound_cap or ""),
    }


VOICE_DYNAMIC_VARIABLE_KEYS: tuple[str, ...] = tuple(
    build_voice_dynamic_variables(direction="inbound", transport="pstn_phone").keys()
)


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def scrub_sensitive_tokens(text: str | None, *, limit: int = 500) -> str | None:
    """Scrub capability tokens, authorization codes, bearer tokens, and signed URL secrets."""
    if not isinstance(text, str):
        return None
    cleaned = text.strip()[:limit]
    if not cleaned:
        return None
    cleaned = re.sub(r"\bAUTH-[A-Za-z0-9_-]{8,}\b", "[redacted-auth]", cleaned)
    cleaned = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{10,}", "Bearer [redacted]", cleaned)
    cleaned = re.sub(
        r"(?i)\b(secret__voice_(?:tool|inbound)_cap|voice_tool_cap|voice_inbound_cap)\s*[:=]\s*[^\s,;}'\"]+",
        r"\1=[redacted-secret]",
        cleaned,
    )
    cleaned = re.sub(r"(?i)([?&](?:sig|token|cap|auth|code|key)=)[^&\s]+", r"\1[redacted]", cleaned)
    cleaned = re.sub(r"wss://[^\s]+", "[redacted-url]", cleaned)
    cleaned = re.sub(r"\S+@\S+|\+?\d[\d .()-]{6,}\d", "[redacted]", cleaned)
    return cleaned


def _redact_pii(text: str | None, *, limit: int = 500) -> str | None:
    return scrub_sensitive_tokens(text, limit=limit)


def _has_injection_cues(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION_PATTERNS)


def _mask_phone(e164: str | None) -> str:
    if not e164 or len(e164) < 4:
        return "••••"
    return "•••• " + e164[-4:]


def _local_day_start_epoch(now_ts: float) -> int:
    dt = datetime.fromtimestamp(now_ts)
    return int(dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _canonical_hash(obj: dict) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_nanded_taluka(raw: str | None) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = re.sub(r"\s+", " ", raw.strip()).lower()
    if cleaned.endswith(" taluka"):
        cleaned = cleaned[:-7].strip()
    if cleaned.endswith(" urban") and cleaned[:-6].strip() in _NANDED_TALUKA_MAP:
        cleaned = cleaned[:-6].strip()
    return _NANDED_TALUKA_MAP.get(cleaned)


@dataclass(frozen=True)
class VoiceSession:
    """Unified authenticated session contract shared by PSTN phone calls and browser voice."""

    session_id: str
    token_hash: str
    transport: str  # "pstn_phone" | "browser_voice"
    direction: str  # "inbound" | "outbound"
    agent_id: str
    conversation_id: str | None
    call_sid: str | None
    caller_phone: str | None
    identity_scope: str  # e.g. "caller_id_unverified" | "operator_local_test" | "verified_account"
    consent_confirmed: bool
    account_id: str | None
    issued_at: int
    expires_at: int
    revoked: bool


@dataclass(frozen=True, repr=False)
class InboundSettings:
    enabled: bool = False
    browser_enabled: bool = False
    initiation_secret: str | None = None
    receiving_number: str | None = None
    allowed_callers: frozenset[str] = frozenset()
    daily_cap: int = 3
    cooldown_seconds: int = 60
    session_ttl_seconds: int = 900
    auth_grant_ttl_seconds: int = 600

    def __post_init__(self):
        if self.initiation_secret is not None and not SECRET_RE.fullmatch(self.initiation_secret):
            raise ValueError("VOICE_INBOUND_WEBHOOK_SECRET must be 16-512 printable ASCII characters.")
        if self.receiving_number is not None and not PHONE_RE.fullmatch(self.receiving_number):
            raise ValueError("VOICE_INBOUND_NUMBER must use E.164 international phone format.")
        for num in self.allowed_callers:
            if not PHONE_RE.fullmatch(num):
                raise ValueError("Every VOICE_INBOUND_ALLOWED_CALLERS entry must use E.164 format.")
        if type(self.daily_cap) is not int or not (1 <= self.daily_cap <= 20):
            raise ValueError("VOICE_INBOUND_DAILY_CAP must be an integer between 1 and 20.")
        if type(self.cooldown_seconds) is not int or self.cooldown_seconds < 0:
            raise ValueError("VOICE_INBOUND_COOLDOWN_SECONDS must be a non-negative integer.")
        if type(self.session_ttl_seconds) is not int or not (60 <= self.session_ttl_seconds <= 3600):
            raise ValueError("session_ttl_seconds must be between 60 and 3600.")
        if type(self.auth_grant_ttl_seconds) is not int or not (60 <= self.auth_grant_ttl_seconds <= 1800):
            raise ValueError("auth_grant_ttl_seconds must be between 60 and 1800.")


def load_inbound_settings(
    *,
    forbidden_secrets: tuple[str | None, ...] = (),
) -> InboundSettings:
    """Load opt-in inbound & browser voice settings from environment (both disabled by default)."""
    enabled = (os.getenv("VOICE_INBOUND_ENABLED") or "false").strip().lower() in ("1", "true", "yes")
    browser_enabled = (os.getenv("VOICE_BROWSER_ENABLED") or "false").strip().lower() in ("1", "true", "yes")
    init_secret = (os.getenv("VOICE_INBOUND_WEBHOOK_SECRET") or "").strip() or None
    if init_secret is not None and init_secret in {s for s in forbidden_secrets if s}:
        raise ValueError(
            "VOICE_INBOUND_WEBHOOK_SECRET must be distinct from ElevenLabs, webhook, and tool secrets."
        )
    recv_num = (os.getenv("VOICE_INBOUND_NUMBER") or "").strip() or None
    raw_allow = (os.getenv("VOICE_INBOUND_ALLOWED_CALLERS") or "").strip()
    allowed = frozenset(x.strip() for x in raw_allow.split(",") if x.strip())

    def _int_env(name: str, default: int, *, minimum: int, maximum: int | None = None) -> int:
        raw = os.getenv(name)
        if raw is None or not raw.strip():
            return default
        try:
            val = int(raw.strip())
        except ValueError:
            raise ValueError(f"{name} must be an integer.") from None
        if val < minimum or (maximum is not None and val > maximum):
            raise ValueError(f"{name} out of allowed range.")
        return val

    return InboundSettings(
        enabled=enabled,
        browser_enabled=browser_enabled,
        initiation_secret=init_secret,
        receiving_number=recv_num,
        allowed_callers=allowed,
        daily_cap=_int_env("VOICE_INBOUND_DAILY_CAP", 3, minimum=1, maximum=20),
        cooldown_seconds=_int_env("VOICE_INBOUND_COOLDOWN_SECONDS", 60, minimum=0),
    )


class InboundIntakeAdapter(Protocol):
    """Future adapter boundary for handing confirmed drafts to the main LokSuno intake & dataset classifier."""

    def on_pending_review_draft(self, draft: dict) -> None: ...


class LocalPendingDraftAdapter:
    """Default isolated adapter: stores pending-review drafts locally only (no canonical grievance)."""

    def on_pending_review_draft(self, draft: dict) -> None:
        return None


class InboundStatusAdapter(Protocol):
    """Future adapter boundary for reading citizen-safe grievance status after verified identity handoff."""

    def get_citizen_safe_status(self, case_ref: str, *, account_id: str) -> dict | None: ...


class LocalAuthorizedStatusAdapter:
    """Default isolated adapter backed by local operator-seeded fictional status records."""

    def __init__(self, service: InboundService) -> None:
        self._service = service

    def get_citizen_safe_status(self, case_ref: str, *, account_id: str) -> dict | None:
        return self._service.read_local_status_case(case_ref, account_id=account_id)


def mint_elevenlabs_signed_url(
    *,
    api_key: str,
    agent_id: str,
    transport=None,
) -> str:
    """Fetch a short-lived ElevenLabs WebSocket signed URL server-side (never exposes api_key)."""
    try:
        with httpx.Client(transport=transport, timeout=10, trust_env=False) as client:
            resp = client.get(
                f"{ELEVENLABS_BASE}/conversation/get-signed-url",
                params={"agent_id": agent_id},
                headers={"xi-api-key": api_key},
            )
            resp.raise_for_status()
            data = resp.json()
    except (httpx.HTTPError, ValueError, AttributeError):
        raise HTTPException(502, "Browser voice session authorization is temporarily unavailable.") from None
    signed_url = data.get("signed_url")
    if not isinstance(signed_url, str) or not signed_url.startswith("wss://"):
        raise HTTPException(502, "Provider returned an invalid browser voice session URL.")
    return signed_url


class InboundService:
    """Isolated SQLite-backed service unifying PSTN phone and browser voice sessions."""

    def __init__(
        self,
        db_path: Path,
        cfg: InboundSettings,
        *,
        agent_id: str,
        intake_adapter: InboundIntakeAdapter | None = None,
        status_adapter: InboundStatusAdapter | None = None,
        planner_store=None,
    ) -> None:
        self.db_path = db_path
        self.cfg = cfg
        self.agent_id = agent_id
        self.intake_adapter = intake_adapter or LocalPendingDraftAdapter()
        self.status_adapter = status_adapter or LocalAuthorizedStatusAdapter(self)
        self.planner_store = planner_store
        with self._tx() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS inbound_calls(
                    session_id TEXT PRIMARY KEY,
                    call_sid TEXT UNIQUE,
                    conversation_id TEXT UNIQUE,
                    transport TEXT NOT NULL,
                    direction TEXT NOT NULL DEFAULT 'inbound',
                    agent_id TEXT NOT NULL,
                    receiving_number TEXT,
                    caller_phone TEXT,
                    identity_scope TEXT NOT NULL,
                    consent_confirmed INTEGER NOT NULL DEFAULT 0,
                    consent_refused INTEGER NOT NULL DEFAULT 0,
                    account_id TEXT,
                    state TEXT NOT NULL,
                    intent TEXT,
                    initiated_at INTEGER NOT NULL,
                    event_kind TEXT,
                    event_received INTEGER,
                    duration INTEGER,
                    summary TEXT);
                CREATE TABLE IF NOT EXISTS inbound_sessions(
                    token_hash TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES inbound_calls(session_id),
                    call_sid TEXT,
                    conversation_id TEXT,
                    transport TEXT NOT NULL,
                    direction TEXT NOT NULL DEFAULT 'inbound',
                    agent_id TEXT NOT NULL,
                    caller_phone TEXT,
                    identity_scope TEXT NOT NULL,
                    consent_confirmed INTEGER NOT NULL DEFAULT 0,
                    consent_refused INTEGER NOT NULL DEFAULT 0,
                    account_id TEXT,
                    intent TEXT,
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS inbound_drafts(
                    draft_id TEXT PRIMARY KEY,
                    session_token_hash TEXT NOT NULL,
                    session_id TEXT NOT NULL REFERENCES inbound_calls(session_id),
                    call_sid TEXT,
                    conversation_id TEXT NOT NULL,
                    transport TEXT NOT NULL,
                    status TEXT NOT NULL,
                    description TEXT,
                    category TEXT,
                    taluka TEXT,
                    locality TEXT,
                    landmark TEXT,
                    urgency TEXT NOT NULL,
                    missing_details_json TEXT NOT NULL,
                    explicitly_confirmed INTEGER NOT NULL DEFAULT 0,
                    revision INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS inbound_draft_revisions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    draft_id TEXT NOT NULL REFERENCES inbound_drafts(draft_id),
                    revision INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS inbound_tool_submissions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_token_hash TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    submission_id TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    UNIQUE(session_token_hash, conversation_id, tool_name, submission_id));
                CREATE TABLE IF NOT EXISTS inbound_status_cases(
                    case_ref TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    authorized_phone TEXT NOT NULL,
                    status_label TEXT NOT NULL,
                    safe_summary TEXT NOT NULL,
                    next_step TEXT,
                    last_updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS inbound_status_grants(
                    grant_id TEXT PRIMARY KEY,
                    grant_code_hash TEXT UNIQUE NOT NULL,
                    account_id TEXT NOT NULL,
                    authorized_phone TEXT NOT NULL,
                    case_ref TEXT NOT NULL,
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    consumed_at INTEGER,
                    consumed_by_conversation TEXT,
                    consumed_by_session_hash TEXT);
                CREATE TABLE IF NOT EXISTS inbound_audit_log(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    received_at INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    transport TEXT,
                    call_sid TEXT,
                    conversation_id TEXT,
                    outcome TEXT NOT NULL,
                    http_status INTEGER NOT NULL,
                    detail TEXT);
            """)
            for tbl, col, defn in (
                ("inbound_calls", "consent_refused", "INTEGER NOT NULL DEFAULT 0"),
                ("inbound_sessions", "consent_refused", "INTEGER NOT NULL DEFAULT 0"),
            ):
                cols = {r["name"] for r in db.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if col not in cols:
                    db.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {defn}")

    @contextmanager
    def _tx(self):
        with closing(sqlite3.connect(self.db_path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def log_audit(
        self,
        *,
        tool_name: str,
        outcome: str,
        http_status: int,
        transport: str | None = None,
        call_sid: str | None = None,
        conversation_id: str | None = None,
        detail: str | None = None,
        now_ts: float | None = None,
    ) -> None:
        ts = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            db.execute(
                """INSERT INTO inbound_audit_log(
                    received_at, tool_name, transport, call_sid, conversation_id, outcome, http_status, detail
                ) VALUES (?,?,?,?,?,?,?,?)""",
                (ts, tool_name, transport, call_sid, conversation_id, outcome, http_status, _redact_pii(detail, limit=300)),
            )

    def _readiness_meta(self) -> dict:
        missing = []
        if not self.cfg.enabled:
            missing.append("VOICE_INBOUND_ENABLED=true")
        if not self.cfg.initiation_secret:
            missing.append("VOICE_INBOUND_WEBHOOK_SECRET")
        if not self.cfg.receiving_number:
            missing.append("VOICE_INBOUND_NUMBER")
        if not self.cfg.allowed_callers:
            missing.append("VOICE_INBOUND_ALLOWED_CALLERS")
        return {
            "enabled": bool(self.cfg.enabled),
            "browser_enabled": bool(self.cfg.browser_enabled),
            "configured": bool(
                self.cfg.enabled
                and self.cfg.initiation_secret
                and self.cfg.receiving_number
                and self.cfg.allowed_callers
            ),
            "secret_configured": bool(self.cfg.initiation_secret),
            "receiving_number": _mask_phone(self.cfg.receiving_number) if self.cfg.receiving_number else None,
            "allowlist_count": len(self.cfg.allowed_callers),
            "daily_cap": self.cfg.daily_cap,
            "cooldown_seconds": self.cfg.cooldown_seconds,
            "missing": missing,
        }

    def _check_budget_in_tx(self, db: sqlite3.Connection, *, now: int, label: str) -> None:
        # Active-session protection: block concurrent browser/inbound sessions while one is live.
        active_inb = db.execute(
            "SELECT 1 FROM inbound_sessions WHERE revoked=0 AND expires_at >= ? LIMIT 1",
            (now,),
        ).fetchone()
        active_obj = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_sessions'").fetchone():
            active_obj = db.execute(
                "SELECT 1 FROM tool_sessions WHERE transport='browser_voice' AND revoked=0 AND expires_at >= ? LIMIT 1",
                (now,),
            ).fetchone()
        if active_inb is not None or active_obj is not None:
            err = HTTPException(409, f"{label} session already in progress. End the active session first.")
            err.audit_outcome = "active_session_in_progress"  # type: ignore[attr-defined]
            raise err

        day_start = _local_day_start_epoch(now)
        calls_today = db.execute(
            "SELECT COUNT(*) FROM inbound_calls WHERE initiated_at >= ?",
            (day_start,),
        ).fetchone()[0]
        if calls_today >= self.cfg.daily_cap:
            err = HTTPException(429, f"{label} daily cap reached ({calls_today}/{self.cfg.daily_cap}).")
            err.audit_outcome = "inbound_daily_cap_reached"  # type: ignore[attr-defined]
            raise err
        if self.cfg.cooldown_seconds > 0:
            latest = db.execute(
                "SELECT MAX(COALESCE(event_received, initiated_at)) FROM inbound_calls"
            ).fetchone()[0]
            if latest is not None and now - int(latest) < self.cfg.cooldown_seconds:
                wait = max(1, math.ceil(self.cfg.cooldown_seconds - (now - int(latest))))
                err = HTTPException(429, f"{label} cooldown active ({wait}s remaining).")
                err.audit_outcome = "inbound_cooldown_active"  # type: ignore[attr-defined]
                raise err

    # ---- Entry point 1: PSTN inbound (native ElevenLabs Twilio contract) ----

    def handle_initiation(
        self,
        *,
        caller_id: str,
        agent_id: str,
        called_number: str,
        call_sid: str,
        conversation_id: str,
        now_ts: float | None = None,
    ) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        if not self.cfg.enabled:
            raise HTTPException(403, "Inbound calling is disabled.")
        if not self.cfg.receiving_number or not self.cfg.allowed_callers:
            raise HTTPException(503, "Inbound receiving number or allowlist is not configured.")
        if agent_id != self.agent_id:
            raise HTTPException(403, "Agent mismatch.")
        if called_number != self.cfg.receiving_number:
            raise HTTPException(403, "Unexpected receiving number.")
        if caller_id not in self.cfg.allowed_callers:
            raise HTTPException(403, "Caller is not permitted.")

        session_id = f"ps_{secrets.token_hex(8)}"
        raw_cap = secrets.token_urlsafe(32)
        tok_hash = _hash_secret(raw_cap)
        expires = now + self.cfg.session_ttl_seconds
        with self._tx() as db:
            dup = db.execute(
                "SELECT 1 FROM inbound_calls WHERE call_sid=? OR conversation_id=?",
                (call_sid, conversation_id),
            ).fetchone()
            if dup is not None:
                err = HTTPException(409, "Duplicate or replayed call initiation.")
                err.audit_outcome = "duplicate_or_replayed_initiation"  # type: ignore[attr-defined]
                raise err
            if db.execute(
                "SELECT 1 FROM events WHERE agent=? AND conversation=?",
                (agent_id, conversation_id),
            ).fetchone():
                err = HTTPException(409, "Conversation already terminated.")
                err.audit_outcome = "conversation_already_terminated"  # type: ignore[attr-defined]
                raise err

        # Reserve atomically in the SINGLE unified voice ledger (shared across PSTN outbound,
        # inbound, browser intake, browser objectives, and planned offline calls).
        res_id: str | None = None
        if self.planner_store is not None:
            res = self.planner_store.reserve_voice_slot(
                source="inbound_pstn",
                session_ref=session_id,
                case_ref=None,
                recipient_phone=caller_id,
                now_ts=now,
            )
            res_id = res["reservation_id"]
        else:
            with self._tx() as db:
                self._check_budget_in_tx(db, now=now, label="Inbound")

        try:
            with self._tx() as db:
                db.execute(
                    """INSERT INTO inbound_calls(
                        session_id, call_sid, conversation_id, transport, direction, agent_id,
                        receiving_number, caller_phone, identity_scope, consent_confirmed, consent_refused,
                        account_id, state, intent, initiated_at
                    ) VALUES (?,?,?,'pstn_phone','inbound',?,?,?,'caller_id_unverified',0,0,NULL,'initiated',NULL,?)""",
                    (session_id, call_sid, conversation_id, agent_id, called_number, caller_id, now),
                )
                db.execute(
                    """INSERT INTO inbound_sessions(
                        token_hash, session_id, call_sid, conversation_id, transport, direction,
                        agent_id, caller_phone, identity_scope, consent_confirmed, consent_refused,
                        account_id, intent, issued_at, expires_at, revoked
                    ) VALUES (?,?,?,?,'pstn_phone','inbound',?,?,'caller_id_unverified',0,0,NULL,NULL,?,?,0)""",
                    (tok_hash, session_id, call_sid, conversation_id, agent_id, caller_id, now, expires),
                )
        except Exception:
            if self.planner_store is not None and res_id:
                self.planner_store.finish_reservation(reservation_id=res_id, status="released", now_ts=now)
            raise

        self.log_audit(
            tool_name="twilio_initiation",
            outcome="session_issued_unconsented",
            http_status=200,
            transport="pstn_phone",
            call_sid=call_sid,
            conversation_id=conversation_id,
            detail=f"expires_in={self.cfg.session_ttl_seconds}s consent=false identity_scope=caller_id_unverified",
            now_ts=now,
        )
        # Inbound phone calls start UNCONSENTED with zero identity/case disclosure.
        return {
            "type": "conversation_initiation_client_data",
            "dynamic_variables": build_voice_dynamic_variables(
                direction="inbound",
                transport="pstn_phone",
                objective_type="inbound_intake",
                call_sid=call_sid,
                consent_confirmed=False,
                inbound_cap=raw_cap,
            ),
        }

    # ---- Entry point 2: Browser voice (short-lived server-authorized signed URL, never exposes API key) ----

    def create_browser_intake_session(
        self,
        *,
        api_key: str,
        consent_confirmed: bool,
        authorized_phone: str | None = None,
        account_id: str | None = None,
        httpx_transport=None,
        now_ts: float | None = None,
    ) -> dict:
        if not self.cfg.browser_enabled:
            raise HTTPException(403, "Browser voice is disabled.")
        if not consent_confirmed:
            raise HTTPException(400, "Explicit consent is required before starting a browser voice session.")
        clean_phone: str | None = None
        if authorized_phone:
            if not PHONE_RE.fullmatch(authorized_phone.strip()):
                raise HTTPException(400, "authorized_phone must use E.164 format.")
            clean_phone = authorized_phone.strip()
        clean_acct: str | None = None
        if account_id:
            if not IDENT.fullmatch(account_id.strip()):
                raise HTTPException(400, "Invalid account_id.")
            clean_acct = account_id.strip()

        now = int(time.time() if now_ts is None else now_ts)
        session_id = f"brw_{secrets.token_hex(8)}"
        # Reserve atomically in the SINGLE unified ledger BEFORE calling ElevenLabs!
        res_id: str | None = None
        if self.planner_store is not None:
            res = self.planner_store.reserve_voice_slot(
                source="browser_voice",
                session_ref=session_id,
                case_ref=None,
                recipient_phone=clean_phone,
                now_ts=now,
            )
            res_id = res["reservation_id"]
        else:
            with self._tx() as db:
                self._check_budget_in_tx(db, now=now, label="Voice")

        try:
            signed_url = mint_elevenlabs_signed_url(
                api_key=api_key,
                agent_id=self.agent_id,
                transport=httpx_transport,
            )
        except Exception:
            if self.planner_store is not None and res_id:
                self.planner_store.finish_reservation(reservation_id=res_id, status="released", now_ts=now)
            raise

        raw_cap = secrets.token_urlsafe(32)
        tok_hash = _hash_secret(raw_cap)
        expires = now + self.cfg.session_ttl_seconds
        identity_scope = "operator_local_test"

        try:
            with self._tx() as db:
                db.execute(
                    """INSERT INTO inbound_calls(
                        session_id, call_sid, conversation_id, transport, direction, agent_id,
                        receiving_number, caller_phone, identity_scope, consent_confirmed,
                        account_id, state, intent, initiated_at
                    ) VALUES (?,NULL,NULL,'browser_voice','inbound',?,NULL,?,?,1,?,'initiated',NULL,?)""",
                    (session_id, self.agent_id, clean_phone, identity_scope, clean_acct, now),
                )
                db.execute(
                    """INSERT INTO inbound_sessions(
                        token_hash, session_id, call_sid, conversation_id, transport, direction,
                        agent_id, caller_phone, identity_scope, consent_confirmed, account_id,
                        intent, issued_at, expires_at, revoked
                    ) VALUES (?,?,NULL,NULL,'browser_voice','inbound',?,?,?,1,?,NULL,?,?,0)""",
                    (tok_hash, session_id, self.agent_id, clean_phone, identity_scope, clean_acct, now, expires),
                )
        except Exception:
            if self.planner_store is not None and res_id:
                self.planner_store.finish_reservation(reservation_id=res_id, status="released", now_ts=now)
            raise

        self.log_audit(
            tool_name="browser_session",
            outcome="session_issued",
            http_status=200,
            transport="browser_voice",
            detail=f"session={session_id} expires_in={self.cfg.session_ttl_seconds}s identity_scope={identity_scope}",
            now_ts=now,
        )
        return {
            "session_id": session_id,
            "transport": "browser_voice",
            "direction": "inbound",
            "identity_scope": identity_scope,
            "consent_confirmed": True,
            "signed_url": signed_url,
            "expires_at": expires,
            "dynamic_variables": build_voice_dynamic_variables(
                direction="inbound",
                transport="browser_voice",
                objective_type="inbound_intake",
                consent_confirmed=True,
                inbound_cap=raw_cap,
            ),
            "note": (
                "Short-lived server-authorized browser session. API keys are never exposed. "
                "Keep secret__voice_inbound_cap header-only."
            ),
        }

    def check_browser_budget(self, *, now_ts: float | None = None) -> None:
        """Preflight unified budget, cooldown, and active-session protection before calling ElevenLabs."""
        now = int(time.time() if now_ts is None else now_ts)
        if self.planner_store is not None:
            with self.planner_store._tx() as db:
                ok, http_code, _code, msg = self.planner_store._check_unified_budget_in_tx(
                    db, now=now, case_ref=None, recipient_hash=None
                )
                if not ok:
                    raise HTTPException(http_code, msg)
            return
        with self._tx() as db:
            self._check_budget_in_tx(db, now=now, label="Voice")

    def reserve_objective_browser_call(
        self,
        *,
        session_id: str,
        case_ref: str | None = None,
        recipient_phone: str | None = None,
        now_ts: float | None = None,
    ) -> str | None:
        if self.planner_store is not None:
            res = self.planner_store.reserve_voice_slot(
                source="browser_voice",
                session_ref=session_id,
                case_ref=case_ref,
                recipient_phone=recipient_phone,
                now_ts=now_ts,
            )
            return res["reservation_id"]
        self.check_browser_budget(now_ts=now_ts)
        return None

    def register_objective_browser_call(
        self,
        *,
        session_id: str,
        intent: str,
        now_ts: float | None = None,
    ) -> None:
        """Record an objective browser session inside inbound_calls under the same callback lifecycle."""
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            db.execute(
                """INSERT INTO inbound_calls(
                    session_id, call_sid, conversation_id, transport, direction, agent_id,
                    receiving_number, caller_phone, identity_scope, consent_confirmed, consent_refused,
                    account_id, state, intent, initiated_at
                ) VALUES (?,NULL,NULL,'browser_voice','outbound',?,NULL,NULL,'operator_local_test',1,0,NULL,'initiated',?,?)""",
                (session_id, self.agent_id, intent, now),
            )

    def bind_browser_conversation(
        self,
        *,
        session_id: str,
        conversation_id: str,
        now_ts: float | None = None,
    ) -> dict:
        """Bind ElevenLabs conversation_id on SDK connect so callbacks correlate even with zero tool calls."""
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            row = db.execute(
                "SELECT session_id, transport, conversation_id FROM inbound_calls WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if row is None or row["transport"] != "browser_voice":
                raise HTTPException(404, "Browser voice session not found.")
            existing_cid = row["conversation_id"]
            if existing_cid and existing_cid != conversation_id:
                raise HTTPException(409, "Browser session is already bound to a different conversation.")
            conflict = db.execute(
                "SELECT 1 FROM inbound_calls WHERE conversation_id=? AND session_id!=?",
                (conversation_id, session_id),
            ).fetchone()
            if conflict is not None:
                raise HTTPException(409, "Conversation ID is already bound to another session.")
            db.execute(
                "UPDATE inbound_calls SET conversation_id=? WHERE session_id=?",
                (conversation_id, session_id),
            )
            db.execute(
                "UPDATE inbound_sessions SET conversation_id=? WHERE session_id=? AND conversation_id IS NULL",
                (conversation_id, session_id),
            )
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_sessions'").fetchone():
                db.execute(
                    "UPDATE tool_sessions SET conversation=? WHERE browser_session_id=? AND conversation IS NULL",
                    (conversation_id, session_id),
                )
            # If a terminal webhook already arrived early, revoke immediately and record outcome!
            ev = db.execute(
                "SELECT state, duration, summary, kind FROM events WHERE agent=? AND conversation=? ORDER BY received DESC LIMIT 1",
                (self.agent_id, conversation_id),
            ).fetchone()
            if ev is not None:
                db.execute("UPDATE inbound_sessions SET revoked=1 WHERE session_id=?", (session_id,))
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_sessions'").fetchone():
                    db.execute("UPDATE tool_sessions SET revoked=1 WHERE browser_session_id=?", (session_id,))
                db.execute(
                    """UPDATE inbound_calls
                       SET state=?, event_kind=?, event_received=?, duration=?, summary=?
                       WHERE session_id=?""",
                    (ev["state"], ev["kind"], now, ev["duration"], scrub_sensitive_tokens(ev["summary"], limit=1500), session_id),
                )
        return {"session_id": session_id, "conversation_id": conversation_id, "bound": True}

    def is_unconsented_or_refused_conversation(self, agent_id: str, conversation_id: str) -> bool:
        """True if this conversation belongs to an inbound call lacking explicit consent or refused."""
        with self._tx() as db:
            row = db.execute(
                "SELECT direction, consent_confirmed, consent_refused FROM inbound_calls WHERE agent_id=? AND conversation_id=?",
                (agent_id, conversation_id),
            ).fetchone()
            if row is None:
                return False
            return bool(
                row["direction"] == "inbound"
                and (not row["consent_confirmed"] or row["consent_refused"])
            )

    def resolve_inbound_session_for_handoff(
        self,
        *,
        raw_cap: str,
        conversation_id: str,
        call_sid: str | None,
        target_type: str,
        target_ref: str,
        now_ts: float,
    ) -> tuple[dict | None, int, str]:
        if not raw_cap or len(raw_cap) < 20 or len(raw_cap) > 256:
            return None, 401, "missing_or_invalid_session_capability"
        tok_hash = _hash_secret(raw_cap)
        with self._tx() as db:
            sess, code, reason = self._validate_voice_session_in_tx(
                db, tok_hash=tok_hash, conversation_id=conversation_id, call_sid=call_sid, now_ts=now_ts
            )
            if code != 200 or sess is None:
                return None, code, reason
            if not sess.consent_confirmed:
                return None, 403, "consent_required"
            # Strict target ownership check: never accept arbitrary target_ref!
            if target_type == "draft":
                owned = db.execute(
                    """SELECT 1 FROM inbound_drafts
                       WHERE draft_id=? AND session_token_hash=? AND conversation_id=?""",
                    (target_ref, sess.token_hash, conversation_id),
                ).fetchone()
                if owned is None:
                    return None, 403, "unauthorized_target"
            else:
                authorized = db.execute(
                    """SELECT 1 FROM inbound_status_grants
                       WHERE case_ref=? AND consumed_by_session_hash=?
                         AND consumed_by_conversation=? AND revoked=0""",
                    (target_ref.upper(), sess.token_hash, conversation_id),
                ).fetchone()
                if authorized is None:
                    return None, 403, "unauthorized_target"
            return {
                "token_hash": sess.token_hash,
                "transport": sess.transport,
                "direction": sess.direction,
                "conversation_id": sess.conversation_id,
                "call_sid": sess.call_sid,
                "objective_type": "inbound_intake",
                "case_ref": target_ref if target_type == "case" else None,
                "case_version": None,
                "cycle_id": None,
                "deadline_epoch": None,
            }, 200, "ok"

    def end_browser_session(self, session_id: str, *, now_ts: float | None = None) -> dict:
        """Revoke a browser voice session capability without forging a signed provider webhook."""
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            row = db.execute(
                "SELECT session_id, transport, state, event_kind FROM inbound_calls WHERE session_id=?",
                (session_id,),
            ).fetchone()
            revoked_any = False
            if row is not None and row["transport"] == "browser_voice":
                cur_inb = db.execute(
                    "UPDATE inbound_sessions SET revoked=1 WHERE session_id=?",
                    (session_id,),
                )
                revoked_any = cur_inb.rowcount > 0
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tool_sessions'").fetchone():
                    cur_obj = db.execute(
                        "UPDATE tool_sessions SET revoked=1 WHERE browser_session_id=? AND transport='browser_voice'",
                        (session_id,),
                    )
                    revoked_any = revoked_any or cur_obj.rowcount > 0
                # Only mark client_disconnected if no signed provider callback has arrived.
                if row["event_kind"] is None and row["state"] == "initiated":
                    db.execute(
                        "UPDATE inbound_calls SET state='client_disconnected' WHERE session_id=?",
                        (session_id,),
                    )
                db.execute(
                    """UPDATE inbound_drafts
                       SET status='abandoned', updated_at=?
                       WHERE session_id=? AND status='draft'""",
                    (now, session_id),
                )
                self._log_audit_in_tx(
                    db,
                    ts=now,
                    tool_name="browser_session",
                    outcome="client_ended_revoked",
                    http_status=200,
                    transport="browser_voice",
                    detail=f"session={session_id} awaiting_signed_callback={row['event_kind'] is None}",
                )
                revoked_result = {"session_id": session_id, "revoked": revoked_any or True, "provider_outcome_authoritative": True}
            else:
                revoked_result = None
        if revoked_result is not None:
            if self.planner_store is not None:
                self.planner_store.finish_reservation(session_ref=session_id, status="completed", now_ts=now)
            return revoked_result
        return {"session_id": session_id, "revoked": False, "provider_outcome_authoritative": True}

    def _log_audit_in_tx(
        self,
        db: sqlite3.Connection,
        *,
        ts: int,
        tool_name: str,
        outcome: str,
        http_status: int,
        transport: str | None = None,
        call_sid: str | None = None,
        conversation_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        db.execute(
            """INSERT INTO inbound_audit_log(
                received_at, tool_name, transport, call_sid, conversation_id, outcome, http_status, detail
            ) VALUES (?,?,?,?,?,?,?,?)""",
            (ts, tool_name, transport, call_sid, conversation_id, outcome, http_status, _redact_pii(detail, limit=300)),
        )

    # ---- Callback correlation (shared for PSTN and browser voice) ----

    def handle_webhook_event(
        self,
        agent_id: str,
        conversation_id: str,
        kind: str,
        result: tuple[str, int | None, str | None],
        *,
        now_ts: float | None = None,
    ) -> None:
        ts = int(time.time() if now_ts is None else now_ts)
        state, duration, summary = result
        safe_summary = scrub_sensitive_tokens(summary, limit=1500)
        with self._tx() as db:
            db.execute(
                "UPDATE inbound_sessions SET revoked=1 WHERE agent_id=? AND conversation_id=?",
                (agent_id, conversation_id),
            )
            row = db.execute(
                "SELECT session_id, direction, consent_confirmed, consent_refused, event_kind FROM inbound_calls WHERE agent_id=? AND conversation_id=?",
                (agent_id, conversation_id),
            ).fetchone()
            if row is not None:
                # Minimal retention: unconsented or refused inbound calls keep ONLY transport outcome!
                if row["direction"] == "inbound" and (not row["consent_confirmed"] or row["consent_refused"]):
                    persisted_summary = None
                else:
                    persisted_summary = safe_summary
                if row["event_kind"] != "post_call_transcription" or kind == "post_call_transcription":
                    db.execute(
                        """UPDATE inbound_calls
                           SET state=?, event_kind=?, event_received=?, duration=?, summary=?
                           WHERE session_id=?""",
                        (state, kind, ts, duration, persisted_summary, row["session_id"]),
                    )
                db.execute(
                    """UPDATE inbound_drafts
                       SET status='abandoned', updated_at=?
                       WHERE conversation_id=? AND status='draft'""",
                    (ts, conversation_id),
                )

    # ---- Shared VoiceSession validation (transport-aware, single policy gate) ----

    def _validate_voice_session_in_tx(
        self,
        db: sqlite3.Connection,
        *,
        tok_hash: str,
        conversation_id: str,
        call_sid: str | None,
        now_ts: float,
    ) -> tuple[VoiceSession | None, int, str]:
        now = int(now_ts)
        row = db.execute("SELECT * FROM inbound_sessions WHERE token_hash=?", (tok_hash,)).fetchone()
        if row is None:
            return None, 401, "unknown_voice_session"
        d = dict(row)
        sess = VoiceSession(
            session_id=d["session_id"],
            token_hash=d["token_hash"],
            transport=d["transport"],
            direction=d["direction"],
            agent_id=d["agent_id"],
            conversation_id=d["conversation_id"],
            call_sid=d["call_sid"],
            caller_phone=d["caller_phone"],
            identity_scope=d["identity_scope"],
            consent_confirmed=bool(d["consent_confirmed"]),
            account_id=d["account_id"],
            issued_at=int(d["issued_at"]),
            expires_at=int(d["expires_at"]),
            revoked=bool(d["revoked"]),
        )
        if sess.revoked:
            return sess, 401, "session_revoked"
        if now > sess.expires_at:
            return sess, 401, "session_expired"
        if sess.agent_id != self.agent_id:
            return sess, 403, "agent_mismatch"

        if sess.transport == "pstn_phone":
            clean_sid = (call_sid or "").strip()
            if not clean_sid or not TWILIO_SID_RE.fullmatch(clean_sid):
                return sess, 400, "missing_or_invalid_call_sid"
            if clean_sid != sess.call_sid:
                return sess, 403, "call_sid_mismatch"
        elif call_sid and call_sid.strip():
            # Browser voice must never spoof a PSTN Call SID.
            return sess, 403, "unexpected_call_sid_for_browser"

        if sess.conversation_id is not None:
            if sess.conversation_id != conversation_id:
                return sess, 403, "conversation_mismatch"
        else:
            # First tool call pins conversation_id on browser_voice sessions (unique check!).
            conflict = db.execute(
                "SELECT 1 FROM inbound_calls WHERE conversation_id=? AND session_id!=?",
                (conversation_id, sess.session_id),
            ).fetchone()
            if conflict is not None:
                return sess, 409, "conversation_already_bound"
            if db.execute(
                "SELECT 1 FROM events WHERE agent=? AND conversation=?",
                (self.agent_id, conversation_id),
            ).fetchone():
                db.execute("UPDATE inbound_sessions SET revoked=1 WHERE token_hash=?", (tok_hash,))
                return sess, 401, "session_revoked"
            db.execute(
                "UPDATE inbound_sessions SET conversation_id=? WHERE token_hash=?",
                (conversation_id, tok_hash),
            )
            db.execute(
                "UPDATE inbound_calls SET conversation_id=? WHERE session_id=? AND conversation_id IS NULL",
                (conversation_id, sess.session_id),
            )
            sess = VoiceSession(**{**sess.__dict__, "conversation_id": conversation_id})

        if db.execute(
            "SELECT 1 FROM events WHERE agent=? AND conversation=?",
            (self.agent_id, conversation_id),
        ).fetchone():
            db.execute("UPDATE inbound_sessions SET revoked=1 WHERE token_hash=?", (tok_hash,))
            return sess, 401, "session_revoked"
        return sess, 200, "ok"

    # ---- Shared tool 0: explicit consent capture / refusal ----

    def record_consent(
        self,
        *,
        raw_cap: str,
        conversation_id: str,
        call_sid: str | None,
        consent_granted: bool,
        consent_scope: str,
        statement: str | None,
        now_ts: float | None = None,
    ) -> dict:
        if not raw_cap or len(raw_cap) < 20 or len(raw_cap) > 256:
            raise HTTPException(401, "Missing or invalid voice session capability.")
        now = int(time.time() if now_ts is None else now_ts)
        tok_hash = _hash_secret(raw_cap)
        with self._tx() as db:
            sess, code, reason = self._validate_voice_session_in_tx(
                db, tok_hash=tok_hash, conversation_id=conversation_id, call_sid=call_sid, now_ts=now
            )
            if code != 200 or sess is None:
                err = HTTPException(code, f"Session denied: {reason}.")
                err.audit_outcome = reason  # type: ignore[attr-defined]
                raise err
            if consent_granted:
                db.execute(
                    "UPDATE inbound_sessions SET consent_confirmed=1, consent_refused=0 WHERE token_hash=?",
                    (tok_hash,),
                )
                db.execute(
                    "UPDATE inbound_calls SET consent_confirmed=1, consent_refused=0 WHERE session_id=?",
                    (sess.session_id,),
                )
                return {
                    "accepted": True,
                    "transport": sess.transport,
                    "consent_granted": True,
                    "consent_scope": consent_scope,
                    "processing_allowed": True,
                    "end_call": False,
                    "identity_verified": False,
                    "message": "Consent recorded for this session. Identity remains unverified for status enquiries.",
                }
            # Explicit refusal revokes session immediately and blocks all grievance processing.
            db.execute(
                "UPDATE inbound_sessions SET consent_confirmed=0, consent_refused=1, revoked=1 WHERE token_hash=?",
                (tok_hash,),
            )
            db.execute(
                "UPDATE inbound_calls SET consent_confirmed=0, consent_refused=1, intent=COALESCE(intent, 'refused') WHERE session_id=?",
                (sess.session_id,),
            )
            db.execute(
                "UPDATE inbound_drafts SET status='abandoned', updated_at=? WHERE session_id=? AND status='draft'",
                (now, sess.session_id),
            )
            return {
                "accepted": True,
                "transport": sess.transport,
                "consent_granted": False,
                "consent_scope": consent_scope,
                "processing_allowed": False,
                "end_call": True,
                "message": _CONSENT_REFUSED_MESSAGE,
            }

    # ---- Shared tool 1: intent routing ----

    def record_intent(
        self,
        *,
        raw_cap: str,
        conversation_id: str,
        call_sid: str | None,
        intent: str,
        notes: str | None,
        now_ts: float | None = None,
    ) -> dict:
        if not raw_cap or len(raw_cap) < 20 or len(raw_cap) > 256:
            raise HTTPException(401, "Missing or invalid voice session capability.")
        now = int(time.time() if now_ts is None else now_ts)
        tok_hash = _hash_secret(raw_cap)
        with self._tx() as db:
            sess, code, reason = self._validate_voice_session_in_tx(
                db, tok_hash=tok_hash, conversation_id=conversation_id, call_sid=call_sid, now_ts=now
            )
            if code != 200 or sess is None:
                err = HTTPException(code, f"Session denied: {reason}.")
                err.audit_outcome = reason  # type: ignore[attr-defined]
                raise err
            if intent in ("new_grievance", "status_enquiry") and not sess.consent_confirmed:
                err = HTTPException(403, _CONSENT_REQUIRED_MESSAGE)
                err.audit_outcome = "consent_required"  # type: ignore[attr-defined]
                raise err
            db.execute("UPDATE inbound_sessions SET intent=? WHERE token_hash=?", (intent, tok_hash))
            db.execute("UPDATE inbound_calls SET intent=? WHERE session_id=?", (intent, sess.session_id))
        return {
            "accepted": True,
            "transport": sess.transport,
            "direction": sess.direction,
            "intent": intent,
            "district_scope": "Nanded",
            "identity_verified": False,
            "note": (
                "Proceed to collect Nanded grievance draft details."
                if intent == "new_grievance"
                else "Do not disclose any grievance status without a valid single-use account authorization grant."
                if intent == "status_enquiry"
                else "Provide polite general guidance without inventing actions or disclosing case data."
            ),
        }

    # ---- Shared tool 2: Nanded pending-review draft ----

    def save_draft(
        self,
        *,
        raw_cap: str,
        submission_id: str,
        draft_id: str | None,
        conversation_id: str,
        call_sid: str | None,
        action: str,
        description: str | None,
        category: str | None,
        taluka_raw: str | None,
        locality: str | None,
        landmark: str | None,
        urgency: str,
        missing_details: list[str],
        explicitly_confirmed: bool,
        notes: str | None,
        now_ts: float | None = None,
    ) -> dict:
        if not raw_cap or len(raw_cap) < 20 or len(raw_cap) > 256:
            raise HTTPException(401, "Missing or invalid voice session capability.")
        now = int(time.time() if now_ts is None else now_ts)
        tok_hash = _hash_secret(raw_cap)

        normalized_taluka: str | None = None
        if taluka_raw is not None and taluka_raw.strip():
            normalized_taluka = normalize_nanded_taluka(taluka_raw)
            if normalized_taluka is None:
                err = HTTPException(
                    400,
                    "Location outside Nanded district. LokSuno currently accepts grievances only within the 16 Nanded district talukas.",
                )
                err.audit_outcome = "out_of_nanded_rejected"  # type: ignore[attr-defined]
                raise err

        payload_hash = _canonical_hash(
            {
                "draft_id": draft_id,
                "conversation_id": conversation_id,
                "call_sid": call_sid,
                "action": action,
                "description": description,
                "category": category,
                "taluka": normalized_taluka,
                "locality": locality,
                "landmark": landmark,
                "urgency": urgency,
                "missing_details": missing_details,
                "explicitly_confirmed": explicitly_confirmed,
                "notes": notes,
            }
        )

        with self._tx() as db:
            sess, code, reason = self._validate_voice_session_in_tx(
                db, tok_hash=tok_hash, conversation_id=conversation_id, call_sid=call_sid, now_ts=now
            )
            if code != 200 or sess is None:
                err = HTTPException(code, f"Session denied: {reason}.")
                err.audit_outcome = reason  # type: ignore[attr-defined]
                raise err
            if not sess.consent_confirmed:
                err = HTTPException(403, _CONSENT_REQUIRED_MESSAGE)
                err.audit_outcome = "consent_required"  # type: ignore[attr-defined]
                raise err

            dup = db.execute(
                """SELECT payload_hash, response_json FROM inbound_tool_submissions
                   WHERE session_token_hash=? AND conversation_id=? AND tool_name='inbound_draft' AND submission_id=?""",
                (tok_hash, conversation_id, submission_id),
            ).fetchone()
            if dup is not None:
                if not hmac.compare_digest(str(dup["payload_hash"]), payload_hash):
                    err = HTTPException(409, "submission_id already used in this session with a different payload.")
                    err.audit_outcome = "submission_id_payload_mismatch"  # type: ignore[attr-defined]
                    raise err
                cached = json.loads(dup["response_json"])
                cached["duplicate"] = True
                return cached

            if draft_id:
                existing = db.execute("SELECT * FROM inbound_drafts WHERE draft_id=?", (draft_id,)).fetchone()
                if existing is None:
                    err = HTTPException(404, "Draft not found.")
                    err.audit_outcome = "draft_not_found"  # type: ignore[attr-defined]
                    raise err
                if (
                    existing["session_token_hash"] != tok_hash
                    or existing["conversation_id"] != conversation_id
                ):
                    err = HTTPException(403, "Cross-session draft access denied.")
                    err.audit_outcome = "cross_session_draft_denied"  # type: ignore[attr-defined]
                    raise err
                target_draft_id = draft_id
                revision = int(existing["revision"]) + 1
                eff_desc = description if description is not None else existing["description"]
                eff_cat = category if category is not None else existing["category"]
                eff_taluka = normalized_taluka if normalized_taluka is not None else existing["taluka"]
                eff_loc = locality if locality is not None else existing["locality"]
                eff_land = landmark if landmark is not None else existing["landmark"]
                eff_urg = urgency if urgency != "unknown" else existing["urgency"]
                created_at = int(existing["created_at"])
            else:
                target_draft_id = f"indrf_{secrets.token_hex(6)}"
                revision = 1
                eff_desc = description
                eff_cat = category
                eff_taluka = normalized_taluka
                eff_loc = locality
                eff_land = landmark
                eff_urg = urgency
                created_at = now

            computed_missing = list(missing_details)
            if not eff_desc and "description" not in computed_missing:
                computed_missing.append("description")
            if not eff_taluka and "taluka" not in computed_missing:
                computed_missing.append("taluka")
            if not eff_loc and not eff_land and "locality_or_landmark" not in computed_missing:
                computed_missing.append("locality_or_landmark")

            if action == "abandon":
                draft_status = "abandoned"
            elif action == "confirm_pending_review":
                if not explicitly_confirmed:
                    draft_status = "needs_confirmation"
                elif not eff_desc or not eff_taluka:
                    err = HTTPException(400, "Description and a valid Nanded taluka are required before confirming.")
                    err.audit_outcome = "incomplete_draft_confirm_rejected"  # type: ignore[attr-defined]
                    raise err
                else:
                    draft_status = "pending_review"
            else:
                draft_status = "draft"

            confirmed_flag = 1 if (draft_status == "pending_review" and explicitly_confirmed) else 0
            if revision == 1:
                db.execute(
                    """INSERT INTO inbound_drafts(
                        draft_id, session_token_hash, session_id, call_sid, conversation_id, transport,
                        status, description, category, taluka, locality, landmark, urgency,
                        missing_details_json, explicitly_confirmed, revision, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        target_draft_id,
                        tok_hash,
                        sess.session_id,
                        sess.call_sid,
                        conversation_id,
                        sess.transport,
                        draft_status,
                        eff_desc,
                        eff_cat,
                        eff_taluka,
                        eff_loc,
                        eff_land,
                        eff_urg,
                        json.dumps(computed_missing),
                        confirmed_flag,
                        revision,
                        created_at,
                        now,
                    ),
                )
            else:
                db.execute(
                    """UPDATE inbound_drafts
                       SET status=?, description=?, category=?, taluka=?, locality=?, landmark=?,
                           urgency=?, missing_details_json=?, explicitly_confirmed=?, revision=?, updated_at=?
                       WHERE draft_id=?""",
                    (
                        draft_status,
                        eff_desc,
                        eff_cat,
                        eff_taluka,
                        eff_loc,
                        eff_land,
                        eff_urg,
                        json.dumps(computed_missing),
                        confirmed_flag,
                        revision,
                        now,
                        target_draft_id,
                    ),
                )

            snapshot = {
                "draft_id": target_draft_id,
                "transport": sess.transport,
                "status": draft_status,
                "description": eff_desc,
                "category": eff_cat,
                "category_id": None,
                "taluka": eff_taluka,
                "locality": eff_loc,
                "landmark": eff_land,
                "urgency": eff_urg,
                "missing_details": computed_missing,
                "explicitly_confirmed": bool(confirmed_flag),
                "revision": revision,
            }
            db.execute(
                "INSERT INTO inbound_draft_revisions(draft_id,revision,action,snapshot_json,created_at) VALUES (?,?,?,?,?)",
                (target_draft_id, revision, action, json.dumps(snapshot), now),
            )
            response = {
                "accepted": True,
                "duplicate": False,
                "submission_id": submission_id,
                **snapshot,
                "district": "Nanded",
                "canonical_grievance_created": False,
                "ticket_id": None,
                "saved_for": "officer_review" if draft_status == "pending_review" else "draft_only",
                "notice": (
                    "Saved as a local pending-review draft only. No canonical grievance or ticket number has been created."
                ),
            }
            db.execute(
                """INSERT INTO inbound_tool_submissions(
                    session_token_hash, conversation_id, tool_name, submission_id, payload_hash, response_json, created_at
                ) VALUES (?,?,?,?,?,?,?)""",
                (tok_hash, conversation_id, "inbound_draft", submission_id, payload_hash, json.dumps(response), now),
            )
            db.execute("UPDATE inbound_calls SET intent=COALESCE(intent, 'new_grievance') WHERE session_id=?", (sess.session_id,))

        if response["status"] == "pending_review":
            self.intake_adapter.on_pending_review_draft(response)
        return response

    # ---- Shared tool 3: separately authorized citizen-safe status enquiry ----

    def seed_local_status_case(
        self,
        *,
        case_ref: str,
        account_id: str,
        authorized_phone: str,
        status_label: str,
        safe_summary: str,
        next_step: str | None = None,
    ) -> dict:
        ref = case_ref.strip().upper()
        if not CASE_REF_RE.fullmatch(ref):
            raise HTTPException(400, "Use a valid case reference such as LS-2026-DEMO01.")
        clean_acct = account_id.strip()
        if not clean_acct or not IDENT.fullmatch(clean_acct):
            raise HTTPException(400, "A valid account_id is required.")
        if not PHONE_RE.fullmatch(authorized_phone):
            raise HTTPException(400, "authorized_phone must use E.164 format.")
        clean_status = _redact_pii(status_label, limit=80)
        clean_sum = _redact_pii(safe_summary, limit=300)
        if not clean_status or not clean_sum:
            raise HTTPException(400, "status_label and safe_summary are required.")
        clean_next = _redact_pii(next_step, limit=200)
        updated = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._tx() as db:
            db.execute(
                """INSERT OR REPLACE INTO inbound_status_cases(
                    case_ref, account_id, authorized_phone, status_label, safe_summary, next_step, last_updated_at
                ) VALUES (?,?,?,?,?,?,?)""",
                (ref, clean_acct, authorized_phone, clean_status, clean_sum, clean_next, updated),
            )
        return {
            "case_ref": ref,
            "account_id": clean_acct,
            "authorized_phone": _mask_phone(authorized_phone),
            "status_label": clean_status,
            "safe_summary": clean_sum,
            "next_step": clean_next,
            "last_updated_at": updated,
        }

    def read_local_status_case(self, case_ref: str, *, account_id: str) -> dict | None:
        with self._tx() as db:
            row = db.execute(
                "SELECT * FROM inbound_status_cases WHERE case_ref=? AND account_id=?",
                (case_ref, account_id),
            ).fetchone()
            if row is None:
                return None
            return {
                "case_ref": row["case_ref"],
                "status_label": row["status_label"],
                "safe_summary": row["safe_summary"],
                "next_step": row["next_step"],
                "last_updated_at": row["last_updated_at"],
            }

    def issue_status_grant(
        self,
        *,
        case_ref: str,
        account_id: str,
        authorized_phone: str,
        now_ts: float | None = None,
    ) -> dict:
        ref = case_ref.strip().upper()
        if not CASE_REF_RE.fullmatch(ref):
            raise HTTPException(400, "Use a valid case reference such as LS-2026-DEMO01.")
        clean_acct = account_id.strip()
        if not clean_acct or not IDENT.fullmatch(clean_acct):
            raise HTTPException(400, "A valid account_id is required.")
        if not PHONE_RE.fullmatch(authorized_phone):
            raise HTTPException(400, "authorized_phone must use E.164 format.")
        now = int(time.time() if now_ts is None else now_ts)
        expires = now + self.cfg.auth_grant_ttl_seconds
        grant_id = f"grt_{secrets.token_hex(6)}"
        raw_code = f"AUTH-{secrets.token_urlsafe(18)}"
        code_hash = _hash_secret(raw_code)
        with self._tx() as db:
            db.execute(
                """INSERT INTO inbound_status_grants(
                    grant_id, grant_code_hash, account_id, authorized_phone, case_ref,
                    issued_at, expires_at, revoked
                ) VALUES (?,?,?,?,?,?,?,0)""",
                (grant_id, code_hash, clean_acct, authorized_phone, ref, now, expires),
            )
        return {
            "grant_id": grant_id,
            "case_ref": ref,
            "account_id": clean_acct,
            "authorized_phone": _mask_phone(authorized_phone),
            "auth_grant_code": raw_code,
            "expires_at": expires,
            "single_use": True,
            "note": "One-time offline authorization grant. Never logged or stored in plaintext.",
        }

    def revoke_status_grant(self, grant_id: str) -> dict:
        with self._tx() as db:
            cur = db.execute("UPDATE inbound_status_grants SET revoked=1 WHERE grant_id=?", (grant_id,))
            if cur.rowcount == 0:
                raise HTTPException(404, "Grant not found.")
        return {"grant_id": grant_id, "revoked": True}

    def check_status(
        self,
        *,
        raw_cap: str,
        submission_id: str,
        conversation_id: str,
        call_sid: str | None,
        case_ref: str,
        auth_grant_code: str | None,
        claimed_account_id: str | None,
        now_ts: float | None = None,
    ) -> dict:
        if not raw_cap or len(raw_cap) < 20 or len(raw_cap) > 256:
            raise HTTPException(401, "Missing or invalid voice session capability.")
        now = int(time.time() if now_ts is None else now_ts)
        tok_hash = _hash_secret(raw_cap)
        ref = case_ref.strip().upper()
        grant_digest = _hash_secret(auth_grant_code.strip()) if (auth_grant_code and auth_grant_code.strip()) else None
        payload_hash = _canonical_hash(
            {
                "conversation_id": conversation_id,
                "call_sid": call_sid,
                "case_ref": ref,
                "has_grant": bool(grant_digest),
                "grant_digest": grant_digest,
                "claimed_account_id": claimed_account_id,
            }
        )

        with self._tx() as db:
            sess, code, reason = self._validate_voice_session_in_tx(
                db, tok_hash=tok_hash, conversation_id=conversation_id, call_sid=call_sid, now_ts=now
            )
            if code != 200 or sess is None:
                err = HTTPException(code, f"Session denied: {reason}.")
                err.audit_outcome = reason  # type: ignore[attr-defined]
                raise err
            if not sess.consent_confirmed:
                err = HTTPException(403, _CONSENT_REQUIRED_MESSAGE)
                err.audit_outcome = "consent_required"  # type: ignore[attr-defined]
                raise err

            dup = db.execute(
                """SELECT payload_hash, response_json FROM inbound_tool_submissions
                   WHERE session_token_hash=? AND conversation_id=? AND tool_name='inbound_status' AND submission_id=?""",
                (tok_hash, conversation_id, submission_id),
            ).fetchone()
            if dup is not None:
                if not hmac.compare_digest(str(dup["payload_hash"]), payload_hash):
                    err = HTTPException(409, "submission_id already used in this session with a different payload.")
                    err.audit_outcome = "submission_id_payload_mismatch"  # type: ignore[attr-defined]
                    raise err
                cached = json.loads(dup["response_json"])
                cached["duplicate"] = True
                return cached

            def _deny(audit_reason: str) -> dict:
                generic = {
                    "authorized": False,
                    "duplicate": False,
                    "transport": sess.transport,
                    "submission_id": submission_id,
                    "case_status": None,
                    "message": _GENERIC_DENIED_MESSAGE,
                }
                db.execute(
                    """INSERT INTO inbound_tool_submissions(
                        session_token_hash, conversation_id, tool_name, submission_id, payload_hash, response_json, created_at
                    ) VALUES (?,?,?,?,?,?,?)""",
                    (tok_hash, conversation_id, "inbound_status", submission_id, payload_hash, json.dumps(generic), now),
                )
                db.execute(
                    """INSERT INTO inbound_audit_log(
                        received_at, tool_name, transport, call_sid, conversation_id, outcome, http_status, detail
                    ) VALUES (?,?,?,?,?,?,?,?)""",
                    (now, "inbound_status", sess.transport, sess.call_sid, conversation_id, audit_reason, 200, f"ref={ref} denied generically"),
                )
                return generic

            if not grant_digest:
                return _deny("unauthorized_status_no_grant")

            grant = db.execute(
                "SELECT * FROM inbound_status_grants WHERE grant_code_hash=?",
                (grant_digest,),
            ).fetchone()
            if grant is None:
                return _deny("unauthorized_status_invalid_grant")
            if grant["revoked"]:
                return _deny("grant_revoked")
            if grant["consumed_at"] is not None:
                return _deny("grant_already_used")
            if now > int(grant["expires_at"]):
                return _deny("grant_expired")
            # Enforce identical binding rules across BOTH PSTN and browser voice!
            if sess.caller_phone is not None and grant["authorized_phone"] != sess.caller_phone:
                return _deny("grant_caller_mismatch")
            if sess.transport == "pstn_phone" and grant["authorized_phone"] != sess.caller_phone:
                return _deny("grant_caller_mismatch")
            if sess.account_id is not None and grant["account_id"] != sess.account_id:
                return _deny("grant_account_mismatch")
            if grant["case_ref"] != ref:
                return _deny("grant_case_mismatch")
            if claimed_account_id is not None and claimed_account_id.strip() != grant["account_id"]:
                return _deny("grant_account_mismatch")

            cur = db.execute(
                """UPDATE inbound_status_grants
                   SET consumed_at=?, consumed_by_conversation=?, consumed_by_session_hash=?
                   WHERE grant_id=? AND consumed_at IS NULL AND revoked=0""",
                (now, conversation_id, tok_hash, grant["grant_id"]),
            )
            if cur.rowcount != 1:
                return _deny("grant_already_used")
            account_id = str(grant["account_id"])
            db.execute("UPDATE inbound_calls SET intent=COALESCE(intent, 'status_enquiry') WHERE session_id=?", (sess.session_id,))

        status_data = self.status_adapter.get_citizen_safe_status(ref, account_id=account_id)
        if status_data is None:
            response = {
                "authorized": True,
                "duplicate": False,
                "transport": sess.transport,
                "submission_id": submission_id,
                "case_status": None,
                "message": "Your authorization was accepted, but no status summary is currently available for that grievance.",
            }
            audit_out = "authorized_status_unavailable"
        else:
            response = {
                "authorized": True,
                "duplicate": False,
                "transport": sess.transport,
                "submission_id": submission_id,
                "case_status": status_data,
                "message": "Here is the current citizen-safe status for your authorized grievance.",
            }
            audit_out = "authorized_status_disclosed"

        with self._tx() as db:
            db.execute(
                """INSERT INTO inbound_tool_submissions(
                    session_token_hash, conversation_id, tool_name, submission_id, payload_hash, response_json, created_at
                ) VALUES (?,?,?,?,?,?,?)""",
                (tok_hash, conversation_id, "inbound_status", submission_id, payload_hash, json.dumps(response), now),
            )
            db.execute(
                """INSERT INTO inbound_audit_log(
                    received_at, tool_name, transport, call_sid, conversation_id, outcome, http_status, detail
                ) VALUES (?,?,?,?,?,?,?,?)""",
                (now, "inbound_status", sess.transport, sess.call_sid, conversation_id, audit_out, 200, f"ref={ref}"),
            )
        return response

    # ---- Operator state view (no secrets, hashes, or raw phones!) ----

    def state_payload(self, *, now_ts: float | None = None) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            calls = [
                {
                    "session_id": r["session_id"],
                    "call_sid": r["call_sid"],
                    "conversation_id": r["conversation_id"],
                    "transport": r["transport"],
                    "direction": r["direction"],
                    "caller": _mask_phone(r["caller_phone"]) if r["caller_phone"] else "Browser session",
                    "receiving": _mask_phone(r["receiving_number"]) if r["receiving_number"] else "WebSocket",
                    "identity_scope": r["identity_scope"],
                    "consent_confirmed": bool(r["consent_confirmed"]),
                    "consent_refused": bool(r["consent_refused"]) if "consent_refused" in r.keys() else False,
                    "state": r["state"],
                    "intent": r["intent"],
                    "initiated_at": int(r["initiated_at"]),
                    "duration": r["duration"],
                    "event_kind": r["event_kind"],
                    "summary": r["summary"],
                }
                for r in db.execute(
                    "SELECT * FROM inbound_calls ORDER BY initiated_at DESC LIMIT 25"
                ).fetchall()
            ]
            drafts = [
                {
                    "draft_id": r["draft_id"],
                    "transport": r["transport"],
                    "call_sid": r["call_sid"],
                    "conversation_id": r["conversation_id"],
                    "status": r["status"],
                    "description": r["description"],
                    "category": r["category"],
                    "taluka": r["taluka"],
                    "locality": r["locality"],
                    "landmark": r["landmark"],
                    "urgency": r["urgency"],
                    "missing_details": json.loads(r["missing_details_json"]),
                    "explicitly_confirmed": bool(r["explicitly_confirmed"]),
                    "revision": int(r["revision"]),
                    "updated_at": int(r["updated_at"]),
                }
                for r in db.execute(
                    "SELECT * FROM inbound_drafts ORDER BY updated_at DESC LIMIT 25"
                ).fetchall()
            ]
            cases = [
                {
                    "case_ref": r["case_ref"],
                    "account_id": r["account_id"],
                    "authorized_phone": _mask_phone(r["authorized_phone"]),
                    "status_label": r["status_label"],
                    "safe_summary": r["safe_summary"],
                    "next_step": r["next_step"],
                    "last_updated_at": r["last_updated_at"],
                }
                for r in db.execute(
                    "SELECT * FROM inbound_status_cases ORDER BY case_ref ASC LIMIT 25"
                ).fetchall()
            ]
            grants = [
                {
                    "grant_id": r["grant_id"],
                    "case_ref": r["case_ref"],
                    "account_id": r["account_id"],
                    "authorized_phone": _mask_phone(r["authorized_phone"]),
                    "expires_at": int(r["expires_at"]),
                    "state": (
                        "revoked"
                        if r["revoked"]
                        else "consumed"
                        if r["consumed_at"] is not None
                        else "expired"
                        if now > int(r["expires_at"])
                        else "active"
                    ),
                }
                for r in db.execute(
                    "SELECT * FROM inbound_status_grants ORDER BY issued_at DESC LIMIT 25"
                ).fetchall()
            ]
            audit = [
                {
                    "id": int(r["id"]),
                    "received_at": int(r["received_at"]),
                    "tool_name": r["tool_name"],
                    "transport": r["transport"],
                    "call_sid": r["call_sid"],
                    "conversation_id": r["conversation_id"],
                    "outcome": r["outcome"],
                    "http_status": int(r["http_status"]),
                    "detail": r["detail"],
                }
                for r in db.execute(
                    "SELECT * FROM inbound_audit_log ORDER BY id DESC LIMIT 30"
                ).fetchall()
            ]
        return {
            "readiness": self._readiness_meta(),
            "allowed_talukas": list(NANDED_TALUKAS),
            "calls": calls,
            "drafts": drafts,
            "status_cases": cases,
            "status_grants": grants,
            "audit": audit,
        }


def register_inbound_routes(
    console: FastAPI,
    receiver: FastAPI,
    service: InboundService,
    *,
    api_key: str,
    tool_secret: str | None,
    httpx_transport,
    create_objective_browser_session: Callable[..., dict],
    end_objective_browser_session: Callable[..., dict],
    read_json_bounded: Callable[..., object],
    clock: Callable[[], float],
) -> None:
    """Mount unified Stage 4 PSTN + browser voice routes on existing console (8765) and receiver (8766)."""

    def _require_tool_key(request: Request, *, tool_name: str) -> None:
        if not tool_secret:
            service.log_audit(tool_name=tool_name, outcome="tool_secret_unconfigured", http_status=503, now_ts=clock())
            raise HTTPException(503, "Voice tool endpoint is not configured.")
        provided = (request.headers.get("x-voice-tool-key") or "").strip()
        if not provided or not hmac.compare_digest(provided.encode(), tool_secret.encode()):
            service.log_audit(tool_name=tool_name, outcome="unauthorized_tool_key", http_status=401, now_ts=clock())
            raise HTTPException(401, "Unauthorized tool request.")

    def _require_init_secret(request: Request) -> None:
        secret = service.cfg.initiation_secret
        if not secret:
            service.log_audit(tool_name="twilio_initiation", outcome="initiation_secret_unconfigured", http_status=503, transport="pstn_phone", now_ts=clock())
            raise HTTPException(503, "Inbound initiation webhook secret is not configured.")
        provided = (request.headers.get("x-voice-inbound-secret") or "").strip()
        if not provided or not hmac.compare_digest(provided.encode(), secret.encode()):
            service.log_audit(tool_name="twilio_initiation", outcome="unauthorized_initiation_secret", http_status=401, transport="pstn_phone", now_ts=clock())
            raise HTTPException(401, "Unauthorized initiation webhook.")

    def _parse_conv_and_optional_sid(payload: dict, *, tool_name: str) -> tuple[str, str | None]:
        raw_cid = payload.get("conversation_id")
        cid = raw_cid.strip() if isinstance(raw_cid, str) else ""
        if not cid or not IDENT.fullmatch(cid):
            service.log_audit(tool_name=tool_name, outcome="missing_or_invalid_conversation_id", http_status=400, now_ts=clock())
            raise HTTPException(400, "A valid conversation_id is required.")
        raw_sid = payload.get("call_sid")
        sid: str | None = None
        if raw_sid is not None and raw_sid != "":
            if not isinstance(raw_sid, str) or not TWILIO_SID_RE.fullmatch(raw_sid.strip()):
                service.log_audit(tool_name=tool_name, outcome="invalid_call_sid", http_status=400, conversation_id=cid, now_ts=clock())
                raise HTTPException(400, "Invalid Twilio call_sid format.")
            sid = raw_sid.strip()
        return cid, sid

    def _sanitize_text(raw: object, *, label: str, limit: int, cid: str, sid: str | None, tool_name: str) -> str | None:
        if raw is None:
            return None
        if not isinstance(raw, str):
            raise HTTPException(400, f"{label} must be text.")
        trimmed = raw.strip()[:limit]
        if not trimmed:
            return None
        if _has_injection_cues(trimmed):
            service.log_audit(tool_name=tool_name, outcome="prompt_injection_blocked", http_status=400, call_sid=sid, conversation_id=cid, detail=f"Blocked unsafe text in {label}.", now_ts=clock())
            raise HTTPException(400, "Submission blocked by prompt-injection safety check.")
        return _redact_pii(trimmed, limit=limit)

    # ---- Receiver port 8766 (only tunnelled surface) ----

    @receiver.post("/voice/webhooks/twilio-initiation")
    async def twilio_initiation(request: Request):
        _require_init_secret(request)
        if not service.cfg.enabled:
            service.log_audit(tool_name="twilio_initiation", outcome="inbound_disabled", http_status=403, transport="pstn_phone", now_ts=clock())
            raise HTTPException(403, "Inbound calling is disabled.")
        payload = await read_json_bounded(request, max_bytes=MAX_INIT_BODY_BYTES)  # type: ignore[misc]
        unknown = set(payload.keys()) - _INIT_ALLOWED_KEYS
        if unknown:
            service.log_audit(tool_name="twilio_initiation", outcome="unexpected_parameters", http_status=400, transport="pstn_phone", detail=f"keys={sorted(unknown)}", now_ts=clock())
            raise HTTPException(400, "Unexpected parameters in initiation webhook.")
        caller_id = str(payload.get("caller_id") or "").strip()
        agent_id = str(payload.get("agent_id") or "").strip()
        called_number = str(payload.get("called_number") or "").strip()
        call_sid = str(payload.get("call_sid") or "").strip()
        conversation_id = str(payload.get("conversation_id") or "").strip()
        if (
            not PHONE_RE.fullmatch(caller_id)
            or not PHONE_RE.fullmatch(called_number)
            or not IDENT.fullmatch(agent_id)
            or not TWILIO_SID_RE.fullmatch(call_sid)
            or not IDENT.fullmatch(conversation_id)
        ):
            service.log_audit(tool_name="twilio_initiation", outcome="invalid_initiation_fields", http_status=400, transport="pstn_phone", now_ts=clock())
            raise HTTPException(400, "Invalid initiation webhook payload fields.")
        try:
            return service.handle_initiation(
                caller_id=caller_id,
                agent_id=agent_id,
                called_number=called_number,
                call_sid=call_sid,
                conversation_id=conversation_id,
                now_ts=clock(),
            )
        except HTTPException as exc:
            service.log_audit(
                tool_name="twilio_initiation",
                outcome=getattr(exc, "audit_outcome", "initiation_rejected"),
                http_status=exc.status_code,
                transport="pstn_phone",
                call_sid=call_sid,
                conversation_id=conversation_id,
                detail=str(exc.detail),
                now_ts=clock(),
            )
            raise

    @receiver.post("/voice/tools/inbound/consent")
    async def inbound_consent(request: Request):
        _require_tool_key(request, tool_name="inbound_consent")
        payload = await read_json_bounded(request, max_bytes=MAX_TOOL_BODY_BYTES)  # type: ignore[misc]
        unknown = set(payload.keys()) - _CONSENT_ALLOWED_KEYS
        if unknown:
            raise HTTPException(400, "Unexpected parameters in inbound consent request.")
        cid, sid = _parse_conv_and_optional_sid(payload, tool_name="inbound_consent")
        granted = payload.get("consent_granted")
        if not isinstance(granted, bool):
            raise HTTPException(400, "consent_granted must be a strict boolean.")
        scope = str(payload.get("consent_scope") or "grievance_processing").strip()[:80]
        if not IDENT.fullmatch(scope):
            raise HTTPException(400, "Invalid consent_scope.")
        stmt = _sanitize_text(payload.get("statement"), label="statement", limit=240, cid=cid, sid=sid, tool_name="inbound_consent")
        raw_cap = (request.headers.get("x-voice-session-cap") or "").strip()
        try:
            res = service.record_consent(
                raw_cap=raw_cap,
                conversation_id=cid,
                call_sid=sid,
                consent_granted=granted,
                consent_scope=scope,
                statement=stmt,
                now_ts=clock(),
            )
        except HTTPException as exc:
            service.log_audit(tool_name="inbound_consent", outcome=getattr(exc, "audit_outcome", "consent_rejected"), http_status=exc.status_code, call_sid=sid, conversation_id=cid, now_ts=clock())
            raise
        service.log_audit(
            tool_name="inbound_consent",
            outcome="consent_granted" if granted else "consent_refused",
            http_status=200,
            transport=res["transport"],
            call_sid=sid,
            conversation_id=cid,
            now_ts=clock(),
        )
        return res

    @receiver.post("/voice/tools/inbound/intent")
    async def inbound_intent(request: Request):
        _require_tool_key(request, tool_name="inbound_intent")
        payload = await read_json_bounded(request, max_bytes=MAX_TOOL_BODY_BYTES)  # type: ignore[misc]
        unknown = set(payload.keys()) - _INTENT_ALLOWED_KEYS
        if unknown:
            raise HTTPException(400, "Unexpected parameters in inbound intent request.")
        cid, sid = _parse_conv_and_optional_sid(payload, tool_name="inbound_intent")
        intent = str(payload.get("intent") or "").strip().lower()
        if intent not in ALLOWED_INBOUND_INTENTS:
            raise HTTPException(400, "intent must be one of: new_grievance, status_enquiry, unclear, refused.")
        notes = _sanitize_text(payload.get("notes"), label="notes", limit=240, cid=cid, sid=sid, tool_name="inbound_intent")
        raw_cap = (request.headers.get("x-voice-session-cap") or "").strip()
        try:
            res = service.record_intent(raw_cap=raw_cap, conversation_id=cid, call_sid=sid, intent=intent, notes=notes, now_ts=clock())
        except HTTPException as exc:
            service.log_audit(tool_name="inbound_intent", outcome=getattr(exc, "audit_outcome", "intent_rejected"), http_status=exc.status_code, call_sid=sid, conversation_id=cid, now_ts=clock())
            raise
        service.log_audit(tool_name="inbound_intent", outcome=f"intent_{intent}", http_status=200, transport=res["transport"], call_sid=sid, conversation_id=cid, now_ts=clock())
        return res

    @receiver.post("/voice/tools/inbound/draft")
    async def inbound_draft(request: Request):
        _require_tool_key(request, tool_name="inbound_draft")
        payload = await read_json_bounded(request, max_bytes=MAX_TOOL_BODY_BYTES)  # type: ignore[misc]
        unknown = set(payload.keys()) - _DRAFT_ALLOWED_KEYS
        if unknown:
            raise HTTPException(400, "Unexpected parameters in inbound draft request.")
        raw_sub = payload.get("submission_id")
        sub_id = raw_sub.strip() if isinstance(raw_sub, str) else ""
        if not sub_id or not IDENT.fullmatch(sub_id):
            raise HTTPException(400, "A valid submission_id is required.")
        cid, sid = _parse_conv_and_optional_sid(payload, tool_name="inbound_draft")
        raw_draft_id = payload.get("draft_id")
        draft_id = None
        if raw_draft_id is not None and raw_draft_id != "":
            if not isinstance(raw_draft_id, str) or not IDENT.fullmatch(raw_draft_id.strip()):
                raise HTTPException(400, "Invalid draft_id.")
            draft_id = raw_draft_id.strip()
        action = str(payload.get("action") or "save_draft").strip().lower()
        if action not in ALLOWED_DRAFT_ACTIONS:
            raise HTTPException(400, "action must be save_draft, confirm_pending_review, or abandon.")
        urgency = str(payload.get("urgency") or "unknown").strip().lower()
        if urgency not in ALLOWED_URGENCY:
            raise HTTPException(400, "urgency must be low, medium, high, or unknown.")
        raw_missing = payload.get("missing_details")
        missing_details: list[str] = []
        if raw_missing is not None:
            if not isinstance(raw_missing, list):
                raise HTTPException(400, "missing_details must be a list of strings.")
            for m in raw_missing[:10]:
                cm = _redact_pii(str(m), limit=80)
                if cm and not _has_injection_cues(cm) and cm not in missing_details:
                    missing_details.append(cm)
            missing_details.sort()
        desc = _sanitize_text(payload.get("description"), label="description", limit=500, cid=cid, sid=sid, tool_name="inbound_draft")
        cat = _sanitize_text(payload.get("category"), label="category", limit=80, cid=cid, sid=sid, tool_name="inbound_draft")
        taluka_raw = _sanitize_text(payload.get("taluka"), label="taluka", limit=80, cid=cid, sid=sid, tool_name="inbound_draft")
        loc = _sanitize_text(payload.get("locality"), label="locality", limit=160, cid=cid, sid=sid, tool_name="inbound_draft")
        land = _sanitize_text(payload.get("landmark"), label="landmark", limit=160, cid=cid, sid=sid, tool_name="inbound_draft")
        notes = _sanitize_text(payload.get("notes"), label="notes", limit=240, cid=cid, sid=sid, tool_name="inbound_draft")
        raw_cap = (request.headers.get("x-voice-session-cap") or "").strip()
        try:
            res = service.save_draft(
                raw_cap=raw_cap,
                submission_id=sub_id,
                draft_id=draft_id,
                conversation_id=cid,
                call_sid=sid,
                action=action,
                description=desc,
                category=cat,
                taluka_raw=taluka_raw,
                locality=loc,
                landmark=land,
                urgency=urgency,
                missing_details=missing_details,
                explicitly_confirmed=payload.get("explicitly_confirmed") is True,
                notes=notes,
                now_ts=clock(),
            )
        except HTTPException as exc:
            service.log_audit(tool_name="inbound_draft", outcome=getattr(exc, "audit_outcome", "draft_rejected"), http_status=exc.status_code, call_sid=sid, conversation_id=cid, detail=str(exc.detail), now_ts=clock())
            raise
        service.log_audit(
            tool_name="inbound_draft",
            outcome="duplicate_ignored" if res["duplicate"] else f"draft_{res['status']}",
            http_status=200,
            transport=res["transport"],
            call_sid=sid,
            conversation_id=cid,
            detail=f"draft={res['draft_id']} rev={res['revision']} taluka={res.get('taluka') or 'missing'}",
            now_ts=clock(),
        )
        return res

    @receiver.post("/voice/tools/inbound/status")
    async def inbound_status(request: Request):
        _require_tool_key(request, tool_name="inbound_status")
        payload = await read_json_bounded(request, max_bytes=MAX_TOOL_BODY_BYTES)  # type: ignore[misc]
        unknown = set(payload.keys()) - _STATUS_ALLOWED_KEYS
        if unknown:
            raise HTTPException(400, "Unexpected parameters in inbound status request.")
        raw_sub = payload.get("submission_id")
        sub_id = raw_sub.strip() if isinstance(raw_sub, str) else ""
        if not sub_id or not IDENT.fullmatch(sub_id):
            raise HTTPException(400, "A valid submission_id is required.")
        cid, sid = _parse_conv_and_optional_sid(payload, tool_name="inbound_status")
        raw_ref = payload.get("case_ref")
        ref = str(raw_ref).strip().upper() if isinstance(raw_ref, str) else ""
        if not ref or not CASE_REF_RE.fullmatch(ref):
            service.log_audit(tool_name="inbound_status", outcome="invalid_case_ref", http_status=400, call_sid=sid, conversation_id=cid, now_ts=clock())
            raise HTTPException(400, "A valid case_ref is required.")
        raw_grant = payload.get("auth_grant_code")
        grant_code = raw_grant if isinstance(raw_grant, str) else None
        raw_acct = payload.get("claimed_account_id")
        claimed_acct = raw_acct if isinstance(raw_acct, str) else None
        raw_cap = (request.headers.get("x-voice-session-cap") or "").strip()
        try:
            return service.check_status(
                raw_cap=raw_cap,
                submission_id=sub_id,
                conversation_id=cid,
                call_sid=sid,
                case_ref=ref,
                auth_grant_code=grant_code,
                claimed_account_id=claimed_acct,
                now_ts=clock(),
            )
        except HTTPException as exc:
            service.log_audit(tool_name="inbound_status", outcome=getattr(exc, "audit_outcome", "status_rejected"), http_status=exc.status_code, call_sid=sid, conversation_id=cid, now_ts=clock())
            raise

    # ---- Private console port 8765 (never tunnelled) ----

    @console.get("/voice/inbound/state")
    def inbound_state():
        return service.state_payload(now_ts=clock())

    @console.post("/voice/inbound/status-cases")
    async def seed_status_case(request: Request):
        payload = await read_json_bounded(request, max_bytes=MAX_TOOL_BODY_BYTES)  # type: ignore[misc]
        service.seed_local_status_case(
            case_ref=str(payload.get("case_ref") or ""),
            account_id=str(payload.get("account_id") or ""),
            authorized_phone=str(payload.get("authorized_phone") or ""),
            status_label=str(payload.get("status_label") or ""),
            safe_summary=str(payload.get("safe_summary") or ""),
            next_step=str(payload.get("next_step") or "") or None,
        )
        return service.state_payload(now_ts=clock())

    @console.post("/voice/inbound/status-grants")
    async def create_status_grant(request: Request):
        payload = await read_json_bounded(request, max_bytes=MAX_TOOL_BODY_BYTES)  # type: ignore[misc]
        grant = service.issue_status_grant(
            case_ref=str(payload.get("case_ref") or ""),
            account_id=str(payload.get("account_id") or ""),
            authorized_phone=str(payload.get("authorized_phone") or ""),
            now_ts=clock(),
        )
        return {**grant, "state": service.state_payload(now_ts=clock())}

    @console.post("/voice/inbound/status-grants/{grant_id}/revoke")
    def revoke_grant(grant_id: str):
        service.revoke_status_grant(grant_id)
        return service.state_payload(now_ts=clock())

    @console.post("/voice/browser/sessions")
    async def create_browser_session(request: Request):
        """Mint a short-lived server-authorized browser voice session (never exposes API keys)."""
        payload = await read_json_bounded(request, max_bytes=MAX_TOOL_BODY_BYTES)  # type: ignore[misc]
        mode = str(payload.get("mode") or "inbound_intake").strip().lower()
        consent_ok = payload.get("consent_confirmed") is True
        if mode == "inbound_intake":
            return service.create_browser_intake_session(
                api_key=api_key,
                consent_confirmed=consent_ok,
                authorized_phone=str(payload.get("authorized_phone") or "") or None,
                account_id=str(payload.get("account_id") or "") or None,
                httpx_transport=httpx_transport,
                now_ts=clock(),
            )
        if mode in ("clarification", "resolution_verification"):
            if not service.cfg.browser_enabled:
                raise HTTPException(403, "Browser voice is disabled.")
            if not consent_ok:
                raise HTTPException(400, "Explicit consent is required before starting a browser voice session.")
            oid = str(payload.get("objective_id") or "").strip()
            if not oid:
                raise HTTPException(400, "objective_id is required for clarification or verification browser sessions.")
            return create_objective_browser_session(
                objective_id=oid,
                expected_type=mode,
                now_ts=clock(),
            )
        raise HTTPException(400, "mode must be inbound_intake, clarification, or resolution_verification.")

    @console.post("/voice/browser/sessions/{session_id}/end")
    def end_browser_session(session_id: str):
        """Revoke a browser voice capability on exit without fabricating a signed provider callback."""
        if not IDENT.fullmatch(session_id):
            raise HTTPException(400, "Invalid browser session ID.")
        res_inb = service.end_browser_session(session_id, now_ts=clock())
        if res_inb["revoked"]:
            return res_inb
        return end_objective_browser_session(session_id, now_ts=clock())

    @console.post("/voice/browser/sessions/{session_id}/bind")
    async def bind_browser_session(session_id: str, request: Request):
        """Bind ElevenLabs conversation_id on SDK connect so callbacks correlate even with zero tool calls."""
        if not IDENT.fullmatch(session_id):
            raise HTTPException(400, "Invalid browser session ID.")
        payload = await read_json_bounded(request, max_bytes=4096)  # type: ignore[misc]
        cid = str(payload.get("conversation_id") or "").strip()
        if not cid or not IDENT.fullmatch(cid):
            raise HTTPException(400, "A valid conversation_id is required.")
        return service.bind_browser_conversation(session_id=session_id, conversation_id=cid, now_ts=clock())
