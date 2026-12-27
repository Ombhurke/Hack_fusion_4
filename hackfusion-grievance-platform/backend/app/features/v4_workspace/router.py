"""B11 typed scoped workspace router matching useV4CaseWorkspace exactly.

Endpoint: GET /api/v1/v4/workspace/{role}/cases/{case_id}
Developer A registers this router in `backend/app/main.py` and overrides
`get_workspace_caller_scope` and `get_workspace_data_provider` with real
authenticated DB-derived dependencies. Zero hardcoded/fixture data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.v4_workspace.lifecycle_service import (
    ApproveAndSendDraftRequest,
    ApproveAndSendDraftResponse,
    CoordinationConsultationSummaryView,
    CoordinationDraftView,
    CoordinationProofSummaryView,
    CreateCoordinationDraftRequest,
    FinalOfficerDecisionRequest,
    FinalOfficerDecisionResponse,
    PostgresV4LifecycleCoordinator,
    StartCitizenVerificationRequest,
    SubmitInternalProofRequest,
    SyncRepliesResponse,
    V4CoordinationSnapshot,
)

WorkspaceRole = Literal["citizen", "officer", "supervisor", "admin"]

router = APIRouter(prefix="/v4/workspace", tags=["v4-workspace"])


class WorkspaceConsultationView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cycleId: str
    evidenceVersion: int
    officialSlaDueIso: str
    acknowledgementDueIso: str
    committedCompletionIso: str
    citizenDueIso: str


class WorkspaceCapabilities(BaseModel):
    """Server-computed permissions & route availability for UI gating (never client-assumed)."""

    model_config = ConfigDict(extra="forbid")

    canUploadProof: bool = False
    canSubmitConsultation: bool = False
    canViewNotices: bool = False
    canViewCoverage: bool = False
    canSubmitReview: bool = False
    canViewRecurrence: bool = False
    canManageWorkOrder: bool = False
    disabledReason: str | None = None


class WorkspaceWorkOrderView(BaseModel):
    """Persisted A06 internal/dispatch work-order task bound to exact revision & case epoch."""

    model_config = ConfigDict(extra="forbid")

    taskId: str
    planId: str
    title: str
    workCode: str
    status: str
    taskRevision: int
    officerReviewed: bool = False
    owningOfficerId: str | None = None
    responsiblePartyId: str | None = None
    dueIso: str | None = None
    blockerReasons: list[str] = Field(default_factory=list)
    deliveryOverrideNotice: str | None = None


class WorkOrderDecisionRequest(BaseModel):
    """Officer decision on a persisted work-order task fenced by revision and epoch."""

    model_config = ConfigDict(extra="forbid")

    taskId: str = Field(min_length=2, max_length=128)
    expectedTaskRevision: int = Field(ge=1)
    expectedEpoch: int = Field(ge=1)
    decision: Literal["APPROVE", "REQUEST_CHANGES", "CANCEL"]
    rationale: str = Field(min_length=3, max_length=600)


class WorkOrderDecisionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    taskId: str
    status: str
    taskRevision: int
    officerReviewed: bool
    owningOfficerId: str | None = None
    threadStatus: str
    checkpointCursor: str
    resumeJobId: str | None = None
    eventId: str
    deliveryModeNotice: str | None = None


class WorkspaceProofPackageView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    packageId: str
    version: int
    attemptNumber: int = 1
    cycleId: str | None = None
    requiresPhoto: bool = True
    consultationDueIso: str | None = None


class V4WorkspaceCasePayload(BaseModel):
    """Exact DTO consumed by frontend `useV4CaseWorkspace`."""

    model_config = ConfigDict(extra="forbid")

    caseId: str
    trackingRef: str
    epoch: int
    revision: int
    officialStatus: str
    role: WorkspaceRole
    ownerLabel: str | None = None
    blockerSummary: str | None = None
    nextPermittedAction: str | None = None
    slaDueIso: str | None = None
    consultation: WorkspaceConsultationView | None = None
    proofPackage: WorkspaceProofPackageView | None = None
    workOrder: WorkspaceWorkOrderView | None = None
    capabilities: WorkspaceCapabilities = Field(default_factory=WorkspaceCapabilities)


@dataclass(frozen=True)
class WorkspaceCallerScope:
    """Server-verified identity & role derived strictly from auth + staff assignments."""

    actor_id: str
    verified_role: WorkspaceRole
    authorized_case_ids: set[str]


class WorkspaceCaseDataProvider(Protocol):
    """Reads canonical case, proof, consultation, review, and action state."""

    def load_case_workspace(
        self,
        *,
        case_id: str,
        role: WorkspaceRole,
        actor_id: str,
    ) -> V4WorkspaceCasePayload | None: ...

    def decide_work_order(
        self,
        *,
        case_id: str,
        role: WorkspaceRole,
        actor_id: str,
        request: WorkOrderDecisionRequest,
    ) -> WorkOrderDecisionResponse: ...


def get_workspace_caller_scope() -> WorkspaceCallerScope:
    """Developer A overrides with real authenticated DB scope resolver."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated workspace caller scope resolver is required.",
    )


def get_workspace_data_provider() -> WorkspaceCaseDataProvider:
    """Developer A overrides with real canonical DB-backed provider."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_workspace canonical DB provider is pending Developer A registration.",
    )


@router.get("/{role}/cases/{case_id}", response_model=V4WorkspaceCasePayload)
def get_scoped_case_workspace(
    role: WorkspaceRole,
    case_id: str,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    provider: WorkspaceCaseDataProvider = Depends(get_workspace_data_provider),
) -> V4WorkspaceCasePayload:
    if role != caller.verified_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Requested role '{role}' does not match authenticated role "
                f"'{caller.verified_role}'."
            ),
        )
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to access this grievance case.",
        )
    payload = provider.load_case_workspace(case_id=case_id, role=role, actor_id=caller.actor_id)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{case_id}' not found.",
        )
    if payload.caseId != case_id or payload.role != caller.verified_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace provider returned mismatched case or role scope.",
        )
    return payload


@router.post(
    "/{role}/cases/{case_id}/work-order/decision",
    response_model=WorkOrderDecisionResponse,
)
def submit_work_order_decision(
    role: WorkspaceRole,
    case_id: str,
    payload: WorkOrderDecisionRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    provider: WorkspaceCaseDataProvider = Depends(get_workspace_data_provider),
) -> WorkOrderDecisionResponse:
    if role not in {"officer", "supervisor", "admin"} or role != caller.verified_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only authorized department staff may decide work orders.",
        )
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to manage work orders for this case.",
        )
    return provider.decide_work_order(
        case_id=case_id,
        role=role,
        actor_id=caller.actor_id,
        request=payload,
    )


def get_lifecycle_coordinator(
    settings: Settings = Depends(get_settings),
) -> PostgresV4LifecycleCoordinator:
    return PostgresV4LifecycleCoordinator(settings)


def _assert_staff_role(role: WorkspaceRole, caller: WorkspaceCallerScope) -> None:
    if role not in {"officer", "supervisor", "admin"} or role != caller.verified_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only authorized department staff may access coordination controls.",
        )


@router.get(
    "/{role}/cases/{case_id}/coordination",
    response_model=V4CoordinationSnapshot,
)
def get_case_coordination(
    role: WorkspaceRole,
    case_id: str,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> V4CoordinationSnapshot:
    _assert_staff_role(role, caller)
    return coord.get_coordination_snapshot(actor, case_id)


@router.post(
    "/{role}/cases/{case_id}/coordination/draft",
    response_model=CoordinationDraftView,
)
def save_case_coordination_draft(
    role: WorkspaceRole,
    case_id: str,
    payload: CreateCoordinationDraftRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> CoordinationDraftView:
    _assert_staff_role(role, caller)
    return coord.generate_or_save_draft(actor, case_id, payload)


@router.post(
    "/{role}/cases/{case_id}/coordination/send",
    response_model=ApproveAndSendDraftResponse,
)
def approve_and_send_case_coordination_draft(
    role: WorkspaceRole,
    case_id: str,
    payload: ApproveAndSendDraftRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> ApproveAndSendDraftResponse:
    _assert_staff_role(role, caller)
    return coord.approve_and_send_draft(actor, case_id, payload)


@router.post(
    "/{role}/cases/{case_id}/coordination/sync-replies",
    response_model=SyncRepliesResponse,
)
def sync_case_coordination_replies(
    role: WorkspaceRole,
    case_id: str,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> SyncRepliesResponse:
    _assert_staff_role(role, caller)
    return coord.sync_and_correlate_replies(actor, case_id)


@router.post(
    "/{role}/cases/{case_id}/proof/internal",
    response_model=CoordinationProofSummaryView,
)
def submit_case_internal_proof(
    role: WorkspaceRole,
    case_id: str,
    payload: SubmitInternalProofRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> CoordinationProofSummaryView:
    _assert_staff_role(role, caller)
    return coord.submit_internal_proof(actor, case_id, payload)


from app.features.v4_workspace.evidence_verification import (  # noqa: E402
    EnsureProofPackageRequest,
    EnsureProofPackageResponse,
    ReviewEvidenceRequest,
    ReviewEvidenceResponse,
)


@router.post(
    "/{role}/cases/{case_id}/proof/packages",
    response_model=EnsureProofPackageResponse,
)
def ensure_case_proof_package_route(
    role: WorkspaceRole,
    case_id: str,
    payload: EnsureProofPackageRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> EnsureProofPackageResponse:
    _assert_staff_role(role, caller)
    return coord.ensure_proof_package(actor, case_id, payload)


@router.post(
    "/{role}/cases/{case_id}/evidence/review",
    response_model=ReviewEvidenceResponse,
)
def review_case_evidence_route(
    role: WorkspaceRole,
    case_id: str,
    payload: ReviewEvidenceRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> ReviewEvidenceResponse:
    _assert_staff_role(role, caller)
    return coord.review_evidence(actor, case_id, payload)


@router.post(
    "/{role}/cases/{case_id}/attachments/{attachment_id}/signed-link",
)
def sign_case_inbound_attachment_route(
    role: WorkspaceRole,
    case_id: str,
    attachment_id: str,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> dict[str, str]:
    """Issue a short-lived signed preview URL for a VALIDATED Gmail attachment correlated to this case."""
    _assert_staff_role(role, caller)
    return coord.sign_inbound_attachment_preview(actor, case_id, attachment_id)


@router.post(
    "/{role}/cases/{case_id}/verification/start",
    response_model=CoordinationConsultationSummaryView,
)
def start_case_citizen_verification(
    role: WorkspaceRole,
    case_id: str,
    payload: StartCitizenVerificationRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> CoordinationConsultationSummaryView:
    _assert_staff_role(role, caller)
    return coord.start_citizen_verification(actor, case_id, payload)


@router.post(
    "/{role}/cases/{case_id}/decision/final",
    response_model=FinalOfficerDecisionResponse,
)
def submit_case_final_officer_decision(
    role: WorkspaceRole,
    case_id: str,
    payload: FinalOfficerDecisionRequest,
    caller: WorkspaceCallerScope = Depends(get_workspace_caller_scope),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    coord: PostgresV4LifecycleCoordinator = Depends(get_lifecycle_coordinator),
) -> FinalOfficerDecisionResponse:
    _assert_staff_role(role, caller)
    return coord.submit_final_officer_decision(actor, case_id, payload)
