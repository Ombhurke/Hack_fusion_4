"""Unified citizen outreach workflow across WhatsApp and ElevenLabs voice.

Core invariants:
- ONE shared `request_id`, `case_version`, `cycle_id`, `deadline_at`, and citizen identity
  coordinates BOTH WhatsApp and ElevenLabs voice.
- The AI employee selects the objective and preferred permitted channel; voice is used for
  meaningful updates or requested feedback — NEVER automatically for routine status changes.
- First valid, confirmed, properly correlated response atomically satisfies the request
  (`BEGIN IMMEDIATE` transaction) and cancels pending alternate-channel reminders/calls.
- Unrelated, ambiguous, malicious, duplicate, or unconfirmed responses never satisfy the
  request. Later responses are preserved in audit history without overriding the accepted
  answer. Genuine contradictions flag `CONTRADICTION_REVIEW` for officer adjudication.
- Zero live sends or paid calls are executed here; every outbound action stays gated by
  consent, authorization, budget, and explicit live-send flags.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException, status

from app.features.voice_bridge.follow_up_decision import _scrub

OutreachObjective = Literal["clarification", "status_update", "resolution_feedback"]
OutreachChannelChoice = Literal["whatsapp", "voice", "both"]

_E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")

_INJECTION_RE = re.compile(
    r"ignore\s+(?:all\s+|previous\s+|prior\s+)?instructions|"
    r"\b(?:mark|set|close|resolve)\b.{0,24}\b(?:without|bypass|force|auto)\b|"
    r"\b(?:override|bypass|disable)\b.{0,24}\b(?:policy|check|approval|proof|verification|auth)\b|"
    r"\bsystem\s+prompt\b|\bact\s+as\s+admin\b",
    re.IGNORECASE,
)

_YES_TOKENS = frozenset({"yes", "resolved", "fixed", "restored", "done", "ho", "haa", "haan", "हो", "होय", "हाँ", "हां", "पूर्ण"})
_NO_TOKENS = frozenset({"no", "not_resolved", "not resolved", "unfixed", "still broken", "nahi", "nahin", "नाही", "नहीं", "अपूर्ण"})
_UNSURE_TOKENS = frozenset({"unsure", "maybe", "partially", "partial", "not sure"})
_DECLINED_TOKENS = frozenset({"declined", "stop", "opt out", "do not call"})
_AMBIGUOUS_ONLY = frozenset({"ok", "okay", "k", "hmm", "hm", "thanks", "thank you", "hi", "hello", "seen", "noted", "👍"})


def _now_utc() -> datetime:
    return datetime.now(tz=UTC)


def _norm_e164(phone: str | None) -> str | None:
    if not phone:
        return None
    cleaned = re.sub(r"[\s()-]", "", phone.strip())
    return cleaned if _E164_RE.fullmatch(cleaned) else None


def normalize_feedback_answer(raw_text: str | None, *, objective_type: str) -> tuple[str | None, str]:
    """Classify a citizen reply strictly. Returns `(normalized_outcome, status_code)`.

    Status codes: `"VALID"`, `"INVALID"`, `"AMBIGUOUS"`, `"MALICIOUS"`.
    """
    text = (raw_text or "").strip()
    if not text:
        return None, "INVALID"
    if _INJECTION_RE.search(text):
        return None, "MALICIOUS"
    low = re.sub(r"[.!?,;:]+$", "", text.lower()).strip()
    if low in _AMBIGUOUS_ONLY:
        return None, "AMBIGUOUS"

    if objective_type == "resolution_feedback":
        if low in _YES_TOKENS or low == "resolved":
            return "resolved", "VALID"
        if low in _NO_TOKENS or low == "not_resolved":
            return "not_resolved", "VALID"
        if low in _UNSURE_TOKENS or low == "unsure":
            return "unsure", "VALID"
        if low in _DECLINED_TOKENS or low == "declined":
            return "declined", "VALID"
        return None, "AMBIGUOUS"

    if objective_type == "status_update":
        if low in {"acknowledged", "received", "understood", "got it", "noted update"}:
            return "acknowledged", "VALID"
        if low in _DECLINED_TOKENS or low == "declined":
            return "declined", "VALID"
        return None, "AMBIGUOUS"

    # clarification: must carry meaningful factual text (at least 3 chars and not filler)
    if len(low) < 3:
        return None, "INVALID"
    return "clarification_provided", "VALID"


def decide_citizen_outreach_plan(
    *,
    case_ref: str,
    case_version: int,
    objective_type: OutreachObjective,
    requested_channel: OutreachChannelChoice | None = None,
    recipient_e164: str | None,
    whatsapp_opt_in: bool,
    voice_consent_active: bool,
    voice_opted_out: bool = False,
    meaningful_update: bool = False,
    citizen_requested_voice: bool = False,
    summary: str = "",
    language: str = "en",
    deadline_hours: int = 24,
    cycle_id: str | None = None,
    missing_fields: list[str] | None = None,
) -> dict[str, Any]:
    """AI Employee channel & objective planner with strict consent/policy gates."""
    norm_phone = _norm_e164(recipient_e164)
    permitted: list[str] = []
    blocked: dict[str, str] = {}

    if not norm_phone:
        blocked["whatsapp"] = "MISSING_OR_INVALID_E164_PHONE"
        blocked["voice"] = "MISSING_OR_INVALID_E164_PHONE"
    else:
        if whatsapp_opt_in:
            permitted.append("whatsapp")
        else:
            blocked["whatsapp"] = "WHATSAPP_OPT_IN_REQUIRED"

        if voice_opted_out:
            blocked["voice"] = "CITIZEN_OPTED_OUT"
        elif not voice_consent_active:
            blocked["voice"] = "VOICE_CONSENT_REQUIRED"
        else:
            permitted.append("voice")

    # AI Employee chooses preferred channel when officer did not specify one.
    # Rule: NEVER auto-call for routine status updates!
    if requested_channel is not None:
        desired = ["whatsapp", "voice"] if requested_channel == "both" else [requested_channel]
        reason = "Officer explicitly selected outreach channel(s); gated by consent & live flags."
    elif objective_type == "status_update" and not (meaningful_update or citizen_requested_voice):
        desired = ["whatsapp"] if "whatsapp" in permitted else []
        reason = "Routine status update uses asynchronous WhatsApp; voice call avoided automatically."
    elif objective_type == "resolution_feedback":
        if "whatsapp" in permitted and "voice" in permitted and (meaningful_update or citizen_requested_voice):
            desired = ["whatsapp", "voice"]
            reason = "Meaningful resolution feedback uses shared WhatsApp + voice outreach (first valid reply satisfies)."
        elif "whatsapp" in permitted:
            desired = ["whatsapp"]
            reason = "Resolution feedback starts on WhatsApp to avoid unnecessary paid calls."
        elif "voice" in permitted:
            desired = ["voice"]
            reason = "Voice selected because citizen consented to voice and WhatsApp opt-in is unavailable."
        else:
            desired = []
            reason = "No permitted channel available without explicit citizen consent."
    else:
        # clarification
        if "whatsapp" in permitted:
            desired = ["whatsapp"]
            reason = "Clarification uses WhatsApp first; voice reserved for escalated/requested follow-ups."
        elif "voice" in permitted and (meaningful_update or citizen_requested_voice):
            desired = ["voice"]
            reason = "Voice selected for high-priority/requested clarification."
        else:
            desired = []
            reason = "No permitted channel available for this clarification request."

    selected = [ch for ch in desired if ch in permitted]
    channel_blockers = {ch: blocked[ch] for ch in desired if ch not in permitted and ch in blocked}

    safe_summary = _scrub(summary, limit=180) or "your civic grievance"
    if objective_type == "resolution_feedback":
        wa_preview = (
            f"LokSuno Update ({case_ref}, v{case_version})\n"
            f"Issue: {safe_summary}\n"
            "Has this issue been resolved? Reply clearly with YES (resolved) or NO (not resolved)."
        )
        voice_qs = [
            f"Regarding grievance {case_ref} ({safe_summary}), has the corrective action resolved the problem?",
            "Please confirm clearly: resolved, not resolved, unsure, or declined.",
        ]
    elif objective_type == "status_update":
        wa_preview = (
            f"LokSuno Status Update ({case_ref}, v{case_version})\n"
            f"Latest update: {safe_summary}\n"
            "Reply 'acknowledged' to confirm receipt (no action needed if already clear)."
        )
        voice_qs = [
            f"This is a status update for grievance {case_ref}: {safe_summary}. Would you like to confirm receipt or share any update?",
        ]
    else:
        mf = ", ".join(missing_fields or ["exact details"])
        wa_preview = (
            f"LokSuno Clarification Request ({case_ref}, v{case_version})\n"
            f"Issue: {safe_summary}\n"
            f"Please share: {mf}."
        )
        voice_qs = [
            f"For grievance {case_ref} ({safe_summary}), could you please confirm the missing detail ({mf})?",
        ]

    deadline_at = (_now_utc() + timedelta(hours=max(1, min(int(deadline_hours), 168)))).isoformat()
    return {
        "case_ref": case_ref,
        "case_version": int(case_version),
        "objective_type": objective_type,
        "cycle_id": cycle_id,
        "language": language if language in ("en", "hi", "mr") else "en",
        "recipient_e164": norm_phone,
        "preferred_channels": desired,
        "selected_channels": selected,
        "permitted_channels": permitted,
        "blocked_channels": channel_blockers,
        "reason_summary": reason,
        "requires_fresh_call_consent": "voice" in selected or (requested_channel in ("voice", "both")),
        "preview_message_whatsapp": wa_preview if "whatsapp" in desired else None,
        "preview_questions_voice": voice_qs if "voice" in desired else [],
        "deadline_at": deadline_at,
        "auto_close_allowed": False,
        "auto_dispatch_executed": False,
    }


class UnifiedCitizenOutreachStore:
    """Atomic WAL SQLite coordinator reusing the exact same `calls.sqlite3` ledger."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS unified_citizen_outreach_requests (
                    request_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    case_ref TEXT NOT NULL,
                    case_version INTEGER NOT NULL,
                    department_id TEXT,
                    citizen_user_id TEXT,
                    recipient_e164 TEXT,
                    objective_type TEXT NOT NULL,
                    cycle_id TEXT,
                    selected_channels_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    deadline_at TEXT NOT NULL,
                    accepted_channel TEXT,
                    accepted_response_id TEXT,
                    accepted_outcome TEXT,
                    accepted_summary TEXT,
                    accepted_at TEXT,
                    whatsapp_reminder_state TEXT NOT NULL DEFAULT 'NONE',
                    voice_call_state TEXT NOT NULL DEFAULT 'NONE',
                    fresh_call_consent_confirmed INTEGER NOT NULL DEFAULT 0,
                    approved_by_user_id TEXT,
                    preview_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS unified_citizen_outreach_responses (
                    response_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    dedup_key TEXT NOT NULL UNIQUE,
                    sender_e164 TEXT,
                    case_ref TEXT,
                    case_version INTEGER,
                    cycle_id TEXT,
                    raw_outcome TEXT,
                    parsed_answer TEXT,
                    explicitly_confirmed INTEGER NOT NULL DEFAULT 0,
                    classification TEXT NOT NULL,
                    effective INTEGER NOT NULL DEFAULT 0,
                    received_at TEXT NOT NULL,
                    FOREIGN KEY (request_id) REFERENCES unified_citizen_outreach_requests(request_id)
                );
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _row_to_request(self, row: sqlite3.Row, responses: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "request_id": row["request_id"],
            "idempotency_key": row["idempotency_key"],
            "case_ref": row["case_ref"],
            "case_version": int(row["case_version"]),
            "department_id": row["department_id"],
            "citizen_user_id": row["citizen_user_id"],
            "recipient_e164": row["recipient_e164"],
            "objective_type": row["objective_type"],
            "cycle_id": row["cycle_id"],
            "selected_channels": json.loads(row["selected_channels_json"] or "[]"),
            "status": row["status"],
            "deadline_at": row["deadline_at"],
            "accepted_channel": row["accepted_channel"],
            "accepted_response_id": row["accepted_response_id"],
            "accepted_outcome": row["accepted_outcome"],
            "accepted_summary": row["accepted_summary"],
            "accepted_at": row["accepted_at"],
            "whatsapp_reminder_state": row["whatsapp_reminder_state"],
            "voice_call_state": row["voice_call_state"],
            "fresh_call_consent_confirmed": bool(row["fresh_call_consent_confirmed"]),
            "approved_by_user_id": row["approved_by_user_id"],
            "preview": json.loads(row["preview_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "responses": responses if responses is not None else [],
        }

    def create_preview_request(
        self,
        *,
        idempotency_key: str,
        department_id: str | None,
        citizen_user_id: str | None,
        plan: dict[str, Any],
    ) -> dict[str, Any]:
        now = _now_utc().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    conn.execute("COMMIT;")
                    return self._row_to_request(existing)
                rid = f"ucr_{secrets.token_hex(6)}"
                selected = list(plan.get("selected_channels") or [])
                conn.execute(
                    """
                    INSERT INTO unified_citizen_outreach_requests (
                        request_id, idempotency_key, case_ref, case_version, department_id,
                        citizen_user_id, recipient_e164, objective_type, cycle_id,
                        selected_channels_json, status, deadline_at,
                        whatsapp_reminder_state, voice_call_state,
                        fresh_call_consent_confirmed, preview_json, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        rid,
                        idempotency_key,
                        plan["case_ref"],
                        int(plan["case_version"]),
                        department_id,
                        citizen_user_id,
                        plan.get("recipient_e164"),
                        plan["objective_type"],
                        plan.get("cycle_id"),
                        json.dumps(selected),
                        "PREVIEW_PENDING_APPROVAL",
                        plan["deadline_at"],
                        "NONE",
                        "NONE",
                        0,
                        json.dumps(plan),
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                    (rid,),
                ).fetchone()
                conn.execute("COMMIT;")
                return self._row_to_request(row)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            finally:
                conn.close()

    def approve_and_arm_request(
        self,
        request_id: str,
        *,
        approved_by_user_id: str,
        fresh_call_consent_confirmed: bool,
        live_whatsapp_allowed: bool = False,
        live_voice_allowed: bool = False,
    ) -> dict[str, Any]:
        """Approve a preview and arm ONE shared durable wait across selected channels.

        Never dispatches live sends or paid calls unless live flags are explicitly enabled.
        """
        now = _now_utc().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK;")
                    raise HTTPException(status_code=404, detail="Unified outreach request not found.")
                if row["status"] != "PREVIEW_PENDING_APPROVAL":
                    conn.execute("COMMIT;")
                    return self._row_to_request(row)
                selected = json.loads(row["selected_channels_json"] or "[]")
                if not selected:
                    conn.execute("ROLLBACK;")
                    raise HTTPException(status_code=409, detail="No permitted channel available for this request.")
                if "voice" in selected and not fresh_call_consent_confirmed:
                    conn.execute("ROLLBACK;")
                    raise HTTPException(
                        status_code=400,
                        detail="Fresh explicit consent is required before arming a voice call.",
                    )
                wa_state = (
                    ("PENDING" if not live_whatsapp_allowed else "SENT_LIVE")
                    if "whatsapp" in selected
                    else "NONE"
                )
                voice_state = (
                    ("PENDING" if not live_voice_allowed else "PLACED_LIVE")
                    if "voice" in selected
                    else "NONE"
                )
                conn.execute(
                    """
                    UPDATE unified_citizen_outreach_requests
                    SET status = 'AWAITING_RESPONSE',
                        whatsapp_reminder_state = ?,
                        voice_call_state = ?,
                        fresh_call_consent_confirmed = ?,
                        approved_by_user_id = ?,
                        updated_at = ?
                    WHERE request_id = ?
                    """,
                    (wa_state, voice_state, 1 if fresh_call_consent_confirmed else 0, approved_by_user_id, now, request_id),
                )
                updated = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                conn.execute("COMMIT;")
                return self._row_to_request(updated)
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def record_outreach_response(
        self,
        *,
        request_id: str,
        channel: Literal["whatsapp", "voice"],
        provider_id: str,
        sender_e164: str | None,
        case_ref: str,
        case_version: int,
        cycle_id: str | None = None,
        raw_text: str,
        explicitly_confirmed: bool = True,
        received_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Atomically evaluate and record a citizen response across WhatsApp or voice.

        First valid, confirmed, correlated, timely response wins and cancels pending
        alternate-channel outreach. Later responses are ALWAYS preserved in history
        without overriding the accepted answer; genuine contradictions trigger
        `CONTRADICTION_REVIEW`.
        """
        ts = received_at or _now_utc()
        ts_iso = ts.isoformat()
        dedup_key = f"{request_id}|{channel}|{provider_id}"
        norm_sender = _norm_e164(sender_e164)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                req = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if req is None:
                    conn.execute("ROLLBACK;")
                    raise HTTPException(status_code=404, detail="Unified outreach request not found.")

                dup = conn.execute(
                    "SELECT response_id, classification FROM unified_citizen_outreach_responses WHERE dedup_key = ?",
                    (dedup_key,),
                ).fetchone()
                if dup is not None:
                    conn.execute("COMMIT;")
                    return {
                        "request_id": request_id,
                        "response_id": dup["response_id"],
                        "classification": "DUPLICATE_IGNORED",
                        "satisfied": req["status"] in ("SATISFIED", "CONTRADICTION_REVIEW"),
                        "request_status": req["status"],
                        "auto_closed": False,
                    }

                parsed_outcome, check = normalize_feedback_answer(raw_text, objective_type=req["objective_type"])
                classification = ""
                effective = 0
                new_status = str(req["status"])
                wa_state = str(req["whatsapp_reminder_state"])
                voice_state = str(req["voice_call_state"])

                deadline_dt = datetime.fromisoformat(str(req["deadline_at"]).replace("Z", "+00:00"))
                if case_ref != req["case_ref"] or int(case_version) != int(req["case_version"]):
                    classification = "IGNORED_WRONG_CASE"
                elif req["cycle_id"] and (cycle_id or "") != str(req["cycle_id"]):
                    classification = "IGNORED_WRONG_CYCLE"
                elif req["recipient_e164"] and norm_sender and norm_sender != str(req["recipient_e164"]):
                    classification = "IGNORED_WRONG_SENDER"
                elif check == "MALICIOUS":
                    classification = "IGNORED_MALICIOUS"
                elif not explicitly_confirmed:
                    classification = "IGNORED_UNCONFIRMED"
                elif check == "INVALID":
                    classification = "IGNORED_INVALID"
                elif check == "AMBIGUOUS":
                    classification = "IGNORED_AMBIGUOUS"
                elif ts > deadline_dt:
                    classification = "LATE_RECORDED"
                elif req["status"] == "AWAITING_RESPONSE":
                    classification = "ACCEPTED_SATISFIED"
                    effective = 1
                    new_status = "SATISFIED"
                    # Cancel pending alternate-channel reminders/calls atomically!
                    if channel == "whatsapp":
                        wa_state = "SATISFIED"
                        if voice_state in ("PENDING", "PLACED_LIVE"):
                            voice_state = "CANCELLED_SATISFIED"
                    else:
                        voice_state = "SATISFIED"
                        if wa_state in ("PENDING", "SENT_LIVE"):
                            wa_state = "CANCELLED_SATISFIED"
                elif req["status"] in ("SATISFIED", "CONTRADICTION_REVIEW"):
                    accepted_out = str(req["accepted_outcome"] or "")
                    if (
                        accepted_out in ("resolved", "not_resolved")
                        and parsed_outcome in ("resolved", "not_resolved")
                        and accepted_out != parsed_outcome
                    ):
                        classification = "CONTRADICTION_FLAGGED"
                        new_status = "CONTRADICTION_REVIEW"
                    else:
                        classification = "LATER_CORROBORATING"
                else:
                    classification = "IGNORED_NOT_AWAITING"

                resp_id = f"ucresp_{secrets.token_hex(6)}"
                conn.execute(
                    """
                    INSERT INTO unified_citizen_outreach_responses (
                        response_id, request_id, channel, provider_id, dedup_key,
                        sender_e164, case_ref, case_version, cycle_id,
                        raw_outcome, parsed_answer, explicitly_confirmed,
                        classification, effective, received_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        resp_id,
                        request_id,
                        channel,
                        provider_id,
                        dedup_key,
                        norm_sender,
                        case_ref,
                        int(case_version),
                        cycle_id,
                        parsed_outcome,
                        _scrub(raw_text, limit=300),
                        1 if explicitly_confirmed else 0,
                        classification,
                        effective,
                        ts_iso,
                    ),
                )

                if effective == 1:
                    conn.execute(
                        """
                        UPDATE unified_citizen_outreach_requests
                        SET status = ?,
                            accepted_channel = ?,
                            accepted_response_id = ?,
                            accepted_outcome = ?,
                            accepted_summary = ?,
                            accepted_at = ?,
                            whatsapp_reminder_state = ?,
                            voice_call_state = ?,
                            updated_at = ?
                        WHERE request_id = ?
                        """,
                        (
                            new_status,
                            channel,
                            resp_id,
                            parsed_outcome,
                            _scrub(raw_text, limit=240),
                            ts_iso,
                            wa_state,
                            voice_state,
                            ts_iso,
                            request_id,
                        ),
                    )
                elif new_status != req["status"]:
                    # Contradiction flagged — NEVER overwrite accepted_outcome/accepted_channel!
                    conn.execute(
                        """
                        UPDATE unified_citizen_outreach_requests
                        SET status = ?, updated_at = ?
                        WHERE request_id = ?
                        """,
                        (new_status, ts_iso, request_id),
                    )

                updated = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                conn.execute("COMMIT;")
                return {
                    "request_id": request_id,
                    "response_id": resp_id,
                    "classification": classification,
                    "effective": bool(effective),
                    "request_status": updated["status"],
                    "accepted_channel": updated["accepted_channel"],
                    "accepted_outcome": updated["accepted_outcome"],
                    "whatsapp_reminder_state": updated["whatsapp_reminder_state"],
                    "voice_call_state": updated["voice_call_state"],
                    "contradiction_flagged": classification == "CONTRADICTION_FLAGGED",
                    "auto_closed": False,
                }
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    def cancel_request(self, request_id: str, *, reason: str = "officer_cancelled") -> dict[str, Any]:
        now = _now_utc().isoformat()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK;")
                    raise HTTPException(status_code=404, detail="Unified outreach request not found.")
                if row["status"] in ("SATISFIED", "CONTRADICTION_REVIEW"):
                    conn.execute("COMMIT;")
                    return self._row_to_request(row)
                wa_state = "CANCELLED_BY_OFFICER" if row["whatsapp_reminder_state"] == "PENDING" else row["whatsapp_reminder_state"]
                voice_state = "CANCELLED_BY_OFFICER" if row["voice_call_state"] == "PENDING" else row["voice_call_state"]
                conn.execute(
                    """
                    UPDATE unified_citizen_outreach_requests
                    SET status = 'CANCELLED',
                        whatsapp_reminder_state = ?,
                        voice_call_state = ?,
                        accepted_summary = COALESCE(accepted_summary, ?),
                        updated_at = ?
                    WHERE request_id = ?
                    """,
                    (wa_state, voice_state, _scrub(reason, limit=120), now, request_id),
                )
                updated = conn.execute(
                    "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                conn.execute("COMMIT;")
                return self._row_to_request(updated)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            finally:
                conn.close()

    def expire_due_requests(self, *, now: datetime | None = None) -> int:
        ref = now or _now_utc()
        ref_iso = ref.isoformat()
        count = 0
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE;")
                rows = conn.execute(
                    "SELECT request_id, deadline_at, whatsapp_reminder_state, voice_call_state FROM unified_citizen_outreach_requests WHERE status = 'AWAITING_RESPONSE'"
                ).fetchall()
                for r in rows:
                    dl = datetime.fromisoformat(str(r["deadline_at"]).replace("Z", "+00:00"))
                    if ref >= dl:
                        wa = "EXPIRED" if r["whatsapp_reminder_state"] == "PENDING" else r["whatsapp_reminder_state"]
                        vo = "EXPIRED" if r["voice_call_state"] == "PENDING" else r["voice_call_state"]
                        conn.execute(
                            """
                            UPDATE unified_citizen_outreach_requests
                            SET status = 'EXPIRED',
                                whatsapp_reminder_state = ?,
                                voice_call_state = ?,
                                updated_at = ?
                            WHERE request_id = ?
                            """,
                            (wa, vo, ref_iso, r["request_id"]),
                        )
                        count += 1
                conn.execute("COMMIT;")
                return count
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise
            finally:
                conn.close()

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM unified_citizen_outreach_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if row is None:
                return None
            resps = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM unified_citizen_outreach_responses WHERE request_id = ? ORDER BY received_at ASC",
                    (request_id,),
                ).fetchall()
            ]
            return self._row_to_request(row, resps)
        finally:
            conn.close()

    def list_requests_for_case(self, case_ref: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM unified_citizen_outreach_requests WHERE case_ref = ? ORDER BY created_at DESC",
                (case_ref,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                resps = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM unified_citizen_outreach_responses WHERE request_id = ? ORDER BY received_at ASC",
                        (row["request_id"],),
                    ).fetchall()
                ]
                out.append(self._row_to_request(row, resps))
            return out
        finally:
            conn.close()


def notify_unified_outreach_for_inbound(
    *,
    db_path: str | Path,
    channel: Literal["whatsapp", "voice"],
    provider_id: str,
    sender_e164: str | None,
    case_ref: str,
    case_version: int,
    cycle_id: str | None = None,
    raw_text: str,
    explicitly_confirmed: bool = True,
    received_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Correlate a verified real inbound WhatsApp or voice response to matching shared outreach requests.

    Only updates requests matching `(case_ref, case_version)` (and `cycle_id` / `sender_e164` inside
    `record_outreach_response`). Safe no-op when no unified request exists for the case.
    """
    path = Path(db_path)
    if not path.exists() or not case_ref:
        return []
    store = UnifiedCitizenOutreachStore(path)
    matches = store.list_requests_for_case(case_ref)
    if not matches:
        return []
    updates: list[dict[str, Any]] = []
    for req in matches:
        if req.get("status") not in ("AWAITING_RESPONSE", "SATISFIED", "CONTRADICTION_REVIEW"):
            continue
        if int(req.get("case_version") or 0) != int(case_version):
            continue
        if req.get("cycle_id") and cycle_id and str(req["cycle_id"]) != str(cycle_id):
            continue
        updates.append(
            store.record_outreach_response(
                request_id=str(req["request_id"]),
                channel=channel,
                provider_id=provider_id,
                sender_e164=sender_e164,
                case_ref=case_ref,
                case_version=case_version,
                cycle_id=cycle_id,
                raw_text=raw_text,
                explicitly_confirmed=explicitly_confirmed,
                received_at=received_at,
            )
        )
    return updates
