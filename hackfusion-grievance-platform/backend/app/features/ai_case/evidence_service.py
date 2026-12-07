"""B02: AI Evidence Understanding & Multimodal Analysis service."""

from __future__ import annotations

from fastapi import HTTPException, status
from pydantic import BaseModel, Field, ValidationError

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    EvidenceAnalysisResult,
    classify_confidence_band,
)
from app.features.ai_case.provider import CaseProviderError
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
    )
    parsed = dict(completion.parsed)
    parsed["evidence_id"] = req.evidence_id
    parsed["mime_type"] = mime
    parsed["is_official_verification"] = False
    try:
        confidence = float(parsed.get("confidence", 0.6))
    except (TypeError, ValueError) as exc:
        raise CaseProviderError(
            code="MALFORMED_MODEL_RESPONSE",
            detail="Model evidence output contained invalid confidence value.",
            status_code=502,
            retryable=False,
        ) from exc
    parsed.setdefault("confidence_band", classify_confidence_band(confidence))
    try:
        result = EvidenceAnalysisResult.model_validate(parsed)
    except ValidationError as exc:
        raise CaseProviderError(
            code="MALFORMED_MODEL_RESPONSE",
            detail="Model evidence output failed structured contract validation.",
            status_code=502,
            retryable=False,
        ) from exc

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
