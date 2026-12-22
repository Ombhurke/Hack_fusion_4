"""B08: Resolution Verification & Citizen Dispute/Reopen Assistance."""

from __future__ import annotations

import unicodedata
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    ResolutionVerificationResult,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    RegisteredTool,
)


class ResolutionVerifyRequest(BaseModel):
    """Input payload comparing original grievance against officer resolution."""

    grievance_id: str = Field(..., min_length=1, max_length=128)
    original_title: str = Field(..., min_length=3, max_length=200)
    original_description: str = Field(..., min_length=5, max_length=5000)
    officer_resolution_notes: str = Field(default="", max_length=5000)
    resolution_evidence_attached: bool = False
    citizen_feedback_note: str | None = Field(default=None, max_length=2000)
    original_evidence_ids: list[str] = Field(default_factory=list)
    completion_evidence_ids: list[str] = Field(default_factory=list)
    original_evidence_tags: list[str] = Field(default_factory=list)
    completion_evidence_tags: list[str] = Field(default_factory=list)
    completion_evidence_notes: str = Field(default="", max_length=2000)


_IRRELEVANT_EVIDENCE_MARKERS = frozenset(
    {
        "irrelevant",
        "unrelated",
        "wrong_photo",
        "wrong_location",
        "selfie",
        "meme",
        "random",
        "indoor_wall",
    }
)

_INCONCLUSIVE_EVIDENCE_MARKERS = frozenset(
    {
        "blurry",
        "blurred",
        "low_resolution",
        "low_res",
        "dark",
        "blank",
        "inconclusive",
        "uncertain",
        "partial",
        "obstructed",
    }
)


def _tokenize(text: str) -> set[str]:
    buf: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch.isalnum() or cat.startswith("M") or ch == "_":
            buf.append(ch.lower())
        else:
            buf.append(" ")
    return {tok for tok in "".join(buf).split() if len(tok) > 3}


def _contains_non_ascii_script(text: str) -> bool:
    return any(ord(ch) > 127 for ch in text)


def _handle_verify_resolution(
    inp: BaseModel,
    _context: CaseExecutionContext,
    _orchestrator: CaseIntelligenceOrchestrator,
) -> ResolutionVerificationResult:
    req = ResolutionVerifyRequest.model_validate(inp)
    officer_note = req.officer_resolution_notes.strip()
    has_officer_notes = len(officer_note) >= 5

    orig_tokens = _tokenize(
        f"{req.original_title} {req.original_description} {' '.join(req.original_evidence_tags)}"
    )
    res_tokens = _tokenize(f"{officer_note} {req.completion_evidence_notes}")
    overlap = orig_tokens & res_tokens
    cross_script = (
        has_officer_notes
        and len(overlap) == 0
        and (
            _contains_non_ascii_script(f"{req.original_title} {req.original_description}")
            != _contains_non_ascii_script(officer_note)
        )
    )

    addressed: list[str] = []
    unresolved: list[str] = []

    if not has_officer_notes:
        unresolved.append("Official officer resolution notes are missing from the status history.")
    elif cross_script:
        unresolved.append(
            "Cross-language or non-Latin wording cannot be verified reliably by lexical overlap "
            "alone; human confirmation is recommended."
        )
    elif overlap:
        addressed.append(
            f"Officer resolution note shares issue terms ({', '.join(sorted(overlap)[:5])}); "
            "this deterministic overlap check is non-binding."
        )
    else:
        unresolved.append(
            "Officer resolution notes do not clearly reference the specific issue described."
        )

    has_completion_evidence = bool(
        req.resolution_evidence_attached or req.completion_evidence_ids
    )
    comp_tags_norm = {tag.strip().lower().replace(" ", "_") for tag in req.completion_evidence_tags}
    orig_tags_norm = {tag.strip().lower().replace(" ", "_") for tag in req.original_evidence_tags}
    comp_text_tokens = _tokenize(
        f"{' '.join(req.completion_evidence_tags)} {req.completion_evidence_notes}"
    )

    evidence_status: Literal["matched", "missing", "irrelevant", "inconclusive"] = "matched"
    reused_original_ids = {
        oid.strip() for oid in req.original_evidence_ids if oid.strip()
    } & {cid.strip() for cid in req.completion_evidence_ids if cid.strip()}
    if not has_completion_evidence:
        evidence_status = "missing"
        unresolved.append("No post-resolution photo or inspection proof attached.")
    elif reused_original_ids:
        evidence_status = "inconclusive"
        unresolved.append(
            "Completion evidence reuses an original grievance attachment ID rather than new "
            "after-repair proof; independent human verification required."
        )
    elif comp_tags_norm & _IRRELEVANT_EVIDENCE_MARKERS or (
        orig_tags_norm
        and comp_tags_norm
        and not (orig_tags_norm & comp_tags_norm)
        and not (orig_tokens & comp_text_tokens)
    ):
        evidence_status = "irrelevant"
        unresolved.append(
            "Completion evidence appears irrelevant or mismatched to the original issue; "
            "human review required."
        )
    elif comp_tags_norm & _INCONCLUSIVE_EVIDENCE_MARKERS or any(
        hint in req.completion_evidence_notes.lower()
        for hint in ("blur", "dark", "uncertain", "inconclusive", "partial")
    ):
        evidence_status = "inconclusive"
        unresolved.append(
            "Completion evidence quality is blurry, partial, or inconclusive; visual review "
            "is needed before closure."
        )
    else:
        addressed.append(
            "Post-resolution attachment metadata is present (comparing original and completion "
            "records cleanly), though live visual proof requires human or vision-model check."
        )

    citizen_unhappy = bool(
        req.citizen_feedback_note
        and any(
            kw in req.citizen_feedback_note.lower() or kw in req.citizen_feedback_note
            for kw in (
                "not fixed",
                "still",
                "incomplete",
                "reopen",
                "broken",
                "dispute",
                "अधूरा",
                "अपूर्ण",
                "दुरुस्त झाले नाही",
                "अजूनही",
                "बाकी",
                "ठीक नहीं",
                "अभी भी",
                "कायम",
            )
        )
    )
    if citizen_unhappy:
        unresolved.append(f"Citizen feedback indicates ongoing issue: {req.citizen_feedback_note}")

    recommends_reopen = bool(
        citizen_unhappy
        or not has_officer_notes
        or cross_script
        or len(overlap) == 0
        or evidence_status in {"irrelevant", "inconclusive"}
    )
    if evidence_status in {"irrelevant", "inconclusive"} or not has_officer_notes or cross_script:
        confidence = 0.35
    elif not unresolved:
        # Honest ceiling for deterministic keyword + attachment-metadata checks (no media AI)
        confidence = 0.65
    else:
        confidence = 0.45

    note_excerpt = (
        f"Official officer note: '{officer_note[:200]}'."
        if has_officer_notes
        else "Official officer resolution notes were not recorded in the status timeline."
    )
    post_summary = (
        "Metadata and checklist comparison found matching issue terms and a post-resolution "
        "attachment record, though media pixels are not automatically verified. Please verify "
        "the physical outcome before confirming."
        if has_completion_evidence
        else "Keyword comparison found matching issue terms in the officer note, though no "
        "post-resolution attachment timestamp was detected. Please visually inspect the outcome "
        "before confirming."
    )
    citizen_explanation = (
        f"Metadata-and-text checklist comparison (not official visual AI verification). "
        f"{note_excerpt} "
        + (
            "Some points remain missing, mismatched, inconclusive, or disputed; you may submit "
            "a review request (dispute) without changing official case status directly."
            if recommends_reopen
            else post_summary
        )
    )

    return ResolutionVerificationResult(
        grievance_id=req.grievance_id,
        resolution_summary=(
            officer_note[:400]
            if has_officer_notes
            else "No official officer resolution notes recorded."
        ),
        addressed_points=addressed,
        unresolved_points=unresolved,
        citizen_explanation=citizen_explanation,
        recommends_reopen_or_dispute=recommends_reopen,
        confidence=confidence,
        evidence_comparison_status=evidence_status,
        check_mode="metadata_and_text_only",
        official_status_changed=False,
    )


def ensure_b08_tool_registered(orchestrator: CaseIntelligenceOrchestrator) -> None:
    """Idempotently register B08 verify_resolution tool."""
    try:
        orchestrator.registry.get(CaseDomainToolName.VERIFY_RESOLUTION)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.VERIFY_RESOLUTION,
                allowed_scopes=frozenset(
                    {ActorScope.CITIZEN, ActorScope.OFFICER, ActorScope.SUPERVISOR}
                ),
                input_schema=ResolutionVerifyRequest,
                output_schema=ResolutionVerificationResult,
                handler=lambda inp, ctx: _handle_verify_resolution(inp, ctx, orchestrator),
                description=(
                    "Compare officer resolution against original grievance without changing status."
                ),
            )
        )


def verify_resolution_for_actor(
    orchestrator: CaseIntelligenceOrchestrator,
    req: ResolutionVerifyRequest,
    context: CaseExecutionContext,
) -> ResolutionVerificationResult:
    ensure_b08_tool_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.VERIFY_RESOLUTION,
        req.model_dump(),
        context,
        untrusted_text_fields=("original_description", "citizen_feedback_note"),
    )
    return ResolutionVerificationResult.model_validate(res)
