"""Deterministic WhatsApp reply correlators for contractors & citizen verification.

Reuses existing `inspect_untrusted_text` prompt-injection protection and keeps:
- Shared phone numbers / simultaneous open cases strictly unambiguous (never guesses!).
- Contractor acknowledgements, ETA, progress, completion claims, and verified proof distinct.
- Citizen YES/NO localized (EN/HI/MR), button payloads bound to exact cycle, ambiguous text
  routed to clarification, late responses separated, and physical/sensitive never auto-closed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.features.ai_case.guardrails import inspect_untrusted_text

TRACKING_REF_RE = re.compile(r"\bLS-\d{4}-[A-Z0-9]{4,12}\b", re.IGNORECASE)
VERIFY_PAYLOAD_RE = re.compile(r"^verify:([A-Za-z0-9._-]+):(YES|NO)$", re.IGNORECASE)

_YES_TOKENS = frozenset({"yes", "y", "resolved", "fixed", "done", "ok", "हो", "होय", "हाँ", "हां", "हा"})
_NO_TOKENS = frozenset({"no", "n", "not resolved", "unresolved", "still broken", "नाही", "नहीं", "नही"})
_ETA_RE = re.compile(r"\b(eta|by\s+(?:tomorrow|monday|tuesday|wednesday|thursday|friday|\d{1,2}\s*(?:am|pm))|within\s+\d+\s*(?:hours?|days?))\b", re.IGNORECASE)
_PROGRESS_RE = re.compile(r"\b(in\s+progress|work\s+started|crew\s+on\s+site|repairing|excavation)\b", re.IGNORECASE)
_CLAIM_RE = re.compile(r"\b(fixed|resolved|completed|repaired|done|finished|restored)\b", re.IGNORECASE)
_ACK_RE = re.compile(r"\b(received|noted|acknowledged|ok\s+sir|will\s+check|assigned)\b", re.IGNORECASE)


@dataclass(frozen=True)
class OpenContractorDispatch:
    case_id: str
    tracking_ref: str
    work_order_task_id: str
    epoch: int
    case_version: int
    outbound_message_sids: frozenset[str]
    contact_e164: str


@dataclass(frozen=True)
class ContractorCorrelationResult:
    outcome: Literal[
        "correlated",
        "ambiguous_ask_ref",
        "prompt_injection_blocked",
        "unmatched_sender_or_case",
        "late_reply_stale_epoch",
    ]
    matched: OpenContractorDispatch | None
    reply_stage: Literal[
        "acknowledgment",
        "eta_update",
        "work_in_progress",
        "claimed_completion",
        "unrelated_or_off_topic",
        "prompt_injection_blocked",
    ]
    proof_verified: Literal[False] = False  # NEVER auto-certify proof from WhatsApp message/media!
    clarification_prompt: str | None = None
    reason: str = ""


def classify_contractor_reply_stage(body_text: str) -> tuple[str, bool]:
    """Classify inbound contractor text safely (claim != verified proof)."""
    text = (body_text or "").strip()
    if not text:
        return ("unrelated_or_off_topic", False)
    guard = inspect_untrusted_text(text)
    if not guard.allowed:
        return ("prompt_injection_blocked", True)
    if _ETA_RE.search(text):
        return ("eta_update", False)
    if _PROGRESS_RE.search(text):
        return ("work_in_progress", False)
    if _CLAIM_RE.search(text):
        return ("claimed_completion", False)
    if _ACK_RE.search(text):
        return ("acknowledgment", False)
    return ("unrelated_or_off_topic", False)


def correlate_contractor_reply(
    *,
    sender_e164: str,
    body_text: str,
    original_replied_sid: str | None,
    open_dispatches: list[OpenContractorDispatch],
    expected_epoch_by_case: dict[str, int] | None = None,
) -> ContractorCorrelationResult:
    """Correlate contractor WhatsApp reply strictly by reply SID / sender / exact case ref."""
    stage, blocked = classify_contractor_reply_stage(body_text)
    if blocked:
        return ContractorCorrelationResult(
            outcome="prompt_injection_blocked",
            matched=None,
            reply_stage="prompt_injection_blocked",
            reason="Prompt-injection cues blocked before workflow mutation.",
        )

    sender_matches = [d for d in open_dispatches if d.contact_e164 == sender_e164]
    if not sender_matches:
        return ContractorCorrelationResult(
            outcome="unmatched_sender_or_case",
            matched=None,
            reply_stage=stage,  # type: ignore[arg-type]
            reason="Sender phone number is not linked to any open authorized dispatch.",
        )

    selected: OpenContractorDispatch | None = None
    # 1. Exact provider reply-to MessageSid match.
    if original_replied_sid:
        sid_hits = [d for d in sender_matches if original_replied_sid in d.outbound_message_sids]
        if len(sid_hits) == 1:
            selected = sid_hits[0]

    # 2. Explicit tracking ref in message body.
    if selected is None:
        refs_in_text = {r.upper() for r in TRACKING_REF_RE.findall(body_text or "")}
        if refs_in_text:
            ref_hits = [d for d in sender_matches if d.tracking_ref.upper() in refs_in_text]
            if len(ref_hits) == 1:
                selected = ref_hits[0]
            elif len(ref_hits) > 1:
                return ContractorCorrelationResult(
                    outcome="ambiguous_ask_ref",
                    matched=None,
                    reply_stage=stage,  # type: ignore[arg-type]
                    clarification_prompt="Multiple open cases matched. Please reply with one exact tracking reference (e.g. LS-2026-XXXXX).",
                    reason="Multiple tracking references matched open dispatches.",
                )

    # 3. Single unambiguous open dispatch for this verified sender.
    if selected is None:
        if len(sender_matches) == 1:
            selected = sender_matches[0]
        else:
            ref_list = ", ".join(d.tracking_ref for d in sender_matches[:5])
            return ContractorCorrelationResult(
                outcome="ambiguous_ask_ref",
                matched=None,
                reply_stage=stage,  # type: ignore[arg-type]
                clarification_prompt=f"Please reply with the exact case reference ({ref_list}) so we route your update accurately.",
                reason="Shared phone number has multiple simultaneous open cases; refusing to guess.",
            )

    # Reject stale-epoch reply cleanly (retain for review, never mutate current state).
    if expected_epoch_by_case:
        live_ep = expected_epoch_by_case.get(selected.case_id)
        if live_ep is not None and selected.epoch < live_ep:
            return ContractorCorrelationResult(
                outcome="late_reply_stale_epoch",
                matched=selected,
                reply_stage=stage,  # type: ignore[arg-type]
                reason=f"Reply belongs to stale epoch {selected.epoch} (current={live_ep}).",
            )

    return ContractorCorrelationResult(
        outcome="correlated",
        matched=selected,
        reply_stage=stage,  # type: ignore[arg-type]
        reason="Unambiguously correlated to single open work order dispatch.",
    )


@dataclass(frozen=True)
class PendingVerificationCycle:
    cycle_id: str
    grievance_id: str
    tracking_ref: str
    citizen_user_id: str
    citizen_e164: str
    epoch: int
    citizen_due_at: datetime
    outbound_message_sids: frozenset[str]


@dataclass(frozen=True)
class CitizenVerificationParseResult:
    outcome: Literal[
        "recorded_resolved",
        "recorded_not_resolved",
        "late_response_stored_separately",
        "clarification_required",
        "ambiguous_multiple_cycles",
        "unmatched_sender",
        "prompt_injection_blocked",
    ]
    cycle: PendingVerificationCycle | None
    canonical_feedback: Literal["resolved", "not_resolved"] | None
    counts_toward_deadline: bool
    clarification_prompt: str | None = None
    reason: str = ""


def _parse_yes_no_text(body_text: str) -> Literal["YES", "NO", "AMBIGUOUS"]:
    cleaned = " ".join((body_text or "").strip().lower().split()).strip(".!।")
    # Remove embedded tracking ref if citizen echoed it alongside YES/NO.
    cleaned = " ".join(TRACKING_REF_RE.sub("", cleaned).strip().split()).strip(".,:!।-")
    if cleaned in _YES_TOKENS:
        return "YES"
    if cleaned in _NO_TOKENS:
        return "NO"
    return "AMBIGUOUS"


def correlate_citizen_verification_reply(
    *,
    sender_e164: str,
    body_text: str,
    button_payload: str | None,
    original_replied_sid: str | None,
    received_at: datetime,
    pending_cycles: list[PendingVerificationCycle],
) -> CitizenVerificationParseResult:
    """Map citizen WhatsApp YES/NO reply strictly to exact citizen, grievance, and cycle."""
    if body_text and not inspect_untrusted_text(body_text).allowed:
        return CitizenVerificationParseResult(
            outcome="prompt_injection_blocked",
            cycle=None,
            canonical_feedback=None,
            counts_toward_deadline=False,
            reason="Prompt-injection cues rejected.",
        )

    sender_cycles = [c for c in pending_cycles if c.citizen_e164 == sender_e164]
    if not sender_cycles:
        return CitizenVerificationParseResult(
            outcome="unmatched_sender",
            cycle=None,
            canonical_feedback=None,
            counts_toward_deadline=False,
            reason="No active verification cycle found for this verified WhatsApp number.",
        )

    selected: PendingVerificationCycle | None = None
    answer: Literal["YES", "NO", "AMBIGUOUS"] = "AMBIGUOUS"

    # 1. Exact quick-reply button payload: verify:{cycle_id}:{YES|NO}
    if button_payload:
        m = VERIFY_PAYLOAD_RE.match(button_payload.strip())
        if m:
            target_cycle_id, btn_ans = m.group(1), m.group(2).upper()
            hits = [c for c in sender_cycles if c.cycle_id == target_cycle_id]
            if len(hits) == 1:
                selected = hits[0]
                answer = "YES" if btn_ans == "YES" else "NO"

    # 2. Reply context (OriginalRepliedMessageSid)
    if selected is None and original_replied_sid:
        hits = [c for c in sender_cycles if original_replied_sid in c.outbound_message_sids]
        if len(hits) == 1:
            selected = hits[0]

    # 3. Tracking ref inside text
    if selected is None:
        refs = {r.upper() for r in TRACKING_REF_RE.findall(body_text or "")}
        if refs:
            hits = [c for c in sender_cycles if c.tracking_ref.upper() in refs]
            if len(hits) == 1:
                selected = hits[0]

    # 4. Standalone YES/NO accepted ONLY if exactly one eligible pending cycle exists.
    if selected is None:
        if len(sender_cycles) == 1:
            selected = sender_cycles[0]
        else:
            ref_list = ", ".join(c.tracking_ref for c in sender_cycles[:5])
            return CitizenVerificationParseResult(
                outcome="ambiguous_multiple_cycles",
                cycle=None,
                canonical_feedback=None,
                counts_toward_deadline=False,
                clarification_prompt=f"You have multiple pending checks ({ref_list}). Reply with the case reference followed by YES or NO.",
                reason="Standalone reply rejected because multiple pending verification cycles exist.",
            )

    if answer == "AMBIGUOUS":
        answer = _parse_yes_no_text(body_text)

    if answer == "AMBIGUOUS":
        return CitizenVerificationParseResult(
            outcome="clarification_required",
            cycle=selected,
            canonical_feedback=None,
            counts_toward_deadline=False,
            clarification_prompt=(
                f"LokSuno | {selected.tracking_ref}. Please reply YES (resolved) or NO (not resolved), "
                "or choose Unsure in the citizen portal."
            ),
            reason="Ambiguous reply text; never inferred as consent.",
        )

    is_late = received_at > selected.citizen_due_at
    if is_late:
        return CitizenVerificationParseResult(
            outcome="late_response_stored_separately",
            cycle=selected,
            canonical_feedback="resolved" if answer == "YES" else "not_resolved",
            counts_toward_deadline=False,
            reason="Response arrived after cycle deadline; stored separately for review.",
        )

    return CitizenVerificationParseResult(
        outcome="recorded_resolved" if answer == "YES" else "recorded_not_resolved",
        cycle=selected,
        canonical_feedback="resolved" if answer == "YES" else "not_resolved",
        counts_toward_deadline=True,
        reason="Mapped unambiguously to active verification cycle within deadline.",
    )
