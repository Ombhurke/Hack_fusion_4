"""B02 Private Proof Intake schemas (bound to contracts/v4 C3)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4 import C3EvidenceRef, C3ProofAssessmentPacket, ProofVerdict

SourceRole = Literal[
    "citizen_owner",
    "officer",
    "contractor_email",
    "supervisor",
    "field_inspector",
]
LocationSourceKind = Literal["manual", "live_gps", "asset_record", "unknown"]
UploadLifecycleState = Literal["STAGED", "FINALIZED", "QUARANTINED"]
AudienceScope = Literal["citizen_owner", "officer", "supervisor", "public_safe"]
AttachmentIngestionOutcome = Literal["accepted", "quarantined", "duplicate_ignored", "failed"]


class ProofPackageRecord(BaseModel):
    """Versioned private proof package binding evidence strictly to case/task/attempt/cycle."""

    model_config = ConfigDict(extra="forbid")

    package_id: str = Field(min_length=4, max_length=128)
    version: int = Field(ge=1)
    case_id: str = Field(min_length=4, max_length=128)
    incident_id: str | None = Field(default=None, max_length=128)
    task_id: str | None = Field(default=None, max_length=128)
    attempt_number: int = Field(ge=1)
    cycle_id: str | None = Field(default=None, max_length=128)
    approved_shared_repair: bool = False
    requires_photo: bool = True
    no_photo_intake_note: str | None = Field(default=None, max_length=500)
    consultation_due_at: datetime | None = None
    legal_hold: bool = False
    created_at: datetime


class StoredProofEvidence(BaseModel):
    """Immutable metadata record for one validated or quarantined evidence item."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=4, max_length=128)
    package_id: str = Field(min_length=4, max_length=128)
    package_version: int = Field(ge=1)
    case_id: str = Field(min_length=4, max_length=128)
    incident_id: str | None = Field(default=None, max_length=128)
    task_id: str | None = Field(default=None, max_length=128)
    attempt_number: int = Field(ge=1)
    cycle_id: str | None = Field(default=None, max_length=128)
    actor_id: str = Field(min_length=1, max_length=128)
    source_role: SourceRole
    original_filename: str = Field(min_length=1, max_length=180)
    verified_mime_type: str = Field(min_length=3, max_length=80)
    file_size_bytes: int = Field(ge=0)
    original_content_sha256: str = Field(min_length=16, max_length=128)
    sanitized_content_sha256: str | None = Field(default=None, max_length=128)
    storage_key: str = Field(min_length=4, max_length=300)
    upload_state: UploadLifecycleState
    quarantine_reason: str | None = Field(default=None, max_length=300)
    received_at: datetime
    claimed_capture_at: datetime | None = None
    location_source: LocationSourceKind = "unknown"
    location_accuracy_m: float | None = Field(default=None, ge=0.0)
    image_width: int | None = Field(default=None, ge=1)
    image_height: int | None = Field(default=None, ge=1)
    exif_stripped: bool = False
    metadata_sanitized: bool = False
    flagged_reuse: bool = False
    reuse_reason: str | None = Field(default=None, max_length=240)
    legal_hold: bool = False
    redacted_derivatives: dict[AudienceScope, str] = Field(default_factory=dict)
    scoped_idempotency_key: str | None = Field(default=None, max_length=320)
    payload_fingerprint: str | None = Field(default=None, max_length=128)


class ProofEvidencePublicResponse(BaseModel):
    """Sanitized API response DTO omitting internal storage keys and idempotency metadata."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    package_id: str
    package_version: int = Field(ge=1)
    case_id: str
    incident_id: str | None = None
    task_id: str | None = None
    attempt_number: int = Field(ge=1)
    cycle_id: str | None = None
    source_role: SourceRole
    original_filename: str
    verified_mime_type: str
    file_size_bytes: int = Field(ge=0)
    sanitized_content_sha256: str | None = None
    upload_state: UploadLifecycleState
    quarantine_reason: str | None = None
    received_at: datetime
    claimed_capture_at: datetime | None = None
    location_source: LocationSourceKind = "unknown"
    location_accuracy_m: float | None = None
    image_width: int | None = None
    image_height: int | None = None
    exif_stripped: bool = False
    metadata_sanitized: bool = False
    flagged_reuse: bool = False
    reuse_reason: str | None = None
    authorized_derivative_id: str | None = None


def to_public_evidence_response(
    evidence: StoredProofEvidence,
    *,
    role_scope: AudienceScope,
) -> ProofEvidencePublicResponse:
    """Project internal evidence record to a sanitized response with zero internal paths."""
    return ProofEvidencePublicResponse(
        evidence_id=evidence.evidence_id,
        package_id=evidence.package_id,
        package_version=evidence.package_version,
        case_id=evidence.case_id,
        incident_id=evidence.incident_id,
        task_id=evidence.task_id,
        attempt_number=evidence.attempt_number,
        cycle_id=evidence.cycle_id,
        source_role=evidence.source_role,
        original_filename=evidence.original_filename,
        verified_mime_type=evidence.verified_mime_type,
        file_size_bytes=evidence.file_size_bytes,
        sanitized_content_sha256=evidence.sanitized_content_sha256,
        upload_state=evidence.upload_state,
        quarantine_reason=evidence.quarantine_reason,
        received_at=evidence.received_at,
        claimed_capture_at=evidence.claimed_capture_at,
        location_source=evidence.location_source,
        location_accuracy_m=evidence.location_accuracy_m,
        image_width=evidence.image_width,
        image_height=evidence.image_height,
        exif_stripped=evidence.exif_stripped,
        metadata_sanitized=evidence.metadata_sanitized,
        flagged_reuse=evidence.flagged_reuse,
        reuse_reason=evidence.reuse_reason,
        authorized_derivative_id=evidence.redacted_derivatives.get(role_scope),
    )


class RedactedEvidenceCopy(BaseModel):
    """Audience-scoped derivative backed by actual sanitized bytes in private storage."""

    model_config = ConfigDict(extra="forbid")

    derivative_id: str
    evidence_id: str
    case_id: str
    role_scope: AudienceScope
    storage_key: str
    verified_mime_type: str
    content_sha256: str
    file_size_bytes: int = Field(ge=0)
    metadata_stripped: bool = True
    contains_exif: bool = False
    contains_precise_gps: bool = False
    contains_personal_contacts: bool = False
    contains_internal_storage_key: bool = False
    captured_or_received_at: str


class SignedProofLink(BaseModel):
    """Short-lived signed link bound to an authorized derivative (never public original)."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    derivative_id: str
    role_scope: AudienceScope
    signed_url: str
    expires_at: datetime
    consultation_due_at: datetime | None = None


class EmailAttachmentIngestionResult(BaseModel):
    """Port result returned to A07 mail reply handler."""

    model_config = ConfigDict(extra="forbid")

    outcome: AttachmentIngestionOutcome
    evidence_id: str | None = None
    quarantine_reason: str | None = None
    flagged_reuse: bool = False
    reuse_reason: str | None = None
    idempotency_key: str


class ProofPackageUploadRequest(BaseModel):
    """Input envelope for uploading evidence into a versioned proof package."""

    model_config = ConfigDict(extra="forbid")

    package_id: str
    package_version: int = Field(default=1, ge=1)
    case_id: str
    task_id: str | None = None
    attempt_number: int = Field(ge=1)
    cycle_id: str | None = None
    source_role: SourceRole
    filename: str = Field(min_length=1, max_length=180)
    declared_mime_type: str = Field(min_length=3, max_length=80)
    claimed_capture_at: datetime | None = None
    location_source: LocationSourceKind = "unknown"
    location_accuracy_m: float | None = Field(default=None, ge=0.0)
    finalize: bool = True
    idempotency_key: str | None = Field(default=None, max_length=160)


def build_c3_packet_from_package(
    package: ProofPackageRecord,
    evidence_items: list[StoredProofEvidence],
    *,
    role_scope: AudienceScope = "officer",
    verdict: ProofVerdict = "insufficient",
    rubric_version: str = "intake-v1.0.0",
    limitations: list[str] | None = None,
    contradictions: list[str] | None = None,
    required_next_check: str | None = None,
    authorized_for_consultation: bool = False,
) -> C3ProofAssessmentPacket:
    """Convert stored package metadata into A's canonical C3ProofAssessmentPacket."""
    finalized = [e for e in evidence_items if e.upload_state == "FINALIZED"]
    refs = [
        C3EvidenceRef(
            evidence_id=e.evidence_id,
            derivative_id=e.redacted_derivatives.get(role_scope),
            role_scope=role_scope,
            content_sha256=e.sanitized_content_sha256 or e.original_content_sha256,
            captured_or_received_at=e.received_at.isoformat(),
            flagged_reuse=e.flagged_reuse,
        )
        for e in finalized
    ]
    return C3ProofAssessmentPacket(
        package_id=package.package_id,
        version=package.version,
        case_id=package.case_id,
        task_id=package.task_id,
        evidence_refs=refs,
        verdict=verdict,
        limitations=list(limitations or []),
        contradictions=list(contradictions or []),
        rubric_version=rubric_version,
        required_next_check=required_next_check,
        authorized_for_consultation=authorized_for_consultation,
    )
