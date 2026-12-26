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
    disabledReason: str | None = None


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
