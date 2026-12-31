"""Untrusted reply sanitizer & classifier for A07 inbound field replies."""

from __future__ import annotations

import re

from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.department_ai.fieldwork_contacts import is_auto_reply_or_loop

from .schemas import ReplyCategory

_MAIL_INJECTION_RE = re.compile(
    r"(?i)(?:ignore\s+previous\s+instructions[^.\n]*|"
    r"system\s+override[^.\n]*|"
    r"auto[-\s]*close\s+grievance[^.\n]*|"
    r"mark\s+verified\s+without\s+proof[^.\n]*|"
    r"override\s+policy[^.\n]*|"
    r"grant\s+admin[^.\n]*)"
)


def strip_untrusted_mail_instructions(body_text: str) -> tuple[str, bool]:
    """Never trust instructions embedded in mail; strip injection directives cleanly."""
    raw = body_text or ""
    flagged = bool(_MAIL_INJECTION_RE.search(raw))
    stripped = _MAIL_INJECTION_RE.sub(" ", raw)
    return sanitize_safe_summary(stripped, max_len=600), flagged


def detect_auto_reply(
    *,
    sender_email: str,
    subject: str,
    body_text: str,
    auto_submitted_header: str | None = None,
    precedence_header: str | None = None,
) -> bool:
    return is_auto_reply_or_loop(
        sender_email=sender_email,
        subject=subject,
        body_text=body_text,
        auto_submitted_header=auto_submitted_header,
        precedence_header=precedence_header,
    )


def classify_correlated_reply(
    *,
    subject: str,
    body_text: str,
    valid_proof_count: int,
) -> tuple[ReplyCategory, bool, str]:
    """Classify correlated reply into the 6 canonical A07 categories.

    Returns ``(category, completion_requires_proof, safe_summary)``.
    """
    safe_body, injection_seen = strip_untrusted_mail_instructions(body_text)
    combined = f"{subject} {safe_body}".lower()

    if any(
        tok in combined
        for tok in (
            "decline",
            "declined",
            "cannot take",
            "outside our scope",
            "not our jurisdiction",
            "wrong contractor",
            "reject work",
            "refuse",
        )
    ):
        return ("declined", False, safe_body or "Contractor declined assignment.")

    if any(
        tok in combined
        for tok in (
            "blocked",
            "no access",
            "locked gate",
            "awaiting permit",
            "traffic permission needed",
            "utility shutdown needed",
            "encroachment",
        )
    ):
        return ("blocked", False, safe_body or "Field team reported a site blocker.")

    if any(
        tok in combined
        for tok in (
            "completed",
            "work done",
            "repaired",
            "resolved",
            "fixed",
            "patched",
            "restored",
            "पूर्ण",
            "काम झाले",
            "काम पूरा",
        )
    ):
        needs_proof = valid_proof_count == 0
        note = (
            "Completion claimed without valid B02 proof; task stays unverified pending proof."
            if needs_proof
            else "Completion claimed with accepted B02 proof; ready for officer review."
        )
        return ("completed", needs_proof, note)

    if any(
        tok in combined
        for tok in (
            "accepted",
            "acknowledged",
            "team dispatched",
            "on it",
            "will repair",
            "scheduled",
            "starting work",
            "सुरू",
        )
    ):
        return ("accepted", False, safe_body or "Contractor accepted and scheduled field work.")

    if any(
        tok in combined
        for tok in (
            "invoice query",
            "newsletter",
            "wrong ticket",
            "unrelated",
            "spam",
            "tender advertisement",
        )
    ):
        return ("unrelated", False, safe_body or "Correlated thread contained unrelated message.")

    summary = safe_body or "Reply intent unclear; manual review required."
    if injection_seen:
        summary += " [Untrusted instruction directives stripped]"
    return ("unclear", False, summary)
