"""B03: Conversational, Voice & Multilingual Grievance Drafting Service."""

from __future__ import annotations

import hashlib
import html
import re
import threading
import unicodedata
import uuid
from typing import Any, Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.ai_case.contracts import (
    CaseDomainToolName,
    CaseGrievanceDraftDTO,
    DraftFieldState,
    DraftLocationConfirmation,
    EvidenceAnalysisResult,
    ExplicitSubmissionConfirmation,
    VoiceIntakeTranscript,
)
from app.features.ai_case.guardrails import inspect_untrusted_text, redact_secrets
from app.features.ai_case.provider import CaseProviderError
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    CasePromptRegistry,
    RegisteredTool,
)
from app.services.grievance_intake_service import (
    acquire_intake_idempotency_lock,
    create_grievance_record_in_tx,
    load_category_policy,
    lookup_intake_idempotency,
)


class VoiceTranscribeRequest(BaseModel):
    """B-owned voice intake request (independent of Developer A's A04)."""

    language_code: str = Field(default="en", min_length=2, max_length=16)
    audio_filename: str = Field(..., min_length=1, max_length=255)
    mime_type: str = Field(default="audio/webm", max_length=64)
    fallback_transcript_hint: str | None = Field(default=None, max_length=5000)


class PrepareDraftRequest(BaseModel):
    """Citizen conversational input to create or revise an editable grievance draft."""

    draft_id: str | None = Field(default=None, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    language_code: str = Field(default="en", min_length=2, max_length=16)
    citizen_message: str = Field(..., min_length=5, max_length=5000)
    location: DraftLocationConfirmation | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_summaries: list[EvidenceAnalysisResult] = Field(default_factory=list)


class UpdateDraftFieldRequest(BaseModel):
    """Citizen action to accept, edit, or reject an AI-suggested draft field."""

    field_name: Literal[
        "title",
        "description",
        "suggested_category_id",
        "suggested_subcategory",
        "suggested_department_code",
        "suggested_priority",
    ]
    action: DraftFieldState
    new_value: str | None = Field(default=None, max_length=5000)


class DraftSubmitResponse(BaseModel):
    """Result of explicit citizen submission confirmation backed by persistent DB intake."""

    draft_id: str
    grievance_id: uuid.UUID
    grievance_reference: str
    status: Literal["SUBMITTED"] = "SUBMITTED"
    explicit_user_confirmed: Literal[True] = True
    replayed: bool = False
    classification_job_key: str | None = None


_DRAFT_STORE_LOCK = threading.Lock()
_DRAFT_STORE: dict[str, CaseGrievanceDraftDTO] = {}

_SCRIPT_STYLE_BLOCK_RE = re.compile(
    r"<\s*(script|style)[^>]*>.*?<\s*/\s*\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_JAVASCRIPT_URI_RE = re.compile(r"javascript\s*:\S*", re.IGNORECASE)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NON_SPEECH_ANNOTATION_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)")

_PLACEHOLDER_LOCALITIES = frozenset(
    {
        "current gps location",
        "gps location",
        "current location",
        "live location",
        "user location",
        "my location",
        "location",
        "unknown",
        "not provided",
        "not specified",
        "n/a",
        "na",
        "none",
        "null",
    }
)

_TALUKA_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("ardhapur", "अर्धापूर", "अर्धापुर"), "Ardhapur"),
    (("bhokar", "भोकर"), "Bhokar"),
    (("biloli", "बिलोली"), "Biloli"),
    (("degloor", "देगलूर", "देगलुर"), "Degloor"),
    (("dharmabad", "धर्माबाद"), "Dharmabad"),
    (("hadgaon", "हदगाव", "हदगांव"), "Hadgaon"),
    (("himayatnagar", "हिमायतनगर"), "Himayatnagar"),
    (("kandhar", "कंधार"), "Kandhar"),
    (("kinwat", "किनवट"), "Kinwat"),
    (("loha", "लोहा"), "Loha"),
    (("mahoor", "माहूर", "माहुर"), "Mahoor"),
    (("mudkhed", "मुदखेड", "मुदखेड़"), "Mudkhed"),
    (("mukhed", "मुखेड"), "Mukhed"),
    (("naigaon", "नायगाव", "नायगांव"), "Naigaon"),
    (("nanded", "नांदेड", "नांदेड़"), "Nanded"),
    (("umri", "उमरी"), "Umri"),
)

_LOCALITY_PHRASE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:near|at|in|on|opposite|behind|beside)\s+"
        r"([A-Za-z][A-Za-z0-9\s\-]{2,45}?(?:Road|Street|Nagar|Colony|Chowk|Ward|Lane|Market|Stand|Bazar))(?=$|[\s,.;:!?])",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b([A-Z][A-Za-z0-9\-]{2,20}(?:\s+[A-Z0-9][A-Za-z0-9\-]{1,20}){0,2}\s+"
        r"(?:Road|Street|Nagar|Colony|Chowk|Ward|Lane|Market|Stand|Bazar|Area|Sector|Gate|Junction))(?=$|[\s,.;:!?])"
    ),
    re.compile(
        r"(?:आमच्या|आमचा|माझ्या|हमारे|हमारी|मेरी|मेरे|जवळ|पास|येथे|में)?\s*"
        r"([\u0900-\u097FA-Za-z0-9\-]{2,24}(?:\s+[\u0900-\u097FA-Za-z0-9\-]{2,24}){0,2}\s*"
        r"(?:नगर|रोड|मार्ग|चौक|गल्ली|वॉर्ड|परिसर|वसाहत|पेठ))(?=$|[\s,.;:!?])"
    ),
)

_LOCALITY_LEADING_FILLER_RE = re.compile(
    r"^(?:आमच्या|आमचा|माझ्या|हमारे|हमारी|मेरी|मेरे|येथील|यहाँ\s+के|in|at|near|on)\s+",
    re.IGNORECASE,
)

_URGENCY_CRITICAL_KEYWORDS: tuple[str, ...] = (
    "live wire",
    "fallen electric pole",
    "electric pole fallen",
    "electrocution",
    "short circuit",
    "sparking",
    "fire",
    "explosion",
    "emergency",
    "life threatening",
    "severe flood",
    "aag",
    "dhoka",
    "current",
    "vij khamb",
    "khamba gira",
    "जिवंत तार",
    "वीज खांब पडला",
    "वीज धक्का",
    "शॉर्ट सर्किट",
    "धोका",
    "तात्काळ",
    "आग",
    "खतरा",
    "करंट",
    "तुरंत",
    "बिजली का खंभा गिर",
    "गंभीर",
)

_URGENCY_HIGH_KEYWORDS: tuple[str, ...] = (
    "urgent",
    "leaking",
    "burst",
    "overflowing",
    "sewage",
    "contaminated",
    "dirty water",
    "no water",
    "power outage",
    "deep pothole",
    "blocked",
    "paani nahi",
    "ganda pani",
    "tatkal",
    "turant",
    "पाणी नाही",
    "पाणी गळती",
    "नाली तुंबली",
    "गटार",
    "खड्डा",
    "गंदा पानी",
    "पाइपलाइन फूट",
    "जलभराव",
)

_MISSING_PROMPT_I18N: dict[str, dict[str, str]] = {
    "en": {
        "location": "Please share the exact street/locality and taluka (or pin your location).",
        "timing": "When did this issue start, and how long has it been happening?",
        "outcome": "What specific action or repair would resolve this issue?",
        "evidence": "Optional: attach a photo or PDF if available.",
    },
    "hi": {
        "location": "कृपया सटीक गली/मोहल्ला और तालुका बताएं (या लोकेशन पिन करें)।",
        "timing": "यह समस्या कब से शुरू हुई और कितने समय से हो रही है?",
        "outcome": "इसके समाधान के लिए आप किस कार्रवाई या मरम्मत की अपेक्षा रखते हैं?",
        "evidence": "वैकल्पिक: यदि उपलब्ध हो तो फोटो या दस्तावेज़ संलग्न करें।",
    },
    "mr": {
        "location": "कृपया नेमके ठिकाण, रस्ता/भाग आणि तालुका सांगा (किंवा लोकेशन पिन करा).",
        "timing": "ही समस्या कधीपासून सुरू झाली आणि किती दिवसांपासून आहे?",
        "outcome": "ही समस्या सोडवण्यासाठी कोणती कार्यवाही किंवा दुरुस्ती अपेक्षित आहे?",
        "evidence": "ऐच्छिक: शक्य असल्यास फोटो किंवा कागदपत्र जोडा.",
    },
}


def sanitize_intake_text(raw: str | None, *, max_length: int = 5000) -> str:
    """Strip scripts/HTML tags, JS URIs, control bytes, and secrets; NFC-normalize Unicode."""
    if not raw:
        return ""
    normalized = unicodedata.normalize("NFC", raw)
    unescaped = html.unescape(normalized)
    no_blocks = _SCRIPT_STYLE_BLOCK_RE.sub(" ", unescaped)
    no_tags = _HTML_TAG_RE.sub(" ", no_blocks)
    no_js = _JAVASCRIPT_URI_RE.sub("", no_tags)
    no_ctrl = _CONTROL_CHAR_RE.sub("", no_js)
    collapsed = re.sub(r"\s+", " ", redact_secrets(no_ctrl)).strip()
    return collapsed[:max_length]


def sanitize_intake_locality(raw: str | None) -> str:
    """Clean locality strings and reject placeholder values like 'Current GPS Location'."""
    cleaned = sanitize_intake_text(raw, max_length=200)
    if not cleaned:
        return ""
    if cleaned.lower() in _PLACEHOLDER_LOCALITIES:
        return ""
    return cleaned


def _normalize_intake_language(raw_lang: str | None, text: str) -> Literal["en", "hi", "mr"]:
    code = (raw_lang or "").strip().lower()
    if code in {"mr", "mar", "marathi"}:
        return "mr"
    if code in {"hi", "hin", "hindi"}:
        return "hi"
    if code in {"en", "eng", "english"}:
        if any("\u0900" <= ch <= "\u097f" for ch in text):
            if (
                "ळ" in text
                or "ऱ" in text
                or any(w in text for w in ("आहे", "नाही", "आमच्या", "माझ्या", "खांब", "रस्ता", "तात्काळ"))
            ):
                return "mr"
            return "hi"
        return "en"
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        if (
            "ळ" in text
            or "ऱ" in text
            or any(w in text for w in ("आहे", "नाही", "आमच्या", "माझ्या", "खांब", "रस्ता", "तात्काळ"))
        ):
            return "mr"
        return "hi"
    return "en"


def _extract_location_from_message(
    citizen_message: str,
    existing: DraftLocationConfirmation | None,
) -> DraftLocationConfirmation:
    base = existing.model_copy() if existing is not None else DraftLocationConfirmation()
    clean_addr = sanitize_intake_locality(base.address_text)
    clean_loc = sanitize_intake_locality(base.broad_locality)
    clean_taluka = sanitize_intake_text(base.broad_taluka, max_length=120)

    if not clean_taluka:
        for aliases, canonical in _TALUKA_KEYWORDS:
            alias_pattern = "|".join(re.escape(a) for a in aliases)
            if re.search(
                rf"(?:^|[\s,(])(?:{alias_pattern})"
                r"(?!\s+(?:road|street|rd|lane|chowk|nagar|colony|रोड|मार्ग|चौक|नगर|गल्ली))"
                r"(?=$|[\s,.;:!?)])",
                citizen_message,
                flags=re.IGNORECASE,
            ):
                clean_taluka = canonical
                break

    if not clean_loc and not clean_addr:
        for pattern in _LOCALITY_PHRASE_PATTERNS:
            match = pattern.search(citizen_message)
            if match:
                raw_cand = _LOCALITY_LEADING_FILLER_RE.sub("", match.group(1)).strip()
                candidate = sanitize_intake_locality(raw_cand)
                if candidate and len(candidate) >= 3:
                    clean_loc = candidate
                    clean_addr = f"{candidate}, {clean_taluka}" if clean_taluka else candidate
                    break

    return DraftLocationConfirmation(
        address_text=clean_addr or None,
        broad_locality=clean_loc or None,
        broad_taluka=clean_taluka or None,
        latitude=base.latitude,
        longitude=base.longitude,
        citizen_confirmed=bool(base.citizen_confirmed),
    )


def _extract_urgency_priority(
    citizen_message: str,
    model_priority: str | None,
) -> Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]:
    lower = citizen_message.lower()
    if any(kw in lower or kw in citizen_message for kw in _URGENCY_CRITICAL_KEYWORDS):
        return "CRITICAL"
    if any(kw in lower or kw in citizen_message for kw in _URGENCY_HIGH_KEYWORDS):
        return "HIGH" if model_priority != "CRITICAL" else "CRITICAL"
    if model_priority in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}:
        return model_priority  # type: ignore[return-value]
    return "MEDIUM"


def _extract_incident_duration(
    text: str,
    parsed: dict[str, Any],
) -> (
    Literal[
        "today_new",
        "days_1_7",
        "weeks_1_4",
        "months_1_6",
        "months_6_plus",
        "ongoing",
        "unknown",
    ]
    | None
):
    model_val = parsed.get("incident_duration")
    allowed = {
        "today_new",
        "days_1_7",
        "weeks_1_4",
        "months_1_6",
        "months_6_plus",
        "ongoing",
        "unknown",
    }
    if isinstance(model_val, str) and model_val in allowed:
        return model_val  # type: ignore[return-value]

    lower = text.lower()
    if any(k in lower or k in text for k in ("6 month", "six month", "सहा महिन्यांपासून", "6 महीने से")):
        return "months_6_plus"
    if any(k in lower or k in text for k in ("month", "महिन्यां", "महीने", "महीनों")):
        return "months_1_6"
    if any(k in lower or k in text for k in ("week", "आठवड्यां", "सप्ताह", "हफ्ते")):
        return "weeks_1_4"
    if any(
        k in lower or k in text for k in ("yesterday", "days", "दिवसांपासून", "दिवस", "दिनों", "कल से")
    ):
        return "days_1_7"
    if any(k in lower or k in text for k in ("today", "this morning", "आजपासून", "आज से")):
        return "today_new"
    if any(k in lower or k in text for k in ("ongoing", "recurring", "वारंवार", "लगातार")):
        return "ongoing"
    return None


def _build_focused_missing_prompts(
    req: PrepareDraftRequest,
    loc: DraftLocationConfirmation,
    lang: Literal["en", "hi", "mr"],
    parsed: dict[str, Any],
    duration: str | None = None,
) -> list[str]:
    prompts_i18n = _MISSING_PROMPT_I18N.get(lang, _MISSING_PROMPT_I18N["en"])
    prompts: list[str] = []
    if not loc.address_text and not loc.broad_locality and loc.latitude is None:
        prompts.append(prompts_i18n["location"])
    if not duration and not parsed.get("incident_duration"):
        prompts.append(prompts_i18n["timing"])
    if not parsed.get("desired_outcome") and len(req.citizen_message.strip()) < 100:
        prompts.append(prompts_i18n["outcome"])
    if not req.evidence_ids:
        prompts.append(prompts_i18n["evidence"])
    return prompts


def _handle_voice_transcribe(
    inp: BaseModel,
    _context: CaseExecutionContext,
    orchestrator: CaseIntelligenceOrchestrator,
) -> VoiceIntakeTranscript:
    req = VoiceTranscribeRequest.model_validate(inp)
    raw_hint = req.fallback_transcript_hint or ""
    if raw_hint.strip():
        stripped_annotations = _NON_SPEECH_ANNOTATION_RE.sub(" ", raw_hint)
        transcript = sanitize_intake_text(stripped_annotations, max_length=5000)
        if not transcript:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "No clear speech detected in voice recording; "
                    "please speak clearly and try again."
                ),
            )
        provider_name = orchestrator.settings.speech_provider.strip() or "client_transcript_hint"
        detected_lang = _normalize_intake_language(req.language_code, transcript)
        word_count = len(transcript.split())
        confidence = 0.48 if word_count < 2 or len(transcript) < 6 else 0.82
        return VoiceIntakeTranscript(
            language_code=detected_lang,
            transcript_text=transcript,
            provider=provider_name,
            confidence=confidence,
        )
    raise CaseProviderError(
        code="PROVIDER_UNCONFIGURED",
        detail=(
            "No live speech-to-text provider is configured and no client transcript was supplied."
        ),
        status_code=503,
        retryable=False,
    )


def _handle_prepare_draft(
    inp: BaseModel,
    context: CaseExecutionContext,
    orchestrator: CaseIntelligenceOrchestrator,
) -> CaseGrievanceDraftDTO:
    req = PrepareDraftRequest.model_validate(inp)
    _, system_prompt = CasePromptRegistry.get("grievance_drafting")
    clean_message = sanitize_intake_text(req.citizen_message, max_length=5000)
    resolved_lang = _normalize_intake_language(req.language_code, clean_message)

    completion = orchestrator.provider.complete_json(
        system_prompt=system_prompt,
        user_payload={
            "language_code": resolved_lang,
            "citizen_message": clean_message,
            "evidence_tags": [
                tag for ev in req.evidence_summaries for tag in ev.issue_characteristics
            ],
        },
    )
    parsed = dict(completion.parsed)
    title_raw = parsed.get("title")
    desc_raw = parsed.get("description")
    clean_title = sanitize_intake_text(
        title_raw if isinstance(title_raw, str) else "", max_length=200
    )
    if len(clean_title) < 3:
        raise CaseProviderError(
            code="MALFORMED_MODEL_RESPONSE",
            detail="Model draft output did not provide a valid title.",
            status_code=502,
            retryable=False,
        )
    clean_desc = (
        sanitize_intake_text(desc_raw if isinstance(desc_raw, str) else "", max_length=5000)
        or clean_message
    )
    loc = _extract_location_from_message(clean_message, req.location)
    suggested_priority = _extract_urgency_priority(
        clean_message,
        (
            parsed.get("suggested_priority")
            if isinstance(parsed.get("suggested_priority"), str)
            else None
        ),
    )
    extracted_duration = _extract_incident_duration(clean_message, parsed)
    missing_prompts = _build_focused_missing_prompts(
        req, loc, resolved_lang, parsed, duration=extracted_duration
    )

    draft_id = req.draft_id or str(uuid.uuid4())
    # Conversational approval like "that looks good" must NEVER auto-submit.
    draft = CaseGrievanceDraftDTO(
        draft_id=draft_id,
        citizen_user_id=context.actor_user_id,
        language_code=resolved_lang,
        title=clean_title,
        description=clean_desc[:5000],
        suggested_category_id=parsed.get("suggested_category_id"),
        suggested_subcategory=parsed.get("suggested_subcategory"),
        suggested_department_code=parsed.get("suggested_department_code"),
        suggested_priority=suggested_priority,
        location=loc,
        evidence_ids=req.evidence_ids,
        evidence_summaries=req.evidence_summaries,
        missing_info_prompts=missing_prompts,
        incident_duration=extracted_duration,
        field_states={
            "title": DraftFieldState.SUGGESTED,
            "description": DraftFieldState.SUGGESTED,
            "suggested_category_id": DraftFieldState.SUGGESTED,
            "suggested_department_code": DraftFieldState.SUGGESTED,
            "suggested_priority": DraftFieldState.SUGGESTED,
        },
        requires_explicit_submission=True,
        is_submitted=False,
    )

    with _DRAFT_STORE_LOCK:
        _DRAFT_STORE[draft.draft_id] = draft

    if context.session_id:
        orchestrator.memory.append_turn(
            session_id=context.session_id,
            owner_user_id=context.actor_user_id,
            role="assistant_draft",
            content=f"Prepared draft {draft.draft_id}",
        )
    return draft


def ensure_b03_tools_registered(orchestrator: CaseIntelligenceOrchestrator) -> None:
    """Idempotently register B03 voice & drafting tools on the orchestrator."""
    try:
        orchestrator.registry.get(CaseDomainToolName.TRANSCRIBE_INTAKE_VOICE)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.TRANSCRIBE_INTAKE_VOICE,
                allowed_scopes=frozenset({ActorScope.CITIZEN}),
                input_schema=VoiceTranscribeRequest,
                output_schema=VoiceIntakeTranscript,
                handler=lambda inp, ctx: _handle_voice_transcribe(inp, ctx, orchestrator),
                description="Transcribe citizen voice intake using B-owned adapter.",
            )
        )

    try:
        orchestrator.registry.get(CaseDomainToolName.PREPARE_GRIEVANCE_DRAFT)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.PREPARE_GRIEVANCE_DRAFT,
                allowed_scopes=frozenset({ActorScope.CITIZEN}),
                input_schema=PrepareDraftRequest,
                output_schema=CaseGrievanceDraftDTO,
                handler=lambda inp, ctx: _handle_prepare_draft(inp, ctx, orchestrator),
                description="Prepare editable grievance draft requiring explicit confirmation.",
            )
        )


def transcribe_voice_for_citizen(
    orchestrator: CaseIntelligenceOrchestrator,
    req: VoiceTranscribeRequest,
    context: CaseExecutionContext,
) -> VoiceIntakeTranscript:
    ensure_b03_tools_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.TRANSCRIBE_INTAKE_VOICE,
        req.model_dump(),
        context,
        untrusted_text_fields=("fallback_transcript_hint", "audio_filename"),
    )
    return VoiceIntakeTranscript.model_validate(res)


def prepare_draft_for_citizen(
    orchestrator: CaseIntelligenceOrchestrator,
    req: PrepareDraftRequest,
    context: CaseExecutionContext,
) -> CaseGrievanceDraftDTO:
    ensure_b03_tools_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.PREPARE_GRIEVANCE_DRAFT,
        req.model_dump(),
        context,
        untrusted_text_fields=("citizen_message",),
    )
    return CaseGrievanceDraftDTO.model_validate(res)


def update_draft_field_for_citizen(
    draft_id: str,
    citizen_user_id: str,
    req: UpdateDraftFieldRequest,
) -> CaseGrievanceDraftDTO:
    with _DRAFT_STORE_LOCK:
        draft = _DRAFT_STORE.get(draft_id)
        if draft is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found.")
        if draft.citizen_user_id != citizen_user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not own this grievance draft.",
            )
        if draft.is_submitted:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Submitted drafts cannot be edited.",
            )

        updates: dict[str, Any] = {}
        new_states = dict(draft.field_states)
        new_states[req.field_name] = req.action
        updates["field_states"] = new_states

        if req.action == DraftFieldState.REJECTED:
            if req.field_name in {
                "suggested_category_id",
                "suggested_subcategory",
                "suggested_department_code",
            }:
                updates[req.field_name] = None
        elif req.action == DraftFieldState.EDITED and req.new_value is not None:
            guard = inspect_untrusted_text(req.new_value)
            if not guard.allowed:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=guard.blocked_reason or "Edited value rejected by safety guardrails.",
                )
            max_len = 200 if req.field_name == "title" else 5000
            clean_val = sanitize_intake_text(req.new_value, max_length=max_len)
            if not clean_val:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Edited field value cannot be empty after sanitization.",
                )
            updates[req.field_name] = clean_val

        updated = draft.model_copy(update=updates)
        _DRAFT_STORE[draft_id] = updated
        return updated


def build_sanitized_confirmed_payload(
    draft: CaseGrievanceDraftDTO,
    confirmation: ExplicitSubmissionConfirmation,
) -> dict[str, Any]:
    """Validate completeness, enforce explicit confirmation, and sanitize B1 intake fields."""
    if not confirmation.explicit_user_confirmed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Explicit citizen confirmation is required before creating a grievance ticket.",
        )

    chosen_cat = sanitize_intake_text(
        confirmation.category_id or draft.suggested_category_id or "",
        max_length=64,
    )
    if not chosen_cat:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please confirm a valid grievance category before submitting.",
        )

    clean_title = sanitize_intake_text(draft.title, max_length=200)
    clean_description = sanitize_intake_text(draft.description, max_length=5000)
    if len(clean_title) < 3 or len(clean_description) < 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Incomplete draft: title and problem description are required before submitting."
            ),
        )

    locality = (
        sanitize_intake_locality(confirmation.locality)
        or sanitize_intake_locality(draft.location.broad_locality)
        or sanitize_intake_locality(draft.location.address_text)
    )
    has_confirmed_pin = bool(
        draft.location.citizen_confirmed
        and draft.location.latitude is not None
        and draft.location.longitude is not None
    )
    has_meaningful_locality = bool(re.search(r"[A-Za-z0-9\u0900-\u097F]{2,}", locality))
    if len(locality) < 2 or not has_meaningful_locality:
        if has_confirmed_pin:
            locality = f"GPS Pin ({draft.location.latitude:.4f}, {draft.location.longitude:.4f})"
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Incomplete draft: street locality or confirmed map location is required "
                    "before submitting."
                ),
            )

    clean_taluka = sanitize_intake_text(draft.location.broad_taluka, max_length=120)
    clean_ref = (
        sanitize_intake_text(
            confirmation.reference_number or draft.reference_number,
            max_length=100,
        )
        or None
    )
    clean_outcome = (
        sanitize_intake_text(
            confirmation.desired_outcome or draft.desired_outcome,
            max_length=500,
        )
        or None
    )

    return {
        "draft_id": draft.draft_id,
        "explicit_user_confirmed": True,
        "category_id": chosen_cat,
        "subcategory": confirmation.subcategory,
        "jurisdiction_id": confirmation.jurisdiction_id,
        "jurisdiction_code": confirmation.jurisdiction_code,
        "taluka_name": clean_taluka,
        "locality": locality,
        "title": clean_title,
        "description": clean_description,
        "language_code": draft.language_code,
        "priority_override": draft.suggested_priority,
        "incident_date": confirmation.incident_date or draft.incident_date,
        "incident_duration": confirmation.incident_duration or draft.incident_duration,
        "reference_number": clean_ref,
        "desired_outcome": clean_outcome,
        "latitude": draft.location.latitude if draft.location.citizen_confirmed else None,
        "longitude": draft.location.longitude if draft.location.citizen_confirmed else None,
        "evidence_ids": list(draft.evidence_ids),
    }


def submit_draft_with_explicit_confirmation(
    draft_id: str,
    citizen_user_id: str,
    confirmation: ExplicitSubmissionConfirmation,
    settings: Settings | None = None,
) -> DraftSubmitResponse:
    """Persist an explicitly confirmed AI grievance draft via canonical intake in Postgres."""
    if confirmation.draft_id != draft_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation draft_id does not match URL draft_id.",
        )

    with _DRAFT_STORE_LOCK:
        draft = _DRAFT_STORE.get(draft_id)
        if draft is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found.")
        if draft.citizen_user_id != citizen_user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not own this grievance draft.",
            )
        if draft.is_submitted:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Draft has already been submitted.",
            )

    sanitized = build_sanitized_confirmed_payload(draft, confirmation)
    chosen_cat = sanitized["category_id"]

    try:
        citizen_uuid = uuid.UUID(citizen_user_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid authenticated citizen UUID is required to submit a grievance.",
        ) from exc

    locality = sanitized["locality"]
    chosen_incident_date = sanitized["incident_date"]
    chosen_incident_duration = sanitized["incident_duration"]
    chosen_reference_number = sanitized["reference_number"]
    chosen_desired_outcome = sanitized["desired_outcome"]

    draft_idem_key = f"ai-draft:{draft_id}"
    digest_base = (
        f"{draft_id}:{chosen_cat}:{sanitized['title']}:{sanitized['description']}:"
        f"{sanitized['taluka_name']}:{locality}:{confirmation.jurisdiction_id}"
    )
    if any(
        v is not None
        for v in (
            chosen_incident_date,
            chosen_incident_duration,
            chosen_reference_number,
            chosen_desired_outcome,
        )
    ):
        digest_base = (
            f"{digest_base}:{chosen_incident_date}:{chosen_incident_duration}:"
            f"{chosen_reference_number}:{chosen_desired_outcome}"
        )
    draft_digest = hashlib.sha256(digest_base.encode()).hexdigest()

    with open_rls_transaction(citizen_uuid, settings=settings) as conn:
        acquire_intake_idempotency_lock(
            conn,
            actor_user_id=citizen_uuid,
            idempotency_key=draft_idem_key,
        )
        replay = lookup_intake_idempotency(
            conn,
            actor_user_id=citizen_uuid,
            idempotency_key=draft_idem_key,
            payload_sha256=draft_digest,
        )
        if replay is not None:
            existing_gid, existing_ref = replay
            with _DRAFT_STORE_LOCK:
                current = _DRAFT_STORE.get(draft_id)
                if current is not None:
                    _DRAFT_STORE[draft_id] = current.model_copy(update={"is_submitted": True})
            return DraftSubmitResponse(
                draft_id=draft_id,
                grievance_id=existing_gid,
                grievance_reference=existing_ref,
                replayed=True,
                classification_job_key=f"classify:{existing_gid}:v1",
            )
        profile = conn.execute(
            """
            SELECT display_name, preferred_language
            FROM app.user_profiles
            WHERE id = %s;
            """,
            (citizen_uuid,),
        ).fetchone()
        if profile is None or not (profile[0] and str(profile[0]).strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please complete your citizen profile before raising a grievance.",
            )
        reporter_name = str(profile[0]).strip()
        preferred_language = str(profile[1] or draft.language_code or "en")

        category = load_category_policy(
            conn,
            category_id=chosen_cat,
            subcategory=confirmation.subcategory,
            jurisdiction_id=confirmation.jurisdiction_id,
            strict_hackfusion_profile=settings.hackfusion_strict_profile,
        )

        jurisdiction_id: uuid.UUID | None = None
        taluka_name = sanitized["taluka_name"]
        if confirmation.jurisdiction_id is not None:
            j_row = conn.execute(
                """
                SELECT id, name
                FROM app.jurisdictions
                WHERE id = %s AND jurisdiction_level = 'TALUKA';
                """,
                (confirmation.jurisdiction_id,),
            ).fetchone()
            if j_row is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Selected taluka is invalid.",
                )
            jurisdiction_id, taluka_name = j_row[0], str(j_row[1])
        else:
            if confirmation.jurisdiction_code and confirmation.jurisdiction_code.strip():
                j_row = conn.execute(
                    """
                    SELECT id, name
                    FROM app.jurisdictions
                    WHERE jurisdiction_code = %s AND jurisdiction_level = 'TALUKA'
                    LIMIT 1;
                    """,
                    (confirmation.jurisdiction_code.strip(),),
                ).fetchone()
                if j_row is not None:
                    jurisdiction_id, taluka_name = j_row[0], str(j_row[1])
            if jurisdiction_id is None and taluka_name:
                j_row = conn.execute(
                    """
                    SELECT id, name
                    FROM app.jurisdictions
                    WHERE jurisdiction_level = 'TALUKA' AND LOWER(name) = LOWER(%s)
                    LIMIT 1;
                    """,
                    (taluka_name,),
                ).fetchone()
                if j_row is not None:
                    jurisdiction_id, taluka_name = j_row[0], str(j_row[1])
            if jurisdiction_id is None:
                j_row = conn.execute(
                    """
                    SELECT j.id, j.name
                    FROM app.department_jurisdictions dj
                    JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
                    WHERE dj.department_id = %s AND j.jurisdiction_level = 'TALUKA'
                    ORDER BY j.name ASC
                    LIMIT 1;
                    """,
                    (category.department_id,),
                ).fetchone()
                if j_row is not None:
                    jurisdiction_id, taluka_name = j_row[0], str(j_row[1])

        created = create_grievance_record_in_tx(
            conn,
            citizen_user_id=citizen_uuid,
            actor_user_id=citizen_uuid,
            actor_kind="citizen",
            category=category,
            jurisdiction_id=jurisdiction_id,
            taluka_name=taluka_name or "",
            title=sanitized["title"],
            description=sanitized["description"],
            locality=locality,
            preferred_language=preferred_language,
            reporter_name=reporter_name,
            latitude=sanitized["latitude"],
            longitude=sanitized["longitude"],
            incident_date=chosen_incident_date,
            incident_duration=chosen_incident_duration,
            reference_number=chosen_reference_number,
            desired_outcome=chosen_desired_outcome,
            priority_override=sanitized["priority_override"],
            status_reason_code="AI_DRAFT_CONFIRMED_SUBMITTED",
            status_safe_note="Grievance submitted after explicit citizen confirmation of AI draft.",
            audit_action="GRIEVANCE_AI_DRAFT_SUBMITTED",
            audit_extra_metadata={"draft_id": draft_id},
            idempotency_key=draft_idem_key,
            payload_sha256=draft_digest,
        )

    with _DRAFT_STORE_LOCK:
        current = _DRAFT_STORE.get(draft_id)
        if current is not None:
            _DRAFT_STORE[draft_id] = current.model_copy(update={"is_submitted": True})

    from app.features.communications.live_local_dispatch import (
        schedule_citizen_lifecycle_notification,
    )

    schedule_citizen_lifecycle_notification(
        settings,
        grievance_id=created.grievance_id,
        status_label="REPORTED",
        event_type="grievance.submitted",
        note=f"Registered under {created.department_name} in {created.taluka_name}.",
    )

    return DraftSubmitResponse(
        draft_id=draft_id,
        grievance_id=created.grievance_id,
        grievance_reference=created.tracking_ref,
        replayed=False,
        classification_job_key=(
            created.classification_job_key or f"classify:{created.grievance_id}:v1"
        ),
    )
