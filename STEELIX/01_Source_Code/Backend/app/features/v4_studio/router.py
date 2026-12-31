"""B09b authenticated v4_studio router submodule.

Delegates policy revisions and rollback to the EXISTING department_ai employee revision
services (`app.features.department_ai.service` and `operations_service`) rather than
maintaining a parallel in-memory policy store in production.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from fastapi import APIRouter, Depends, HTTPException, status

from app.features.v4_studio.service import (
    COMPATIBLE_MODELS,
    DEPARTMENT_PRESETS,
    DeptCode,
    EmployeePolicyDraft,
    PolicyValidationReport,
    PublishedPolicyRevision,
)
from contracts.v4 import ContractRejectionError

router = APIRouter(prefix="/v4/studio", tags=["v4-studio"])


@dataclass(frozen=True)
class StudioCallerAuthority:
    """Server-verified admin authority derived from authoritative staff assignments."""

    actor_id: str
    role: str
    allowed_department_codes: set[DeptCode]


class EmployeeRevisionBackendPort(Protocol):
    """Port backed by existing department_ai employee revision repository/APIs."""

    def list_revisions(self, department_code: DeptCode) -> list[PublishedPolicyRevision]: ...
    def validate_draft(self, draft: EmployeePolicyDraft) -> PolicyValidationReport: ...
    def simulate_draft(self, draft: EmployeePolicyDraft) -> dict[str, object]: ...
    def publish_revision(
        self,
        draft: EmployeePolicyDraft,
        *,
        actor_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision: ...
    def rollback_revision(
        self,
        *,
        department_code: DeptCode,
        target_revision_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision: ...


def get_studio_caller_authority() -> StudioCallerAuthority:
    """Developer A overrides this dependency with real authenticated admin authority."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated administrator authority is required.",
    )


def get_employee_revision_backend() -> EmployeeRevisionBackendPort:
    """Developer A wires existing department_ai employee revision storage here."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=(
            "v4_studio delegates to existing department_ai revision storage; "
            "backend adapter registration is pending Developer A."
        ),
    )


@router.get("/presets")
def get_v4_studio_presets() -> dict[str, object]:
    return {
        "module": "v4_studio",
        "backs_onto": "app.features.department_ai.repository",
        "compatible_models": list(COMPATIBLE_MODELS),
        "presets": DEPARTMENT_PRESETS,
    }


@router.get("/{department_code}/revisions", response_model=list[PublishedPolicyRevision])
def list_revisions_route(
    department_code: DeptCode,
    caller: StudioCallerAuthority = Depends(get_studio_caller_authority),
    backend: EmployeeRevisionBackendPort = Depends(get_employee_revision_backend),
) -> list[PublishedPolicyRevision]:
    if department_code not in caller.allowed_department_codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator is not authorized for this department.",
        )
    return backend.list_revisions(department_code)


@router.post("/validate", response_model=PolicyValidationReport)
def validate_policy_route(
    draft: EmployeePolicyDraft,
    caller: StudioCallerAuthority = Depends(get_studio_caller_authority),
    backend: EmployeeRevisionBackendPort = Depends(get_employee_revision_backend),
) -> PolicyValidationReport:
    if draft.department_code not in caller.allowed_department_codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator is not authorized for this department.",
        )
    return backend.validate_draft(draft)


@router.post("/simulate")
def simulate_policy_route(
    draft: EmployeePolicyDraft,
    caller: StudioCallerAuthority = Depends(get_studio_caller_authority),
    backend: EmployeeRevisionBackendPort = Depends(get_employee_revision_backend),
) -> dict[str, object]:
    if draft.department_code not in caller.allowed_department_codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator is not authorized for this department.",
        )
    return backend.simulate_draft(draft)


@router.post(
    "/publish",
    response_model=PublishedPolicyRevision,
    status_code=status.HTTP_201_CREATED,
)
def publish_policy_route(
    draft: EmployeePolicyDraft,
    caller: StudioCallerAuthority = Depends(get_studio_caller_authority),
    backend: EmployeeRevisionBackendPort = Depends(get_employee_revision_backend),
) -> PublishedPolicyRevision:
    if draft.department_code not in caller.allowed_department_codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator is not authorized for this department.",
        )
    try:
        return backend.publish_revision(draft, actor_id=caller.actor_id, actor_role=caller.role)
    except ContractRejectionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post(
    "/{department_code}/rollback/{target_revision_id}",
    response_model=PublishedPolicyRevision,
)
def rollback_policy_route(
    department_code: DeptCode,
    target_revision_id: str,
    caller: StudioCallerAuthority = Depends(get_studio_caller_authority),
    backend: EmployeeRevisionBackendPort = Depends(get_employee_revision_backend),
) -> PublishedPolicyRevision:
    if department_code not in caller.allowed_department_codes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator is not authorized for this department.",
        )
    try:
        return backend.rollback_revision(
            department_code=department_code,
            target_revision_id=target_revision_id,
            actor_role=caller.role,
        )
    except ContractRejectionError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.code == "SCOPE_MISMATCH"
            else status.HTTP_403_FORBIDDEN
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
