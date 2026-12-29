"""Independently pluggable Stage 6 module: deterministic call planning, durable scheduling,
safe retries, IST calling-hours enforcement, lease/restart recovery, and unified voice budget.

Zero real calls, zero live provider execution, zero unbounded LLM agents, zero Supabase writes.
"""

from __future__ import annotations

import hashlib
import math
import re
import secrets
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, HTTPException, Request

IST = timezone(timedelta(hours=5, minutes=30))
CASE_REF_RE = re.compile(r"^LS-\d{4}-[A-Z0-9]{3,16}$")
IDENT = re.compile(r"[a-zA-Z0-9_-]{1,160}")
E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")

ALLOWED_EVENT_KINDS = frozenset(
    {
        "missing_essential_info",
        "callback_requested",
        "resolution_verification",
        "declining_response",
        "sla_risk",
        "status_update",
        "contractor_confirmation",
        "other",
    }
)
ACTIVE_PLANNED_STATUSES = (
    "pending_approval",
    "scheduled",
    "leased",
    "retry_scheduled",
    "executing_offline",
    "blocked_reconcile",
)
DEFAULT_CALLING_HOUR_START = 9
DEFAULT_CALLING_HOUR_END = 20
DEFAULT_LEASE_SECONDS = 120
DEFAULT_RETRY_DELAY_SECONDS = 900  # 15 min minimum backoff on no-answer


def _hash_recipient(e164: str | None) -> str | None:
    if not e164:
        return None
    return hashlib.sha256(e164.encode("utf-8")).hexdigest()


def _mask_phone(e164: str | None) -> str:
    if not e164 or len(e164) < 4:
        return "••••"
    return "•••• " + e164[-4:]


def _local_day_start_epoch(now_ts: float) -> int:
    dt = datetime.fromtimestamp(now_ts)
    return int(dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def is_within_ist_calling_hours(
    ts: float,
    *,
    start_hour: int = DEFAULT_CALLING_HOUR_START,
    end_hour: int = DEFAULT_CALLING_HOUR_END,
) -> bool:
    dt = datetime.fromtimestamp(ts, tz=IST)
    return start_hour <= dt.hour < end_hour


def next_permitted_ist_epoch(
    ts: float,
    *,
    start_hour: int = DEFAULT_CALLING_HOUR_START,
    end_hour: int = DEFAULT_CALLING_HOUR_END,
) -> int:
    dt = datetime.fromtimestamp(ts, tz=IST)
    if start_hour <= dt.hour < end_hour:
        return int(ts)
    if dt.hour < start_hour:
        target = dt.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    else:
        target = (dt + timedelta(days=1)).replace(hour=start_hour, minute=0, second=0, microsecond=0)
    return int(target.timestamp())


@dataclass(frozen=True)
class CaseSignal:
    """Grounded case event/objective input from the future LokSuno employee adapter."""

    case_ref: str
    case_version: int
    event_kind: str
    authorized_phone: str | None
    cycle_id: str | None = None
    phone_verified: bool = False
    consent_active: bool = False
    opted_out: bool = False
    declined_before: bool = False
    already_answered: bool = False
    uncertain_transport_pending: bool = False
    case_status: str = "active"  # active | closed | expired
    deadline_epoch: int | None = None
    sla_hours_remaining: float | None = None
    other_channel_sufficient: bool = False
    high_risk_or_sensitive: bool = False
    summary: str = ""


@dataclass(frozen=True)
class CallPlanDecision:
    decision: str  # schedule_call | use_other_channel | require_officer_review | suppress
    priority: int
    reason_code: str
    reason_summary: str
    objective_type: str | None
    recipient_masked: str | None
    proposed_at: int
    next_permitted_action: str


class CaseStateReader(Protocol):
    """Future Stage 7 adapter boundary to read live canonical case state before dialing."""

    def read_case_state(self, case_ref: str) -> dict | None: ...


class StaticCaseStateReader:
    """Default offline reader backed by the planned intent's local snapshot (zero network)."""

    def read_case_state(self, case_ref: str) -> dict | None:
        return None


def plan_call_decision(signal: CaseSignal, *, now_ts: float) -> CallPlanDecision:
    """Deterministic, auditable policy deciding whether a call is justified."""
    now = int(now_ts)
    proposed = next_permitted_ist_epoch(now)
    masked = _mask_phone(signal.authorized_phone) if signal.authorized_phone else None

    if signal.case_status != "active":
        return CallPlanDecision("suppress", 0, "case_not_active", f"Case status is {signal.case_status}; no call permitted.", None, masked, proposed, "no_action")
    if signal.deadline_epoch is not None and now > signal.deadline_epoch:
        return CallPlanDecision("suppress", 0, "case_deadline_expired", "Case or verification deadline has expired.", None, masked, proposed, "no_action")
    if signal.uncertain_transport_pending:
        return CallPlanDecision("require_officer_review", 40, "uncertain_transport_reconcile_first", "Prior call has uncertain transport outcome; reconcile before dialing again.", None, masked, proposed, "reconcile_unknown_attempt")
    if signal.already_answered:
        return CallPlanDecision("suppress", 0, "already_answered_no_call", "Citizen already answered for this version/cycle.", None, masked, proposed, "no_action")
    if signal.declined_before:
        return CallPlanDecision("suppress", 0, "declined_no_retry", "Caller previously declined voice contact; no retry allowed.", None, masked, proposed, "no_action")
    if signal.opted_out or not signal.consent_active:
        return CallPlanDecision("suppress", 0, "missing_consent_or_opted_out", "Active voice consent missing or recipient opted out.", None, masked, proposed, "use_portal_or_officer_review")
    if not signal.authorized_phone or not E164_RE.fullmatch(signal.authorized_phone) or not signal.phone_verified:
        return CallPlanDecision("require_officer_review", 30, "no_verified_authorized_contact", "No verified authorized E.164 contact available; never fabricate recipients.", None, masked, proposed, "verify_contact_first")
    if signal.other_channel_sufficient and signal.event_kind not in ("callback_requested", "sla_risk"):
        return CallPlanDecision("use_other_channel", 25, "other_channel_sufficient", "Another approved channel (WhatsApp/email/portal) is sufficient for this event.", None, masked, proposed, "send_whatsapp_or_email_instead")

    if signal.event_kind == "sla_risk":
        prio = 100 if (signal.sla_hours_remaining is not None and signal.sla_hours_remaining <= 6) else 90
        obj_type = "resolution_verification" if signal.cycle_id else "clarification"
        reason = "sla_risk_justified"
        summary = "SLA risk justifies proactive voice outreach during permitted IST hours."
    elif signal.event_kind == "contractor_confirmation":
        prio, obj_type, reason, summary = (
            85,
            "clarification",
            "contractor_confirmation_justified",
            "Unacknowledged contractor assignment justifies a focused confirmation call.",
        )
    elif signal.event_kind == "callback_requested":
        prio, obj_type, reason, summary = 80, "clarification", "callback_requested_justified", "Citizen explicitly requested a callback."
    elif signal.event_kind == "resolution_verification":
        prio, obj_type, reason, summary = 75, "resolution_verification", "verification_justified", "Grounded verification cycle justifies outbound resolution check."
    elif signal.event_kind == "declining_response":
        prio, obj_type, reason, summary = 70, "clarification", "declining_response_justified", "Non-response or declining engagement justifies polite follow-up call."
    elif signal.event_kind == "missing_essential_info":
        prio, obj_type, reason, summary = 55, "clarification", "missing_info_justified", "Missing essential case details justify a focused clarification call."
    else:
        return CallPlanDecision("use_other_channel", 20, "routine_update_other_channel", "Routine updates do not justify a phone call.", None, masked, proposed, "send_whatsapp_or_email_instead")

    if signal.high_risk_or_sensitive:
        return CallPlanDecision("require_officer_review", prio, f"{reason}_sensitive", f"{summary} Sensitive/high-risk case requires officer review first.", obj_type, masked, proposed, "await_officer_approval")

    return CallPlanDecision("schedule_call", prio, reason, summary, obj_type, masked, proposed, "await_officer_approval")


@dataclass(frozen=True)
class UnifiedBudgetPolicy:
    daily_cap: int = 3
    max_concurrent: int = 1
    recipient_cooldown_seconds: int = 60
    case_cooldown_seconds: int = 60
    reservation_ttl_seconds: int = 900


class CallPlannerStore:
    """Durable local call queue, safe offline executor, and unified cross-channel voice budget."""

    def __init__(
        self,
        db_path: Path,
        *,
        budget_policy: UnifiedBudgetPolicy | None = None,
        case_reader: CaseStateReader | None = None,
    ) -> None:
        self.db_path = db_path
        self.budget = budget_policy or UnifiedBudgetPolicy()
        self.case_reader = case_reader or StaticCaseStateReader()
        with self._tx() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS planned_call_intents(
                    intent_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    case_ref TEXT NOT NULL,
                    case_version INTEGER NOT NULL,
                    cycle_id TEXT,
                    event_kind TEXT NOT NULL,
                    objective_type TEXT,
                    authorized_phone TEXT,
                    recipient_masked TEXT,
                    priority INTEGER NOT NULL,
                    decision TEXT NOT NULL,
                    reason_code TEXT NOT NULL,
                    reason_summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    scheduled_at INTEGER NOT NULL,
                    deadline_epoch INTEGER,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 2,
                    approved_by_officer INTEGER NOT NULL DEFAULT 0,
                    consent_active INTEGER NOT NULL DEFAULT 0,
                    opted_out INTEGER NOT NULL DEFAULT 0,
                    declined INTEGER NOT NULL DEFAULT 0,
                    already_answered INTEGER NOT NULL DEFAULT 0,
                    uncertain_transport INTEGER NOT NULL DEFAULT 0,
                    case_status TEXT NOT NULL DEFAULT 'active',
                    lease_owner TEXT,
                    lease_expires_at INTEGER,
                    last_outcome TEXT,
                    last_error TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_planned_active_unique
                    ON planned_call_intents(case_ref, case_version, COALESCE(cycle_id, ''), event_kind)
                    WHERE status IN ('pending_approval','scheduled','leased','retry_scheduled','executing_offline','blocked_reconcile');
                CREATE TABLE IF NOT EXISTS planned_call_audit(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    intent_id TEXT,
                    case_ref TEXT,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT,
                    created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS unified_voice_reservations(
                    reservation_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    session_ref TEXT,
                    case_ref TEXT,
                    recipient_hash TEXT,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    completed_at INTEGER);
            """)

    @contextmanager
    def _tx(self):
        with closing(sqlite3.connect(self.db_path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _audit(self, db: sqlite3.Connection, *, ts: int, intent_id: str | None, case_ref: str | None, action: str, status: str, detail: str = "") -> None:
        db.execute(
            "INSERT INTO planned_call_audit(intent_id,case_ref,action,status,detail,created_at) VALUES (?,?,?,?,?,?)",
            (intent_id, case_ref, action, status, detail[:300], ts),
        )

    # ---- Unified voice budget (shared across PSTN outbound, inbound, browser, and offline planner) ----

    def _check_unified_budget_in_tx(
        self,
        db: sqlite3.Connection,
        *,
        now: int,
        case_ref: str | None,
        recipient_hash: str | None,
    ) -> tuple[bool, int, str, str]:
        # Recover stale reservations conservatively (never silently drop active call!).
        db.execute(
            """UPDATE unified_voice_reservations
               SET status='stale_recovered', completed_at=?
               WHERE status='reserved' AND expires_at < ?""",
            (now, now),
        )
        # Active unknown reservations block new attempts until reconciled.
        unk = db.execute(
            "SELECT 1 FROM unified_voice_reservations WHERE status='unknown_pending_reconcile' LIMIT 1"
        ).fetchone()
        if unk is not None:
            return False, 409, "unknown_pending_reconciliation", "A prior reservation has uncertain transport outcome; reconcile first."

        # Respect existing Stage 1 outbound call history (unknown/accepted/initiating block cross-channel!).
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='calls'").fetchone():
            unk_call = db.execute(
                """SELECT 1 FROM calls c
                   LEFT JOIN manual_reconciliations m ON m.call_id = c.id
                   LEFT JOIN events e ON e.agent = c.agent AND e.conversation = c.conversation
                   WHERE c.state = 'unknown' AND m.call_id IS NULL AND e.conversation IS NULL
                   LIMIT 1"""
            ).fetchone()
            if unk_call is not None:
                return False, 409, "unknown_pending_reconciliation", "A prior call has uncertain transport outcome; reconcile first."
            active_call = db.execute(
                """SELECT 1 FROM calls c
                   LEFT JOIN manual_reconciliations m ON m.call_id = c.id
                   LEFT JOIN events e ON e.agent = c.agent AND e.conversation = c.conversation
                   WHERE c.state IN ('initiating','accepted') AND m.call_id IS NULL AND e.conversation IS NULL
                   LIMIT 1"""
            ).fetchone()
            if active_call is not None and not db.execute(
                "SELECT 1 FROM unified_voice_reservations WHERE status='reserved' LIMIT 1"
            ).fetchone():
                return False, 409, "concurrency_limit_reached", "Another call is currently active."

        active_count = db.execute(
            "SELECT COUNT(*) FROM unified_voice_reservations WHERE status='reserved'"
        ).fetchone()[0]
        if active_count >= self.budget.max_concurrent:
            return False, 409, "concurrency_limit_reached", "Another voice call or browser session is currently active."

        day_start = _local_day_start_epoch(now)
        today_count = db.execute(
            "SELECT COUNT(*) FROM unified_voice_reservations WHERE created_at >= ? AND status != 'released'",
            (day_start,),
        ).fetchone()[0]
        if today_count >= self.budget.daily_cap:
            return False, 429, "unified_daily_cap_reached", f"Unified daily voice cap reached ({today_count}/{self.budget.daily_cap})."

        if recipient_hash and self.budget.recipient_cooldown_seconds > 0:
            last_r = db.execute(
                "SELECT MAX(COALESCE(completed_at, created_at)) FROM unified_voice_reservations WHERE recipient_hash=? AND status != 'released'",
                (recipient_hash,),
            ).fetchone()[0]
            if last_r is not None and now - int(last_r) < self.budget.recipient_cooldown_seconds:
                wait = max(1, math.ceil(self.budget.recipient_cooldown_seconds - (now - int(last_r))))
                return False, 429, "recipient_cooldown_active", f"Recipient cooldown active ({wait}s remaining)."

        if case_ref and self.budget.case_cooldown_seconds > 0:
            last_c = db.execute(
                "SELECT MAX(COALESCE(completed_at, created_at)) FROM unified_voice_reservations WHERE case_ref=? AND status != 'released'",
                (case_ref,),
            ).fetchone()[0]
            if last_c is not None and now - int(last_c) < self.budget.case_cooldown_seconds:
                wait = max(1, math.ceil(self.budget.case_cooldown_seconds - (now - int(last_c))))
                return False, 429, "case_cooldown_active", f"Case cooldown active ({wait}s remaining)."

        return True, 200, "ok", "Budget available."

    def reserve_voice_slot(
        self,
        *,
        source: str,
        session_ref: str | None = None,
        case_ref: str | None = None,
        recipient_phone: str | None = None,
        now_ts: float | None = None,
    ) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        rhash = _hash_recipient(recipient_phone)
        res_id = f"vres_{secrets.token_hex(6)}"
        with self._tx() as db:
            ok, http_code, code, msg = self._check_unified_budget_in_tx(
                db, now=now, case_ref=case_ref, recipient_hash=rhash
            )
            if not ok:
                self._audit(db, ts=now, intent_id=None, case_ref=case_ref, action=f"reserve_{source}", status=code, detail=msg)
                raise HTTPException(http_code, msg)
            db.execute(
                """INSERT INTO unified_voice_reservations(
                    reservation_id, source, session_ref, case_ref, recipient_hash, status, created_at, expires_at
                ) VALUES (?,?,?,?,?,'reserved',?,?)""",
                (res_id, source, session_ref, case_ref, rhash, now, now + self.budget.reservation_ttl_seconds),
            )
            self._audit(db, ts=now, intent_id=None, case_ref=case_ref, action=f"reserve_{source}", status="reserved", detail=f"id={res_id}")
        return {"reservation_id": res_id, "source": source, "status": "reserved"}

    def finish_reservation(
        self,
        *,
        reservation_id: str | None = None,
        session_ref: str | None = None,
        status: str = "completed",
        now_ts: float | None = None,
    ) -> None:
        if status not in ("completed", "released", "unknown_pending_reconcile"):
            status = "completed"
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            if reservation_id:
                db.execute(
                    "UPDATE unified_voice_reservations SET status=?, completed_at=? WHERE reservation_id=? AND status IN ('reserved','unknown_pending_reconcile')",
                    (status, now, reservation_id),
                )
            elif session_ref:
                db.execute(
                    "UPDATE unified_voice_reservations SET status=?, completed_at=? WHERE session_ref=? AND status IN ('reserved','unknown_pending_reconcile')",
                    (status, now, session_ref),
                )

    def recover_stale_reservations(self, *, now_ts: float | None = None) -> int:
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            cur = db.execute(
                "UPDATE unified_voice_reservations SET status='stale_recovered', completed_at=? WHERE status='reserved' AND expires_at < ?",
                (now, now),
            )
            return cur.rowcount

    # ---- Planning & durable call queue ----

    def plan_and_enqueue(
        self,
        signal: CaseSignal,
        *,
        max_attempts: int = 2,
        now_ts: float | None = None,
    ) -> dict:
        if not CASE_REF_RE.fullmatch(signal.case_ref):
            raise HTTPException(400, "Invalid case_ref.")
        if type(signal.case_version) is not int or signal.case_version < 1:
            raise HTTPException(400, "case_version must be a positive integer.")
        if signal.event_kind not in ALLOWED_EVENT_KINDS:
            raise HTTPException(400, "Unsupported event_kind.")
        if type(max_attempts) is not int or not (1 <= max_attempts <= 3):
            raise HTTPException(400, "max_attempts must be between 1 and 3.")

        now = int(time.time() if now_ts is None else now_ts)
        plan = plan_call_decision(signal, now_ts=now)
        if plan.decision == "schedule_call":
            initial_status = "pending_approval"
        elif plan.decision == "require_officer_review":
            initial_status = "requires_officer_review"
        else:
            initial_status = "suppressed"

        idem = f"plan_{hashlib.sha256(f'{signal.case_ref}:{signal.case_version}:{signal.cycle_id or ''}:{signal.event_kind}'.encode()).hexdigest()[:24]}"
        intent_id = f"pln_{secrets.token_hex(6)}"
        with self._tx() as db:
            existing = db.execute(
                """SELECT * FROM planned_call_intents
                   WHERE case_ref=? AND case_version=? AND COALESCE(cycle_id,'')=COALESCE(?, '') AND event_kind=?
                     AND status IN ('pending_approval','scheduled','leased','retry_scheduled','executing_offline','blocked_reconcile')""",
                (signal.case_ref, signal.case_version, signal.cycle_id, signal.event_kind),
            ).fetchone()
            if existing is not None:
                return {**self._fmt_intent(dict(existing)), "duplicate": True}

            try:
                db.execute(
                    """INSERT INTO planned_call_intents(
                        intent_id, idempotency_key, case_ref, case_version, cycle_id, event_kind,
                        objective_type, authorized_phone, recipient_masked, priority, decision,
                        reason_code, reason_summary, status, scheduled_at, deadline_epoch,
                        attempt_count, max_attempts, approved_by_officer, consent_active,
                        opted_out, declined, already_answered, uncertain_transport, case_status,
                        created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,0,?,?,?,?,?,?,?,?)""",
                    (
                        intent_id,
                        idem,
                        signal.case_ref,
                        signal.case_version,
                        signal.cycle_id,
                        signal.event_kind,
                        plan.objective_type,
                        signal.authorized_phone,
                        plan.recipient_masked,
                        plan.priority,
                        plan.decision,
                        plan.reason_code,
                        plan.reason_summary,
                        initial_status,
                        plan.proposed_at,
                        signal.deadline_epoch,
                        max_attempts,
                        1 if signal.consent_active else 0,
                        1 if signal.opted_out else 0,
                        1 if signal.declined_before else 0,
                        1 if signal.already_answered else 0,
                        1 if signal.uncertain_transport_pending else 0,
                        signal.case_status,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError:
                row = db.execute("SELECT * FROM planned_call_intents WHERE idempotency_key=?", (idem,)).fetchone()
                if row is not None:
                    return {**self._fmt_intent(dict(row)), "duplicate": True}
                raise HTTPException(409, "Active call intent already exists for this case event.") from None

            self._audit(db, ts=now, intent_id=intent_id, case_ref=signal.case_ref, action="planned", status=initial_status, detail=f"{plan.reason_code} prio={plan.priority}")
            row = db.execute("SELECT * FROM planned_call_intents WHERE intent_id=?", (intent_id,)).fetchone()
            return {**self._fmt_intent(dict(row)), "duplicate": False}

    def approve_intent(self, intent_id: str, *, now_ts: float | None = None) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            row = db.execute("SELECT * FROM planned_call_intents WHERE intent_id=?", (intent_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "Planned call intent not found.")
            d = dict(row)
            if d["status"] not in ("pending_approval", "requires_officer_review"):
                raise HTTPException(409, f"Cannot approve intent in state {d['status']}.")
            if d["uncertain_transport"]:
                raise HTTPException(409, "Reconcile uncertain prior attempt before approving.")
            if not d["consent_active"] or d["opted_out"] or d["declined"] or d["already_answered"] or d["case_status"] != "active":
                db.execute("UPDATE planned_call_intents SET status='cancelled_obsolete', updated_at=? WHERE intent_id=?", (now, intent_id))
                self._audit(db, ts=now, intent_id=intent_id, case_ref=d["case_ref"], action="approve_blocked", status="cancelled_obsolete", detail="State changed before approval.")
                raise HTTPException(409, "Intent is no longer eligible and was cancelled.")
            sched = next_permitted_ist_epoch(max(now, int(d["scheduled_at"])))
            db.execute(
                "UPDATE planned_call_intents SET status='scheduled', approved_by_officer=1, scheduled_at=?, updated_at=? WHERE intent_id=?",
                (sched, now, intent_id),
            )
            self._audit(db, ts=now, intent_id=intent_id, case_ref=d["case_ref"], action="approved", status="scheduled", detail=f"scheduled_at={sched}")
            updated = db.execute("SELECT * FROM planned_call_intents WHERE intent_id=?", (intent_id,)).fetchone()
            return self._fmt_intent(dict(updated))

    def cancel_intent(self, intent_id: str, *, reason: str = "officer_cancelled", now_ts: float | None = None) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            row = db.execute("SELECT * FROM planned_call_intents WHERE intent_id=?", (intent_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "Planned call intent not found.")
            db.execute(
                "UPDATE planned_call_intents SET status='cancelled_by_officer', lease_owner=NULL, lease_expires_at=NULL, last_error=?, updated_at=? WHERE intent_id=?",
                (reason[:200], now, intent_id),
            )
            self._audit(db, ts=now, intent_id=intent_id, case_ref=row["case_ref"], action="cancelled", status="cancelled_by_officer", detail=reason)
            updated = db.execute("SELECT * FROM planned_call_intents WHERE intent_id=?", (intent_id,)).fetchone()
            return self._fmt_intent(dict(updated))

    def recover_expired_leases(self, *, now_ts: float | None = None) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        requeued = 0
        blocked = 0
        with self._tx() as db:
            rows = db.execute(
                "SELECT * FROM planned_call_intents WHERE status IN ('leased','executing_offline') AND lease_expires_at < ?",
                (now,),
            ).fetchall()
            for r in rows:
                if r["status"] == "executing_offline":
                    # Provider acceptance ambiguous -> NEVER blindly re-dial!
                    db.execute(
                        "UPDATE planned_call_intents SET status='blocked_reconcile', uncertain_transport=1, lease_owner=NULL, lease_expires_at=NULL, last_error='lease_expired_during_execution', updated_at=? WHERE intent_id=?",
                        (now, r["intent_id"]),
                    )
                    self._audit(db, ts=now, intent_id=r["intent_id"], case_ref=r["case_ref"], action="lease_recovery", status="blocked_reconcile", detail="Execution lease expired; reconciliation required.")
                    blocked += 1
                else:
                    nxt = "retry_scheduled" if int(r["attempt_count"]) > 0 else "scheduled"
                    db.execute(
                        "UPDATE planned_call_intents SET status=?, lease_owner=NULL, lease_expires_at=NULL, updated_at=? WHERE intent_id=?",
                        (nxt, now, r["intent_id"]),
                    )
                    self._audit(db, ts=now, intent_id=r["intent_id"], case_ref=r["case_ref"], action="lease_recovery", status=nxt, detail="Pre-execution lease released safely.")
                    requeued += 1
        return {"requeued": requeued, "blocked_for_reconciliation": blocked}

    def execute_next_due_offline(
        self,
        *,
        worker_id: str = "offline_worker",
        simulated_outcome: str = "answered",
        now_ts: float | None = None,
    ) -> dict:
        """Offline-only executor with atomic leasing, live revalidation, IST hours, and safe retry rules."""
        if simulated_outcome not in ("answered", "no-answer", "declined", "unknown_transport"):
            raise HTTPException(400, "simulated_outcome must be answered, no-answer, declined, or unknown_transport.")
        now = int(time.time() if now_ts is None else now_ts)

        # Phase 1: Atomically lease highest-priority due scheduled item.
        with self._tx() as db:
            row = db.execute(
                """SELECT * FROM planned_call_intents
                   WHERE status IN ('scheduled','retry_scheduled') AND approved_by_officer=1 AND scheduled_at <= ?
                   ORDER BY priority DESC, scheduled_at ASC LIMIT 1""",
                (now,),
            ).fetchone()
            if row is None:
                return {"executed": False, "reason": "no_due_intent"}
            intent_id = str(row["intent_id"])
            db.execute(
                "UPDATE planned_call_intents SET status='leased', lease_owner=?, lease_expires_at=?, updated_at=? WHERE intent_id=?",
                (worker_id, now + DEFAULT_LEASE_SECONDS, now, intent_id),
            )
            intent = dict(row)

        # Phase 2: Revalidate against live CaseStateReader adapter (if present) immediately before execution.
        live = self.case_reader.read_case_state(intent["case_ref"]) or {}
        eff_version = int(live.get("case_version", intent["case_version"]))
        eff_status = str(live.get("case_status", intent["case_status"]))
        eff_consent = bool(live.get("consent_active", intent["consent_active"]))
        eff_opt_out = bool(live.get("opted_out", intent["opted_out"]))
        eff_declined = bool(live.get("declined", intent["declined"]))
        eff_answered = bool(live.get("already_answered", intent["already_answered"]))
        eff_deadline = live.get("deadline_epoch", intent["deadline_epoch"])
        eff_uncertain = bool(live.get("uncertain_transport", intent["uncertain_transport"]))

        def _cancel(code: str, msg: str) -> dict:
            with self._tx() as db:
                db.execute(
                    "UPDATE planned_call_intents SET status='cancelled_obsolete', lease_owner=NULL, lease_expires_at=NULL, last_error=?, updated_at=? WHERE intent_id=?",
                    (code, now, intent_id),
                )
                self._audit(db, ts=now, intent_id=intent_id, case_ref=intent["case_ref"], action="revalidated_cancel", status="cancelled_obsolete", detail=msg)
            return {"executed": False, "intent_id": intent_id, "status": "cancelled_obsolete", "reason": code}

        if eff_version != int(intent["case_version"]):
            return _cancel("case_version_changed", f"Version changed {intent['case_version']} -> {eff_version}.")
        if eff_status != "active":
            return _cancel("case_not_active", f"Case status is {eff_status}.")
        if eff_deadline is not None and now > int(eff_deadline):
            return _cancel("deadline_expired", "Case or verification deadline passed.")
        if eff_opt_out or not eff_consent:
            return _cancel("consent_revoked_or_opted_out", "Consent revoked or opted out before execution.")
        if eff_declined:
            return _cancel("declined_no_retry", "Caller declined; no call placed.")
        if eff_answered:
            return _cancel("already_answered", "Already answered before execution.")
        if eff_uncertain:
            with self._tx() as db:
                db.execute(
                    "UPDATE planned_call_intents SET status='blocked_reconcile', uncertain_transport=1, lease_owner=NULL, lease_expires_at=NULL, last_error='uncertain_transport_pending', updated_at=? WHERE intent_id=?",
                    (now, intent_id),
                )
                self._audit(db, ts=now, intent_id=intent_id, case_ref=intent["case_ref"], action="revalidated_block", status="blocked_reconcile", detail="Uncertain prior attempt.")
            return {"executed": False, "intent_id": intent_id, "status": "blocked_reconcile", "reason": "uncertain_transport_pending"}

        # Enforce IST permitted calling hours (09:00-20:00 IST).
        if not is_within_ist_calling_hours(now):
            nxt = next_permitted_ist_epoch(now)
            with self._tx() as db:
                db.execute(
                    "UPDATE planned_call_intents SET status='scheduled', scheduled_at=?, lease_owner=NULL, lease_expires_at=NULL, updated_at=? WHERE intent_id=?",
                    (nxt, now, intent_id),
                )
                self._audit(db, ts=now, intent_id=intent_id, case_ref=intent["case_ref"], action="quiet_hours_deferred", status="scheduled", detail=f"Deferred to {nxt} (09:00 IST).")
            return {"executed": False, "intent_id": intent_id, "status": "scheduled", "reason": "outside_ist_calling_hours", "next_scheduled_at": nxt}

        # Phase 3: Reserve unified voice slot atomically!
        try:
            res = self.reserve_voice_slot(
                source="planned_offline",
                session_ref=intent_id,
                case_ref=intent["case_ref"],
                recipient_phone=intent["authorized_phone"],
                now_ts=now,
            )
        except HTTPException as exc:
            with self._tx() as db:
                db.execute(
                    "UPDATE planned_call_intents SET status='scheduled', lease_owner=NULL, lease_expires_at=NULL, last_error=?, updated_at=? WHERE intent_id=?",
                    (str(exc.detail)[:200], now, intent_id),
                )
                self._audit(db, ts=now, intent_id=intent_id, case_ref=intent["case_ref"], action="budget_blocked", status="scheduled", detail=str(exc.detail))
            return {"executed": False, "intent_id": intent_id, "status": "scheduled", "reason": "unified_budget_blocked"}

        # Phase 4: Offline simulated execution ONLY (live execution disabled!).
        attempt = int(intent["attempt_count"]) + 1
        max_att = int(intent["max_attempts"])
        with self._tx() as db:
            db.execute(
                "UPDATE planned_call_intents SET status='executing_offline', attempt_count=?, updated_at=? WHERE intent_id=?",
                (attempt, now, intent_id),
            )

        if simulated_outcome == "answered":
            final_status = "completed_offline"
            res_status = "completed"
            nxt_sched = int(intent["scheduled_at"])
        elif simulated_outcome == "declined":
            final_status = "cancelled_obsolete"
            res_status = "completed"
            nxt_sched = int(intent["scheduled_at"])
        elif simulated_outcome == "unknown_transport":
            final_status = "blocked_reconcile"
            res_status = "unknown_pending_reconcile"
            nxt_sched = int(intent["scheduled_at"])
        else:  # no-answer -> bounded retry shifted into permitted IST hours!
            res_status = "completed"
            if attempt < max_att:
                final_status = "retry_scheduled"
                nxt_sched = next_permitted_ist_epoch(now + DEFAULT_RETRY_DELAY_SECONDS)
            else:
                final_status = "completed_offline"
                nxt_sched = int(intent["scheduled_at"])

        self.finish_reservation(reservation_id=res["reservation_id"], status=res_status, now_ts=now)
        with self._tx() as db:
            db.execute(
                """UPDATE planned_call_intents
                   SET status=?, scheduled_at=?, declined=?, uncertain_transport=?,
                       lease_owner=NULL, lease_expires_at=NULL, last_outcome=?, updated_at=?
                   WHERE intent_id=?""",
                (
                    final_status,
                    nxt_sched,
                    1 if simulated_outcome == "declined" else int(intent["declined"]),
                    1 if simulated_outcome == "unknown_transport" else int(intent["uncertain_transport"]),
                    simulated_outcome,
                    now,
                    intent_id,
                ),
            )
            self._audit(db, ts=now, intent_id=intent_id, case_ref=intent["case_ref"], action="offline_executed", status=final_status, detail=f"attempt={attempt}/{max_att} outcome={simulated_outcome} live_call=false")
        return {
            "executed": True,
            "live_call_placed": False,
            "intent_id": intent_id,
            "attempt": attempt,
            "outcome": simulated_outcome,
            "status": final_status,
            "next_scheduled_at": nxt_sched if final_status == "retry_scheduled" else None,
        }

    def _fmt_intent(self, d: dict) -> dict:
        return {
            "intent_id": d["intent_id"],
            "idempotency_key": d["idempotency_key"],
            "case_ref": d["case_ref"],
            "case_version": int(d["case_version"]),
            "cycle_id": d["cycle_id"],
            "event_kind": d["event_kind"],
            "objective_type": d["objective_type"],
            "recipient_masked": d["recipient_masked"],
            "priority": int(d["priority"]),
            "decision": d["decision"],
            "reason_code": d["reason_code"],
            "reason_summary": d["reason_summary"],
            "status": d["status"],
            "scheduled_at": int(d["scheduled_at"]),
            "deadline_epoch": d["deadline_epoch"],
            "attempt_count": int(d["attempt_count"]),
            "max_attempts": int(d["max_attempts"]),
            "approved_by_officer": bool(d["approved_by_officer"]),
            "last_outcome": d["last_outcome"],
            "last_error": d["last_error"],
            "updated_at": int(d["updated_at"]),
        }

    def state_payload(self, *, now_ts: float | None = None) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        day_start = _local_day_start_epoch(now)
        with self._tx() as db:
            intents = [
                self._fmt_intent(dict(r))
                for r in db.execute(
                    "SELECT * FROM planned_call_intents ORDER BY priority DESC, scheduled_at ASC LIMIT 40"
                ).fetchall()
            ]
            audit = [
                {
                    "id": int(r["id"]),
                    "intent_id": r["intent_id"],
                    "case_ref": r["case_ref"],
                    "action": r["action"],
                    "status": r["status"],
                    "detail": r["detail"],
                    "created_at": int(r["created_at"]),
                }
                for r in db.execute("SELECT * FROM planned_call_audit ORDER BY id DESC LIMIT 40").fetchall()
            ]
            used_today = db.execute(
                "SELECT COUNT(*) FROM unified_voice_reservations WHERE created_at >= ? AND status != 'released'",
                (day_start,),
            ).fetchone()[0]
            active_now = db.execute(
                "SELECT COUNT(*) FROM unified_voice_reservations WHERE status='reserved'"
            ).fetchone()[0]
        return {
            "live_execution_enabled": False,
            "calling_hours_ist": f"{DEFAULT_CALLING_HOUR_START:02d}:00-{DEFAULT_CALLING_HOUR_END:02d}:00 IST",
            "within_calling_hours": is_within_ist_calling_hours(now),
            "budget": {
                "daily_cap": self.budget.daily_cap,
                "used_today": int(used_today),
                "remaining_today": max(0, self.budget.daily_cap - int(used_today)),
                "max_concurrent": self.budget.max_concurrent,
                "active_now": int(active_now),
            },
            "intents": intents,
            "audit": audit,
        }


def register_planner_routes(
    console: FastAPI,
    store: CallPlannerStore,
    *,
    read_json_bounded: Callable[..., object],
    clock: Callable[[], float],
) -> None:
    """Mount Stage 6 private console routes on port 8765 (never tunnelled)."""

    @console.get("/voice/planner/state")
    def planner_state():
        return store.state_payload(now_ts=clock())

    @console.post("/voice/planner/intents")
    async def create_planned_intent(request: Request):
        payload = await read_json_bounded(request, max_bytes=32_000)  # type: ignore[misc]
        sig = CaseSignal(
            case_ref=str(payload.get("case_ref") or "").strip().upper(),
            case_version=int(payload.get("case_version") or 1) if not isinstance(payload.get("case_version"), bool) else 0,
            event_kind=str(payload.get("event_kind") or "").strip().lower(),
            cycle_id=str(payload.get("cycle_id") or "").strip() or None,
            authorized_phone=str(payload.get("authorized_phone") or "").strip() or None,
            phone_verified=payload.get("phone_verified") is True,
            consent_active=payload.get("consent_active") is True,
            opted_out=payload.get("opted_out") is True,
            declined_before=payload.get("declined_before") is True,
            already_answered=payload.get("already_answered") is True,
            uncertain_transport_pending=payload.get("uncertain_transport_pending") is True,
            case_status=str(payload.get("case_status") or "active").strip().lower(),
            deadline_epoch=int(payload["deadline_epoch"]) if isinstance(payload.get("deadline_epoch"), int) and not isinstance(payload.get("deadline_epoch"), bool) else None,
            sla_hours_remaining=float(payload["sla_hours_remaining"]) if isinstance(payload.get("sla_hours_remaining"), (int, float)) and not isinstance(payload.get("sla_hours_remaining"), bool) else None,
            other_channel_sufficient=payload.get("other_channel_sufficient") is True,
            high_risk_or_sensitive=payload.get("high_risk_or_sensitive") is True,
            summary=str(payload.get("summary") or "")[:300],
        )
        return store.plan_and_enqueue(sig, now_ts=clock())

    @console.post("/voice/planner/intents/{intent_id}/approve")
    def approve_planned_intent(intent_id: str):
        return store.approve_intent(intent_id, now_ts=clock())

    @console.post("/voice/planner/intents/{intent_id}/cancel")
    def cancel_planned_intent(intent_id: str):
        return store.cancel_intent(intent_id, now_ts=clock())

    @console.post("/voice/planner/execute-offline")
    async def execute_offline(request: Request):
        payload = await read_json_bounded(request, max_bytes=4096)  # type: ignore[misc]
        return store.execute_next_due_offline(
            simulated_outcome=str(payload.get("simulated_outcome") or "answered").strip().lower(),
            now_ts=clock(),
        )

    @console.post("/voice/planner/recover")
    def recover_planner():
        leases = store.recover_expired_leases(now_ts=clock())
        reservations = store.recover_stale_reservations(now_ts=clock())
        return {"leases": leases, "stale_reservations_recovered": reservations}
