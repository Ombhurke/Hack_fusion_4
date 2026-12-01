"""B03: Conversational, Voice & Multilingual Grievance Drafting Service."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any, Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    CaseGrievanceDraftDTO,
    DraftFieldState,
    DraftLocationConfirmation,
    EvidenceAnalysisResult,
    ExplicitSubmissionConfirmation,
    VoiceIntakeTranscript,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    CasePromptRegistry,
    RegisteredTool,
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
    """Result of explicit citizen submission confirmation."""

    draft_id: str
    grievance_reference: str
    status: Literal["SUBMITTED"] = "SUBMITTED"
    explicit_user_confirmed: Literal[True] = True


_DRAFT_STORE_LOCK = threading.Lock()
_DRAFT_STORE: dict[str, CaseGrievanceDraftDTO] = {}


def _infer_draft_fields(
    msg: str, evidence_summaries: list[EvidenceAnalysisResult]
) -> dict[str, Any]:
    lower = msg.lower()
    if any(k in lower for k in ("water", "pipe", "leak", "tap", "पानी", "पाणी")):
        cat, sub, dept, prio = "CAT-WATER-01", "Pipeline Leakage", "DEPT-WATER", "HIGH"
        title = "Water supply or pipeline leakage issue"
    elif any(k in lower for k in ("sewage", "drain", "gutter", "नाली", "गटार")):
        cat, sub, dept, prio = "CAT-SANITATION-01", "Drainage Overflow", "DEPT-SANITATION", "HIGH"
        title = "Drainage or sewage overflow complaint"
    elif any(k in lower for k in ("light", "lamp", "dark", "बिजली", "दिवा")):
        cat, sub, dept, prio = "CAT-LIGHT-01", "Streetlight Outage", "DEPT-ELECTRICAL", "MEDIUM"
        title = "Street lighting outage complaint"
    elif any(k in lower for k in ("pothole", "road", "crater", "सड़क", "खड्डा", "रस्ता")):
        cat, sub, dept, prio = "CAT-ROADS-01", "Road Surface Damage", "DEPT-ROADS", "HIGH"
        title = "Road damage or pothole complaint"
    else:
        cat, sub, dept, prio = "CAT-GENERAL-01", "Civic Service Request", "DEPT-GENERAL", "MEDIUM"
        title = "Civic grievance draft"

    for ev in evidence_summaries:
        if "electrical_hazard" in ev.issue_characteristics:
            prio = "CRITICAL"
            break

    return {
        "title": title,
        "description": msg.strip(),
        "suggested_category_id": cat,
        "suggested_subcategory": sub,
        "suggested_department_code": dept,
        "suggested_priority": prio,
    }


def _handle_voice_transcribe(
    inp: BaseModel,
    _context: CaseExecutionContext,
    orchestrator: CaseIntelligenceOrchestrator,
) -> VoiceIntakeTranscript:
    req = VoiceTranscribeRequest.model_validate(inp)
    provider_name = orchestrator.settings.speech_provider.strip() or "deterministic-voice-fallback"
    transcript = (
        req.fallback_transcript_hint.strip()
        if req.fallback_transcript_hint and req.fallback_transcript_hint.strip()
        else f"[Voice recording {req.audio_filename} received in {req.language_code}]"
    )
    return VoiceIntakeTranscript(
        language_code=req.language_code,
        transcript_text=transcript,
        provider=provider_name,
        confidence=0.82 if req.fallback_transcript_hint else 0.65,
    )


def _handle_prepare_draft(
    inp: BaseModel,
    context: CaseExecutionContext,
    orchestrator: CaseIntelligenceOrchestrator,
) -> CaseGrievanceDraftDTO:
    req = PrepareDraftRequest.model_validate(inp)
    _, system_prompt = CasePromptRegistry.get("grievance_drafting")

    def _fallback() -> dict[str, Any]:
        return _infer_draft_fields(req.citizen_message, req.evidence_summaries)

    completion = orchestrator.provider.complete_json(
        system_prompt=system_prompt,
        user_payload={
            "language_code": req.language_code,
            "citizen_message": req.citizen_message,
            "evidence_tags": [
                tag for ev in req.evidence_summaries for tag in ev.issue_characteristics
            ],
        },
        fallback_factory=_fallback,
    )
    parsed = json.loads(completion.content)
    loc = req.location or DraftLocationConfirmation()
    missing_prompts: list[str] = []
    if not loc.address_text and loc.latitude is None:
        missing_prompts.append("Please confirm the street address or map pin for this issue.")
    if not req.evidence_ids:
        missing_prompts.append("Optional: attach a photo or PDF if available.")

    draft_id = req.draft_id or str(uuid.uuid4())
    # Conversational approval like "that looks good" must NEVER auto-submit.
    draft = CaseGrievanceDraftDTO(
        draft_id=draft_id,
        citizen_user_id=context.actor_user_id,
        language_code=req.language_code,
        title=parsed.get("title", "Civic grievance draft")[:200],
        description=parsed.get("description", req.citizen_message)[:5000],
        suggested_category_id=parsed.get("suggested_category_id"),
        suggested_subcategory=parsed.get("suggested_subcategory"),
        suggested_department_code=parsed.get("suggested_department_code"),
        suggested_priority=parsed.get("suggested_priority", "MEDIUM"),
        location=loc,
        evidence_ids=req.evidence_ids,
        evidence_summaries=req.evidence_summaries,
        missing_info_prompts=missing_prompts,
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
            updates[req.field_name] = req.new_value

        updated = draft.model_copy(update=updates)
        _DRAFT_STORE[draft_id] = updated
        return updated


def submit_draft_with_explicit_confirmation(
    draft_id: str,
    citizen_user_id: str,
    confirmation: ExplicitSubmissionConfirmation,
) -> DraftSubmitResponse:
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

        submitted_draft = draft.model_copy(update={"is_submitted": True})
        _DRAFT_STORE[draft_id] = submitted_draft

    ref = f"LS-AI-{uuid.uuid4().hex[:8].upper()}"
    return DraftSubmitResponse(draft_id=draft_id, grievance_reference=ref)
