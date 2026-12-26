"""B02 functional scoped FastAPI router (for Developer A to register in backend/app/main.py).

Routes enforce server-verified actor scope via injected dependencies and return
honest HTTP 503 when no durable DB/storage adapter is registered (zero live in-memory fallback).
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status

from app.features.v4_proof.schemas import (
    AudienceScope,
    ProofPackageUploadRequest,
    SignedProofLink,
    SourceRole,
    StoredProofEvidence,
)
from app.features.v4_proof.service import (
    PrivateProofIntakeService,
    ProofAuthorizationError,
)
from contracts.v4 import C3ProofAssessmentPacket, ContractRejectionError

router = APIRouter(prefix="/v4/proof", tags=["v4-proof"])


@dataclass(frozen=True)
class ProofCallerScope:
    """Server-derived caller identity and authorized case IDs."""

    actor_id: str
    role_scope: AudienceScope
    authorized_case_ids: set[str]


def get_v4_proof_service() -> PrivateProofIntakeService:
    """Developer A overrides this dependency with the Postgres/RLS + Storage service."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_proof durable storage/repository adapter is pending Developer A registration.",
    )


def get_proof_caller_scope() -> ProofCallerScope:
    """Developer A overrides this dependency with authenticated DB-derived scope resolution."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated proof caller scope resolver is required.",
    )


@router.get("/health")
def get_v4_proof_health() -> dict[str, object]:
    """Readiness probe reporting honest adapter state."""
    return {
        "module": "v4_proof",
        "status": "adapter_required",
        "contract_version": "1.0.0",
    }


@router.post(
    "/packages/{package_id}/evidence",
    response_model=StoredProofEvidence,
    status_code=status.HTTP_201_CREATED,
)
async def upload_proof_evidence_route(
    package_id: str,
    file: UploadFile = File(...),
    case_id: str = Form(...),
    package_version: int = Form(1),
    attempt_number: int = Form(...),
    source_role: SourceRole = Form(...),
    cycle_id: str | None = Form(None),
    task_id: str | None = Form(None),
    finalize: bool = Form(True),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    caller: ProofCallerScope = Depends(get_proof_caller_scope),
    svc: PrivateProofIntakeService = Depends(get_v4_proof_service),
) -> StoredProofEvidence:
    raw = await file.read()
    req = ProofPackageUploadRequest(
        package_id=package_id,
        package_version=package_version,
        case_id=case_id,
        attempt_number=attempt_number,
        source_role=source_role,
        cycle_id=cycle_id,
        task_id=task_id,
        filename=file.filename or "upload.bin",
        declared_mime_type=file.content_type or "application/octet-stream",
        finalize=finalize,
        idempotency_key=idempotency_key,
    )
    try:
        return svc.upload_evidence(
            req,
            raw,
            actor_id=caller.actor_id,
            authorized_case_ids=caller.authorized_case_ids,
        )
    except ProofAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ContractRejectionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/packages/{package_id}/c3", response_model=C3ProofAssessmentPacket)
def get_package_c3_packet_route(
    package_id: str,
    caller: ProofCallerScope = Depends(get_proof_caller_scope),
    svc: PrivateProofIntakeService = Depends(get_v4_proof_service),
) -> C3ProofAssessmentPacket:
    try:
        packet = svc.export_c3_packet(package_id, role_scope=caller.role_scope)
    except ContractRejectionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if packet.case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to read this proof package.",
        )
    return packet


@router.post("/evidence/{evidence_id}/signed-link", response_model=SignedProofLink)
def refresh_signed_proof_link_route(
    evidence_id: str,
    caller: ProofCallerScope = Depends(get_proof_caller_scope),
    svc: PrivateProofIntakeService = Depends(get_v4_proof_service),
) -> SignedProofLink:
    try:
        return svc.refresh_signed_link(
            evidence_id,
            role_scope=caller.role_scope,
            authorized_case_ids=caller.authorized_case_ids,
        )
    except ProofAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
