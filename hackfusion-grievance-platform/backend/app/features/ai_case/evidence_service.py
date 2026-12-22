"""B02: AI Evidence Understanding & Multimodal Analysis service."""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np
from fastapi import HTTPException, status
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, ValidationError

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    EvidenceAnalysisResult,
    classify_confidence_band,
)
from app.features.ai_case.guardrails import inspect_untrusted_text
from app.features.ai_case.provider import CaseProviderError
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    CasePromptRegistry,
    RegisteredTool,
)
from app.services.evidence_service import extract_pdf_text_excerpt, normalize_image_for_vision

SUPPORTED_EVIDENCE_MIMES: frozenset[str] = frozenset(
    {"image/jpeg", "image/png", "image/webp", "application/pdf"}
)
MAX_EVIDENCE_FILE_SIZE_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class ImageQualityDiagnostics:
    """Deterministic image sharpness, exposure, and dimension diagnostics."""

    is_low_resolution: bool
    is_blank_or_uniform: bool
    is_blurry: bool
    quality_hint: str | None
    uncertainty_note: str | None


def assess_image_quality_from_bytes(raw_bytes: bytes) -> ImageQualityDiagnostics:
    """Inspect decoded pixels for blank frames, blur, or low resolution without external APIs."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as src:
            img = ImageOps.exif_transpose(src).convert("RGB")
            width, height = img.size
            sample = img.resize((128, 128), Image.Resampling.BILINEAR)
            arr = np.asarray(sample, dtype=np.float32) / 255.0
    except Exception:
        return ImageQualityDiagnostics(
            is_low_resolution=True,
            is_blank_or_uniform=False,
            is_blurry=True,
            quality_hint="Image could not be inspected cleanly; upload a clear JPEG, PNG, or WebP.",
            uncertainty_note="Pixel quality pre-check could not decode image dimensions.",
        )

    luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    luma_mean = float(np.mean(luma))
    luma_std = float(np.std(luma))
    gx = np.abs(luma[:, 1:] - luma[:, :-1])
    gy = np.abs(luma[1:, :] - luma[:-1, :])
    edge_mean = float((np.mean(gx) + np.mean(gy)) * 0.5)

    is_low_res = width < 320 or height < 240
    is_blank = luma_std < 0.03
    is_dark = (not is_blank) and (luma_mean < 0.12)
    is_overexposed = (not is_blank) and (luma_mean > 0.94)
    is_blurry = (not is_blank) and (edge_mean < 0.015)

    hints: list[str] = []
    if is_low_res:
        hints.append(
            f"Image resolution ({width}x{height}) is low; upload a clearer close-up photo."
        )
    if is_blank:
        hints.append(
            "Photo appears blank or lacks visible contrast; capture the issue in good lighting."
        )
    elif is_dark:
        hints.append(
            "Photo is too dark to inspect details clearly; retake in brighter lighting."
        )
    elif is_overexposed:
        hints.append(
            "Photo appears overexposed or washed out; retake without direct glare."
        )
    elif is_blurry:
        hints.append(
            "Photo appears blurry or out of focus; hold the camera steady and retake."
        )

    joined = " ".join(hints) if hints else None
    note = (
        f"Deterministic pixel check flagged image quality issue ({joined})"
        if joined
        else None
    )
    return ImageQualityDiagnostics(
        is_low_resolution=is_low_res,
        is_blank_or_uniform=is_blank,
        is_blurry=is_blurry,
        quality_hint=joined,
        uncertainty_note=note,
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
    inline_images: list[tuple[str, str]] = Field(default_factory=list, exclude=True)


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
    if req.file_size_bytes is not None and req.file_size_bytes > MAX_EVIDENCE_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Evidence file exceeds the 10 MB maximum allowed size.",
        )

    _, system_prompt = CasePromptRegistry.get("evidence_analysis")
    completion = orchestrator.provider.complete_json(
        system_prompt=system_prompt,
        user_payload=req.model_dump(exclude={"inline_images"}),
        images=req.inline_images or None,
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

    notes = list(parsed.get("uncertainty_notes") or [])
    if mime.startswith("image/") and not req.inline_images:
        metadata_note = "Metadata-only check (no raw image pixels were inspected)."
        if metadata_note not in notes:
            notes.append(metadata_note)
    elif mime == "application/pdf" and not (
        req.extracted_pdf_text and req.extracted_pdf_text.strip()
    ):
        pdf_meta_note = "Metadata-only check (no extractable PDF text was available)."
        if pdf_meta_note not in notes:
            notes.append(pdf_meta_note)
    if req.file_size_bytes is not None and req.file_size_bytes < 1024 and not parsed.get(
        "quality_feedback"
    ):
        parsed["quality_feedback"] = (
            "File size is unusually small; ensure the uploaded evidence is complete and legible."
        )
        confidence = min(confidence, 0.55)

    parsed["confidence"] = confidence
    parsed["confidence_band"] = classify_confidence_band(confidence)
    parsed["uncertainty_notes"] = notes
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
    raw_payload = req.model_dump(exclude={"inline_images"})
    if req.inline_images:
        raw_payload["inline_images"] = list(req.inline_images)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.ANALYSE_EVIDENCE,
        raw_payload,
        context,
        untrusted_text_fields=("citizen_description", "extracted_pdf_text", "filename"),
    )
    return EvidenceAnalysisResult.model_validate(res)


def _safe_untrusted_text(value: str | None, fallback: str) -> str:
    if not value or not value.strip():
        return ""
    if not inspect_untrusted_text(value).allowed:
        return fallback
    return value.strip()


def inspect_stored_grievance_attachment(
    *,
    orchestrator: CaseIntelligenceOrchestrator,
    context: CaseExecutionContext,
    attachment_id: str,
    mime_type: str,
    filename: str | None,
    file_size_bytes: int | None,
    citizen_description: str,
    raw_bytes: bytes,
) -> EvidenceAnalysisResult:
    """Server-side multimodal inspection for uploaded grievance evidence (staff-only)."""
    mime = mime_type.lower().strip()
    if mime not in SUPPORTED_EVIDENCE_MIMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported evidence MIME type '{mime_type}' for B02 analysis.",
        )

    inline_images: list[tuple[str, str]] = []
    width_px: int | None = None
    height_px: int | None = None
    extracted_pdf: str | None = None
    img_quality: ImageQualityDiagnostics | None = None

    if mime.startswith("image/"):
        img_quality = assess_image_quality_from_bytes(raw_bytes)
        norm_mime, b64, dims = normalize_image_for_vision(raw_bytes, mime)
        width_px, height_px = dims
        inline_images.append((norm_mime, b64))
    elif mime == "application/pdf":
        extracted_pdf = extract_pdf_text_excerpt(raw_bytes) or None
        if extracted_pdf:
            extracted_pdf = (
                _safe_untrusted_text(
                    extracted_pdf,
                    "[PDF text omitted due to untrusted instruction pattern]",
                )
                or None
            )

    safe_desc = _safe_untrusted_text(
        citizen_description,
        "[Citizen description omitted due to untrusted instruction pattern]",
    )[:2000]
    safe_name = (_safe_untrusted_text(filename, "evidence_attachment") or "evidence_attachment")[
        :255
    ]

    req = EvidenceAnalysisRequest(
        evidence_id=attachment_id,
        mime_type=mime,
        filename=safe_name,
        file_size_bytes=file_size_bytes,
        width_px=width_px,
        height_px=height_px,
        citizen_description=safe_desc,
        extracted_pdf_text=extracted_pdf,
        inline_images=inline_images,
    )
    analysis = analyse_evidence_for_actor(orchestrator, req, context)
    if img_quality and img_quality.quality_hint:
        merged_notes = list(analysis.uncertainty_notes)
        if img_quality.uncertainty_note and img_quality.uncertainty_note not in merged_notes:
            merged_notes.append(img_quality.uncertainty_note)
        capped_conf = min(analysis.confidence, 0.56)
        return analysis.model_copy(
            update={
                "quality_feedback": img_quality.quality_hint,
                "confidence": capped_conf,
                "confidence_band": classify_confidence_band(capped_conf),
                "uncertainty_notes": merged_notes,
            }
        )
    return analysis
