"""FastAPI router for Admin Department AI Employee configuration and Staff Capability Views."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.department_ai.approval_service import (
    AiApprovalService,
    build_ai_approval_service,
)
from app.features.department_ai.classification_schemas import (
    ConfirmOrCorrectRoutingRequest,
    ConfirmOrCorrectRoutingResponse,
    StaffTriageDetailResponse,
    StaffTriageQueueResponse,
    TriggerClassificationRequest,
)
from app.features.department_ai.classification_service import (
    GrievanceClassificationService,
    build_grievance_classification_service,
)
from app.features.department_ai.cnn_image_evaluator import CnnEvaluationReport
from app.features.department_ai.conversation_service import (
    DepartmentAiConversationService,
    build_department_ai_conversation_service,
)
from app.features.department_ai.email_schemas import (
    ClaimEmailIntakeRequest,
    ClaimEmailIntakeResponse,
    DraftOutboundEmailRequest,
    EmailIntakeItemView,
    GmailPushAckResponse,
    GmailPushWebhookEnvelope,
    IssueClaimTokenRequest,
    IssueClaimTokenResponse,
    MailboxConnectionView,
    MailboxSyncResponse,
    OAuthCallbackRequest,
    OAuthCallbackResponse,
    OAuthStartRequest,
    OAuthStartResponse,
    OfficerConvertIntakeRequest,
    OfficerConvertIntakeResponse,
    OutboundEmailView,
    StaffMailboxOverviewResponse,
)
from app.features.department_ai.email_service import (
    DepartmentEmailService,
    build_department_email_service,
)
from app.features.department_ai.incident_service import (
    DepartmentIncidentMatchingService,
    build_department_incident_service,
)
from app.features.department_ai.knowledge_and_incident_schemas import (
    DepartmentKnowledgeCreateInput,
    DepartmentKnowledgeSearchRequest,
    DepartmentKnowledgeSearchResult,
    DepartmentKnowledgeSourceRecord,
    DepartmentKnowledgeUpdateInput,
    IncidentLinkDecisionRequest,
    IncidentLinkProposalRequest,
    IncidentLinkRecordView,
    ReindexKnowledgeResponse,
    ServerRelatedIncidentSearchRequest,
    ServerRelatedIncidentSearchResult,
    StaffIncidentsOverviewResponse,
)
from app.features.department_ai.knowledge_service import (
    DepartmentKnowledgeService,
    build_department_knowledge_service,
)
from app.features.department_ai.operations_schemas import (
    ActiveRunOperationsView,
    ApplyDepartmentSplitRequest,
    CancelRunRequest,
    CreateDepartmentRequest,
    CreateDepartmentResponse,
    DeadLetterJobRequest,
    DepartmentSplitPlanView,
    EmployeeLifecycleActionRequest,
    OperationsDashboardResponse,
    PreviewDepartmentSplitRequest,
    RetryJobRequest,
    RollbackRevisionRequest,
    WorkflowJobView,
)
from app.features.department_ai.operations_service import (
    DepartmentOperationsService,
    build_department_operations_service,
)
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    AiTaskAssignmentRecord,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    DepartmentWorkExecutionRecord,
    ExecuteWorkItemRequest,
    StaffSupervisorOverviewResponse,
    SupervisorCoordinateRequest,
    SupervisorCoordinateResponse,
)
from app.features.department_ai.schemas import (
    AdminAiCatalogResponse,
    AgentTemplateCreateInput,
    AgentTemplateSummary,
    AgentTemplateVersionCreateInput,
    AgentTemplateVersionRecord,
    CreateOfficerThreadRequest,
    DepartmentAgentRecord,
    DepartmentAgentRevisionRecord,
    DepartmentAiThreadDetailResponse,
    DepartmentAiThreadSummary,
    DepartmentEmployeeDraftInput,
    DraftValidationPreviewResponse,
    OfficerAiCapabilitiesResponse,
    OfficerChatTurnResponse,
    PublishEmployeeRequest,
    PublishEmployeeResponse,
    SendOfficerMessageRequest,
)
from app.features.department_ai.service import DepartmentAiService, build_department_ai_service
from app.features.department_ai.supervisor_coordination_service import (
    SupervisorCoordinationService,
    build_supervisor_coordination_service,
)
from app.features.department_ai.work_execution_service import (
    DepartmentWorkExecutionService,
    build_work_execution_service,
)

router = APIRouter(tags=["department-ai"])


def get_department_ai_service() -> DepartmentAiService:
    return build_department_ai_service()


def get_department_ai_conversation_service() -> DepartmentAiConversationService:
    return build_department_ai_conversation_service()


def get_grievance_classification_service() -> GrievanceClassificationService:
    return build_grievance_classification_service()


def get_work_execution_service() -> DepartmentWorkExecutionService:
    return build_work_execution_service()


def get_supervisor_coordination_service() -> SupervisorCoordinationService:
    return build_supervisor_coordination_service()


def get_ai_approval_service() -> AiApprovalService:
    return build_ai_approval_service()


def get_department_email_service(
    settings: Settings = Depends(get_settings),
) -> DepartmentEmailService:
    return build_department_email_service(settings)


def get_department_knowledge_service(
    settings: Settings = Depends(get_settings),
) -> DepartmentKnowledgeService:
    return build_department_knowledge_service(settings)


def get_department_incident_service(
    settings: Settings = Depends(get_settings),
) -> DepartmentIncidentMatchingService:
    return build_department_incident_service(settings)


def get_department_operations_service(
    settings: Settings = Depends(get_settings),
) -> DepartmentOperationsService:
    return build_department_operations_service(settings)


@router.get("/admin/ai/catalog", response_model=AdminAiCatalogResponse)
def get_admin_ai_catalog(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> AdminAiCatalogResponse:
    return service.get_admin_catalog(actor)


@router.get("/admin/ai/templates", response_model=list[AgentTemplateSummary])
def list_ai_templates(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> list[AgentTemplateSummary]:
    return service.list_templates(actor)


@router.post(
    "/admin/ai/templates",
    response_model=AgentTemplateSummary,
    status_code=status.HTTP_201_CREATED,
)
def create_ai_template(
    payload: AgentTemplateCreateInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> AgentTemplateSummary:
    return service.create_template(actor, payload)


@router.post(
    "/admin/ai/templates/{template_id}/versions",
    response_model=AgentTemplateVersionRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_ai_template_version(
    template_id: UUID,
    payload: AgentTemplateVersionCreateInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> AgentTemplateVersionRecord:
    return service.create_template_version(actor, template_id, payload)


@router.get("/admin/ai/employees", response_model=list[DepartmentAgentRecord])
def list_department_ai_employees(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> list[DepartmentAgentRecord]:
    return service.list_employees(actor)


@router.get(
    "/admin/ai/employees/{department_id}",
    response_model=DepartmentAgentRecord,
)
def get_department_ai_employee(
    department_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> DepartmentAgentRecord:
    return service.get_employee_by_department(actor, department_id)


@router.put(
    "/admin/ai/employees/{department_id}",
    response_model=DepartmentAgentRecord,
)
def upsert_department_ai_employee(
    department_id: UUID,
    payload: DepartmentEmployeeDraftInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> DepartmentAgentRecord:
    return service.save_employee_draft(actor, department_id, payload)


@router.post(
    "/admin/ai/employees/validate",
    response_model=DraftValidationPreviewResponse,
)
def validate_department_ai_employee(
    payload: DepartmentEmployeeDraftInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> DraftValidationPreviewResponse:
    return service.validate_draft(actor, payload)


@router.post(
    "/admin/ai/employees/{department_id}/publish",
    response_model=PublishEmployeeResponse,
)
def publish_department_ai_employee(
    department_id: UUID,
    payload: PublishEmployeeRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> PublishEmployeeResponse:
    return service.publish_employee(actor, department_id, payload)


@router.get(
    "/admin/ai/employees/{department_id}/revisions",
    response_model=list[DepartmentAgentRevisionRecord],
)
def list_department_ai_revisions(
    department_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> list[DepartmentAgentRevisionRecord]:
    return service.list_revisions(actor, department_id)


@router.get(
    "/officer/ai/capabilities",
    response_model=OfficerAiCapabilitiesResponse,
)
def get_officer_ai_capabilities(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiService = Depends(get_department_ai_service),
) -> OfficerAiCapabilitiesResponse:
    return service.get_officer_capabilities(actor, department_id=department_id)


@router.get(
    "/officer/ai/threads",
    response_model=list[DepartmentAiThreadSummary],
)
def list_officer_ai_threads(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiConversationService = Depends(get_department_ai_conversation_service),
) -> list[DepartmentAiThreadSummary]:
    return service.list_threads(actor, department_id=department_id)


@router.post(
    "/officer/ai/threads",
    response_model=DepartmentAiThreadSummary,
    status_code=status.HTTP_201_CREATED,
)
def create_officer_ai_thread(
    payload: CreateOfficerThreadRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiConversationService = Depends(get_department_ai_conversation_service),
) -> DepartmentAiThreadSummary:
    return service.create_thread(actor, payload)


@router.get(
    "/officer/ai/threads/{thread_id}",
    response_model=DepartmentAiThreadDetailResponse,
)
def get_officer_ai_thread_detail(
    thread_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiConversationService = Depends(get_department_ai_conversation_service),
) -> DepartmentAiThreadDetailResponse:
    return service.get_thread_detail(actor, thread_id)


@router.post(
    "/officer/ai/threads/{thread_id}/messages",
    response_model=OfficerChatTurnResponse,
)
def send_officer_ai_message(
    thread_id: UUID,
    payload: SendOfficerMessageRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiConversationService = Depends(get_department_ai_conversation_service),
) -> OfficerChatTurnResponse:
    return service.send_message(actor, thread_id, payload)


@router.post(
    "/officer/ai/runs/{run_id}/resume",
    response_model=OfficerChatTurnResponse,
)
def resume_officer_ai_run(
    run_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentAiConversationService = Depends(get_department_ai_conversation_service),
) -> OfficerChatTurnResponse:
    return service.resume_run(actor, run_id)


@router.get(
    "/officer/triage/queue",
    response_model=StaffTriageQueueResponse,
)
def list_staff_triage_queue(
    filter_mode: str = Query(default="all"),
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: GrievanceClassificationService = Depends(get_grievance_classification_service),
) -> StaffTriageQueueResponse:
    return service.list_triage_queue(
        actor,
        filter_mode=filter_mode,
        department_id=department_id,
    )


@router.get(
    "/officer/triage/grievances/{ref_or_id}",
    response_model=StaffTriageDetailResponse,
)
def get_staff_triage_detail(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: GrievanceClassificationService = Depends(get_grievance_classification_service),
) -> StaffTriageDetailResponse:
    return service.get_triage_detail(actor, ref_or_id)


@router.post(
    "/officer/triage/grievances/{ref_or_id}/classify",
    response_model=StaffTriageDetailResponse,
)
def trigger_grievance_classification(
    ref_or_id: str,
    payload: TriggerClassificationRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: GrievanceClassificationService = Depends(get_grievance_classification_service),
) -> StaffTriageDetailResponse:
    return service.classify_grievance_for_staff(
        actor,
        ref_or_id,
        idempotency_key=payload.idempotency_key,
        force_reclassify=payload.force_reclassify,
    )


@router.post(
    "/officer/triage/grievances/{ref_or_id}/review",
    response_model=ConfirmOrCorrectRoutingResponse,
)
def confirm_or_correct_routing(
    ref_or_id: str,
    payload: ConfirmOrCorrectRoutingRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: GrievanceClassificationService = Depends(get_grievance_classification_service),
) -> ConfirmOrCorrectRoutingResponse:
    return service.review_routing(actor, ref_or_id, payload)


@router.post(
    "/officer/triage/grievances/{ref_or_id}/retry-dispatch",
    response_model=StaffTriageDetailResponse,
)
def retry_grievance_employee_dispatch(
    ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: GrievanceClassificationService = Depends(get_grievance_classification_service),
) -> StaffTriageDetailResponse:
    return service.retry_dispatch(actor, ref_or_id)


@router.get(
    "/officer/ai/overview",
    response_model=StaffSupervisorOverviewResponse,
)
def get_staff_ai_operations_overview(
    grievance_ref_or_id: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> StaffSupervisorOverviewResponse:
    return service.get_overview(actor, grievance_ref_or_id=grievance_ref_or_id)


@router.get(
    "/officer/ai/work-items",
    response_model=list[DepartmentWorkExecutionRecord],
)
def list_department_work_items(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentWorkExecutionService = Depends(get_work_execution_service),
) -> list[DepartmentWorkExecutionRecord]:
    return service.list_work_items(actor, department_id=department_id)


@router.post(
    "/officer/ai/work-items/{work_item_id}/execute",
    response_model=DepartmentWorkExecutionRecord,
)
def execute_department_work_item(
    work_item_id: UUID,
    payload: ExecuteWorkItemRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentWorkExecutionService = Depends(get_work_execution_service),
) -> DepartmentWorkExecutionRecord:
    return service.execute_work_item(
        actor,
        work_item_id,
        idempotency_key=payload.idempotency_key,
        force_retry=payload.force_retry,
    )


@router.get(
    "/officer/ai/supervisor/assignments",
    response_model=list[AiTaskAssignmentRecord],
)
def list_supervisor_assignments(
    root_id: UUID | None = Query(default=None),
    grievance_ref_or_id: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> list[AiTaskAssignmentRecord]:
    return service.list_assignments(actor, root_id=root_id, grievance_ref_or_id=grievance_ref_or_id)


@router.post(
    "/officer/ai/supervisor/coordinate",
    response_model=SupervisorCoordinateResponse,
)
def coordinate_supervisor_task(
    payload: SupervisorCoordinateRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: SupervisorCoordinationService = Depends(get_supervisor_coordination_service),
) -> SupervisorCoordinateResponse:
    return service.coordinate_task(actor, payload)


@router.get(
    "/officer/ai/approvals",
    response_model=list[AiActionApprovalRecord],
)
def list_ai_action_approvals(
    status_filter: str = Query(default="all"),
    grievance_ref_or_id: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: AiApprovalService = Depends(get_ai_approval_service),
) -> list[AiActionApprovalRecord]:
    return service.list_approvals(
        actor, status_filter=status_filter, grievance_ref_or_id=grievance_ref_or_id
    )


@router.post(
    "/officer/ai/approvals/{approval_id}/decide",
    response_model=ApprovalDecisionResponse,
)
def decide_ai_action_approval(
    approval_id: UUID,
    payload: ApprovalDecisionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: AiApprovalService = Depends(get_ai_approval_service),
) -> ApprovalDecisionResponse:
    return service.decide_approval(actor, approval_id, payload)


# -----------------------------------------------------------------------------
# Phase 5: Department Gmail OAuth, Pub/Sub Push, Intake Claim & Outbound Delivery
# -----------------------------------------------------------------------------


@router.get(
    "/admin/ai/mailboxes",
    response_model=list[MailboxConnectionView],
)
def list_admin_department_mailboxes(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> list[MailboxConnectionView]:
    return service.list_admin_mailboxes(actor)


@router.post(
    "/admin/ai/mailboxes/oauth/start",
    response_model=OAuthStartResponse,
)
def start_department_mailbox_oauth(
    payload: OAuthStartRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> OAuthStartResponse:
    return service.start_oauth(actor, payload)


@router.post(
    "/admin/ai/mailboxes/oauth/callback",
    response_model=OAuthCallbackResponse,
)
def complete_department_mailbox_oauth_callback(
    payload: OAuthCallbackRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> OAuthCallbackResponse:
    return service.complete_oauth_callback(actor, payload)


@router.post(
    "/admin/ai/mailboxes/{mailbox_connection_id}/watch-renew",
    response_model=MailboxConnectionView,
)
def renew_department_mailbox_watch(
    mailbox_connection_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> MailboxConnectionView:
    return service.renew_watch(actor, mailbox_connection_id)


@router.post(
    "/admin/ai/mailboxes/{mailbox_connection_id}/revoke",
    response_model=MailboxConnectionView,
)
def revoke_department_mailbox(
    mailbox_connection_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> MailboxConnectionView:
    return service.revoke_mailbox(actor, mailbox_connection_id)


@router.post(
    "/webhooks/gmail/push",
    response_model=GmailPushAckResponse,
)
def gmail_pubsub_push_webhook(
    payload: GmailPushWebhookEnvelope,
    token: str | None = Query(default=None),
    x_loksuno_webhook_token: str | None = Header(default=None),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> GmailPushAckResponse:
    return service.handle_pubsub_push(
        verification_token=token or x_loksuno_webhook_token,
        envelope=payload,
    )


@router.get(
    "/officer/ai/mailboxes/overview",
    response_model=StaffMailboxOverviewResponse,
)
def get_staff_mailbox_overview(
    department_id: UUID | None = Query(default=None),
    grievance_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> StaffMailboxOverviewResponse:
    return service.get_staff_overview(
        actor,
        department_id=department_id,
        grievance_id=grievance_id,
    )


@router.post(
    "/officer/ai/mailboxes/{mailbox_connection_id}/sync",
    response_model=MailboxSyncResponse,
)
def sync_department_mailbox_manual(
    mailbox_connection_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> MailboxSyncResponse:
    return service.sync_mailbox_manual(actor, mailbox_connection_id)


@router.post(
    "/officer/ai/email-intake/{intake_item_id}/retry",
    response_model=EmailIntakeItemView,
)
def retry_failed_email_intake(
    intake_item_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> EmailIntakeItemView:
    return service.retry_failed_intake(actor, intake_item_id)


@router.post(
    "/officer/ai/email-intake/{intake_item_id}/issue-claim-token",
    response_model=IssueClaimTokenResponse,
)
def issue_email_intake_claim_token(
    intake_item_id: UUID,
    payload: IssueClaimTokenRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> IssueClaimTokenResponse:
    return service.issue_claim_token(
        actor,
        intake_item_id,
        ttl_hours=payload.ttl_hours,
    )


@router.post(
    "/officer/ai/email-intake/{intake_item_id}/convert",
    response_model=OfficerConvertIntakeResponse,
)
def convert_email_intake_to_grievance(
    intake_item_id: UUID,
    payload: OfficerConvertIntakeRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> OfficerConvertIntakeResponse:
    return service.officer_convert_intake(actor, intake_item_id, payload)


@router.post(
    "/officer/ai/email-outbound/draft",
    response_model=OutboundEmailView,
)
def draft_department_outbound_email(
    payload: DraftOutboundEmailRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> OutboundEmailView:
    return service.draft_outbound_reply(actor, payload)


@router.post(
    "/officer/ai/email-outbound/{outbound_id}/send",
    response_model=OutboundEmailView,
)
def send_approved_department_email(
    outbound_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> OutboundEmailView:
    return service.execute_approved_email_send(actor, outbound_id)


@router.post(
    "/officer/ai/email-outbound/{outbound_id}/reconcile",
    response_model=OutboundEmailView,
)
def reconcile_uncertain_department_email(
    outbound_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> OutboundEmailView:
    return service.reconcile_uncertain_outbound(actor, outbound_id)


@router.post(
    "/citizen/email-intake/claim",
    response_model=ClaimEmailIntakeResponse,
)
def claim_citizen_email_intake(
    payload: ClaimEmailIntakeRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentEmailService = Depends(get_department_email_service),
) -> ClaimEmailIntakeResponse:
    return service.claim_intake_and_route(actor, payload)


# -----------------------------------------------------------------------------
# Phase 6: Department Knowledge RAG & Server-Side Related-Incident Review
# -----------------------------------------------------------------------------


@router.get(
    "/admin/ai/knowledge",
    response_model=list[DepartmentKnowledgeSourceRecord],
)
def list_admin_department_knowledge(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> list[DepartmentKnowledgeSourceRecord]:
    return service.list_admin_sources(actor, department_id=department_id)


@router.post(
    "/admin/ai/knowledge",
    response_model=DepartmentKnowledgeSourceRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_admin_department_knowledge(
    payload: DepartmentKnowledgeCreateInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.create_and_index_source(actor, payload)


@router.put(
    "/admin/ai/knowledge/{source_id}",
    response_model=DepartmentKnowledgeSourceRecord,
)
def update_admin_department_knowledge(
    source_id: UUID,
    payload: DepartmentKnowledgeUpdateInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.update_and_reindex_source(actor, source_id, payload)


@router.post(
    "/admin/ai/knowledge/{source_id}/revoke",
    response_model=DepartmentKnowledgeSourceRecord,
)
def revoke_admin_department_knowledge(
    source_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.revoke_source(actor, source_id)


@router.delete(
    "/admin/ai/knowledge/{source_id}",
    response_model=DepartmentKnowledgeSourceRecord,
)
def delete_admin_department_knowledge(
    source_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.delete_source(actor, source_id)


@router.post(
    "/admin/ai/knowledge/reindex",
    response_model=ReindexKnowledgeResponse,
)
def reindex_admin_department_knowledge(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> ReindexKnowledgeResponse:
    return service.reindex_department_sources(actor, department_id=department_id)


@router.get(
    "/officer/ai/knowledge/sources",
    response_model=list[DepartmentKnowledgeSourceRecord],
)
def list_staff_department_knowledge(
    department_id: UUID = Query(...),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> list[DepartmentKnowledgeSourceRecord]:
    return service.list_staff_sources(actor, department_id=department_id)


@router.post(
    "/officer/ai/knowledge/retrieve",
    response_model=DepartmentKnowledgeSearchResult,
)
def retrieve_staff_department_knowledge(
    payload: DepartmentKnowledgeSearchRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSearchResult:
    if payload.department_id is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="department_id is required for knowledge retrieval.")
    return service.retrieve_for_department(
        actor.user_id,
        department_id=payload.department_id,
        query=payload.query,
        top_k=payload.top_k,
    )


@router.post(
    "/officer/ai/incidents/detect",
    response_model=ServerRelatedIncidentSearchResult,
)
def detect_staff_related_incidents(
    payload: ServerRelatedIncidentSearchRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> ServerRelatedIncidentSearchResult:
    return service.find_related_incidents(
        actor,
        grievance_ref_or_id=payload.grievance_ref_or_id,
        limit=payload.limit,
    )


@router.get(
    "/officer/ai/incidents/overview",
    response_model=StaffIncidentsOverviewResponse,
)
def get_staff_incidents_overview(
    grievance_id: UUID | None = Query(default=None),
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> StaffIncidentsOverviewResponse:
    return service.get_overview(
        actor,
        grievance_id=grievance_id,
        department_id=department_id,
    )


@router.post(
    "/officer/ai/incidents/propose",
    response_model=IncidentLinkRecordView,
)
def propose_staff_incident_link(
    payload: IncidentLinkProposalRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> IncidentLinkRecordView:
    return service.propose_link(actor, payload)


@router.post(
    "/officer/ai/incidents/links/{link_id}/decide",
    response_model=IncidentLinkRecordView,
)
def decide_staff_incident_link(
    link_id: UUID,
    payload: IncidentLinkDecisionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> IncidentLinkRecordView:
    return service.decide_link(actor, link_id, payload)


@router.get(
    "/officer/ai/incidents/cnn-evaluation",
    response_model=CnnEvaluationReport,
)
def get_cnn_image_evaluation_report(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> CnnEvaluationReport:
    _ = actor
    return service.get_cnn_evaluation()


# -----------------------------------------------------------------------------
# Phase 7: Operational Controls, Rollback, Queue Recovery & Department Splits
# -----------------------------------------------------------------------------


@router.post(
    "/admin/ai/employees/{department_id}/lifecycle",
    response_model=DepartmentAgentRecord,
)
def set_department_employee_lifecycle(
    department_id: UUID,
    payload: EmployeeLifecycleActionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> DepartmentAgentRecord:
    return service.set_employee_lifecycle(actor, department_id, payload)


@router.post(
    "/admin/ai/employees/{department_id}/rollback",
    response_model=DepartmentAgentRecord,
)
def rollback_department_employee_revision(
    department_id: UUID,
    payload: RollbackRevisionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> DepartmentAgentRecord:
    return service.rollback_revision(actor, department_id, payload)


@router.get(
    "/admin/ai/operations",
    response_model=OperationsDashboardResponse,
)
def get_admin_operations_dashboard(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> OperationsDashboardResponse:
    return service.get_dashboard(actor, department_id=department_id)


@router.get(
    "/officer/ai/operations",
    response_model=OperationsDashboardResponse,
)
def get_staff_operations_dashboard(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> OperationsDashboardResponse:
    return service.get_dashboard(actor, department_id=department_id)


@router.post(
    "/officer/ai/runs/{run_id}/cancel",
    response_model=ActiveRunOperationsView,
)
def cancel_department_ai_run(
    run_id: UUID,
    payload: CancelRunRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> ActiveRunOperationsView:
    return service.cancel_run(actor, run_id, payload)


@router.post(
    "/officer/ai/jobs/{job_id}/retry",
    response_model=WorkflowJobView,
)
def retry_department_workflow_job(
    job_id: UUID,
    payload: RetryJobRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> WorkflowJobView:
    return service.retry_job(actor, job_id, payload)


@router.post(
    "/officer/ai/jobs/{job_id}/dead-letter",
    response_model=WorkflowJobView,
)
def dead_letter_department_workflow_job(
    job_id: UUID,
    payload: DeadLetterJobRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> WorkflowJobView:
    return service.dead_letter_job(actor, job_id, payload.reason)


@router.post(
    "/admin/ai/departments",
    response_model=CreateDepartmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_department_without_code(
    payload: CreateDepartmentRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> CreateDepartmentResponse:
    return service.create_department(actor, payload)


@router.get(
    "/admin/ai/departments/splits",
    response_model=list[DepartmentSplitPlanView],
)
def list_department_split_plans(
    source_department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> list[DepartmentSplitPlanView]:
    return service.list_splits(actor, source_department_id=source_department_id)


@router.post(
    "/admin/ai/departments/splits/preview",
    response_model=DepartmentSplitPlanView,
)
def preview_department_split_plan(
    payload: PreviewDepartmentSplitRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> DepartmentSplitPlanView:
    return service.preview_split(actor, payload)


@router.post(
    "/admin/ai/departments/splits/{split_plan_id}/apply",
    response_model=DepartmentSplitPlanView,
)
def apply_department_split_plan(
    split_plan_id: UUID,
    payload: ApplyDepartmentSplitRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentOperationsService = Depends(get_department_operations_service),
) -> DepartmentSplitPlanView:
    return service.apply_split(actor, split_plan_id, payload)
