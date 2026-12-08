"""API router for Developer B Case Intelligence AI (`ai_case`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Query

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.ai_case.contracts import (
    CaseAuditEvent,
    CaseGrievanceDraftDTO,
    EvidenceAnalysisResult,
    ExplicitSubmissionConfirmation,
    OfficerCopilotBrief,
    RelatedIncidentDetectionResult,
    ResolutionVerificationResult,
    SlaFollowUpRecommendation,
    TriageRecommendationResult,
    VoiceIntakeTranscript,
)
from app.features.ai_case.copilot_service import (
    CopilotBriefRequest,
    generate_copilot_brief,
    retrieve_officer_sops,
)
from app.features.ai_case.drafting_service import (
    DraftSubmitResponse,
    PrepareDraftRequest,
    UpdateDraftFieldRequest,
    VoiceTranscribeRequest,
    prepare_draft_for_citizen,
    submit_draft_with_explicit_confirmation,
    transcribe_voice_for_citizen,
    update_draft_field_for_citizen,
)
from app.features.ai_case.evidence_service import (
    EvidenceAnalysisRequest,
    analyse_evidence_for_actor,
)
from app.features.ai_case.metrics_service import (
    CaseEvaluationReport,
    CaseMetricsSummary,
    build_case_metrics_summary,
    run_b09_evaluation_suite,
)
from app.features.ai_case.related_incidents_service import (
    RelatedIncidentsDetectRequest,
    detect_related_incidents_for_actor,
)
from app.features.ai_case.resolution_service import (
    ResolutionVerifyRequest,
    verify_resolution_for_actor,
)
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    get_case_orchestrator,
)
from app.features.ai_case.sla_coordination_service import (
    SlaCoordinationRequest,
    coordinate_sla_followup,
)
from app.features.ai_case.supervisor_service import (
    SupervisorDashboardRequest,
    SupervisorOperationsDashboard,
    build_supervisor_dashboard,
)
from app.features.ai_case.triage_service import (
    CatalogueLoader,
    TriageRecommendRequest,
    recommend_triage_for_actor,
)
from app.features.department_ai.classification_repository import PostgresClassificationRepository

router = APIRouter(prefix="/ai/case", tags=["AI Case Intelligence (Dev B)"])


def get_triage_catalogue_loader(
    settings: Settings = Depends(get_settings),
) -> CatalogueLoader:
    repo = PostgresClassificationRepository(settings)
    return repo.load_catalogue


@router.get("/runtime/health")
def get_case_runtime_health(
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Return B-domain AI runtime readiness without exposing any secrets."""
    orchestrator = get_case_orchestrator(settings)
    return {
        "domain": "case_operations",
        "status": "ready" if orchestrator.provider.is_live_configured else "unconfigured",
        "live_llm_configured": orchestrator.provider.is_live_configured,
        "provider": settings.llm_provider.strip() or None,
        "registered_tools_count": len(orchestrator.registry.list_tools()),
    }


@router.get("/runtime/tools")
def list_case_runtime_tools(
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[dict[str, Any]]:
    """List allow-listed tools registered in the B-domain orchestrator."""
    orchestrator = get_case_orchestrator(settings)
    return orchestrator.registry.list_tools()


@router.get("/runtime/audit", response_model=list[CaseAuditEvent])
def list_my_case_audit_events(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[CaseAuditEvent]:
    """Return AI case-intelligence audit events owned by the authenticated actor."""
    orchestrator = get_case_orchestrator(settings)
    return orchestrator.get_actor_audit_events(str(actor.user_id))


@router.post("/evidence/analyse", response_model=EvidenceAnalysisResult)
def analyse_evidence_endpoint(
    payload: EvidenceAnalysisRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> EvidenceAnalysisResult:
    """Analyse citizen-uploaded evidence cautiously (B02) via B01 runtime."""
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.CITIZEN,
    )
    payload.inline_images.clear()
    return analyse_evidence_for_actor(orchestrator, payload, context)


@router.post("/drafts/voice-transcribe", response_model=VoiceIntakeTranscript)
def voice_transcribe_endpoint(
    payload: VoiceTranscribeRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> VoiceIntakeTranscript:
    """Transcribe citizen voice intake using B-owned adapter (B03)."""
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.CITIZEN,
    )
    return transcribe_voice_for_citizen(orchestrator, payload, context)


@router.post("/drafts/prepare", response_model=CaseGrievanceDraftDTO)
def prepare_draft_endpoint(
    payload: PrepareDraftRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> CaseGrievanceDraftDTO:
    """Generate or revise an editable AI grievance draft (B03)."""
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.CITIZEN,
        session_id=payload.session_id,
    )
    return prepare_draft_for_citizen(orchestrator, payload, context)


@router.patch("/drafts/{draft_id}/fields", response_model=CaseGrievanceDraftDTO)
def update_draft_field_endpoint(
    draft_id: str,
    payload: UpdateDraftFieldRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> CaseGrievanceDraftDTO:
    """Accept, edit, or reject an AI-suggested draft field (B03)."""
    return update_draft_field_for_citizen(draft_id, str(actor.user_id), payload)


@router.post("/drafts/{draft_id}/submit", response_model=DraftSubmitResponse)
def submit_draft_endpoint(
    draft_id: str,
    payload: ExplicitSubmissionConfirmation,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> DraftSubmitResponse:
    """Submit a reviewed draft only after explicit citizen confirmation (B03)."""
    return submit_draft_with_explicit_confirmation(
        draft_id,
        str(actor.user_id),
        payload,
        settings=settings,
    )


@router.post("/triage/recommend", response_model=TriageRecommendationResult)
def recommend_triage_endpoint(
    payload: TriageRecommendRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    catalogue_loader: CatalogueLoader = Depends(get_triage_catalogue_loader),
) -> TriageRecommendationResult:
    """Recommend live DB-catalogue-validated classification, department, and priority (B04)."""
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.CITIZEN,
    )
    return recommend_triage_for_actor(
        orchestrator,
        payload,
        context,
        catalogue_loader=catalogue_loader,
    )


@router.post("/related-incidents/detect", response_model=RelatedIncidentDetectionResult)
def detect_related_incidents_endpoint(
    payload: RelatedIncidentsDetectRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> RelatedIncidentDetectionResult:
    """Detect potential duplicate or related incidents without merging records (B05)."""
    if not payload.candidates:
        from app.features.ai_case.contracts import RelatedIncidentSuggestion
        from app.features.department_ai.incident_service import build_department_incident_service

        server_res = build_department_incident_service(settings).find_related_incidents(
            actor, grievance_ref_or_id=payload.source_grievance_id
        )
        return RelatedIncidentDetectionResult(
            source_grievance_id=str(server_res.source_grievance_id),
            suggestions=[
                RelatedIncidentSuggestion(
                    target_grievance_id=str(s.target_grievance_id),
                    target_reference=s.target_tracking_ref,
                    match_type=s.match_type,
                    similarity_score=s.similarity_score,
                    matched_signals=s.matched_signals,
                    explanation=s.explanation,
                )
                for s in server_res.suggestions
            ],
            preserve_individual_references=True,
            auto_merged=False,
        )

    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.OFFICER,
    )
    return detect_related_incidents_for_actor(orchestrator, payload, context)


@router.post("/copilot/brief", response_model=OfficerCopilotBrief)
def copilot_brief_endpoint(
    payload: CopilotBriefRequest,
    x_actor_scope: str = Header(default="officer"),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> OfficerCopilotBrief:
    """Generate an officer investigation brief (B06); citizens are denied."""
    orchestrator = get_case_orchestrator(settings)
    scope = (
        ActorScope.CITIZEN
        if x_actor_scope.lower() == "citizen"
        else ActorScope.SUPERVISOR
        if x_actor_scope.lower() == "supervisor"
        else ActorScope.OFFICER
    )
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=scope,
    )
    return generate_copilot_brief(orchestrator, payload, context)


@router.get("/copilot/sops")
def copilot_sops_endpoint(
    department_code: str = Query(default="DEPT-ROADS"),
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> list[dict[str, str]]:
    """Retrieve B06 officer-facing department SOPs."""
    return retrieve_officer_sops(department_code)


@router.post("/sla/coordinate", response_model=SlaFollowUpRecommendation)
def coordinate_sla_endpoint(
    payload: SlaCoordinationRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> SlaFollowUpRecommendation:
    """Evaluate persisted SLA/operational events for proactive follow-up (B07)."""
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.OFFICER,
    )
    return coordinate_sla_followup(orchestrator, payload, context)


@router.post("/resolution/verify", response_model=ResolutionVerificationResult)
def verify_resolution_endpoint(
    payload: ResolutionVerifyRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ResolutionVerificationResult:
    """Compare proposed resolution against original complaint (B08) without changing status."""
    orchestrator = get_case_orchestrator(settings)
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=ActorScope.CITIZEN,
    )
    return verify_resolution_for_actor(orchestrator, payload, context)


@router.get("/metrics/summary", response_model=CaseMetricsSummary)
def get_case_metrics_summary_endpoint(
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> CaseMetricsSummary:
    """Publish B09 case-operation AI metrics (consumable by INT-AI-01)."""
    orchestrator = get_case_orchestrator(settings)
    return build_case_metrics_summary(orchestrator)


@router.post("/evaluation/run", response_model=CaseEvaluationReport)
def run_case_evaluation_endpoint(
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
) -> CaseEvaluationReport:
    """Run B09 deterministic safety and quality evaluation scenarios."""
    return run_b09_evaluation_suite()


@router.post("/supervisor/dashboard", response_model=SupervisorOperationsDashboard)
def supervisor_dashboard_endpoint(
    payload: SupervisorDashboardRequest,
    x_actor_scope: str = Header(default="supervisor"),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> SupervisorOperationsDashboard:
    """Return B10 supervisor case-operation AI dashboard and 21-day geo intelligence."""
    orchestrator = get_case_orchestrator(settings)
    scope = (
        ActorScope.CITIZEN
        if x_actor_scope.lower() == "citizen"
        else ActorScope.OFFICER
        if x_actor_scope.lower() == "officer"
        else ActorScope.SUPERVISOR
    )
    context = CaseExecutionContext(
        actor_user_id=str(actor.user_id),
        actor_scope=scope,
    )
    return build_supervisor_dashboard(orchestrator, payload, context)
