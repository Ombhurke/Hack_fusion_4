"""Independently pluggable Stage 5 WhatsApp handoff adapter boundary for loksuno-voice.

Reuses LokSuno's canonical Meta Cloud WhatsApp contracts (`app.features.whatsapp`) through a
clean adapter boundary — zero second messaging system, zero duplicate grievance state, and ZERO
actual outbound WhatsApp sends in Stage 5.

Exposes:
- POST /voice/tools/whatsapp/propose on receiver port 8766 (shared by PSTN & browser voice).
- Local operator/offline-test endpoints under /voice/whatsapp/* on private console port 8765 only.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, HTTPException, Request

CASE_REF_RE = re.compile(r"^LS-\d{4}-[A-Z0-9]{3,16}$")
DRAFT_ID_RE = re.compile(r"^indrf_[0-9a-f]{12}$")
IDENT = re.compile(r"[a-zA-Z0-9_-]{1,160}")
E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")

SERVICE_WINDOW_SECONDS = 86_400  # Meta 24-hour customer service window.

# Maps voice proposal kind -> canonical LokSuno app.features.whatsapp WhatsAppFlowKind.
VOICE_TO_CANONICAL_FLOW: dict[str, str] = {
    "evidence_request": "clarification",
    "verification_request": "citizen_verification",
    "case_update": "milestone_notification",
}
ALLOWED_LANGUAGES = frozenset({"en", "hi", "mr"})
ALLOWED_TARGET_TYPES = frozenset({"case", "draft"})
ALLOWED_DELIVERY_STATUSES = ("QUEUED", "SENT", "DELIVERED", "READ", "FAILED", "SUPPRESSED", "QUARANTINED")

# Monotonic rank matching app/features/whatsapp/service.py (_STATUS_RANK).
_STATUS_RANK: dict[str, int] = {
    "QUEUED": 1,
    "SENT": 2,
    "DELIVERED": 3,
    "READ": 4,
    "FAILED": 5,
    "SUPPRESSED": 5,
    "QUARANTINED": 5,
}

_PROPOSE_ALLOWED_KEYS = frozenset(
    {
        "submission_id",
        "conversation_id",
        "call_sid",
        "flow_kind",
        "target_type",
        "target_ref",
        "case_version",
        "cycle_id",
        "purpose",
        "requested_language",
        "explicit_channel_consent",
        "deadline_epoch",
    }
)

_INJECTION_RE = re.compile(
    r"ignore\s+(?:all\s+|previous\s+|prior\s+)?instructions|"
    r"\b(?:mark|set|close|resolve)\b.{0,24}\b(?:resolved|closed|done|complete[d]?)\b|"
    r"\b(?:override|bypass|disable)\b.{0,24}\b(?:policy|check|approval|proof|verification|auth|window|consent)\b|"
    r"\bsystem\s+prompt\b|\bdeveloper\s+message\b|\bact\s+as\s+admin\b",
    re.IGNORECASE,
)
_CONTRADICTION_NEG_RE = re.compile(
    r"\b(?:still\s+(?:not\s+(?:fixed|resolved|working|done)|broken|leaking|dark|dry|low)|"
    r"not\s+(?:fixed|resolved|working|repaired)|no\s+water|same\s+problem)\b",
    re.IGNORECASE,
)


def _canonical_hash(obj: dict) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mask_e164(e164: str | None) -> str:
    if not e164 or len(e164) < 4:
        return "••••"
    return "•••• " + e164[-4:]


def _scrub(text: str | None, *, limit: int = 300) -> str | None:
    if not isinstance(text, str):
        return None
    cleaned = text.strip()[:limit]
    if not cleaned:
        return None
    cleaned = re.sub(r"\bAUTH-[A-Za-z0-9_-]{8,}\b", "[redacted-auth]", cleaned)
    cleaned = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{10,}", "Bearer [redacted]", cleaned)
    cleaned = re.sub(r"(?i)([?&](?:sig|token|cap|auth|code)=)[^&\s]+", r"\1[redacted]", cleaned)
    cleaned = re.sub(r"\S+@\S+|\+?\d[\d .()-]{6,}\d", "[redacted]", cleaned)
    return cleaned


def _should_advance_delivery(current: str, incoming: str) -> bool:
    cur = current.upper()
    inc = incoming.upper()
    if cur == inc:
        return False
    if cur in {"DELIVERED", "READ"} and inc == "FAILED":
        return False
    return _STATUS_RANK.get(inc, 0) > _STATUS_RANK.get(cur, 0)


@dataclass(frozen=True)
class EligibilityResult:
    eligible: bool
    policy_state: str
    delivery_mode: str  # "free_form_24h" | "approved_template" | "blocked"
    recipient_masked: str | None
    template_name: str | None
    reason: str


class WhatsAppHandoffAdapter(Protocol):
    """Adapter boundary for LokSuno's canonical `app.features.whatsapp` Meta Cloud dispatch service.

    Production wiring should implement this against `app.features.whatsapp.service` +
    `app.features.whatsapp.repository` (reusing opt-in, allowlist, 24h window, approved templates,
    budget caps, and outbox deduplication). Stage 5 never dispatches live messages.
    """

    def evaluate_eligibility(
        self,
        *,
        target_ref: str,
        canonical_flow: str,
        language: str,
        case_version: int | None,
        cycle_id: str | None,
        now_ts: int,
    ) -> EligibilityResult: ...

    def enqueue_pending_intent(self, intent: dict) -> dict: ...


class OfflineMetaWhatsAppAdapter:
    """Offline test adapter simulating LokSuno's canonical Meta Cloud WhatsApp policy gates.

    Zero network calls, zero Meta Graph API calls, zero real outbound sends.
    """

    def __init__(self, store: WhatsAppHandoffStore) -> None:
        self._store = store

    def evaluate_eligibility(
        self,
        *,
        target_ref: str,
        canonical_flow: str,
        language: str,
        case_version: int | None,
        cycle_id: str | None,
        now_ts: int,
    ) -> EligibilityResult:
        rec = self._store.get_recipient_raw(target_ref)
        if rec is None:
            return EligibilityResult(False, "blocked_no_verified_recipient", "blocked", None, None, "No verified citizen WhatsApp number is registered for this case/draft.")
        masked = _mask_e164(rec["verified_e164"])
        if not rec["whatsapp_verified"]:
            return EligibilityResult(False, "blocked_unverified_number", "blocked", masked, None, "Recipient WhatsApp number is not verified.")
        if rec["opted_out"]:
            return EligibilityResult(False, "blocked_opted_out", "blocked", masked, None, "Recipient has opted out of WhatsApp messages.")
        if not rec["opt_in"]:
            return EligibilityResult(False, "blocked_no_opt_in", "blocked", masked, None, "Recipient has not opted in to WhatsApp messages.")
        if not rec["allowlisted"]:
            return EligibilityResult(False, "blocked_not_allowlisted", "blocked", masked, None, "Recipient is not in the allowed contacts list.")

        # Respect existing messaging budgets (daily, per-case, total cap).
        if int(rec["daily_used"]) >= int(rec["daily_cap"]):
            return EligibilityResult(False, "blocked_daily_budget", "blocked", masked, None, "Daily WhatsApp messaging budget reached.")
        if int(rec["case_daily_used"]) >= int(rec["case_daily_cap"]):
            return EligibilityResult(False, "blocked_case_budget", "blocked", masked, None, "Per-case daily WhatsApp budget reached.")
        if rec["total_cap"] is not None and int(rec["total_used"]) >= int(rec["total_cap"]):
            return EligibilityResult(False, "blocked_total_budget", "blocked", masked, None, "Total WhatsApp send cap reached.")

        # Prevent duplicate email or WhatsApp dispatch for the same flow/cycle.
        existing = set(json.loads(rec["existing_channels_json"] or "[]"))
        if canonical_flow in existing or f"email:{canonical_flow}" in existing or f"whatsapp:{canonical_flow}" in existing:
            return EligibilityResult(False, "blocked_duplicate_dispatch", "blocked", masked, None, "An equivalent email or WhatsApp dispatch already exists for this flow.")

        # Respect Meta 24-hour service window vs approved utility template policy.
        last_in = rec["last_inbound_at"]
        if last_in is not None and 0 <= now_ts - int(last_in) <= SERVICE_WINDOW_SECONDS:
            return EligibilityResult(True, "eligible_free_form_24h", "free_form_24h", masked, None, "Active 24-hour Meta service window available.")

        templates: dict[str, str] = json.loads(rec["approved_templates_json"] or "{}")
        tpl_key = f"{canonical_flow}:{language}"
        tpl_name = templates.get(tpl_key) or templates.get(canonical_flow)
        if tpl_name:
            return EligibilityResult(True, "eligible_template", "approved_template", masked, tpl_name, "Outside 24-hour window; approved utility template available.")

        return EligibilityResult(False, "blocked_no_window_or_template", "blocked", masked, None, "Outside 24-hour service window and no approved template is configured.")

    def enqueue_pending_intent(self, intent: dict) -> dict:
        # Stage 5 NEVER sends a real message; returns pending-adapter receipt only.
        return {
            "enqueued": False,
            "send_executed": False,
            "adapter": "offline_meta_whatsapp",
            "note": "Approved for future dispatch via app.features.whatsapp outbox — no message sent in Stage 5.",
        }


class WhatsAppHandoffStore:
    """Isolated SQLite persistence for Stage 5 handoff intents & immutable delivery/response provenance."""

    def __init__(self, db_path: Path, adapter: WhatsAppHandoffAdapter | None = None) -> None:
        self.db_path = db_path
        self.adapter = adapter or OfflineMetaWhatsAppAdapter(self)
        with self._tx() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS whatsapp_recipients(
                    target_ref TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    verified_e164 TEXT NOT NULL,
                    whatsapp_verified INTEGER NOT NULL DEFAULT 0,
                    opt_in INTEGER NOT NULL DEFAULT 0,
                    opted_out INTEGER NOT NULL DEFAULT 0,
                    allowlisted INTEGER NOT NULL DEFAULT 0,
                    preferred_language TEXT NOT NULL DEFAULT 'en',
                    last_inbound_at INTEGER,
                    approved_templates_json TEXT NOT NULL DEFAULT '{}',
                    daily_used INTEGER NOT NULL DEFAULT 0,
                    daily_cap INTEGER NOT NULL DEFAULT 10,
                    case_daily_used INTEGER NOT NULL DEFAULT 0,
                    case_daily_cap INTEGER NOT NULL DEFAULT 3,
                    total_used INTEGER NOT NULL DEFAULT 0,
                    total_cap INTEGER,
                    existing_channels_json TEXT NOT NULL DEFAULT '[]',
                    updated_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS whatsapp_handoff_intents(
                    intent_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    session_token_hash TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    submission_id TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    transport TEXT NOT NULL,
                    target_type TEXT NOT NULL,
                    target_ref TEXT NOT NULL,
                    case_version INTEGER,
                    cycle_id TEXT,
                    flow_kind TEXT NOT NULL,
                    canonical_flow TEXT NOT NULL,
                    requested_language TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    explicit_channel_consent INTEGER NOT NULL,
                    recipient_masked TEXT,
                    delivery_mode TEXT NOT NULL,
                    template_name TEXT,
                    policy_state TEXT NOT NULL,
                    policy_reason TEXT NOT NULL,
                    review_state TEXT NOT NULL,
                    delivery_status TEXT NOT NULL,
                    latest_response_outcome TEXT,
                    latest_timely_response_outcome TEXT,
                    deadline_epoch INTEGER,
                    send_executed INTEGER NOT NULL DEFAULT 0,
                    proof_verified INTEGER NOT NULL DEFAULT 0,
                    auto_close_allowed INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(session_token_hash, conversation_id, submission_id));
                CREATE TABLE IF NOT EXISTS whatsapp_handoff_events(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    intent_id TEXT NOT NULL REFERENCES whatsapp_handoff_intents(intent_id),
                    event_category TEXT NOT NULL,
                    provider_message_id TEXT,
                    event_status TEXT NOT NULL,
                    is_late INTEGER NOT NULL DEFAULT 0,
                    contradiction_detected INTEGER NOT NULL DEFAULT 0,
                    has_attachment INTEGER NOT NULL DEFAULT 0,
                    detail TEXT,
                    created_at INTEGER NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_wa_handoff_provider_msg
                    ON whatsapp_handoff_events(intent_id, event_category, provider_message_id)
                    WHERE provider_message_id IS NOT NULL;
                CREATE UNIQUE INDEX IF NOT EXISTS idx_wa_active_intent_unique
                    ON whatsapp_handoff_intents(
                        target_ref,
                        COALESCE(case_version, 0),
                        COALESCE(cycle_id, ''),
                        canonical_flow
                    )
                    WHERE review_state IN ('pending_officer_review', 'officer_approved_no_send');
            """)

    @contextmanager
    def _tx(self):
        with closing(sqlite3.connect(self.db_path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def get_recipient_raw(self, target_ref: str) -> dict | None:
        with self._tx() as db:
            row = db.execute("SELECT * FROM whatsapp_recipients WHERE target_ref=?", (target_ref,)).fetchone()
            return dict(row) if row else None

    def seed_recipient(self, payload: dict, *, now_ts: float | None = None) -> dict:
        ref = str(payload.get("target_ref") or "").strip().upper()
        if not CASE_REF_RE.fullmatch(ref):
            raw_ref = str(payload.get("target_ref") or "").strip()
            if not DRAFT_ID_RE.fullmatch(raw_ref):
                raise HTTPException(400, "target_ref must be a valid case ref or draft ID.")
            ref = raw_ref
        acct = str(payload.get("account_id") or "").strip()
        if not acct or not IDENT.fullmatch(acct):
            raise HTTPException(400, "A valid account_id is required.")
        phone = str(payload.get("verified_e164") or "").strip()
        if not E164_RE.fullmatch(phone):
            raise HTTPException(400, "verified_e164 must use E.164 format.")
        lang = str(payload.get("preferred_language") or "en").strip().lower()
        if lang not in ALLOWED_LANGUAGES:
            raise HTTPException(400, "preferred_language must be en, hi, or mr.")
        now = int(time.time() if now_ts is None else now_ts)
        tpls = payload.get("approved_templates") if isinstance(payload.get("approved_templates"), dict) else {}
        existing = payload.get("existing_channels") if isinstance(payload.get("existing_channels"), list) else []
        last_in = payload.get("last_inbound_at")
        last_in_val = int(last_in) if isinstance(last_in, (int, float)) and not isinstance(last_in, bool) else None
        total_cap = payload.get("total_cap")
        total_cap_val = int(total_cap) if isinstance(total_cap, int) and not isinstance(total_cap, bool) else None
        with self._tx() as db:
            db.execute(
                """INSERT OR REPLACE INTO whatsapp_recipients(
                    target_ref, account_id, verified_e164, whatsapp_verified, opt_in, opted_out,
                    allowlisted, preferred_language, last_inbound_at, approved_templates_json,
                    daily_used, daily_cap, case_daily_used, case_daily_cap, total_used, total_cap,
                    existing_channels_json, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ref,
                    acct,
                    phone,
                    1 if payload.get("whatsapp_verified") is True else 0,
                    1 if payload.get("opt_in") is True else 0,
                    1 if payload.get("opted_out") is True else 0,
                    1 if payload.get("allowlisted") is True else 0,
                    lang,
                    last_in_val,
                    json.dumps({str(k): str(v) for k, v in tpls.items()}),
                    int(payload.get("daily_used") or 0),
                    max(0, int(payload.get("daily_cap") if payload.get("daily_cap") is not None else 10)),
                    int(payload.get("case_daily_used") or 0),
                    max(0, int(payload.get("case_daily_cap") if payload.get("case_daily_cap") is not None else 3)),
                    int(payload.get("total_used") or 0),
                    total_cap_val,
                    json.dumps([str(x) for x in existing]),
                    now,
                ),
            )
        return self.state_payload()

    def propose_intent(
        self,
        *,
        session_token_hash: str,
        transport: str,
        conversation_id: str,
        submission_id: str,
        flow_kind: str,
        target_type: str,
        target_ref: str,
        case_version: int | None,
        cycle_id: str | None,
        purpose: str,
        requested_language: str,
        explicit_channel_consent: bool,
        deadline_epoch: int | None,
        now_ts: float | None = None,
    ) -> dict:
        now = int(time.time() if now_ts is None else now_ts)
        canonical_flow = VOICE_TO_CANONICAL_FLOW[flow_kind]
        payload_hash = _canonical_hash(
            {
                "conversation_id": conversation_id,
                "flow_kind": flow_kind,
                "target_type": target_type,
                "target_ref": target_ref,
                "case_version": case_version,
                "cycle_id": cycle_id,
                "purpose": purpose,
                "requested_language": requested_language,
                "explicit_channel_consent": explicit_channel_consent,
            }
        )
        idem_key = f"wa_voice_{_canonical_hash({'t': target_ref, 'v': case_version, 'c': cycle_id, 'f': canonical_flow, 'sub': submission_id})[:24]}"

        if not explicit_channel_consent:
            elig = EligibilityResult(False, "blocked_no_channel_consent", "blocked", None, None, "Explicit channel consent was not granted.")
            review_state = "declined_no_consent"
            delivery_status = "SUPPRESSED"
        else:
            elig = self.adapter.evaluate_eligibility(
                target_ref=target_ref,
                canonical_flow=canonical_flow,
                language=requested_language,
                case_version=case_version,
                cycle_id=cycle_id,
                now_ts=now,
            )
            review_state = "pending_officer_review" if elig.eligible else "blocked_policy"
            delivery_status = "QUEUED" if elig.eligible else "SUPPRESSED"

        intent_id = f"wah_{secrets.token_hex(6)}"
        # Single atomic transaction for dedup + insert (safe against concurrent distinct submission_ids!).
        with self._tx() as db:
            dup = db.execute(
                """SELECT * FROM whatsapp_handoff_intents
                   WHERE session_token_hash=? AND conversation_id=? AND submission_id=?""",
                (session_token_hash, conversation_id, submission_id),
            ).fetchone()
            if dup is not None:
                if not hmac.compare_digest(str(dup["payload_hash"]), payload_hash):
                    raise HTTPException(409, "submission_id already used in this session with a different WhatsApp proposal.")
                return self._format_intent(dict(dup), duplicate=True)

            if review_state == "pending_officer_review":
                active_same = db.execute(
                    """SELECT * FROM whatsapp_handoff_intents
                       WHERE target_ref=? AND COALESCE(case_version, 0)=COALESCE(?, 0)
                         AND COALESCE(cycle_id, '')=COALESCE(?, '') AND canonical_flow=?
                         AND review_state IN ('pending_officer_review', 'officer_approved_no_send')""",
                    (target_ref, case_version, cycle_id, canonical_flow),
                ).fetchone()
                if active_same is not None:
                    out = self._format_intent(dict(active_same), duplicate=True)
                    out["duplicate_reason"] = "active_intent_exists_for_target_flow"
                    return out

            try:
                db.execute(
                    """INSERT INTO whatsapp_handoff_intents(
                        intent_id, idempotency_key, session_token_hash, conversation_id, submission_id,
                        payload_hash, transport, target_type, target_ref, case_version, cycle_id,
                        flow_kind, canonical_flow, requested_language, purpose, explicit_channel_consent,
                        recipient_masked, delivery_mode, template_name, policy_state, policy_reason,
                        review_state, delivery_status, deadline_epoch, send_executed, proof_verified,
                        auto_close_allowed, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,0,?,?)""",
                    (
                        intent_id,
                        idem_key,
                        session_token_hash,
                        conversation_id,
                        submission_id,
                        payload_hash,
                        transport,
                        target_type,
                        target_ref,
                        case_version,
                        cycle_id,
                        flow_kind,
                        canonical_flow,
                        requested_language,
                        purpose,
                        1 if explicit_channel_consent else 0,
                        elig.recipient_masked,
                        elig.delivery_mode,
                        elig.template_name,
                        elig.policy_state,
                        elig.reason,
                        review_state,
                        delivery_status,
                        deadline_epoch,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError:
                active_same = db.execute(
                    """SELECT * FROM whatsapp_handoff_intents
                       WHERE target_ref=? AND COALESCE(case_version, 0)=COALESCE(?, 0)
                         AND COALESCE(cycle_id, '')=COALESCE(?, '') AND canonical_flow=?
                         AND review_state IN ('pending_officer_review', 'officer_approved_no_send')""",
                    (target_ref, case_version, cycle_id, canonical_flow),
                ).fetchone()
                if active_same is not None:
                    out = self._format_intent(dict(active_same), duplicate=True)
                    out["duplicate_reason"] = "active_intent_exists_for_target_flow"
                    return out
                raise HTTPException(409, "Active WhatsApp intent already exists for this target.") from None

            db.execute(
                """INSERT INTO whatsapp_handoff_events(
                    intent_id, event_category, provider_message_id, event_status,
                    is_late, contradiction_detected, has_attachment, detail, created_at
                ) VALUES (?,'intent',NULL,?,0,0,0,?,?)""",
                (intent_id, review_state, f"policy={elig.policy_state} mode={elig.delivery_mode}", now),
            )
            row = db.execute("SELECT * FROM whatsapp_handoff_intents WHERE intent_id=?", (intent_id,)).fetchone()
            return self._format_intent(dict(row), duplicate=False)

    def review_intent(self, intent_id: str, action: str, *, now_ts: float | None = None) -> dict:
        if action not in ("approve_pending_adapter", "reject"):
            raise HTTPException(400, "action must be approve_pending_adapter or reject.")
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            row = db.execute("SELECT * FROM whatsapp_handoff_intents WHERE intent_id=?", (intent_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "WhatsApp handoff intent not found.")
            intent_d = dict(row)
        if action == "approve_pending_adapter":
            if not intent_d["explicit_channel_consent"] or intent_d["review_state"] != "pending_officer_review":
                raise HTTPException(409, "Only consented, policy-eligible pending intents can be approved.")
            # Recheck current recipient consent, opt-in, allowlist, window/template, and budget AT approval time!
            fresh_elig = self.adapter.evaluate_eligibility(
                target_ref=str(intent_d["target_ref"]),
                canonical_flow=str(intent_d["canonical_flow"]),
                language=str(intent_d["requested_language"]),
                case_version=intent_d["case_version"],
                cycle_id=intent_d["cycle_id"],
                now_ts=now,
            )
            if not fresh_elig.eligible:
                with self._tx() as db:
                    db.execute(
                        """UPDATE whatsapp_handoff_intents
                           SET review_state='blocked_policy', delivery_status='SUPPRESSED',
                               policy_state=?, policy_reason=?, updated_at=?
                           WHERE intent_id=?""",
                        (fresh_elig.policy_state, fresh_elig.reason, now, intent_id),
                    )
                    db.execute(
                        """INSERT INTO whatsapp_handoff_events(
                            intent_id, event_category, provider_message_id, event_status,
                            is_late, contradiction_detected, has_attachment, detail, created_at
                        ) VALUES (?,'review',NULL,'blocked_policy',0,0,0,?,?)""",
                        (intent_id, f"Eligibility changed at approval: {fresh_elig.policy_state}", now),
                    )
                raise HTTPException(409, f"Approval blocked: {fresh_elig.reason}")
            receipt = self.adapter.enqueue_pending_intent(intent_d)
            new_state = "officer_approved_no_send"
            detail = str(receipt.get("note") or "Approved for adapter handoff; no send executed.")
        else:
            new_state = "rejected"
            detail = "Rejected by officer review."

        with self._tx() as db:
            db.execute(
                "UPDATE whatsapp_handoff_intents SET review_state=?, updated_at=? WHERE intent_id=?",
                (new_state, now, intent_id),
            )
            db.execute(
                """INSERT INTO whatsapp_handoff_events(
                    intent_id, event_category, provider_message_id, event_status,
                    is_late, contradiction_detected, has_attachment, detail, created_at
                ) VALUES (?,'review',NULL,?,0,0,0,?,?)""",
                (intent_id, new_state, _scrub(detail, limit=240), now),
            )
            updated = db.execute("SELECT * FROM whatsapp_handoff_intents WHERE intent_id=?", (intent_id,)).fetchone()
            return self._format_intent(dict(updated), duplicate=False)

    def record_delivery_event(
        self,
        intent_id: str,
        *,
        provider_message_id: str,
        status: str,
        now_ts: float | None = None,
    ) -> dict:
        clean_status = status.strip().upper()
        if clean_status not in ALLOWED_DELIVERY_STATUSES:
            raise HTTPException(400, f"Unsupported delivery status: {clean_status}")
        if not IDENT.fullmatch(provider_message_id.strip()):
            raise HTTPException(400, "Invalid provider_message_id.")
        now = int(time.time() if now_ts is None else now_ts)
        with self._tx() as db:
            row = db.execute("SELECT * FROM whatsapp_handoff_intents WHERE intent_id=?", (intent_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "WhatsApp handoff intent not found.")
            try:
                db.execute(
                    """INSERT INTO whatsapp_handoff_events(
                        intent_id, event_category, provider_message_id, event_status,
                        is_late, contradiction_detected, has_attachment, detail, created_at
                    ) VALUES (?,'delivery',?,?,0,0,0,?,?)""",
                    (intent_id, provider_message_id.strip(), clean_status, "Delivery event recorded separately from citizen response; proof_verified remains false.", now),
                )
            except sqlite3.IntegrityError:
                return {**self._format_intent(dict(row), duplicate=True), "event_recorded": False}
            if _should_advance_delivery(str(row["delivery_status"]), clean_status):
                db.execute(
                    "UPDATE whatsapp_handoff_intents SET delivery_status=?, updated_at=? WHERE intent_id=?",
                    (clean_status, now, intent_id),
                )
            updated = db.execute("SELECT * FROM whatsapp_handoff_intents WHERE intent_id=?", (intent_id,)).fetchone()
            return {**self._format_intent(dict(updated), duplicate=False), "event_recorded": True}

    def record_response_event(
        self,
        intent_id: str,
        *,
        provider_message_id: str,
        reported_case_ref: str,
        text: str,
        claimed_outcome: str | None = None,
        has_attachment: bool = False,
        prior_voice_outcome: str | None = None,
        now_ts: float | None = None,
    ) -> dict:
        if not IDENT.fullmatch(provider_message_id.strip()):
            raise HTTPException(400, "Invalid provider_message_id.")
        now = int(time.time() if now_ts is None else now_ts)
        safe_text = _scrub(text, limit=300) or ""
        with self._tx() as db:
            row = db.execute("SELECT * FROM whatsapp_handoff_intents WHERE intent_id=?", (intent_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "WhatsApp handoff intent not found.")
            if db.execute(
                "SELECT 1 FROM whatsapp_handoff_events WHERE intent_id=? AND event_category='response' AND provider_message_id=?",
                (intent_id, provider_message_id.strip()),
            ).fetchone():
                return {**self._format_intent(dict(row), duplicate=True), "event_status": "duplicate_ignored"}

            deadline = row["deadline_epoch"]
            is_late = bool(deadline is not None and now > int(deadline))
            contradiction = False

            if reported_case_ref.strip().upper() != str(row["target_ref"]).upper():
                ev_status = "quarantined_wrong_case"
                detail = "Response referenced a different case; quarantined without mutating target intent."
                mutate_latest = False
            elif _INJECTION_RE.search(text or ""):
                ev_status = "quarantined_malicious"
                detail = "Response blocked by prompt-injection safety check."
                mutate_latest = False
            else:
                norm_out = (claimed_outcome or "").strip().lower() or None
                if norm_out == "resolved" and _CONTRADICTION_NEG_RE.search(text or ""):
                    contradiction = True
                if norm_out and prior_voice_outcome and norm_out in ("resolved", "not_resolved") and prior_voice_outcome in ("resolved", "not_resolved") and norm_out != prior_voice_outcome:
                    contradiction = True

                if contradiction:
                    ev_status = "late_contradiction_pending_review" if is_late else "contradiction_pending_review"
                    detail = f"Conflicting/contradictory response ({norm_out or 'text'}); voice={prior_voice_outcome or 'none'}. Flagged for officer review."
                elif has_attachment and not norm_out:
                    ev_status = "late_attachment_unverified_pending_review" if is_late else "attachment_unverified_pending_review"
                    detail = "Attachment received — stored as unverified evidence pending officer review."
                elif norm_out:
                    ev_status = f"late_{norm_out}_pending_review" if is_late else f"{norm_out}_pending_review"
                    detail = safe_text or f"Response outcome: {norm_out}"
                else:
                    ev_status = "late_response_pending_review" if is_late else "response_pending_review"
                    detail = safe_text or "Citizen response received pending officer review."
                mutate_latest = True

            db.execute(
                """INSERT INTO whatsapp_handoff_events(
                    intent_id, event_category, provider_message_id, event_status,
                    is_late, contradiction_detected, has_attachment, detail, created_at
                ) VALUES (?,'response',?,?,?,?,?,?,?)""",
                (
                    intent_id,
                    provider_message_id.strip(),
                    ev_status,
                    1 if is_late else 0,
                    1 if contradiction else 0,
                    1 if has_attachment else 0,
                    detail,
                    now,
                ),
            )
            if mutate_latest:
                # Never let a late response overwrite a recorded timely outcome, and NEVER auto-close or mark proof_verified!
                if is_late:
                    db.execute(
                        "UPDATE whatsapp_handoff_intents SET latest_response_outcome=COALESCE(latest_response_outcome, ?), updated_at=? WHERE intent_id=?",
                        (ev_status, now, intent_id),
                    )
                else:
                    db.execute(
                        """UPDATE whatsapp_handoff_intents
                           SET latest_response_outcome=?, latest_timely_response_outcome=?, updated_at=?
                           WHERE intent_id=?""",
                        (ev_status, ev_status, now, intent_id),
                    )
            updated = db.execute("SELECT * FROM whatsapp_handoff_intents WHERE intent_id=?", (intent_id,)).fetchone()
            return {
                **self._format_intent(dict(updated), duplicate=False),
                "event_status": ev_status,
                "is_late": is_late,
                "contradiction_detected": contradiction,
                "proof_verified": False,
                "auto_close_allowed": False,
            }

    def _format_intent(self, d: dict, *, duplicate: bool) -> dict:
        return {
            "accepted": True,
            "duplicate": duplicate,
            "intent_id": d["intent_id"],
            "idempotency_key": d["idempotency_key"],
            "transport": d["transport"],
            "target_type": d["target_type"],
            "target_ref": d["target_ref"],
            "case_version": d["case_version"],
            "cycle_id": d["cycle_id"],
            "flow_kind": d["flow_kind"],
            "canonical_flow": d["canonical_flow"],
            "requested_language": d["requested_language"],
            "purpose": d["purpose"],
            "explicit_channel_consent": bool(d["explicit_channel_consent"]),
            "recipient_masked": d["recipient_masked"],
            "delivery_mode": d["delivery_mode"],
            "template_name": d["template_name"],
            "policy_state": d["policy_state"],
            "policy_reason": d["policy_reason"],
            "review_state": d["review_state"],
            "delivery_status": d["delivery_status"],
            "latest_response_outcome": d["latest_response_outcome"],
            "latest_timely_response_outcome": d["latest_timely_response_outcome"],
            "send_executed": False,
            "proof_verified": False,
            "auto_close_allowed": False,
            "created_at": int(d["created_at"]),
            "updated_at": int(d["updated_at"]),
        }

    def state_payload(self) -> dict:
        with self._tx() as db:
            recipients = [
                {
                    "target_ref": r["target_ref"],
                    "account_id": r["account_id"],
                    "verified_phone": _mask_e164(r["verified_e164"]),
                    "whatsapp_verified": bool(r["whatsapp_verified"]),
                    "opt_in": bool(r["opt_in"]),
                    "opted_out": bool(r["opted_out"]),
                    "allowlisted": bool(r["allowlisted"]),
                    "preferred_language": r["preferred_language"],
                    "last_inbound_at": r["last_inbound_at"],
                    "daily_used": int(r["daily_used"]),
                    "daily_cap": int(r["daily_cap"]),
                    "case_daily_used": int(r["case_daily_used"]),
                    "case_daily_cap": int(r["case_daily_cap"]),
                    "existing_channels": json.loads(r["existing_channels_json"] or "[]"),
                }
                for r in db.execute("SELECT * FROM whatsapp_recipients ORDER BY updated_at DESC LIMIT 30").fetchall()
            ]
            intents = [
                self._format_intent(dict(r), duplicate=False)
                for r in db.execute("SELECT * FROM whatsapp_handoff_intents ORDER BY updated_at DESC LIMIT 40").fetchall()
            ]
            events = [
                {
                    "id": int(r["id"]),
                    "intent_id": r["intent_id"],
                    "event_category": r["event_category"],
                    "provider_message_id": r["provider_message_id"],
                    "event_status": r["event_status"],
                    "is_late": bool(r["is_late"]),
                    "contradiction_detected": bool(r["contradiction_detected"]),
                    "has_attachment": bool(r["has_attachment"]),
                    "detail": r["detail"],
                    "created_at": int(r["created_at"]),
                }
                for r in db.execute("SELECT * FROM whatsapp_handoff_events ORDER BY id DESC LIMIT 80").fetchall()
            ]
        # Group intents + events by case/draft ref for unified console review.
        by_case: dict[str, dict] = {}
        ev_by_intent: dict[str, list[dict]] = {}
        for ev in events:
            ev_by_intent.setdefault(ev["intent_id"], []).append(ev)
        for it in intents:
            bucket = by_case.setdefault(it["target_ref"], {"target_ref": it["target_ref"], "intents": []})
            bucket["intents"].append({**it, "events": ev_by_intent.get(it["intent_id"], [])})
        return {
            "send_enabled": False,
            "mode": "offline_adapter_no_send",
            "recipients": recipients,
            "intents": intents,
            "grouped_by_case": list(by_case.values()),
        }


def register_whatsapp_handoff_routes(
    console: FastAPI,
    receiver: FastAPI,
    store: WhatsAppHandoffStore,
    *,
    tool_secret: str | None,
    resolve_any_voice_session: Callable[..., tuple[dict | None, int, str]],
    audit_log: Callable[..., None],
    read_json_bounded: Callable[..., object],
    clock: Callable[[], float],
) -> None:
    """Mount Stage 5 WhatsApp handoff routes (shared tool on 8766; review/test controls on 8765)."""

    def _require_tool_key(request: Request) -> None:
        if not tool_secret:
            audit_log(tool_name="whatsapp_propose", outcome="tool_secret_unconfigured", http_status=503, now_ts=clock())
            raise HTTPException(503, "Voice tool endpoint is not configured.")
        provided = (request.headers.get("x-voice-tool-key") or "").strip()
        if not provided or not hmac.compare_digest(provided.encode(), tool_secret.encode()):
            audit_log(tool_name="whatsapp_propose", outcome="unauthorized_tool_key", http_status=401, now_ts=clock())
            raise HTTPException(401, "Unauthorized tool request.")

    @receiver.post("/voice/tools/whatsapp/propose")
    async def propose_whatsapp_handoff(request: Request):
        _require_tool_key(request)
        payload = await read_json_bounded(request, max_bytes=32_000)  # type: ignore[misc]
        unknown = set(payload.keys()) - _PROPOSE_ALLOWED_KEYS
        if unknown:
            audit_log(tool_name="whatsapp_propose", outcome="unexpected_parameters", http_status=400, detail=f"keys={sorted(unknown)}", now_ts=clock())
            raise HTTPException(400, "Unexpected parameters in WhatsApp handoff proposal.")

        sub_id = str(payload.get("submission_id") or "").strip()
        if not sub_id or not IDENT.fullmatch(sub_id):
            raise HTTPException(400, "A valid submission_id is required.")
        cid = str(payload.get("conversation_id") or "").strip()
        if not cid or not IDENT.fullmatch(cid):
            raise HTTPException(400, "A valid conversation_id is required.")
        raw_sid = payload.get("call_sid")
        call_sid = raw_sid.strip() if isinstance(raw_sid, str) and raw_sid.strip() else None

        flow_kind = str(payload.get("flow_kind") or "").strip().lower()
        if flow_kind not in VOICE_TO_CANONICAL_FLOW:
            raise HTTPException(400, "flow_kind must be evidence_request, verification_request, or case_update.")
        target_type = str(payload.get("target_type") or "case").strip().lower()
        if target_type not in ALLOWED_TARGET_TYPES:
            raise HTTPException(400, "target_type must be case or draft.")
        raw_ref = str(payload.get("target_ref") or "").strip()
        if target_type == "case":
            target_ref = raw_ref.upper()
            if not CASE_REF_RE.fullmatch(target_ref):
                raise HTTPException(400, "A valid case target_ref is required.")
            raw_ver = payload.get("case_version")
            if isinstance(raw_ver, bool) or raw_ver is None:
                raise HTTPException(400, "case_version is required for case handoffs.")
            try:
                case_version = int(raw_ver)
            except (TypeError, ValueError):
                raise HTTPException(400, "case_version must be a positive integer.") from None
            if case_version < 1:
                raise HTTPException(400, "case_version must be a positive integer.")
        else:
            if not DRAFT_ID_RE.fullmatch(raw_ref):
                raise HTTPException(400, "A valid draft_id target_ref is required.")
            target_ref = raw_ref
            case_version = None

        raw_cycle = payload.get("cycle_id")
        cycle_id = raw_cycle.strip() if isinstance(raw_cycle, str) and raw_cycle.strip() else None
        if target_type == "case" and flow_kind == "verification_request" and (not cycle_id or not IDENT.fullmatch(cycle_id)):
            raise HTTPException(400, "cycle_id is required for verification_request handoffs.")

        raw_purpose = payload.get("purpose")
        if not isinstance(raw_purpose, str) or not raw_purpose.strip():
            raise HTTPException(400, "A clear structured purpose is required.")
        if _INJECTION_RE.search(raw_purpose):
            audit_log(tool_name="whatsapp_propose", outcome="prompt_injection_blocked", http_status=400, conversation_id=cid, call_sid=call_sid, now_ts=clock())
            raise HTTPException(400, "Purpose blocked by prompt-injection safety check.")
        purpose = _scrub(raw_purpose, limit=300) or ""

        lang = str(payload.get("requested_language") or "en").strip().lower()
        if lang not in ALLOWED_LANGUAGES:
            raise HTTPException(400, "requested_language must be en, hi, or mr.")

        raw_dl = payload.get("deadline_epoch")
        deadline_epoch = int(raw_dl) if isinstance(raw_dl, int) and not isinstance(raw_dl, bool) else None

        # Provider-compatible auth contract: accept EXACTLY ONE nonempty capability header
        # across the two server-bound headers (X-Voice-Objective-Cap / X-Voice-Inbound-Cap)
        # or legacy X-Voice-Session-Cap. Never require the LLM to pick secrets.
        obj_hdr = (request.headers.get("x-voice-objective-cap") or "").strip()
        inb_hdr = (request.headers.get("x-voice-inbound-cap") or "").strip()
        leg_hdr = (request.headers.get("x-voice-session-cap") or "").strip()
        provided_caps = [(name, val) for name, val in (("objective", obj_hdr), ("inbound", inb_hdr), ("legacy", leg_hdr)) if val]
        if len(provided_caps) == 0:
            audit_log(tool_name="whatsapp_propose", outcome="missing_session_capability", http_status=401, conversation_id=cid, call_sid=call_sid, now_ts=clock())
            raise HTTPException(401, "Missing session capability header.")
        if len(provided_caps) > 1:
            audit_log(tool_name="whatsapp_propose", outcome="ambiguous_session_capabilities", http_status=400, conversation_id=cid, call_sid=call_sid, now_ts=clock())
            raise HTTPException(400, "Provide exactly one nonempty capability header.")
        cap_hint, raw_cap = provided_caps[0]
        sess, code, reason = resolve_any_voice_session(
            cap_hint=cap_hint,
            raw_cap=raw_cap,
            conversation_id=cid,
            call_sid=call_sid,
            target_type=target_type,
            target_ref=target_ref,
            case_version=case_version,
            cycle_id=cycle_id,
            now_ts=clock(),
        )
        if code != 200 or sess is None:
            audit_log(tool_name="whatsapp_propose", outcome=reason, http_status=code, conversation_id=cid, call_sid=call_sid, now_ts=clock())
            raise HTTPException(code, f"Session denied: {reason}.")

        explicit_consent = payload.get("explicit_channel_consent") is True
        try:
            res = store.propose_intent(
                session_token_hash=sess["token_hash"],
                transport=sess["transport"],
                conversation_id=cid,
                submission_id=sub_id,
                flow_kind=flow_kind,
                target_type=target_type,
                target_ref=target_ref,
                case_version=case_version,
                cycle_id=cycle_id,
                purpose=purpose,
                requested_language=lang,
                explicit_channel_consent=explicit_consent,
                deadline_epoch=deadline_epoch if deadline_epoch is not None else sess.get("deadline_epoch"),
                now_ts=clock(),
            )
        except HTTPException as exc:
            audit_log(tool_name="whatsapp_propose", outcome="proposal_rejected", http_status=exc.status_code, transport=sess["transport"], conversation_id=cid, call_sid=call_sid, detail=str(exc.detail), now_ts=clock())
            raise
        audit_log(
            tool_name="whatsapp_propose",
            outcome="duplicate_ignored" if res["duplicate"] else res["review_state"],
            http_status=200,
            transport=sess["transport"],
            conversation_id=cid,
            call_sid=call_sid,
            detail=f"target={target_ref} flow={flow_kind} policy={res['policy_state']} send=false",
            now_ts=clock(),
        )
        return res

    # ---- Private console port 8765 (never tunnelled) ----

    @console.get("/voice/whatsapp/state")
    def whatsapp_state():
        return store.state_payload()

    @console.post("/voice/whatsapp/recipients")
    async def seed_wa_recipient(request: Request):
        payload = await read_json_bounded(request, max_bytes=32_000)  # type: ignore[misc]
        return store.seed_recipient(payload, now_ts=clock())

    @console.post("/voice/whatsapp/intents/{intent_id}/review")
    async def review_wa_intent(intent_id: str, request: Request):
        payload = await read_json_bounded(request, max_bytes=32_000)  # type: ignore[misc]
        return store.review_intent(intent_id, str(payload.get("action") or "").strip(), now_ts=clock())

    @console.post("/voice/whatsapp/intents/{intent_id}/simulate-delivery")
    async def simulate_wa_delivery(intent_id: str, request: Request):
        payload = await read_json_bounded(request, max_bytes=32_000)  # type: ignore[misc]
        return store.record_delivery_event(
            intent_id,
            provider_message_id=str(payload.get("provider_message_id") or "").strip(),
            status=str(payload.get("status") or "").strip(),
            now_ts=clock(),
        )

    @console.post("/voice/whatsapp/intents/{intent_id}/simulate-response")
    async def simulate_wa_response(intent_id: str, request: Request):
        payload = await read_json_bounded(request, max_bytes=32_000)  # type: ignore[misc]
        return store.record_response_event(
            intent_id,
            provider_message_id=str(payload.get("provider_message_id") or "").strip(),
            reported_case_ref=str(payload.get("reported_case_ref") or "").strip(),
            text=str(payload.get("text") or ""),
            claimed_outcome=str(payload.get("claimed_outcome") or "") or None,
            has_attachment=payload.get("has_attachment") is True,
            prior_voice_outcome=str(payload.get("prior_voice_outcome") or "") or None,
            now_ts=clock(),
        )
