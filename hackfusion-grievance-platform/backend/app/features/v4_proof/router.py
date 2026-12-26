"""B02 functional scoped FastAPI router (for Developer A to register in backend/app/main.py).

Security invariants:
- Source role is strictly derived from authenticated server scope (`caller.role_scope`);
  client-supplied spoofed `source_role` values are rejected with HTTP 403.
- `public_safe` scope is read-only and may never upload evidence.
- Multipart upload bytes are bounded while streaming BEFORE buffering into memory (HTTP 413).
- Responses return sanitized `ProofEvidencePublicResponse` omitting internal storage paths,
  scoped idempotency keys, payload fingerprints, and raw actor identifiers.
- Returns honest HTTP 503/401 when durable DB/storage dependencies are not registered.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile, status

from app.features.v4_proof.schemas import (
    AudienceScope,
    ProofEvidencePublicResponse,
    ProofPackageRecord,
    ProofPackageUploadRequest,
    SignedProofLink,
    SourceRole,
    to_public_evidence_response,
)
from app.features.v4_proof.service import (
    PrivateProofIntakeService,
    ProofAuthorizationError,
)
from contracts.v4 import C3ProofAssessmentPacket, ContractRejectionError

router = APIRouter(prefix="/v4/proof", tags=["v4-proof"])

_MAX_MULTIPART_BYTES = 10 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024

_SCOPE_TO_SOURCE_ROLE: dict[AudienceScope, SourceRole | None] = {
    "citizen_owner": "citizen_owner",
    "officer": "officer",
    "supervisor": "supervisor",
    "public_safe": None,
}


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


async def _read_bounded_upload(
    file: UploadFile,
    *,
    max_bytes: int = _MAX_MULTIPART_BYTES,
) -> bytes:
    """Stream upload in fixed chunks and abort with HTTP 413 before unbounded buffering."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Uploaded file exceeds maximum allowed size of {max_bytes} bytes.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _derive_authorized_source_role(
    caller_scope: AudienceScope,
    requested_source_role: SourceRole | None,
) -> SourceRole:
    """Never trust client-supplied source_role; reject any spoofed or disallowed claim."""
    derived = _SCOPE_TO_SOURCE_ROLE.get(caller_scope)
    if derived is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Read-only public_safe scope is not permitted to upload evidence.",
        )
    if requested_source_role is not None and requested_source_role != derived:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Spoofed source_role '{requested_source_role}' rejected for "
                f"authenticated scope '{caller_scope}'."
            ),
        )
    return derived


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
    response_model=ProofEvidencePublicResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_proof_evidence_route(
    package_id: str,
    file: UploadFile = File(...),
    case_id: str = Form(...),
    package_version: int = Form(1),
    attempt_number: int = Form(...),
    source_role: SourceRole | None = Form(None),
    cycle_id: str | None = Form(None),
    task_id: str | None = Form(None),
    finalize: bool = Form(True),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    caller: ProofCallerScope = Depends(get_proof_caller_scope),
    svc: PrivateProofIntakeService = Depends(get_v4_proof_service),
) -> ProofEvidencePublicResponse:
    # Check authorization and role spoofing BEFORE reading upload bytes.
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Caller is not authorized to upload proof for case {case_id}.",
        )
    effective_source_role = _derive_authorized_source_role(caller.role_scope, source_role)

    max_bytes = min(_MAX_MULTIPART_BYTES, getattr(svc, "_max_image_size_mb", 10) * 1024 * 1024)
    raw = await _read_bounded_upload(file, max_bytes=max_bytes)

    req = ProofPackageUploadRequest(
        package_id=package_id,
        package_version=package_version,
        case_id=case_id,
        attempt_number=attempt_number,
        source_role=effective_source_role,
        cycle_id=cycle_id,
        task_id=task_id,
        filename=file.filename or "upload.bin",
        declared_mime_type=file.content_type or "application/octet-stream",
        finalize=finalize,
        idempotency_key=idempotency_key,
    )
    try:
        stored = svc.upload_evidence(
            req,
            raw,
            actor_id=caller.actor_id,
            authorized_case_ids=caller.authorized_case_ids,
            caller_role_scope=caller.role_scope,
        )
    except ProofAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ContractRejectionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return to_public_evidence_response(stored, role_scope=caller.role_scope)


@router.get("/cases/{case_id}/packages", response_model=list[ProofPackageRecord])
def list_case_proof_packages_route(
    case_id: str,
    caller: ProofCallerScope = Depends(get_proof_caller_scope),
    svc: PrivateProofIntakeService = Depends(get_v4_proof_service),
) -> list[ProofPackageRecord]:
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to list proof packages for this case.",
        )
    return svc.list_packages_for_case(case_id)


@router.get(
    "/packages/{package_id}/evidence",
    response_model=list[ProofEvidencePublicResponse],
)
def list_package_evidence_route(
    package_id: str,
    caller: ProofCallerScope = Depends(get_proof_caller_scope),
    svc: PrivateProofIntakeService = Depends(get_v4_proof_service),
) -> list[ProofEvidencePublicResponse]:
    pkg = svc.get_package(package_id)
    if pkg is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proof package '{package_id}' not found.",
        )
    if caller.role_scope != "public_safe" and pkg.case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view evidence for this proof package.",
        )
    items = svc.list_package_evidence(package_id)
    # public_safe callers may only see finalized items with sanitized derivatives.
    if caller.role_scope == "public_safe":
        items = [
            i
            for i in items
            if i.upload_state == "FINALIZED" and "public_safe" in i.redacted_derivatives
        ]
    return [to_public_evidence_response(i, role_scope=caller.role_scope) for i in items]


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
