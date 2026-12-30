"""Localized (EN/HI/MR) structured WhatsApp message builders & shared work-order content model.

Design invariants:
- One shared, typed, case-grounded `WorkOrderMessageContent` used by both WhatsApp-only
  and Email+WhatsApp coordination paths.
- Mobile-readable WhatsApp messages with headings & newlines (never a flattened paragraph).
- Strictly grounded in canonical case/work-order/policy fields: NEVER hallucinates findings,
  repair causes, street addresses, dates, or verified proof.
- Sensitive / identity-hiding cases omit precise locations and personal identifiers; secrets
  are always redacted via `redact_secrets`.
- Officers may edit the rendered preview before approval; whatever they approve is persisted
  and sent verbatim.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from app.features.ai_case.guardrails import redact_secrets
from app.features.grievance_messages import citizen_message
from app.features.whatsapp.schemas import MilestoneEventKind, SupportedLang

# Exact utility template keys (actual Meta/Twilio Content SIDs live strictly in runtime env).
TEMPLATE_KEYS = ("contractor_coordination", "citizen_verification", "milestone_notification")
_IST = ZoneInfo("Asia/Kolkata")
_MAX_WA_BODY_CHARS = 1600


class WorkOrderMessageContent(BaseModel):
    """Typed, case-grounded work-order content shared across WhatsApp-only & Email+WhatsApp."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tracking_ref: str
    work_order_id: str
    department_code: str
    department_name: str
    priority: str
    allowed_location: str
    reported_issue: str
    verified_facts: str
    cause_to_investigate: str
    authorized_action: str
    evidence_required: str
    sla_deadline_label: str
    lang: SupportedLang = "en"
    is_sensitive: bool = False
    identity_hiding: bool = False


def format_sla_deadline_ist(value: datetime | str | None) -> str:
    """Format an actual persisted deadline timestamp in IST, or 'Not set' if missing."""
    if value is None:
        return "Not set"
    dt: datetime | None = None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=UTC)
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            return redact_secrets(value.strip())[:48]
    if dt is None:
        return "Not set"
    return dt.astimezone(_IST).strftime("%d %b %Y, %H:%M IST")


def _clean_multiline(text: str, *, max_len: int) -> str:
    """Collapse internal horizontal whitespace while keeping intentional line breaks."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    compact = "\n".join(line for line in lines if line)
    return redact_secrets(compact)[:max_len].strip()


def _safe_location(
    *,
    broad_locality: str | None,
    broad_taluka: str | None,
    is_sensitive: bool,
    identity_hiding: bool,
    lang: SupportedLang,
) -> str:
    if is_sensitive or identity_hiding:
        if lang == "mr":
            return "प्रतिबंधित (संवेदनशील प्रकरण)"
        if lang == "hi":
            return "प्रतिबंधित (संवेदनशील मामला)"
        return "Restricted (sensitive case)"
    parts = [p.strip() for p in (broad_locality, broad_taluka) if p and p.strip()]
    # Deduplicate when locality already contains taluka identically.
    deduped: list[str] = []
    for p in parts:
        if p.lower() not in {x.lower() for x in deduped}:
            deduped.append(p)
    if not deduped:
        return "Not specified"
    return redact_secrets(", ".join(deduped))[:120]


def _default_verified_facts(lang: SupportedLang) -> str:
    if lang == "mr":
        return "नागरिक तक्रार नोंदवली आहे. प्रत्यक्ष पाहणी अद्याप बाकी; कोणताही पडताळलेला पुरावा नाही."
    if lang == "hi":
        return "नागरिक शिकायत दर्ज है। स्थल निरीक्षण अभी बाकी है; कोई सत्यापित प्रमाण उपलब्ध नहीं है।"
    return "Citizen report logged. Field inspection not yet completed; no verified repair proof on file."


def _default_cause_to_investigate(lang: SupportedLang) -> str:
    if lang == "mr":
        return "प्रत्यक्ष जागेवर स्थिती व कारण तपासून निश्चित करा (अद्याप पडताळलेले नाही)."
    if lang == "hi":
        return "स्थल पर वास्तविक स्थिति और कारण की जांच कर पुष्टि करें (अभी सत्यापित नहीं)।"
    return "Confirm actual site condition and cause on inspection (not yet verified)."


def build_work_order_content(
    *,
    tracking_ref: str,
    work_order_id: str,
    department_code: str,
    department_name: str,
    priority: str,
    title: str,
    public_summary: str | None = None,
    broad_taluka: str | None = None,
    broad_locality: str | None = None,
    work_order_title: str | None = None,
    evidence_required: str | None = None,
    verified_facts: str | None = None,
    cause_to_investigate: str | None = None,
    sla_due_at: datetime | str | None = None,
    lang: str | None = "en",
    is_sensitive: bool = False,
    identity_hiding: bool = False,
) -> WorkOrderMessageContent:
    """Build one grounded, redacted `WorkOrderMessageContent` from canonical case & policy."""
    norm_lang: SupportedLang = lang if lang in {"en", "hi", "mr"} else "en"  # type: ignore[assignment]
    clean_title = _clean_multiline(title, max_len=140) or "Reported civic issue"
    clean_summary = _clean_multiline(public_summary or "", max_len=360)
    # Exclude raw citizen summary text if it repeats the title verbatim or case is sensitive.
    if is_sensitive or identity_hiding:
        reported_issue = clean_title
    elif clean_summary and clean_summary.lower() != clean_title.lower():
        reported_issue = f"{clean_title}\n{clean_summary}"
    else:
        reported_issue = clean_title

    action = _clean_multiline(work_order_title or "", max_len=200)
    if not action:
        if norm_lang == "mr":
            action = f"प्रकरणाची प्रत्यक्ष पाहणी करून अधिकृत कार्यवाही करा: {clean_title}"
        elif norm_lang == "hi":
            action = f"मामले का स्थल निरीक्षण कर अधिकृत कार्रवाई करें: {clean_title}"
        else:
            action = f"Inspect site and carry out authorized remediation for: {clean_title}"

    ev_req = _clean_multiline(evidence_required or "", max_len=240)
    if not ev_req:
        ev_req = "Provide authorized inspection record or policy-required completion proof."

    return WorkOrderMessageContent(
        tracking_ref=tracking_ref.strip(),
        work_order_id=work_order_id.strip(),
        department_code=(department_code or "").strip().upper() or "DEPT",
        department_name=redact_secrets((department_name or "").strip())[:80] or "Department",
        priority=(priority or "MEDIUM").strip().upper(),
        allowed_location=_safe_location(
            broad_locality=broad_locality,
            broad_taluka=broad_taluka,
            is_sensitive=bool(is_sensitive),
            identity_hiding=bool(identity_hiding),
            lang=norm_lang,
        ),
        reported_issue=reported_issue,
        verified_facts=(
            _clean_multiline(verified_facts, max_len=200)
            if verified_facts and verified_facts.strip()
            else _default_verified_facts(norm_lang)
        ),
        cause_to_investigate=(
            _clean_multiline(cause_to_investigate, max_len=200)
            if cause_to_investigate and cause_to_investigate.strip()
            else _default_cause_to_investigate(norm_lang)
        ),
        authorized_action=action,
        evidence_required=ev_req,
        sla_deadline_label=format_sla_deadline_ist(sla_due_at),
        lang=norm_lang,
        is_sensitive=bool(is_sensitive),
        identity_hiding=bool(identity_hiding),
    )


_LABELS: dict[SupportedLang, dict[str, str]] = {
    "en": {
        "header": "LokSuno Work Order",
        "case": "Case",
        "wo": "Work order",
        "dept": "Department",
        "priority": "Priority",
        "location": "Location",
        "reported": "Reported issue",
        "verified": "Verified facts",
        "investigate": "To investigate",
        "action": "Authorized action",
        "evidence": "Evidence required",
        "sla": "SLA deadline",
        "reply": "Acknowledgement / ETA requested",
        "reply_body": "Reply with {ref} to confirm receipt, share your ETA, or attach required proof.",
    },
    "hi": {
        "header": "लोकसुनो कार्य आदेश",
        "case": "प्रकरण",
        "wo": "कार्य आदेश",
        "dept": "विभाग",
        "priority": "प्राथमिकता",
        "location": "स्थान",
        "reported": "दर्ज समस्या",
        "verified": "सत्यापित तथ्य",
        "investigate": "जांच का विषय",
        "action": "अधिकृत कार्रवाई",
        "evidence": "आवश्यक प्रमाण",
        "sla": "SLA समयसीमा",
        "reply": "पावती / अनुमानित समय (ETA) अनुरोध",
        "reply_body": "{ref} के साथ उत्तर देकर प्राप्ति की पुष्टि करें, ETA साझा करें, या आवश्यक प्रमाण भेजें।",
    },
    "mr": {
        "header": "लोकसुनो कार्य आदेश",
        "case": "प्रकरण",
        "wo": "कार्य आदेश",
        "dept": "विभाग",
        "priority": "प्राधान्य",
        "location": "ठिकाण",
        "reported": "नोंदवलेली समस्या",
        "verified": "पडताळलेली माहिती",
        "investigate": "तपासणीचा विषय",
        "action": "अधिकृत कार्यवाही",
        "evidence": "आवश्यक पुरावा",
        "sla": "SLA मुदत",
        "reply": "पोचपावती / अपेक्षित वेळ (ETA) विनंती",
        "reply_body": "{ref} सह उत्तर देऊन पोच कळवा, ETA सांगा किंवा आवश्यक पुरावा पाठवा.",
    },
}


def render_contractor_whatsapp_message(content: WorkOrderMessageContent) -> str:
    """Render a clean, mobile-readable WhatsApp work-order message with headings & newlines."""
    lbl = _LABELS.get(content.lang, _LABELS["en"])
    sections = [
        f"*{lbl['header']}*",
        (
            f"{lbl['case']}: {content.tracking_ref}\n"
            f"{lbl['wo']}: {content.work_order_id}\n"
            f"{lbl['dept']}: {content.department_name} ({content.department_code})\n"
            f"{lbl['priority']}: {content.priority}\n"
            f"{lbl['location']}: {content.allowed_location}"
        ),
        f"*{lbl['reported']}*\n{content.reported_issue}",
        f"*{lbl['verified']}*\n{content.verified_facts}",
        f"*{lbl['investigate']}*\n{content.cause_to_investigate}",
        f"*{lbl['action']}*\n{content.authorized_action}",
        f"*{lbl['evidence']}*\n{content.evidence_required}",
        f"*{lbl['sla']}*\n{content.sla_deadline_label}",
        f"*{lbl['reply']}*\n{lbl['reply_body'].format(ref=content.tracking_ref)}",
    ]
    msg = redact_secrets("\n\n".join(sections)).strip()
    if len(msg) <= _MAX_WA_BODY_CHARS:
        return msg
    # Preserve all headings & trailing SLA/reply request by trimming only the longest middle field.
    overflow = len(msg) - _MAX_WA_BODY_CHARS + 3
    trimmed_issue = content.reported_issue[: max(60, len(content.reported_issue) - overflow)].rstrip() + "…"
    shorter = content.model_copy(update={"reported_issue": trimmed_issue})
    sections[2] = f"*{lbl['reported']}*\n{shorter.reported_issue}"
    return redact_secrets("\n\n".join(sections))[:_MAX_WA_BODY_CHARS].strip()


_MILESTONE_HEADER: dict[SupportedLang, str] = {
    "en": "LokSuno Grievance Update",
    "hi": "लोकसुनो शिकायत अपडेट",
    "mr": "लोकसुनो तक्रार अपडेट",
}

_MILESTONE_TEXT: dict[MilestoneEventKind, dict[SupportedLang, str]] = {
    "SUBMITTED": {
        "en": "Your grievance has been received and logged.",
        "hi": "आपकी शिकायत दर्ज कर ली गई है।",
        "mr": "तुमची तक्रार नोंदवली गेली आहे.",
    },
    "DEPARTMENT_ASSIGNED": {
        "en": "Assigned to the responsible department for review.",
        "hi": "समीक्षा के लिए संबंधित विभाग को सौंप दी गई है।",
        "mr": "पडताळणीसाठी संबंधित विभागाकडे सोपवली आहे.",
    },
    "WORK_STARTED": {
        "en": "Authorized field action has started on your grievance.",
        "hi": "आपकी शिकायत पर अधिकृत कार्य शुरू हो गया है।",
        "mr": "तुमच्या तक्रारीवर अधिकृत काम सुरू झाले आहे.",
    },
    "IMPORTANT_PROGRESS": {
        "en": "An important progress update is available on the portal.",
        "hi": "पोर्टल पर एक महत्वपूर्ण प्रगति अपडेट उपलब्ध है।",
        "mr": "पोर्टलवर महत्त्वाचे प्रगती अपडेट उपलब्ध आहे.",
    },
    "VERIFICATION_REQUESTED": {
        "en": "Updates are ready for your review and confirmation.",
        "hi": "अपडेट आपकी समीक्षा और पुष्टि के लिए तैयार हैं।",
        "mr": "तपशील तुमच्या पडताळणीसाठी तयार आहेत.",
    },
    "DELAY_ESCALATION": {
        "en": "Your case has been escalated due to expected SLA delay.",
        "hi": "संभावित देरी के कारण शिकायत उच्चाधिकारियों को भेजी गई है।",
        "mr": "संभाव्य विलंबामुळे तक्रार वरिष्ठांकडे पाठवली आहे.",
    },
    "RESOLVED": {
        "en": "Your grievance has been marked resolved by an authorized officer.",
        "hi": "अधिकृत अधिकारी द्वारा आपकी शिकायत का समाधान दर्ज किया गया है।",
        "mr": "अधिकृत अधिकाऱ्यांनी तुमची तक्रार निकाली काढली आहे.",
    },
    "REOPENED": {
        "en": "Your grievance has been reopened for further review.",
        "hi": "आपकी शिकायत आगे की समीक्षा के लिए पुनः खोली गई है।",
        "mr": "तुमची तक्रार पुढील तपासणीसाठी पुन्हा उघडली आहे.",
    },
    "REJECTED": {
        "en": "Case status was updated by an authorized officer.",
        "hi": "अधिकृत अधिकारी द्वारा स्थिति अद्यतनित की गई है।",
        "mr": "अधिकृत अधिकाऱ्यांनी स्थिती अद्यतनित केली आहे.",
    },
}


def build_milestone_message(
    *,
    tracking_ref: str,
    event_kind: MilestoneEventKind,
    lang: SupportedLang = "en",
    portal_url: str | None = None,
    department_name: str | None = None,
    sla_due_at: datetime | str | None = None,
) -> str:
    """Build a structured, PII-free, localized milestone update (no GPS/logs/sensitive text)."""
    lbl = _LABELS.get(lang, _LABELS["en"])
    hdr = _MILESTONE_HEADER.get(lang, _MILESTONE_HEADER["en"])
    line = _MILESTONE_TEXT[event_kind].get(lang, _MILESTONE_TEXT[event_kind]["en"])
    meta_lines = [f"{lbl['case']}: {tracking_ref.strip()}"]
    if department_name and department_name.strip():
        meta_lines.append(f"{lbl['dept']}: {redact_secrets(department_name.strip())[:80]}")
    if sla_due_at is not None:
        meta_lines.append(f"{lbl['sla']}: {format_sla_deadline_ist(sla_due_at)}")
    blocks = [f"*{hdr}*", "\n".join(meta_lines), line]
    body = redact_secrets("\n\n".join(blocks))
    return citizen_message(body, portal_url, lang) if portal_url else body


def build_verification_message(
    *,
    tracking_ref: str,
    issue_short: str,
    deadline_label: str,
    portal_url: str | None = None,
    lang: SupportedLang = "en",
) -> str:
    """Build a structured localized citizen YES/NO verification request with exact deadline."""
    clean_issue = redact_secrets(" ".join((issue_short or "").split()))[:120]
    clean_deadline = format_sla_deadline_ist(deadline_label)
    if lang == "mr":
        body = (
            f"*लोकसुनो पडताळणी विनंती*\n\n"
            f"प्रकरण: {tracking_ref.strip()}\n"
            f"विषय: {clean_issue}\n\n"
            f"ही समस्या पूर्णपणे सुटली आहे का?\n"
            f"कृपया *YES* (सुटली) किंवा *NO* (अद्याप बाकी) असे उत्तर द्या.\n\n"
            f"उत्तर देण्याची मुदत: {clean_deadline}\n"
            f"टीप: केवळ तुमच्या उत्तराने प्रकरण आपोआप बंद होणार नाही; अधिकारी पडताळणी करतील."
        )
    elif lang == "hi":
        body = (
            f"*लोकसुनो सत्यापन अनुरोध*\n\n"
            f"प्रकरण: {tracking_ref.strip()}\n"
            f"विषय: {clean_issue}\n\n"
            f"क्या यह समस्या पूरी तरह हल हो गई है?\n"
            f"कृपया *YES* (हल हो गई) या *NO* (अभी बाकी) लिखकर उत्तर दें।\n\n"
            f"जवाब की अंतिम तिथि: {clean_deadline}\n"
            f"नोट: केवल आपके उत्तर से मामला अपने-आप बंद नहीं होगा; अधिकारी अंतिम समीक्षा करेंगे।"
        )
    else:
        body = (
            f"*LokSuno Verification Request*\n\n"
            f"Case: {tracking_ref.strip()}\n"
            f"Issue: {clean_issue}\n\n"
            f"Has this issue been fully resolved?\n"
            f"Please reply *YES* (resolved) or *NO* (still open).\n\n"
            f"Response deadline: {clean_deadline}\n"
            f"Note: Your reply helps officer verification; it does not auto-close the case."
        )
    return citizen_message(body, portal_url, lang) if portal_url else body


def build_contractor_assignment_message(
    *,
    tracking_ref: str,
    work_order_id: str,
    summary: str,
    proof_required_label: str,
    department_code: str = "",
    department_name: str = "Department",
    priority: str = "MEDIUM",
    broad_taluka: str | None = None,
    broad_locality: str | None = None,
    sla_due_at: datetime | str | None = None,
    lang: SupportedLang = "en",
    is_sensitive: bool = False,
    identity_hiding: bool = False,
) -> str:
    """Backward-compatible wrapper rendering structured mobile-readable work-order message."""
    content = build_work_order_content(
        tracking_ref=tracking_ref,
        work_order_id=work_order_id,
        department_code=department_code or "DEPT",
        department_name=department_name,
        priority=priority,
        title=summary,
        broad_taluka=broad_taluka,
        broad_locality=broad_locality,
        evidence_required=proof_required_label,
        sla_due_at=sla_due_at,
        lang=lang,
        is_sensitive=is_sensitive,
        identity_hiding=identity_hiding,
    )
    return render_contractor_whatsapp_message(content)


def build_whatsapp_dedup_key(
    *,
    event_id: str,
    recipient_e164: str,
    template_key: str,
    channel: str = "whatsapp",
) -> str:
    """Deterministic idempotency key deduplicating by event, recipient, template, and channel."""
    rec_hash = hashlib.sha256(recipient_e164.encode("utf-8")).hexdigest()[:16]
    return f"wa:{event_id}:{rec_hash}:{template_key}:{channel}"
