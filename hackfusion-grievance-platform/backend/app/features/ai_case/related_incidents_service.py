"""B05: Duplicate and Related-Incident Detection Service."""

from __future__ import annotations

import math
from datetime import datetime

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    RelatedIncidentDetectionResult,
    RelatedIncidentMatchType,
    RelatedIncidentSuggestion,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    RegisteredTool,
)


class CandidateGrievanceRecord(BaseModel):
    """Structured candidate grievance metadata for B05 comparison."""

    grievance_id: str = Field(..., min_length=1, max_length=128)
    grievance_reference: str = Field(..., min_length=1, max_length=64)
    citizen_user_id: str = Field(..., min_length=1, max_length=128)
    category_id: str | None = Field(default=None, max_length=64)
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1, max_length=5000)
    broad_locality: str | None = Field(default=None, max_length=120)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    created_at: datetime | None = None


class RelatedIncidentsDetectRequest(BaseModel):
    """Input payload for B05 duplicate and related-incident detection."""

    source_grievance_id: str = Field(..., min_length=1, max_length=128)
    source_citizen_user_id: str = Field(..., min_length=1, max_length=128)
    category_id: str | None = Field(default=None, max_length=64)
    title: str = Field(..., min_length=3, max_length=200)
    description: str = Field(..., min_length=5, max_length=5000)
    broad_locality: str | None = Field(default=None, max_length=120)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    created_at: datetime | None = None
    candidates: list[CandidateGrievanceRecord] = Field(default_factory=list)


def _tokenize(text: str) -> set[str]:
    cleaned = "".join(ch.lower() if ch.isalnum() else " " for ch in text)
    return {tok for tok in cleaned.split() if len(tok) > 2}


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _score_candidate(
    req: RelatedIncidentsDetectRequest,
    cand: CandidateGrievanceRecord,
) -> RelatedIncidentSuggestion | None:
    if cand.grievance_id == req.source_grievance_id:
        return None

    src_tokens = _tokenize(f"{req.title} {req.description}")
    cand_tokens = _tokenize(f"{cand.title} {cand.description}")
    union = src_tokens | cand_tokens
    text_sim = (len(src_tokens & cand_tokens) / len(union)) if union else 0.0

    signals: list[str] = []
    score = text_sim * 0.50
    if text_sim >= 0.25:
        signals.append("semantic_text_overlap")

    same_category = bool(
        req.category_id and cand.category_id and req.category_id == cand.category_id
    )
    if same_category:
        score += 0.20
        signals.append("category_match")

    same_locality = bool(
        req.broad_locality
        and cand.broad_locality
        and req.broad_locality.strip().lower() == cand.broad_locality.strip().lower()
    )
    if same_locality:
        score += 0.15
        signals.append("locality_match")

    geo_close = False
    geo_far = False
    if (
        req.latitude is not None
        and req.longitude is not None
        and cand.latitude is not None
        and cand.longitude is not None
    ):
        dist_m = _haversine_meters(req.latitude, req.longitude, cand.latitude, cand.longitude)
        if dist_m <= 250.0:
            geo_close = True
            score += 0.20
            signals.append("geo_proximity_250m")
        elif dist_m > 1500.0:
            geo_far = True

    same_day = False
    if req.created_at and cand.created_at:
        diff_hours = abs((req.created_at - cand.created_at).total_seconds()) / 3600.0
        if diff_hours <= 48.0:
            same_day = True
            score += 0.05
            signals.append("temporal_proximity_48h")

    clamped = min(round(score, 2), 0.99)
    if clamped < 0.35:
        return None

    same_citizen = req.source_citizen_user_id == cand.citizen_user_id
    if same_citizen and clamped >= 0.55:
        match_type = RelatedIncidentMatchType.SAME_CITIZEN_DUPLICATE
        explanation = (
            "Likely duplicate submission by the same citizen with overlapping "
            "description and category."
        )
    elif (geo_close or same_locality) and not geo_far and (same_day or clamped >= 0.55):
        match_type = RelatedIncidentMatchType.MULTI_CITIZEN_SAME_INCIDENT
        explanation = (
            "Multiple reports near the same location/time suggest the same civic incident; "
            "preserve both citizen references."
        )
    elif geo_far or (not same_locality and text_sim >= 0.25):
        match_type = RelatedIncidentMatchType.SIMILAR_DIFFERENT_LOCATION
        explanation = "Similar issue characteristics reported in a different location."
    else:
        match_type = RelatedIncidentMatchType.RECURRING_ROOT_CAUSE
        explanation = "Recurring issue in the same category/locality that may share a root cause."

    return RelatedIncidentSuggestion(
        target_grievance_id=cand.grievance_id,
        target_reference=cand.grievance_reference,
        match_type=match_type,
        similarity_score=clamped,
        matched_signals=signals,
        explanation=explanation,
    )


def _handle_detect_related_incidents(
    inp: BaseModel,
    _context: CaseExecutionContext,
    _orchestrator: CaseIntelligenceOrchestrator,
) -> RelatedIncidentDetectionResult:
    req = RelatedIncidentsDetectRequest.model_validate(inp)
    suggestions: list[RelatedIncidentSuggestion] = []
    for cand in req.candidates:
        scored = _score_candidate(req, cand)
        if scored is not None:
            suggestions.append(scored)

    suggestions.sort(key=lambda item: item.similarity_score, reverse=True)
    return RelatedIncidentDetectionResult(
        source_grievance_id=req.source_grievance_id,
        suggestions=suggestions,
        preserve_individual_references=True,
        auto_merged=False,
    )


def ensure_b05_tool_registered(orchestrator: CaseIntelligenceOrchestrator) -> None:
    """Idempotently register B05 detect_related_incidents tool."""
    try:
        orchestrator.registry.get(CaseDomainToolName.DETECT_RELATED_INCIDENTS)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.DETECT_RELATED_INCIDENTS,
                allowed_scopes=frozenset(
                    {ActorScope.CITIZEN, ActorScope.OFFICER, ActorScope.SUPERVISOR}
                ),
                input_schema=RelatedIncidentsDetectRequest,
                output_schema=RelatedIncidentDetectionResult,
                handler=lambda inp, ctx: _handle_detect_related_incidents(inp, ctx, orchestrator),
                description=(
                    "Detect duplicate/related incidents without merging or deleting records."
                ),
            )
        )


def detect_related_incidents_for_actor(
    orchestrator: CaseIntelligenceOrchestrator,
    req: RelatedIncidentsDetectRequest,
    context: CaseExecutionContext,
) -> RelatedIncidentDetectionResult:
    ensure_b05_tool_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.DETECT_RELATED_INCIDENTS,
        req.model_dump(),
        context,
        untrusted_text_fields=("title", "description"),
    )
    return RelatedIncidentDetectionResult.model_validate(res)
