"""B02: AI Evidence Understanding & Multimodal Analysis service."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    EvidenceAnalysisResult,
    classify_confidence_band,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    CasePromptRegistry,
    RegisteredTool,
)

SUPPORTED_EVIDENCE_MIMES: frozenset[str] = frozenset(
    {"image/jpeg", "image/png", "image/webp", "application/pdf"}
)


class EvidenceAnalysisRequest(BaseModel):
    """Input payload for B02 cautious multimodal evidence analysis."""

    evidence_id: str = Field(..., min_length=1, max_length=128)
    mime_type: str = Field(..., min_length=3, max_length=100)
    filename: str | None = Field(default=None, max_length=255)
    file_size_bytes: int | None = Field(default=None, ge=1)
    width_px: int | None = Field(default=None, ge=1)
    height_px: int | None = Field(default=None, ge=1)
    citizen_description: str = Field(default="", max_length=2000)
    extracted_pdf_text: str | None = Field(default=None, max_length=4000)


def _deterministic_evidence_fallback(req: EvidenceAnalysisRequest) -> dict[str, Any]:
    mime = req.mime_type.lower().strip()
    desc_lower = req.citizen_description.lower()
    pdf_lower = (req.extracted_pdf_text or "").lower()
    combined = f"{desc_lower} {pdf_lower} {(req.filename or '').lower()}"

    observations: list[dict[str, Any]] = []
    characteristics: list[str] = []
    uncertainty_notes: list[str] = [
        "AI summary is advisory only and does not constitute official verification.",
    ]

    if mime == "application/pdf":
        observations.append(
            {
                "label": "Document attachment",
                "detail": (
                    "PDF document provided; extracted text reviewed cautiously "
                    "without assuming authenticity."
                ),
                "confidence": 0.72,
            }
        )
        characteristics.append("supporting_document_pdf")
    else:
        observations.append(
            {
                "label": "Visual image attachment",
                "detail": (
                    f"Image ({mime}) attached for case context; visual inspection "
                    "by an authorised officer is still required."
                ),
                "confidence": 0.74,
            }
        )

    keyword_signals = (
        ("pothole", "road_surface_damage", "Possible road surface damage referenced"),
        ("road", "road_infrastructure", "Roadway context referenced"),
        ("water", "water_supply_or_leak", "Water or pipeline issue referenced"),
        ("leak", "water_supply_or_leak", "Leakage context referenced"),
        ("sewage", "drainage_or_sanitation", "Drainage or sanitation context referenced"),
        ("drain", "drainage_or_sanitation", "Drainage blockage or overflow referenced"),
        ("garbage", "solid_waste", "Solid waste accumulation referenced"),
        ("light", "street_lighting", "Street lighting context referenced"),
        ("wire", "electrical_hazard", "Electrical wiring context referenced"),
    )
    for kw, tag, detail in keyword_signals:
        if kw in combined and tag not in characteristics:
            characteristics.append(tag)
            observations.append({"label": tag, "detail": detail, "confidence": 0.71})

    quality_feedback: str | None = None
    confidence = 0.75 if characteristics else 0.62
    if req.width_px is not None and req.height_px is not None:
        if req.width_px < 320 or req.height_px < 240:
            quality_feedback = (
                "Image resolution is low; a clearer, well-lit photo may help officers inspect."
            )
            confidence = min(confidence, 0.58)
            uncertainty_notes.append("Low image dimensions may obscure fine details.")

    if not req.citizen_description.strip():
        relevance_hint = (
            "No citizen description provided yet; please add brief context explaining what "
            "this attachment shows."
        )
        confidence = min(confidence, 0.60)
    elif characteristics:
        relevance_hint = (
            "Attachment metadata/context aligns with the civic issue described by the citizen, "
            "subject to officer verification."
        )
    else:
        relevance_hint = (
            "Attachment received alongside citizen description; specific issue features "
            "cannot be confirmed automatically."
        )

    return {
        "evidence_id": req.evidence_id,
        "mime_type": mime,
        "visible_observations": observations,
        "issue_characteristics": characteristics,
        "relevance_hint": relevance_hint,
        "quality_feedback": quality_feedback,
        "confidence": round(confidence, 2),
        "confidence_band": classify_confidence_band(confidence).value,
        "uncertainty_notes": uncertainty_notes,
        "is_official_verification": False,
    }


def _handle_analyse_evidence(
    inp: BaseModel,
    context: CaseExecutionContext,
    orchestrator: CaseIntelligenceOrchestrator,
) -> EvidenceAnalysisResult:
    req = EvidenceAnalysisRequest.model_validate(inp)
    mime = req.mime_type.lower().strip()
    if mime not in SUPPORTED_EVIDENCE_MIMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported evidence MIME type '{req.mime_type}' for B02 analysis.",
        )

    _, system_prompt = CasePromptRegistry.get("evidence_analysis")
    completion = orchestrator.provider.complete_json(
        system_prompt=system_prompt,
        user_payload=req.model_dump(),
        fallback_factory=lambda: _deterministic_evidence_fallback(req),
    )
    parsed = json.loads(completion.content)
    parsed["is_official_verification"] = False
    parsed.setdefault("confidence_band", classify_confidence_band(parsed.get("confidence", 0.6)))
    result = EvidenceAnalysisResult.model_validate(parsed)

    if context.session_id:
        orchestrator.memory.append_turn(
            session_id=context.session_id,
            owner_user_id=context.actor_user_id,
            role="tool_evidence",
            content=f"Analysed evidence {result.evidence_id} (confidence={result.confidence})",
        )
    return result


def ensure_b02_tool_registered(orchestrator: CaseIntelligenceOrchestrator) -> None:
    """Idempotently register B02's analyse_evidence tool on the orchestrator."""
    try:
        orchestrator.registry.get(CaseDomainToolName.ANALYSE_EVIDENCE)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.ANALYSE_EVIDENCE,
                allowed_scopes=frozenset(
                    {ActorScope.CITIZEN, ActorScope.OFFICER, ActorScope.SUPERVISOR}
                ),
                input_schema=EvidenceAnalysisRequest,
                output_schema=EvidenceAnalysisResult,
                handler=lambda inp, ctx: _handle_analyse_evidence(inp, ctx, orchestrator),
                description="Analyse C1/C2 citizen evidence cautiously without fabricating facts.",
            )
        )


def analyse_evidence_for_actor(
    orchestrator: CaseIntelligenceOrchestrator,
    req: EvidenceAnalysisRequest,
    context: CaseExecutionContext,
) -> EvidenceAnalysisResult:
    """Run B02 evidence analysis through B01 guardrails, tool registry, and audit."""
    ensure_b02_tool_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.ANALYSE_EVIDENCE,
        req.model_dump(),
        context,
        untrusted_text_fields=("citizen_description", "extracted_pdf_text", "filename"),
    )
    return EvidenceAnalysisResult.model_validate(res)
