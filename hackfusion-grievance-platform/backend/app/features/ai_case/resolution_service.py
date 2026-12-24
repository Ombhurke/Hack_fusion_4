"""B08: Resolution Verification & Citizen Dispute/Reopen Assistance."""

from __future__ import annotations

import unicodedata
import uuid
from typing import Any, Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.database import open_rls_transaction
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
from app.features.officer_dashboard.service import pick_primary_role, resolve_staff_scopes
from app.services.lifecycle_evidence_service import lifecycle_tables_available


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


def authorize_and_hydrate_resolution_verify_request(
    actor_user_id: uuid.UUID,
    client_req: ResolutionVerifyRequest,
    settings: Settings,
) -> tuple[CaseExecutionContext, ResolutionVerifyRequest]:
    """Derive official grievance facts, officer notes, and finalized proof strictly from DB.

    Ignores client-supplied officer_resolution_notes, resolution_evidence_attached,
    original_evidence_ids, completion_evidence_ids, and completion_evidence_tags so callers
    cannot forge official verification inputs or read another user's case.
    """
    cleaned_ref = client_req.grievance_id.strip()
    if not cleaned_ref:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grievance not found.",
        )
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authoritative grievance database is currently unavailable.",
        )

    try:
        parsed_uuid = uuid.UUID(cleaned_ref)
        where_sql = "g.id = %s"
        lookup_param: Any = parsed_uuid
    except ValueError:
        where_sql = "UPPER(g.tracking_ref) = UPPER(%s)"
        lookup_param = cleaned_ref

    with open_rls_transaction(actor_user_id, settings=settings) as conn:
        if not lifecycle_tables_available(conn):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Resolution evidence verification is not yet enabled on this database "
                    "(requires migration 20261212000100)."
                ),
            )
        row = conn.execute(
            f"""
            SELECT
                g.id,
                g.tracking_ref,
                g.citizen_user_id,
                g.department_id,
                g.jurisdiction_id,
                g.status,
                g.title,
                COALESCE(pd.raw_complaint_text, g.public_summary, g.title)
            FROM app.grievances g
            LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
            WHERE {where_sql}
              AND g.deleted_at IS NULL
            LIMIT 1;
            """,
            (lookup_param,),
        ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your authorized scope.",
            )

        g_id, tracking_ref, citizen_owner_id, dept_id, jur_id, g_status, db_title, db_desc = row
        actor_scope = ActorScope.CITIZEN
        is_owner = str(citizen_owner_id) == str(actor_user_id)
        if not is_owner:
            scopes = resolve_staff_scopes(conn, actor_user_id)
            in_scope = any(
                (s.role == "admin" and s.department_id is None)
                or (
                    s.department_id == dept_id
                    and (s.jurisdiction_id is None or s.jurisdiction_id == jur_id)
                )
                for s in scopes
            )
            if not in_scope:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized to inspect this grievance resolution.",
                )
            primary_role = pick_primary_role(scopes)
            actor_scope = (
                ActorScope.SUPERVISOR
                if primary_role in {"supervisor", "admin"}
                else ActorScope.OFFICER
            )

        # Fetch original citizen attachment IDs (strictly separated from completion evidence).
        orig_att_rows = conn.execute(
            """
            SELECT id
            FROM app.grievance_attachments
            WHERE grievance_id = %s AND deleted_at IS NULL;
            """,
            (g_id,),
        ).fetchall()
        orig_ev_ids = [str(r[0]) for r in orig_att_rows]

        # Fetch latest authoritative resolution attempt (approved or pending review).
        attempt_row = conn.execute(
            """
            SELECT id, resolution_note, decision_status
            FROM app.grievance_resolution_attempts
            WHERE grievance_id = %s
              AND (
                  decision_status = 'APPROVED'
                  OR (%s = ANY(ARRAY['RESOLUTION_PENDING_REVIEW', 'RESOLVED', 'CLOSED', 'REOPENED'])
                      AND decision_status = 'PENDING_REVIEW')
              )
            ORDER BY attempt_number DESC, created_at DESC
            LIMIT 1;
            """,
            (g_id, str(g_status or "").upper()),
        ).fetchone()

        officer_note = ""
        completion_ev_ids: list[str] = []
        if attempt_row is not None:
            attempt_id, attempt_note, _ = attempt_row
            officer_note = str(attempt_note or "").strip()
            comp_rows = conn.execute(
                """
                SELECT id
                FROM app.grievance_lifecycle_evidence
                WHERE grievance_id = %s
                  AND resolution_attempt_id = %s
                  AND evidence_purpose = 'RESOLUTION_EVIDENCE'
                  AND upload_state = 'FINALIZED'
                  AND deleted_at IS NULL
                ORDER BY created_at ASC;
                """,
                (g_id, attempt_id),
            ).fetchall()
            completion_ev_ids = [str(r[0]) for r in comp_rows]

        # Keep citizen feedback bounded as untrusted input;
        # all official fields are strictly overwritten with DB-derived authoritative values.
        authoritative_req = ResolutionVerifyRequest(
            grievance_id=str(g_id),
            original_title=str(db_title or tracking_ref)[:200],
            original_description=str(db_desc or db_title or tracking_ref)[:5000],
            officer_resolution_notes=officer_note[:5000],
            resolution_evidence_attached=bool(completion_ev_ids),
            citizen_feedback_note=(
                client_req.citizen_feedback_note[:2000]
                if client_req.citizen_feedback_note
                else None
            ),
            original_evidence_ids=orig_ev_ids,
            completion_evidence_ids=completion_ev_ids,
            original_evidence_tags=[],
            completion_evidence_tags=[],
            completion_evidence_notes="",
        )

    return (
        CaseExecutionContext(
            actor_user_id=str(actor_user_id),
            actor_scope=actor_scope,
        ),
        authoritative_req,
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
