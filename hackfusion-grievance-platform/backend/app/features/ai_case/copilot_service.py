"""B06: Officer Investigation Copilot & B-owned Officer SOP Retrieval Service."""

from __future__ import annotations

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from app.features.ai_case.contracts import (
    CaseDomainToolName,
    OfficerCopilotBrief,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    CaseIntelligenceOrchestrator,
    RegisteredTool,
)

# B06 owns its officer-facing SOP knowledge base (independent of Developer A's A02 RAG).
OFFICER_SOP_CATALOGUE: dict[str, list[dict[str, str]]] = {
    "DEPT-ROADS": [
        {
            "sop_id": "SOP-ROADS-01",
            "title": "Arterial Pothole Inspection & Cold-Mix Patching",
            "guidance": "Verify GPS pin, capture depth measurement photo, and schedule patch crew.",
        },
    ],
    "DEPT-WATER": [
        {
            "sop_id": "SOP-WATER-01",
            "title": "Main-Line Leakage Isolation & Pressure Check",
            "guidance": "Dispatch valve technician within 4 hours; record water loss estimate.",
        },
    ],
    "DEPT-SANITATION": [
        {
            "sop_id": "SOP-SAN-01",
            "title": "Blocked Drain Desilting & Hygiene Clearance",
            "guidance": "Inspect manhole blockage, clear silt, and attach post-clearance photo.",
        },
    ],
    "DEPT-ELECTRICAL": [
        {
            "sop_id": "SOP-ELEC-01",
            "title": "Streetlight Feeder & Pole Fault Protocol",
            "guidance": "Check feeder MCB and lamp ballast; isolate exposed wiring immediately.",
        },
    ],
}


class CopilotBriefRequest(BaseModel):
    """Input payload for B06 officer investigation brief."""

    grievance_id: str = Field(..., min_length=1, max_length=128)
    assigned_officer_user_id: str | None = Field(default=None, max_length=128)
    department_code: str = Field(default="DEPT-ROADS", max_length=64)
    title: str = Field(..., min_length=3, max_length=200)
    description: str = Field(..., min_length=5, max_length=5000)
    timeline_events: list[str] = Field(default_factory=list)
    internal_notes: list[str] = Field(default_factory=list)
    evidence_summaries: list[str] = Field(default_factory=list)
    draft_reply_tone: str = Field(default="formal_citizen_update", max_length=64)


def retrieve_officer_sops(department_code: str) -> list[dict[str, str]]:
    """Retrieve B06 officer SOPs for a department."""
    return OFFICER_SOP_CATALOGUE.get(
        department_code,
        [
            {
                "sop_id": "SOP-GEN-01",
                "title": "Standard Field Verification Protocol",
                "guidance": "Review citizen evidence, log field inspection, and update case notes.",
            }
        ],
    )


def _handle_copilot_brief(
    inp: BaseModel,
    context: CaseExecutionContext,
    _orchestrator: CaseIntelligenceOrchestrator,
) -> OfficerCopilotBrief:
    req = CopilotBriefRequest.model_validate(inp)

    # Enforce officer assignment isolation: an officer can only access assigned cases
    # unless acting as supervisor.
    if (
        context.actor_scope == ActorScope.OFFICER
        and req.assigned_officer_user_id
        and req.assigned_officer_user_id != context.actor_user_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Officer is not assigned to this grievance.",
        )

    sops = retrieve_officer_sops(req.department_code)
    sop_refs = [f"{s['sop_id']}: {s['title']}" for s in sops]
    timeline_summary = (
        " -> ".join(req.timeline_events[-5:])
        if req.timeline_events
        else "Submitted and awaiting officer investigation."
    )
    key_facts = [
        f"Title: {req.title}",
        f"Department: {req.department_code}",
        f"Evidence items attached: {len(req.evidence_summaries)}",
    ]
    unanswered: list[str] = []
    if not req.evidence_summaries:
        unanswered.append("No analysed visual evidence attached yet; consider requesting a photo.")

    checklist = [
        "Verify citizen location and jurisdiction scope.",
        *[s["guidance"] for s in sops],
        "Record field verification evidence before proposing resolution.",
    ]

    # Strict visibility separation: NEVER include internal_notes in draft_citizen_reply.
    draft_reply = (
        f"Dear Citizen, your grievance '{req.title}' is under active review by "
        f"{req.department_code}. Our field team is conducting verification per "
        f"standard operating procedure."
    )

    return OfficerCopilotBrief(
        grievance_id=req.grievance_id,
        case_summary=(
            f"Grievance '{req.title}': {req.description[:240]} "
            f"(Internal notes count: {len(req.internal_notes)})."
        ),
        timeline_summary=timeline_summary,
        key_facts=key_facts,
        unanswered_questions=unanswered,
        investigation_checklist=checklist,
        sop_references=sop_refs,
        draft_citizen_reply=draft_reply,
        is_draft_only=True,
    )


def ensure_b06_tools_registered(orchestrator: CaseIntelligenceOrchestrator) -> None:
    """Idempotently register B06 officer copilot tools."""
    try:
        orchestrator.registry.get(CaseDomainToolName.COPILOT_SUMMARISE_CASE)
    except HTTPException:
        orchestrator.registry.register(
            RegisteredTool(
                name=CaseDomainToolName.COPILOT_SUMMARISE_CASE,
                allowed_scopes=frozenset({ActorScope.OFFICER, ActorScope.SUPERVISOR}),
                input_schema=CopilotBriefRequest,
                output_schema=OfficerCopilotBrief,
                handler=lambda inp, ctx: _handle_copilot_brief(inp, ctx, orchestrator),
                description="Generate officer investigation brief, SOP checklist, and draft reply.",
            )
        )


def generate_copilot_brief(
    orchestrator: CaseIntelligenceOrchestrator,
    req: CopilotBriefRequest,
    context: CaseExecutionContext,
) -> OfficerCopilotBrief:
    ensure_b06_tools_registered(orchestrator)
    res = orchestrator.invoke_tool(
        CaseDomainToolName.COPILOT_SUMMARISE_CASE,
        req.model_dump(),
        context,
        untrusted_text_fields=("title", "description"),
    )
    return OfficerCopilotBrief.model_validate(res)
