"""B04: AI Classification, Triage & Routing Recommendations Service."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    TriageRecommendationResult,
    classify_confidence_band,
    requires_human_review,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    CasePromptRegistry,
    RegisteredTool,
)

# Authoritative catalogue subset aligned with LokSuno category/department masters.
OFFICIAL_CATEGORY_CATALOGUE: dict[str, dict[str, Any]] = {
    "CAT-ROADS-01": {
        "subcategory": "Road Surface Damage",
        "department": "DEPT-ROADS",
        "guideline": "Public Works SLA: 5 working days for major arterial potholes.",
    },
    "CAT-WATER-01": {
        "subcategory": "Pipeline Leakage",
        "department": "DEPT-WATER",
        "guideline": "Water Supply SLA: 2 working days for active main-line leaks.",
    },
    "CAT-SANITATION-01": {
        "subcategory": "Drainage Overflow",
        "department": "DEPT-SANITATION",
        "guideline": "Sanitation SLA: 3 working days for blocked drains or sewage.",
    },
    "CAT-LIGHT-01": {
        "subcategory": "Streetlight Outage",
        "department": "DEPT-ELECTRICAL",
        "guideline": "Electrical SLA: 4 working days for streetlamp replacement.",
    },
}

OFFICIAL_JURISDICTIONS: frozenset[str] = frozenset(
    {"NANDED-CENTRAL", "NANDED-NORTH", "NANDED-SOUTH", "WARDHA-GENERAL"}
)


class TriageRecommendRequest(BaseModel):
    """Input payload for B04 classification and routing recommendation."""

    draft_or_grievance_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=3, max_length=200)
    description: str = Field(..., min_length=5, max_length=5000)
    broad_locality: str | None = Field(default=None, max_length=120)
    broad_taluka: str | None = Field(default=None, max_length=120)
    is_sensitive: bool = False
    has_evidence: bool = False


def _deterministic_triage_fallback(req: TriageRecommendRequest) -> dict[str, Any]:
    text = f"{req.title} {req.description}".lower()
    matches: list[tuple[str, str, str]] = []

    if any(k in text for k in ("pothole", "road", "asphalt", "crater", "खड्डा")):
        matches.append(("CAT-ROADS-01", "HIGH", "Road damage affects commuter safety."))
    if any(k in text for k in ("water", "pipe", "leak", "पानी", "पाणी")):
        matches.append(("CAT-WATER-01", "HIGH", "Active water leakage risks supply loss."))
    if any(k in text for k in ("sewage", "drain", "garbage", "नाली", "गटार")):
        matches.append(("CAT-SANITATION-01", "HIGH", "Sanitation overflow poses health risk."))
    if any(k in text for k in ("light", "lamp", "dark", "wire", "दिवा")):
        matches.append(("CAT-LIGHT-01", "MEDIUM", "Streetlight outage affects night visibility."))

    missing: list[str] = []
    if not req.broad_locality:
        missing.append("Broad locality or landmark needed for accurate ward routing.")
    if not req.has_evidence:
        missing.append("Supporting photo/document can speed up officer triage.")

    jurisdiction = "NANDED-CENTRAL"
    if req.broad_taluka and "north" in req.broad_taluka.lower():
        jurisdiction = "NANDED-NORTH"
    elif req.broad_taluka and "south" in req.broad_taluka.lower():
        jurisdiction = "NANDED-SOUTH"

    if len(matches) == 1:
        cat_id, prio, rationale = matches[0]
        meta = OFFICIAL_CATEGORY_CATALOGUE[cat_id]
        confidence = 0.86 if req.broad_locality else 0.78
        return {
            "draft_or_grievance_id": req.draft_or_grievance_id,
            "recommended_category_id": cat_id,
            "recommended_subcategory": meta["subcategory"],
            "recommended_department_code": meta["department"],
            "recommended_jurisdiction_code": jurisdiction,
            "recommended_priority": "CRITICAL" if req.is_sensitive else prio,
            "urgency_rationale": rationale,
            "missing_details": missing,
            "service_guidelines": [meta["guideline"]],
            "confidence": confidence,
        }

    # Ambiguous (0 matches or multiple conflicting categories) -> low confidence + human review
    return {
        "draft_or_grievance_id": req.draft_or_grievance_id,
        "recommended_category_id": matches[0][0] if matches else None,
        "recommended_subcategory": (
            OFFICIAL_CATEGORY_CATALOGUE[matches[0][0]]["subcategory"] if matches else None
        ),
        "recommended_department_code": (
            OFFICIAL_CATEGORY_CATALOGUE[matches[0][0]]["department"] if matches else None
        ),
        "recommended_jurisdiction_code": jurisdiction,
        "recommended_priority": "HIGH" if req.is_sensitive else "MEDIUM",
        "urgency_rationale": (
            "Case description is ambiguous or spans multiple categories; "
            "human triage review is recommended."
        ),
        "missing_details": missing,
        "service_guidelines": ["Route to triage officer for manual category confirmation."],
        "confidence": 0.52,
    }


def _validate_against_catalogue(
    parsed: dict[str, Any],
    is_sensitive: bool,
) -> TriageRecommendationResult:
    cat_id = parsed.get("recommended_category_id")
    dept_code = parsed.get("recommended_department_code")
    jur_code = parsed.get("recommended_jurisdiction_code")
    confidence = float(parsed.get("confidence", 0.5))

    cat_entry = OFFICIAL_CATEGORY_CATALOGUE.get(cat_id) if cat_id else None
    cat_valid = bool(cat_entry and cat_entry["department"] == dept_code)
    jur_valid = bool(jur_code and jur_code in OFFICIAL_JURISDICTIONS)
    catalogue_validated = cat_valid and jur_valid

    needs_review = (
        requires_human_review(confidence, is_sensitive=is_sensitive) or not catalogue_validated
    )

    return TriageRecommendationResult(
        draft_or_grievance_id=parsed["draft_or_grievance_id"],
        recommended_category_id=cat_id if cat_valid else None,
        recommended_subcategory=parsed.get("recommended_subcategory") if cat_valid else None,
        recommended_department_code=dept_code if cat_valid else None,
        recommended_jurisdiction_code=jur_code if jur_valid else None,
        recommended_priority=parsed.get("recommended_priority", "MEDIUM"),
        urgency_rationale=parsed.get("urgency_rationale", "Requires triage review."),
        missing_details=parsed.get("missing_details", []),
        service_guidelines=parsed.get("service_guidelines", []),
        confidence=round(confidence, 2),
        confidence_band=classify_confidence_band(confidence),
        catalogue_validated=catalogue_validated,
        requires_human_review=needs_review,
        is_autonomous_assignment=False,
    )


def _handle_recommend_triage(
    inp: BaseModel,
    _context: CaseExecutionContext,
    orchestrator: CaseIntelligenceOrchestrator,
) -> TriageRecommendationResult:
    req = TriageRecommendRequest.model_validate(inp)
    _, system_prompt = CasePromptRegistry.get("triage")
    completion = orchestrator.provider.complete_json(
        system_prompt=system_prompt,
        user_payload=req.model_dump(),
        fallback_factory=lambda: _deterministic_triage_fallback(req),
    )
    parsed = json.loads(completion.content)
    parsed["draft_or_grievance_id"] = req.draft_or_grievance_id
    return _validate_against_catalogue(parsed, is_sensitive=req.is_sensitive)


def ensure_b04_tool_registered(orchestrator: CaseIntelligenceOrchestrator) -> None:
    """Idempotently register B04 recommend_triage tool on the orchestrator."""
    try:
        orchestrator.registry.get(CaseDomainToolName.RECOMMEND_TRIAGE)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.RECOMMEND_TRIAGE,
                allowed_scopes=frozenset(
                    {ActorScope.CITIZEN, ActorScope.OFFICER, ActorScope.SUPERVISOR}
                ),
                input_schema=TriageRecommendRequest,
                output_schema=TriageRecommendationResult,
                handler=lambda inp, ctx: _handle_recommend_triage(inp, ctx, orchestrator),
                description=(
                    "Recommend validated category, department, and priority "
                    "without autonomous assignment."
                ),
            )
        )


def recommend_triage_for_actor(
    orchestrator: CaseIntelligenceOrchestrator,
    req: TriageRecommendRequest,
    context: CaseExecutionContext,
) -> TriageRecommendationResult:
    ensure_b04_tool_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.RECOMMEND_TRIAGE,
        req.model_dump(),
        context,
        untrusted_text_fields=("title", "description"),
    )
    return TriageRecommendationResult.model_validate(res)
