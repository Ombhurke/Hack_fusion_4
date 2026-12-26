"""B02 exported FastAPI router (for Developer A to register in backend/app/main.py)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.features.v4_proof.schemas import SignedProofLink

router = APIRouter(prefix="/v4/proof", tags=["v4-proof"])


@router.get("/health")
def get_v4_proof_health() -> dict[str, object]:
    """Honest readiness endpoint; live storage routes remain gated until A registers adapter."""
    return {
        "module": "v4_proof",
        "status": "disabled_pending_registration",
        "contract_version": "1.0.0",
    }


@router.post("/signed-link/refresh", response_model=SignedProofLink)
def refresh_signed_proof_link_disabled() -> SignedProofLink:
    """Fail-closed placeholder until A mounts the DB-backed PrivateProofIntakeService."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_proof live storage adapter is pending Developer A registration.",
    )
