"""Deterministic evidence policy, multi-intent facet detection, and pre-return validation.

Covers B01 (draft/evidence lifecycle consistency), B03 (multi-question grievance answering),
and B09 (zero-extra-LLM-call pre-return response reconciliation).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from app.features.ai_support.schemas import (
    DraftLifecycleStage,
    DynamicGuideAction,
    PrefilledGrievanceDraft,
    RequestIntentItem,
    SafePageObservationPayload,
    SupportedLocale,
)
from app.schemas.citizen import status_to_label

EvidencePolicy = Literal["optional_helpful", "optional_not_typical", "recommended"]

_NON_VISUAL_KEYWORDS = (
    "power cut",
    "power interruption",
    "electricity interruption",
    "frequent outage",
    "outage",
    "no electricity",
    "load shedding",
    "voltage",
    "no bus",
    "bus service",
    "transport facility",
    "schedule",
    "timetable",
    "delay",
    "delayed",
    "billing",
    "bill",
    "overcharge",
    "refund",
    "pension",
    "certificate",
    "ration card",
    "scholarship",
    "corruption",
    "bribe",
    "behavior",
    "behaviour",
    "rude",
    "notification",
    "advance notice",
    "बिजली कटौती",
    "वीज खंडित",
    "बस सेवा",
    "बिल",
    "विलंब",
    "सूचना",
)

_VISUAL_DAMAGE_KEYWORDS = (
    "pothole",
    "broken road",
    "damaged road",
    "fallen pole",
    "exposed wire",
    "live wire",
    "water leak",
    "pipe leak",
    "burst pipe",
    "garbage",
    "trash",
    "waste",
    "drain",
    "gutter",
    "sewage",
    "overflow",
    "waterlog",
    "dead animal",
    "encroachment",
    "collapsed",
    "broken",
    "crack",
    "street light",
    "streetlight",
    "खड्डा",
    "गड्डा",
    "कचरा",
    "गळती",
    "रिसाव",
    "खांब",
    "खंभा",
    "तुंबलेली",
    "नाली",
    "गटार",
)


def assess_evidence_policy(
    *,
    category_name: str = "",
    subcategory: str = "",
    title: str = "",
    description: str = "",
    model_hint: str = "auto",
) -> EvidencePolicy:
    """Determine whether evidence upload is typically helpful or not needed.

    Precedence:
    1. Structured model decision (`model_hint` in {'optional_helpful', 'optional_not_typical'})
       when provided by the LLM understanding full context, mixed complaints, spelling mistakes,
       negation, and multilingual text.
    2. Mixed-complaint safety rule: if BOTH physical hazard cues and non-visual cues appear
       (e.g., power outage caused by a fallen electric pole), visual evidence stays helpful.
    3. Keyword cues only serve as secondary fallback when `model_hint == 'auto'`.
    """
    text = f"{category_name} {subcategory} {title} {description}".lower()
    has_visual = any(kw in text for kw in _VISUAL_DAMAGE_KEYWORDS)
    has_non_visual = any(kw in text for kw in _NON_VISUAL_KEYWORDS)

    if model_hint == "optional_helpful":
        return "optional_helpful"
    if model_hint == "optional_not_typical":
        # Even if model thought non-visual, preserve optional offer when a physical hazard is noted
        return "optional_helpful" if has_visual else "optional_not_typical"

    if has_visual:
        return "optional_helpful"
    if has_non_visual:
        return "optional_not_typical"
    return "optional_helpful"


_RAW_STATUS_LABELS: dict[str, dict[SupportedLocale, str]] = {
    "DRAFT": {"en": "Draft", "hi": "ड्राफ्ट", "mr": "मसुदा"},
    "SUBMITTED": {"en": "Submitted", "hi": "जमा की गई", "mr": "नोंदवलेली"},
    "TRIAGE_PENDING": {
        "en": "Pending initial review",
        "hi": "प्रारंभिक समीक्षा लंबित",
        "mr": "प्राथमिक तपासणी प्रलंबित",
    },
    "NEEDS_CLARIFICATION": {
        "en": "Needs your clarification",
        "hi": "आपके स्पष्टीकरण की आवश्यकता",
        "mr": "तुमच्या स्पष्टीकरणाची आवश्यकता",
    },
    "ASSIGNED": {
        "en": "Assigned to an officer",
        "hi": "अधिकारी को सौंपी गई",
        "mr": "अधिकाऱ्याकडे सोपवलेली",
    },
    "IN_PROGRESS": {"en": "In progress", "hi": "प्रगति पर", "mr": "प्रगतीपथावर"},
    "RESOLUTION_PENDING_REVIEW": {
        "en": "Resolution under review",
        "hi": "निपटान समीक्षाधीन",
        "mr": "निराकरण पुनरावलोकनाधीन",
    },
    "RESOLVED": {"en": "Resolved", "hi": "हल हो गई", "mr": "निराकरण झाले"},
    "REOPENED": {"en": "Reopened", "hi": "पुनः खोली गई", "mr": "पुन्हा उघडलेली"},
    "CLOSED": {"en": "Closed", "hi": "बंद", "mr": "बंद"},
    "PENDING_CITIZEN_INFO": {
        "en": "Waiting for your details",
        "hi": "आपकी जानकारी की प्रतीक्षा",
        "mr": "तुमच्या माहितीची प्रतीक्षा",
    },
}

_STATUS_ENUM_RE = re.compile(
    r"\b(" + "|".join(sorted(_RAW_STATUS_LABELS.keys(), key=len, reverse=True)) + r")\b"
)


def localize_status_label(canonical_status: str, locale: SupportedLocale = "en") -> str:
    """Return a citizen-friendly localized label for any canonical grievance status."""
    key = (canonical_status or "").strip().upper()
    entry = _RAW_STATUS_LABELS.get(key)
    if entry:
        return entry.get(locale) or entry["en"]
    if locale == "en":
        return status_to_label(key)
    return key.replace("_", " ").title()


def humanize_status_enums_in_text(text: str, locale: SupportedLocale = "en") -> str:
    """Replace accidentally leaked raw UPPER_SNAKE status codes with readable labels."""
    if not text:
        return text
    return _STATUS_ENUM_RE.sub(lambda m: localize_status_label(m.group(1), locale), text)


def detect_query_facets(text: str) -> set[str]:
    """Identify all meaningful civic query facets inside a single citizen utterance."""
    lower = (text or "").strip().lower()
    facets: set[str] = set()
    if any(
        k in lower
        for k in (
            "how many",
            "count",
            "total",
            "summary",
            "कितने",
            "कितनी",
            "किती",
            "एकूण",
        )
    ):
        facets.add("count")
    if any(
        k in lower
        for k in (
            "resolved",
            "solved",
            "fixed",
            "completed",
            "closed",
            "हल",
            "निपट",
            "निराकरण",
            "पूर्ण",
            "बंद",
        )
    ):
        facets.add("resolved")
    if any(
        k in lower
        for k in (
            "proof",
            "evidence",
            "photo",
            "picture",
            "document",
            "attachment",
            "verified",
            "सबूत",
            "प्रमाण",
            "पुरावा",
            "पुराव",
            "फोटो",
            "कागदपत्र",
        )
    ):
        facets.add("resolution_proof")
    if any(k in lower for k in ("reopen", "पुनः खोल", "पुन्हा उघड")):
        facets.add("reopened")
    if re.search(r"\b(overdue|late|delay|delayed|sla|deadline)\b", lower) or any(
        k in lower for k in ("देर", "विलंब")
    ):
        facets.add("overdue")
    if any(
        k in lower
        for k in (
            "pending",
            "waiting",
            "unresolved",
            "open",
            "why",
            "लंबित",
            "प्रलंबित",
            "बाकी",
            "क्यों",
            "का ",
        )
    ):
        facets.add("pending")
    if any(
        k in lower
        for k in (
            "clarification",
            "require information",
            "need info",
            "from me",
            "spashtikaran",
            "स्पष्टीकरण",
            "माहिती हवी",
        )
    ):
        facets.add("clarification")
    if any(
        k in lower
        for k in ("who handles", "which department", "assigned", "department", "विभाग", "अधिकारी")
    ):
        facets.add("handler")
    if any(k in lower for k in ("dispute", "contest", "incorrect", "विवाद", "आक्षेप")):
        facets.add("dispute")
    if any(
        k in lower for k in ("latest", "recent", "update", "history", "नवीनतम", "ताजा", "अद्ययावत")
    ):
        facets.add("latest")
    if any(
        k in lower
        for k in ("edit", "modify", "change", "correct", "update my", "बदल", "सुधार", "संपादित")
    ):
        facets.add("edit_correction")
    return facets


@dataclass(frozen=True)
class ResponseValidationResult:
    reply: str
    dynamic_guide_action: DynamicGuideAction | None
    corrections_applied: tuple[str, ...]


_PREMATURE_PREFILL_RE = re.compile(
    r"(form\s+(?:has\s+been|is)\s+(?:now\s+)?pre-?filled|review\s+(?:all\s+)?(?:the\s+)?details\s+below|"
    r"click\s+submit\s+grievance|your\s+draft\s+(?:is\s+ready|has\s+been\s+prepared)\s+(?:below|for\s+review)|"
    r"review\s+it\s+below|फॉर्म\s+भर\s+दिया\s+गया|खालील\s+तपशील\s+तपासा)",
    re.IGNORECASE,
)

_FALSE_SUBMISSION_RE = re.compile(
    r"(your\s+grievance\s+(?:has\s+been|is\s+now)\s+submitted\s+successfully|"
    r"complaint\s+(?:has\s+been|is)\s+registered\s+with\s+the\s+department)",
    re.IGNORECASE,
)


def validate_and_reconcile_turn_response(
    *,
    reply: str,
    locale: SupportedLocale,
    client_action: str,
    grievance_draft: PrefilledGrievanceDraft | None,
    has_draft_preview_visible: bool,
    location_confirmed: bool,
    dynamic_guide_action: DynamicGuideAction | None,
    page_observation: SafePageObservationPayload | None,
    is_drafting_turn: bool,
) -> ResponseValidationResult:
    """Lightweight pre-return consistency validator (no extra LLM call).

    Verifies:
    1. Reply matches actual client_action & visible UI state (never claim prefill or review below
       when waiting on optional evidence choice or location confirmation).
    2. Never claim grievance submission succeeded (only form persistence creates a tracking ref).
    3. Raw internal UPPER_SNAKE status codes are humanized for citizens.
    4. Guide actions never target disabled/missing DOM elements or collide with drafting turns.
    """
    notes: list[str] = []
    safe_reply = reply.strip()
    safe_guide = dynamic_guide_action

    # 1. Humanize leaked internal status enums (only outside structured JSON/URLs)
    humanized = humanize_status_enums_in_text(safe_reply, locale)
    if humanized != safe_reply:
        safe_reply = humanized
        notes.append("humanized_status_enum")

    # 2. Prevent draft/evidence state contradictions
    if client_action == "prompt_evidence_upload":
        if _PREMATURE_PREFILL_RE.search(safe_reply):
            if locale == "hi":
                safe_reply = (
                    "मैंने आपकी आवश्यक जानकारी एकत्र कर ली है और शिकायत का ड्राफ्ट तैयार है। "
                    "फॉर्म खोलने से पहले, क्या आप कोई सहायक फ़ोटो या दस्तावेज़ जोड़ना चाहते हैं?"
                )
            elif locale == "mr":
                safe_reply = (
                    "मी तुमची आवश्यक माहिती गोळा केली आहे आणि तक्रारीचा मसुदा तयार आहे. "
                    "फॉर्म उघडण्यापूर्वी, तुम्हाला काही पूरक फोटो किंवा कागदपत्रे जोडायची आहेत का?"
                )
            else:
                safe_reply = (
                    "I have collected the required details and prepared your grievance draft. "
                    "Before I populate the form for your review, would you like to attach a "
                    "supporting photo or document, or continue without one?"
                )
            notes.append("reconciled_evidence_choice_reply")
    elif grievance_draft is None and _PREMATURE_PREFILL_RE.search(safe_reply):
        if not location_confirmed:
            if locale == "hi":
                safe_reply = (
                    "ड्राफ्ट को फॉर्म में भरने से पहले कृपया इस समस्या का सटीक स्थान "
                    "(गाँव/वार्ड, लैंडमार्क और तालुका/जिला) बताएं या लाइव GPS लोकेशन साझा करें।"
                )
            elif locale == "mr":
                safe_reply = (
                    "मसुदा फॉर्ममध्ये भरण्यापूर्वी कृपया या समस्येचे अचूक ठिकाण "
                    "(गाव/वॉर्ड, खूण आणि तालुका/जिल्हा) सांगा किंवा लाईव्ह GPS लोकेशन शेअर करा."
                )
            else:
                safe_reply = (
                    "Before I populate the grievance form, please confirm the exact location "
                    "(locality/village, landmark, and taluka/district) or share live GPS."
                )
            notes.append("reconciled_missing_location_reply")
        elif not has_draft_preview_visible:
            safe_reply = _PREMATURE_PREFILL_RE.sub(
                "your details are noted — please confirm the next step below", safe_reply
            )
            notes.append("removed_invisible_draft_reference")

    # 3. Never claim submission already persisted from Sahayak chat
    if _FALSE_SUBMISSION_RE.search(safe_reply):
        if locale == "hi":
            safe_reply += (
                " (नोट: चैट से शिकायत स्वतः जमा नहीं होती; कृपया फॉर्म की समीक्षा करके "
                "'Submit Grievance' दबाएं।)"
            )
        elif locale == "mr":
            safe_reply += (
                " (टीप: चॅटवरून तक्रार आपोआप सबमिट होत नाही; कृपया फॉर्म तपासून 'Submit Grievance' दाबा.)"
            )
        else:
            safe_reply += (
                " (Note: grievances are only submitted after you review and click "
                "Submit Grievance on the form.)"
            )
        notes.append("guarded_false_submission_claim")

    # 4. Validate dynamic guide action target visibility/enabled state & drafting collision
    if safe_guide is not None:
        if is_drafting_turn:
            safe_guide = None
            notes.append("suppressed_guide_during_drafting")
        elif (
            safe_guide.target_id
            and page_observation is not None
            and safe_guide.action in {"highlight_element", "scroll_to_element", "wait_for_user"}
        ):
            by_id = {el.element_id: el for el in page_observation.elements}
            target_el = by_id.get(safe_guide.target_id)
            if target_el is not None and (not target_el.visible or not target_el.enabled):
                safe_guide = DynamicGuideAction(
                    action="clarify",
                    explanation=(
                        f"The control '{target_el.label}' is currently "
                        f"{'hidden' if not target_el.visible else 'disabled'} on this screen."
                    )[:600],
                    expected_outcome="Choose an available action or finish the current step first.",
                    language=locale,
                    candidate_targets=[],
                )
                notes.append("blocked_disabled_or_hidden_guide_target")

    return ResponseValidationResult(
        reply=safe_reply,
        dynamic_guide_action=safe_guide,
        corrections_applied=tuple(notes),
    )


def build_draft_evidence_prompt(
    draft: PrefilledGrievanceDraft,
    locale: SupportedLocale,
) -> str:
    """Create a clear, non-contradictory message when draft is ready pending optional photo."""
    dept = draft.department_name or "the relevant department"
    cat = draft.category_name or draft.title
    if locale == "hi":
        return (
            f"मैंने '{draft.title}' ({cat}, विभाग: {dept}) के लिए ड्राफ्ट तैयार कर लिया है। "
            "फॉर्म भरने से पहले क्या आप कोई सहायक फ़ोटो जोड़ना चाहते हैं, या बिना फ़ोटो के आगे बढ़ें?"
        )
    if locale == "mr":
        return (
            f"मी '{draft.title}' ({cat}, विभाग: {dept}) साठी मसुदा तयार केला आहे. "
            "फॉर्म भरण्यापूर्वी तुम्हाला पूरक फोटो जोडायचा आहे का, की फोटोशिवाय पुढे जायचे आहे?"
        )
    return (
        f"I have collected the required details for '{draft.title}' ({cat}, {dept}). "
        "Before I populate the form for your review, would you like to attach a supporting "
        "photo or document, or continue without one?"
    )


def is_photo_decision_question_or_edit(text: str) -> bool:
    """Return True if user asks a question or wants to edit instead of answering Yes/No."""
    lower = (text or "").strip().lower()
    if "?" in lower:
        return True
    return any(
        kw in lower
        for kw in (
            "why",
            "change",
            "edit",
            "update",
            "location",
            "address",
            "taluka",
            "district",
            "instead",
            "how many",
            "status",
            "cancel",
            "stop",
            "क्यों",
            "बदल",
            "का ",
            "ठिकाण",
        )
    )


def summarize_unanswered_facets(
    facets: set[str], data: dict[str, Any], locale: SupportedLocale
) -> list[str]:
    """Return grounded factual lines for multi-intent grievance lookup queries."""
    lines: list[str] = []
    counts_labeled: dict[str, int] = data.get("counts_by_status_labeled") or {}
    total = int(data.get("total_matching", 0))
    resolved_count = int(data.get("resolved_count", 0))
    closed_count = int(data.get("closed_count", 0))
    reopened_count = int(data.get("reopened_count", 0))
    overdue_count = int(data.get("overdue_count", 0))
    clarification_count = int(data.get("needs_clarification_count", 0))
    proof_summary: dict[str, Any] = data.get("resolution_proof_summary") or {}
    lookup_status = str(proof_summary.get("evidence_lookup_status") or "not_applicable")

    if total == 0:
        return lines

    if "count" in facets or "resolved" in facets or "pending" in facets:
        breakdown = ", ".join(f"{label}: {cnt}" for label, cnt in sorted(counts_labeled.items()))
        if "resolved" in facets:
            if locale == "hi":
                lines.append(
                    f"कुल {total} शिकायतों में से {resolved_count} हल (Resolved) हैं"
                    + (f" और {closed_count} बंद हैं" if closed_count else "")
                    + (f" (विवरण: {breakdown})।" if breakdown else "।")
                )
            elif locale == "mr":
                lines.append(
                    f"एकूण {total} तक्रारींपैकी {resolved_count} निराकरण झालेल्या आहेत"
                    + (f" आणि {closed_count} बंद आहेत" if closed_count else "")
                    + (f" (तपशील: {breakdown})." if breakdown else ".")
                )
            else:
                closed_note = f" and {closed_count} closed" if closed_count else ""
                lines.append(
                    f"{resolved_count} of your {total} grievance(s) are currently resolved"
                    f"{closed_note} ({breakdown})."
                )
        else:
            if locale == "hi":
                lines.append(f"आपके खाते में कुल {total} शिकायतें हैं ({breakdown})।")
            elif locale == "mr":
                lines.append(f"तुमच्या खात्यात एकूण {total} तक्रारी आहेत ({breakdown}).")
            else:
                lines.append(f"You have {total} grievance(s) on record ({breakdown}).")

    if "resolution_proof" in facets:
        unverifiable = int(proof_summary.get("unverifiable_count", 0))
        verified = int(proof_summary.get("verified_count", 0))
        total_rc = int(proof_summary.get("total_resolved_or_closed", resolved_count + closed_count))
        if lookup_status == "unavailable":
            lines.append(
                "Resolution evidence verification is not yet enabled on this database "
                "(requires migration 20261212000100). This does not mean proof is absent."
            )
        elif lookup_status == "failed":
            if locale == "hi":
                lines.append(
                    "निपटान प्रमाण अभी सत्यापित नहीं हो सके क्योंकि साक्ष्य सेवा अस्थायी रूप से "
                    "उपलब्ध नहीं है। इसका अर्थ यह नहीं है कि कार्य नहीं हुआ।"
                )
            elif locale == "mr":
                lines.append(
                    "निराकरणाचे पुरावे सध्या तपासता आले नाहीत कारण पुरावा सेवा तात्पुरती "
                    "अनुपलब्ध आहे. याचा अर्थ काम झालेले नाही असा होत नाही."
                )
            else:
                lines.append(
                    "Resolution proof could not be checked right now due to a temporary lookup "
                    "failure — this does not mean no work or proof exists. Please retry or open "
                    "My Grievances directly."
                )
        elif resolved_count == 0 and closed_count == 0:
            if locale == "hi":
                lines.append(
                    "अभी कोई भी शिकायत हल या बंद नहीं हुई है, इसलिए कोई निपटान प्रमाण "
                    "उपलब्ध नहीं है। मूल नागरिक अनुलग्नक निपटान प्रमाण नहीं माने जाते।"
                )
            elif locale == "mr":
                lines.append(
                    "सध्या कोणतीही तक्रार निराकरण झालेली किंवा बंद नसल्याने निराकरणाचा पुरावा "
                    "उपलब्ध नाही. मूळ नागरिक संलग्नक निराकरणाचे पुरावे मानले जात नाहीत."
                )
            else:
                lines.append(
                    "Because none of these grievances are currently resolved or closed, there is "
                    "no resolution proof to display yet. (Your original complaint attachments are "
                    "kept separate and are not counted as resolution proof.)"
                )
        else:
            with_proof = int(proof_summary.get("with_resolution_evidence", 0))
            without_proof = int(proof_summary.get("without_resolution_evidence", 0))
            partial_note = (
                f" ({verified} of {total_rc} case(s) verified; {unverifiable} could not be checked)"
                if lookup_status == "partial" and unverifiable > 0
                else ""
            )
            if locale == "hi":
                lines.append(
                    f"निपटान प्रमाण: {with_proof} हल शिकायतों में अधिकारी प्रमाण उपलब्ध है, "
                    f"और {without_proof} में अभी प्रमाण दर्ज नहीं है{partial_note} "
                    "(मूल नागरिक अनुलग्नक अलग रखे जाते हैं)।"
                )
            elif locale == "mr":
                lines.append(
                    f"निराकरण पुरावा: {with_proof} तक्रारींमध्ये अधिकारी पुरावा उपलब्ध आहे "
                    f"आणि {without_proof} मध्ये सध्या पुरावा नोंदलेला नाही{partial_note} "
                    "(मूळ नागरिक संलग्नक वेगळे ठेवले आहेत)."
                )
            else:
                lines.append(
                    f"Resolution proof: {with_proof} resolved/closed case(s) have officer-"
                    f"uploaded resolution evidence and {without_proof} have no recorded "
                    f"resolution proof yet{partial_note} (original citizen attachments are "
                    "excluded; missing proof does not confirm work was not done)."
                )
            for detail in (proof_summary.get("per_case") or [])[:5]:
                ref = detail.get("tracking_ref")
                ev_cnt = int(detail.get("resolution_evidence_count", 0))
                types = ", ".join(detail.get("resolution_evidence_types") or [])
                note_txt = (
                    "with officer note" if detail.get("resolution_note_present") else "no note"
                )
                dispute_txt = ", disputed" if detail.get("is_disputed") else ""
                if ev_cnt > 0:
                    lines.append(
                        f"• {ref}: {ev_cnt} resolution file(s) ({types or 'evidence'}), "
                        f"{note_txt}{dispute_txt}."
                    )
                else:
                    lines.append(
                        f"• {ref}: no resolution files attached ({note_txt}{dispute_txt})."
                    )

    if "reopened" in facets:
        if reopened_count == 0:
            lines.append("None of the matching grievances are currently reopened.")
        else:
            lines.append(f"{reopened_count} grievance(s) have been reopened for further review.")

    if "overdue" in facets:
        if overdue_count == 0:
            lines.append("None of the matching open grievances are past their SLA due date.")
        else:
            lines.append(f"{overdue_count} open grievance(s) are past their target SLA due date.")

    if "clarification" in facets:
        if clarification_count == 0:
            lines.append(
                "None of the matching grievances are currently waiting for your clarification."
            )
        else:
            lines.append(
                f"{clarification_count} grievance(s) currently require clarification from you "
                "on their detail page."
            )

    if "dispute" in facets or "edit_correction" in facets:
        elig = data.get("action_eligibility")
        if isinstance(elig, dict):
            available: list[str] = []
            blocked: list[str] = []
            if elig.get("can_edit_draft"):
                available.append("edit this unsubmitted draft directly")
            if elig.get("can_request_correction"):
                available.append("submit a supervised Correction Request")
            elif elig.get("has_pending_correction"):
                blocked.append("a Correction Request is already pending review")
            if elig.get("can_add_supplementary_evidence"):
                available.append("add supplementary evidence")
            if elig.get("can_reply_clarification"):
                available.append("reply to the pending clarification")
            if elig.get("can_submit_feedback_or_dispute"):
                available.append("submit feedback or dispute the resolution")
            elif elig.get("has_active_dispute"):
                blocked.append("a resolution dispute is already under review")
            if not elig.get("can_request_correction") and not elig.get("can_edit_draft"):
                if elig.get("canonical_status") == "CLOSED":
                    blocked.append("correction requests are blocked because the case is Closed")
            msg = "For this grievance, you can: " + (
                ", ".join(available) if available else "view the case record"
            )
            if blocked:
                msg += f" ({'; '.join(blocked)})"
            lines.append(msg + " from its detail page in My Grievances.")
        else:
            lines.append(
                "You can request a supervised correction on any non-closed submitted grievance "
                "(or submit feedback/dispute a resolution on a resolved grievance) directly from "
                "its detail page in My Grievances (/portal?view=my_grievances)."
            )

    return lines


def evaluate_turn_coverage_and_consistency(
    *,
    intents: list[RequestIntentItem],
    reply: str,
    active_draft_id: str | None,
    location_confirmed: bool,
    location_source: str,
    submission_ref: str | None,
    grievance_draft: PrefilledGrievanceDraft | None,
    already_known_fields: set[str],
    asked_missing_fields: list[str],
) -> dict[str, Any]:
    """Produce a lightweight deterministic coverage & consistency report (no LLM call)."""
    unhandled_intents = [item.intent_id for item in intents if item.status == "pending"]
    blocked_auth = [item.intent_id for item in intents if item.status == "blocked_auth"]
    declined = [item.intent_id for item in intents if item.status == "declined_unsupported"]
    executed = [item.intent_id for item in intents if item.status == "executed"]

    warnings: list[str] = []
    if unhandled_intents:
        warnings.append(f"unhandled_intents:{','.join(unhandled_intents)}")
    if grievance_draft is not None and grievance_draft.ready_to_prefill and not location_confirmed:
        warnings.append("ready_draft_without_confirmed_location")
    if grievance_draft is not None and location_source == "saved_profile_suggestion":
        warnings.append("unconfirmed_saved_profile_location_used")
    if submission_ref is None and _FALSE_SUBMISSION_RE.search(reply or ""):
        warnings.append("false_submission_claim_guarded")
    reasked = sorted(already_known_fields.intersection(asked_missing_fields))
    if reasked:
        warnings.append(f"reasked_known_fields:{','.join(reasked)}")

    return {
        "intent_count": len(intents),
        "executed_intents": executed,
        "blocked_auth_intents": blocked_auth,
        "declined_unsupported_intents": declined,
        "unhandled_intents": unhandled_intents,
        "all_intents_covered": len(unhandled_intents) == 0,
        "active_draft_id": active_draft_id,
        "location_confirmed": location_confirmed,
        "location_source": location_source,
        "has_submission_ref": bool(submission_ref),
        "warnings": warnings,
    }


__all__ = [
    "DraftLifecycleStage",
    "EvidencePolicy",
    "ResponseValidationResult",
    "assess_evidence_policy",
    "build_draft_evidence_prompt",
    "detect_query_facets",
    "evaluate_turn_coverage_and_consistency",
    "humanize_status_enums_in_text",
    "is_photo_decision_question_or_edit",
    "localize_status_label",
    "summarize_unanswered_facets",
    "validate_and_reconcile_turn_response",
]
