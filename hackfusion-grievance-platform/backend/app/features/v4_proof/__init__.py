"""B02 Private Proof Intake package."""

from app.features.v4_proof.repository import InMemoryProofRepository, ProofRepositoryPort
from app.features.v4_proof.router import (
    ProofCallerScope,
    get_proof_caller_scope,
    get_v4_proof_service,
    router,
)
from app.features.v4_proof.schemas import (
    EmailAttachmentIngestionResult,
    ProofPackageRecord,
    ProofPackageUploadRequest,
    RedactedEvidenceCopy,
    SignedProofLink,
    StoredProofEvidence,
    build_c3_packet_from_package,
)
from app.features.v4_proof.service import (
    InMemoryPrivateProofStorage,
    PrivateProofIntakeService,
    PrivateProofStoragePort,
    ProofAuthorizationError,
)

__all__ = [
    "EmailAttachmentIngestionResult",
    "InMemoryPrivateProofStorage",
    "InMemoryProofRepository",
    "PrivateProofIntakeService",
    "PrivateProofStoragePort",
    "ProofAuthorizationError",
    "ProofCallerScope",
    "ProofPackageRecord",
    "ProofPackageUploadRequest",
    "ProofRepositoryPort",
    "RedactedEvidenceCopy",
    "SignedProofLink",
    "StoredProofEvidence",
    "build_c3_packet_from_package",
    "get_proof_caller_scope",
    "get_v4_proof_service",
    "router",
]
