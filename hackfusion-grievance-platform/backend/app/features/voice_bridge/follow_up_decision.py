"""V4 Departmental AI Employee voice follow-up decision & workflow-resume logic.

Core invariants:
- ElevenLabs is a communication executor, NEVER the independent decision-maker.
- Before proposing a call, check existing case history, attachments, prior answers,
  active verification cycles, policy requirements, consent, opt-out, and prior call
  outcomes. If the information already exists, DO NOT call again.
- Never present uncertain AI inferences as proven false statements; ask neutrally.
- Never overwrite evidence, silently change category/location, or auto-close a case
  based on a call.
- Never trigger repeated automatic redials after declined, unanswered, late,
  conflicting, or duplicate responses.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

_CASE_REF_RE = re.compile(r"\b(LS-\d{4}-[A-Z0-9]{4,16})\b", re.IGNORECASE)

_CALL_VERBS = (
    "call",
    "phone",
    "ring",
    "voice follow",
    "follow up",
    "confirm whether",
    "ask the citizen",
    "verify by call",
    "reach out",
)

_VERIFICATION_HINTS = (
    "restored",
    "resolved",
    "fixed",
    "completed",
    "repaired",
    "cleared",
    "working now",
    "water supply",
    "verification",
    "confirm whether",
)

_EVIDENCE_HINTS = ("photo", "picture", "image", "evidence", "proof", "video", "document")
_LOCATION_HINTS = ("landmark", "location", "address", "taluka", "ward", "street", "spot", "near")


def _scrub(text: str | None, *, limit: int = 240) -> str:
    if not text or not isinstance(text, str):
        return ""
    cleaned = text.strip()[:limit]
    return re.sub(r"\S+@\S+|\+?\d[\d .()-]{6,}\d", "[redacted]", cleaned)


class VoiceFollowUpObjective(BaseModel):
    """Structured calling objective generated for approval preview & execution."""

    model_config = ConfigDict(extra="forbid")

    case_ref: str
    case_version: int = Field(ge=1)
    department_id: str | None = None
    objective_type: Literal["clarification", "resolution_verification"]
    reason_code: str
    reason_summary: str
    cycle_id: str | None = None
    permitted_facts: list[str] = Field(default_factory=list)
    missing_or_conflicting_fields: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list, max_length=8)
    language: Literal["en", "hi", "mr"] = "en"
    deadline_at: str | None = None
    success_criteria: list[str] = Field(default_factory=list)
    sensitive_or_identity_hiding: bool = False
    voice_consent_confirmed: bool = False
    auto_close_allowed: bool = False


class VoiceFollowUpDecision(BaseModel):
    """Deterministic decision explaining whether a call should be proposed."""

    model_config = ConfigDict(extra="forbid")

    should_call: bool
    blocked_reason: str | None = None
    needs_clarification: bool = False
    clarification_prompt: str | None = None
    objective: VoiceFollowUpObjective | None = None
    approval_required: bool = True
    live_call_dispatched: bool = False


class OfficerVoiceCommandResolution(BaseModel):
    """Result of resolving a natural-language officer voice request in AI Employee chat."""

    model_config = ConfigDict(extra="forbid")

    matched_voice_command: bool
    resolved_case_ref: str | None = None
    ambiguous: bool = False
    clarification_question: str | None = None
    authorized: bool = True
    decision: VoiceFollowUpDecision | None = None


class V4VoiceResumeOutcome(BaseModel):
    """Authoritative V4 reassessment plan after an authenticated voice result or callback."""

    model_config = ConfigDict(extra="forbid")

    case_ref: str
    case_version: int
    next_v4_state: Literal[
        "AWAITING_CITIZEN_CLARIFICATION",
        "OFFICER_REVIEW_REQUIRED",
        "DUPLICATE_IGNORED",
        "REOPEN_INVESTIGATION_REVIEW",
        "CLOSURE_REVIEW_CANDIDATE",
    ]
    durable_wait_reason: str | None = None
    ai_employee_next_action: str
    evidence_overwritten: bool = False
    category_changed: bool = False
    location_changed: bool = False
    auto_closed: bool = False
    auto_redial_scheduled: bool = False
    rationale: str


def _question_for_field(field_name: str, *, language: str = "en") -> str:
    key = field_name.strip().lower()
    if language == "mr":
        mapping = {
            "landmark": "कृपया तक्रारीच्या ठिकाणाजवळील नेमकी खूण किंवा इमारत सांगू शकाल का?",
            "exact_location": "कृपया या समस्येचे नेमके ठिकाण आणि जवळचा रस्ता सांगू शकाल का?",
            "location_mismatch": "नोंदवलेल्या पत्त्याबाबत आम्हाला खात्री करायची आहे — ही समस्या नेमक्या कोणत्या भागात आहे?",
            "photo_evidence": "या समस्येचे छायाचित्र तुमच्याकडे आहे का? असल्यास आम्ही WhatsApp वर लिंक पाठवू शकतो का?",
            "problem_details": "कृपया समस्या काय आहे आणि ती कधीपासून सुरू आहे याबद्दल थोडी अधिक माहिती सांगाल का?",
            "contradiction": "नोंदवलेल्या माहितीतील तपशील जुळवून घेण्यासाठी कृपया सध्याची नेमकी परिस्थिती स्पष्ट कराल का?",
            "access_blocked": "या समस्येमुळे रस्ता किंवा प्रवेश मार्ग सध्या बंद आहे का?",
            "days_seen": "ही समस्या साधारण किती दिवसांपासून दिसत आहे?",
        }
        return mapping.get(key, f"कृपया '{field_name}' याबद्दल अधिक माहिती सांगू शकाल का?")
    if language == "hi":
        mapping = {
            "landmark": "क्या आप समस्या वाली जगह के पास का सटीक लैंडमार्क या इमारत बता सकते हैं?",
            "exact_location": "क्या आप समस्या का सटीक स्थान और पास की सड़क बता सकते हैं?",
            "location_mismatch": "दर्ज पते की पुष्टि के लिए, क्या आप बता सकते हैं कि यह समस्या वास्तव में किस क्षेत्र में है?",
            "photo_evidence": "क्या आपके पास इस समस्या की तस्वीर उपलब्ध है? यदि हाँ, तो क्या हम WhatsApp पर अनुरोध भेजें?",
            "problem_details": "कृपया समस्या क्या है और यह कब से है, इसके बारे में थोड़ी और जानकारी दें।",
            "contradiction": "दर्ज विवरण की पुष्टि करने के लिए कृपया बताएं कि वर्तमान वास्तविक स्थिति क्या है?",
            "access_blocked": "क्या इस समस्या से रास्ता या प्रवेश फिलहाल बाधित है?",
            "days_seen": "यह समस्या कितने दिनों से बनी हुई है?",
        }
        return mapping.get(key, f"क्या आप '{field_name}' के बारे में स्पष्ट जानकारी दे सकते हैं?")
    mapping = {
        "landmark": "Could you please share the nearest exact landmark or building for this issue?",
        "exact_location": "Could you please confirm the exact location and nearest road where this is occurring?",
        "location_mismatch": "We want to confirm the location details — which exact area or taluka is affected?",
        "photo_evidence": "Do you have a clear photo of the issue? If so, may we send a WhatsApp upload request?",
        "problem_details": "Could you please clarify what exactly is happening and when you first noticed it?",
        "contradiction": "To make sure our record is accurate, could you please confirm the current facts on the ground?",
        "access_blocked": "Is road or pedestrian access currently blocked by this issue?",
        "days_seen": "Roughly how many days have you noticed this issue?",
    }
    return mapping.get(key, f"Could you please confirm the missing detail for '{field_name}'?")


def _verification_questions(summary: str, *, language: str = "en") -> list[str]:
    safe_topic = _scrub(summary, limit=90) or "the reported civic issue"
    if language == "mr":
        return [
            f"तुमच्या तक्रारीतील '{safe_topic}' या समस्येवर केलेली कार्यवाही पूर्ण झाली आहे का?",
            "समस्या अद्याप कायम असल्यास किंवा अंशतः सुटली असल्यास, कृपया नेमकी सध्याची स्थिती सांगा.",
        ]
    if language == "hi":
        return [
            f"आपकी शिकायत '{safe_topic}' पर की गई कार्रवाई से क्या समस्या वास्तव में हल हो गई है?",
            "यदि समस्या अभी भी बनी हुई है या आंशिक रूप से हल हुई है, तो कृपया वर्तमान स्थिति बताएं।",
        ]
    return [
        f"Regarding your reported issue ({safe_topic}), has the corrective action actually resolved it?",
        "If the problem is still present or only partially fixed, could you please describe what you see now?",
    ]


def evaluate_voice_follow_up_need(
    *,
    case_ref: str,
    case_version: int,
    department_id: str | None = None,
    summary: str = "",
    description: str = "",
    landmark: str | None = None,
    broad_locality: str | None = None,
    attachments_count: int = 0,
    prior_answers: dict[str, Any] | None = None,
    policy_required_fields: list[str] | None = None,
    policy_evidence_required: bool = False,
    contradictions: list[str] | None = None,
    location_mismatch: bool = False,
    active_cycle_id: str | None = None,
    verification_answered: bool = False,
    voice_consent_active: bool = False,
    voice_opted_out: bool = False,
    declined_before: bool = False,
    last_call_outcome: str | None = None,
    sensitive_or_identity_hiding: bool = False,
    language: str = "en",
    deadline_at: str | None = None,
    requested_by_officer: bool = False,
    officer_focus_fields: list[str] | None = None,
    officer_objective_type: Literal["clarification", "resolution_verification"] | None = None,
) -> VoiceFollowUpDecision:
    """Decide whether a voice follow-up call proposal is justified.

    Checks existing history, attachments, prior answers, policy rules, consent, and
    previous call attempts BEFORE proposing any call.
    """
    lang: Literal["en", "hi", "mr"] = language if language in ("en", "hi", "mr") else "en"  # type: ignore[assignment]
    if voice_opted_out:
        return VoiceFollowUpDecision(should_call=False, blocked_reason="CITIZEN_OPTED_OUT")
    if declined_before and not requested_by_officer:
        return VoiceFollowUpDecision(should_call=False, blocked_reason="CITIZEN_PREVIOUSLY_DECLINED")
    if not requested_by_officer and (last_call_outcome or "").lower() in {
        "no_answer",
        "early_hangup",
        "transport_failure",
        "declined",
    }:
        return VoiceFollowUpDecision(should_call=False, blocked_reason="PRIOR_CALL_ATTEMPT_REQUIRES_OFFICER_REVIEW")

    existing = {k.strip().lower(): str(v).strip() for k, v in (prior_answers or {}).items() if str(v or "").strip()}
    if (landmark or "").strip():
        existing.setdefault("landmark", landmark.strip())
    if (broad_locality or "").strip():
        existing.setdefault("exact_location", broad_locality.strip())
    if attachments_count > 0:
        existing.setdefault("photo_evidence", f"{attachments_count} attachment(s) on file")

    permitted_facts: list[str] = []
    if summary.strip() or description.strip():
        safe_fact = _scrub(summary or description, limit=180)
        if sensitive_or_identity_hiding:
            safe_fact = re.sub(r"\S+@\S+|\+?\d[\d .()-]{6,}\d", "[redacted]", safe_fact)
        permitted_facts.append(safe_fact)
    if (broad_locality or "").strip() and not sensitive_or_identity_hiding:
        permitted_facts.append(f"Recorded area: {_scrub(broad_locality, limit=80)}")
    if attachments_count > 0:
        permitted_facts.append(f"Attachments already on file: {attachments_count}")

    # Resolution verification flow (explicit active cycle, never re-ask if already answered!)
    if officer_objective_type == "resolution_verification" or (active_cycle_id and not verification_answered):
        if verification_answered:
            return VoiceFollowUpDecision(should_call=False, blocked_reason="VERIFICATION_ALREADY_ANSWERED")
        if not active_cycle_id:
            return VoiceFollowUpDecision(
                should_call=False,
                blocked_reason="NO_ACTIVE_VERIFICATION_CYCLE",
                needs_clarification=True,
                clarification_prompt="There is no active resolution-verification cycle for this case yet. Open a verification cycle first or choose clarification.",
            )
        questions = _verification_questions(summary or description, language=lang)
        return VoiceFollowUpDecision(
            should_call=True,
            objective=VoiceFollowUpObjective(
                case_ref=case_ref,
                case_version=case_version,
                department_id=department_id,
                objective_type="resolution_verification",
                reason_code="PENDING_RESOLUTION_VERIFICATION",
                reason_summary="Confirm directly with the citizen whether the reported corrective action resolved the issue.",
                cycle_id=active_cycle_id,
                permitted_facts=permitted_facts,
                missing_or_conflicting_fields=["resolution_confirmation"],
                questions=questions,
                language=lang,
                deadline_at=deadline_at,
                success_criteria=[
                    "Explicit identity and consent verified before discussing the case.",
                    "Citizen explicitly confirms resolved, not_resolved, unsure, or declined.",
                    "Saved as pending_officer_review with transcript provenance (never auto-closes).",
                ],
                sensitive_or_identity_hiding=sensitive_or_identity_hiding,
                voice_consent_confirmed=voice_consent_active,
                auto_close_allowed=False,
            ),
        )

    # Clarification flow: check policy, missing details, contradictions, location mismatch, evidence.
    missing: list[str] = []
    reason_code = "MISSING_ESSENTIAL_INFO"
    reason_parts: list[str] = []

    if contradictions:
        reason_code = "CONTRADICTORY_DESCRIPTION"
        missing.append("contradiction")
        # Neutral wording — never assert uncertain inference as a proven false statement!
        reason_parts.append("Details in the report appear to need neutral confirmation with the citizen.")
    if location_mismatch:
        if reason_code == "MISSING_ESSENTIAL_INFO":
            reason_code = "LOCATION_MISMATCH"
        if "location_mismatch" not in missing:
            missing.append("location_mismatch")
        reason_parts.append("Recorded location details may need confirmation to route field teams accurately.")

    req_fields = list(policy_required_fields or [])
    if officer_focus_fields:
        for f in officer_focus_fields:
            if f not in req_fields:
                req_fields.append(f)

    for field_name in req_fields:
        key = field_name.strip().lower()
        if key in existing:
            continue
        if key not in missing:
            missing.append(key)

    if policy_evidence_required and attachments_count == 0 and "photo_evidence" not in existing:
        if "photo_evidence" not in missing:
            missing.append("photo_evidence")
        if reason_code == "MISSING_ESSENTIAL_INFO":
            reason_code = "INSUFFICIENT_EVIDENCE"
        reason_parts.append("Active policy requires supporting evidence and none is attached yet.")

    # Do NOT ask again if description is already rich and nothing required is missing!
    if not missing and not (summary.strip() or description.strip()):
        missing.append("problem_details")

    if not missing:
        return VoiceFollowUpDecision(
            should_call=False,
            blocked_reason="REQUIRED_INFORMATION_ALREADY_PRESENT",
        )

    questions = [_question_for_field(f, language=lang) for f in missing[:6]]
    if not reason_parts:
        reason_parts.append(f"Missing details required to proceed: {', '.join(missing[:5])}.")

    return VoiceFollowUpDecision(
        should_call=True,
        objective=VoiceFollowUpObjective(
            case_ref=case_ref,
            case_version=case_version,
            department_id=department_id,
            objective_type="clarification",
            reason_code=reason_code,
            reason_summary=" ".join(reason_parts)[:320],
            permitted_facts=permitted_facts,
            missing_or_conflicting_fields=missing[:8],
            questions=questions,
            language=lang,
            deadline_at=deadline_at,
            success_criteria=[
                "Explicit identity and consent verified before discussing the case.",
                "Each question asked neutrally without asserting AI inferences as fact.",
                "Citizen explicitly confirms corrected/missing answers before saving pending review.",
                "Saved with transcript provenance; never overwrites attachments or category/location automatically.",
            ],
            sensitive_or_identity_hiding=sensitive_or_identity_hiding,
            voice_consent_confirmed=voice_consent_active,
            auto_close_allowed=False,
        ),
    )


def resolve_officer_voice_command(
    message: str,
    *,
    attached_case_ref: str | None = None,
    authorized_case_refs: set[str] | None = None,
    case_loader=None,
) -> OfficerVoiceCommandResolution:
    """Parse a natural-language officer voice request in AI Employee chat.

    Resolves the exact case reference, recipient authorization, and objective.
    Asks for clarification whenever the target case or intent is ambiguous.
    """
    text = (message or "").strip()
    lower = text.lower()
    if not any(v in lower for v in _CALL_VERBS):
        return OfficerVoiceCommandResolution(matched_voice_command=False)

    refs = [m.upper() for m in _CASE_REF_RE.findall(text)]
    unique_refs = list(dict.fromkeys(refs))
    if len(unique_refs) > 1:
        return OfficerVoiceCommandResolution(
            matched_voice_command=True,
            ambiguous=True,
            clarification_question=(
                f"Multiple grievance references were mentioned ({', '.join(unique_refs)}). "
                "Which single grievance should I prepare a voice follow-up proposal for?"
            ),
        )
    target_ref = unique_refs[0] if unique_refs else ((attached_case_ref or "").strip().upper() or None)
    if not target_ref:
        return OfficerVoiceCommandResolution(
            matched_voice_command=True,
            ambiguous=True,
            clarification_question=(
                "Please specify or attach the grievance reference (e.g., LS-2026-XXXXXXXX) "
                "before I prepare a voice call approval preview."
            ),
        )
    if authorized_case_refs is not None and target_ref not in {r.upper() for r in authorized_case_refs}:
        return OfficerVoiceCommandResolution(
            matched_voice_command=True,
            resolved_case_ref=target_ref,
            authorized=False,
            clarification_question=f"You are not authorized to initiate a voice follow-up for {target_ref}.",
        )

    is_verification = any(h in lower for h in _VERIFICATION_HINTS)
    focus_fields: list[str] = []
    if any(h in lower for h in _LOCATION_HINTS):
        focus_fields.append("landmark" if "landmark" in lower else "exact_location")
    if any(h in lower for h in _EVIDENCE_HINTS):
        focus_fields.append("photo_evidence")
    if not is_verification and not focus_fields:
        focus_fields.append("problem_details")

    snap: dict[str, Any] = case_loader(target_ref) if case_loader is not None else {}
    if case_loader is not None and not snap:
        return OfficerVoiceCommandResolution(
            matched_voice_command=True,
            resolved_case_ref=target_ref,
            ambiguous=True,
            clarification_question=f"Grievance {target_ref} was not found within your authorized scope.",
        )

    decision = evaluate_voice_follow_up_need(
        case_ref=target_ref,
        case_version=int(snap.get("case_version") or snap.get("version") or 1),
        department_id=snap.get("department_id"),
        summary=str(snap.get("summary") or ""),
        description=str(snap.get("description") or ""),
        landmark=snap.get("landmark"),
        broad_locality=snap.get("broad_locality"),
        attachments_count=int(snap.get("attachments_count") or 0),
        prior_answers=snap.get("prior_answers"),
        policy_required_fields=list(snap.get("policy_required_fields") or []),
        policy_evidence_required=bool(snap.get("policy_evidence_required", False)),
        active_cycle_id=snap.get("cycle_id"),
        verification_answered=bool(snap.get("verification_answered", False)),
        voice_consent_active=bool(snap.get("voice_consent_active", snap.get("consent_active", False))),
        voice_opted_out=bool(snap.get("voice_opted_out", snap.get("opted_out", False))),
        declined_before=bool(snap.get("declined", False)),
        sensitive_or_identity_hiding=bool(snap.get("sensitive") or snap.get("identity_hiding")),
        language=str(snap.get("preferred_language") or "en"),
        deadline_at=snap.get("deadline_at"),
        requested_by_officer=True,
        officer_focus_fields=focus_fields,
        officer_objective_type="resolution_verification" if is_verification else "clarification",
    )
    return OfficerVoiceCommandResolution(
        matched_voice_command=True,
        resolved_case_ref=target_ref,
        ambiguous=decision.needs_clarification,
        clarification_question=decision.clarification_prompt,
        authorized=True,
        decision=decision,
    )


def assess_voice_result_for_v4_resume(
    *,
    case_ref: str,
    case_version: int,
    kind: str,
    outcome: str | None = None,
    explicitly_confirmed: bool = False,
    unresolved_fields: list[str] | None = None,
    disagreement_detected: bool = False,
    is_late: bool = False,
    duplicate: bool = False,
    sensitive: bool = False,
) -> V4VoiceResumeOutcome:
    """Determine the authoritative V4 workflow transition after a voice event.

    Invariants enforced on every branch:
    - evidence_overwritten=False
    - category_changed=False
    - location_changed=False
    - auto_closed=False
    - auto_redial_scheduled=False
    """
    if duplicate:
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="DUPLICATE_IGNORED",
            ai_employee_next_action="no_op_duplicate_voice_result",
            rationale="Duplicate authenticated voice submission ignored idempotently; no workflow replay or redial.",
        )
    if sensitive:
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="OFFICER_REVIEW_REQUIRED",
            ai_employee_next_action="mandatory_human_officer_review",
            rationale="Sensitive or identity-hiding case always requires human officer review.",
        )
    if is_late:
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="OFFICER_REVIEW_REQUIRED",
            ai_employee_next_action="review_late_response_separately",
            rationale="Late voice response preserved in history for separate officer review without overwriting prior outcome.",
        )
    if disagreement_detected:
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="OFFICER_REVIEW_REQUIRED",
            ai_employee_next_action="hold_disagreement_for_officer_review",
            rationale="Voice response conflicts with another channel (email/WhatsApp); held for officer adjudication.",
        )

    norm_outcome = (outcome or "").strip().lower()
    if kind in {"no_answer", "silence", "voicemail", "busy", "failed", "early_hangup", "transport_failure"} or norm_outcome in {
        "no_answer",
        "declined",
        "early_hangup",
        "transport_failure",
        "failed",
        "busy",
        "silence",
    }:
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="OFFICER_REVIEW_REQUIRED" if norm_outcome == "declined" else "AWAITING_CITIZEN_CLARIFICATION",
            durable_wait_reason="VOICE_DECLINED" if norm_outcome == "declined" else "VOICE_ATTEMPT_UNANSWERED",
            ai_employee_next_action="await_officer_or_alternate_channel",
            rationale=f"Voice outcome '{norm_outcome or kind}' recorded without automatic redial; officer may choose another channel or wait.",
        )

    if not explicitly_confirmed:
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="AWAITING_CITIZEN_CLARIFICATION",
            durable_wait_reason="VOICE_CONFIRMATION_INCOMPLETE",
            ai_employee_next_action="await_explicit_confirmation",
            rationale="Unconfirmed voice response cannot alter grievance fields or close the case.",
        )

    if kind == "clarification":
        rem = list(unresolved_fields or [])
        if rem:
            return V4VoiceResumeOutcome(
                case_ref=case_ref,
                case_version=case_version,
                next_v4_state="AWAITING_CITIZEN_CLARIFICATION",
                durable_wait_reason="FIELDS_STILL_MISSING",
                ai_employee_next_action="officer_review_partial_clarification",
                rationale=f"Partial clarification saved pending review; fields still missing: {', '.join(rem)}.",
            )
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="OFFICER_REVIEW_REQUIRED",
            ai_employee_next_action="officer_review_clarification_complete",
            rationale="Confirmed clarification saved pending officer review; category/location/evidence unchanged until approved.",
        )

    # resolution_verification
    if norm_outcome == "resolved":
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="CLOSURE_REVIEW_CANDIDATE",
            ai_employee_next_action="queue_evidence_and_officer_closure_review",
            rationale="Citizen confirmed resolution on call; queued for officer review with evidence check (never auto-closed).",
        )
    if norm_outcome == "not_resolved":
        return V4VoiceResumeOutcome(
            case_ref=case_ref,
            case_version=case_version,
            next_v4_state="REOPEN_INVESTIGATION_REVIEW",
            ai_employee_next_action="reopen_investigation_review",
            rationale="Citizen reported issue NOT resolved; routed to investigation reassessment review.",
        )
    return V4VoiceResumeOutcome(
        case_ref=case_ref,
        case_version=case_version,
        next_v4_state="OFFICER_REVIEW_REQUIRED",
        ai_employee_next_action="escalate_uncertain_verification_review",
        rationale="Verification response was unsure or non-committal; escalated for officer review.",
    )
