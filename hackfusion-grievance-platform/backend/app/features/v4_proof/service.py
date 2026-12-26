"""B02 Private Proof Intake service using real decoded media validation & scoped idempotency.

Security invariants:
- Idempotency keys are strictly scoped by (actor_id, case_id, package_id, package_version,
  attempt_number, action, key) and verified against the exact payload SHA-256 fingerprint.
- Uploads are validated via `app.services.evidence_validation.validate_lifecycle_media_payload`
  (real Pillow decoding, pixel limits, EXIF/GPS stripping, PDF structure verification).
- Raw originals remain private and immutable; audience derivatives store actual sanitized bytes.
- Signed URLs are issued ONLY for the requested authorized derivative key (never public originals).
- Fake/in-memory adapters are strictly for isolated tests; live routes fail closed if unconfigured.
"""

from __future__ import annotations

import hashlib
import io
import secrets
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from PIL import Image

from app.features.v4_proof.repository import InMemoryProofRepository, ProofRepositoryPort
from app.features.v4_proof.schemas import (
    AudienceScope,
    EmailAttachmentIngestionResult,
    ProofPackageRecord,
    ProofPackageUploadRequest,
    RedactedEvidenceCopy,
    SignedProofLink,
    StoredProofEvidence,
    build_c3_packet_from_package,
)
from app.services.evidence_validation import (
    EvidenceValidationError,
    validate_lifecycle_media_payload,
)
from contracts.v4 import C3ProofAssessmentPacket, ContractRejectionError

_DEFAULT_MAX_IMAGE_MB = 10
_DEFAULT_MAX_DIMENSION_PX = 6000
_DEFAULT_SIGNED_TTL_SECONDS = 900
_ALL_AUDIENCES: tuple[AudienceScope, ...] = (
    "citizen_owner",
    "officer",
    "supervisor",
    "public_safe",
)


class PrivateProofStoragePort(Protocol):
    """Storage abstraction keeping originals private and immutable."""

    def put_private(self, key: str, content: bytes, mime_type: str) -> None: ...
    def get_private(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete_staged(self, key: str) -> bool: ...
    def issue_signed_url(self, key: str, *, ttl_seconds: int) -> str: ...


class InMemoryPrivateProofStorage:
    """Isolated test-only storage adapter (never registered as production fallback)."""

    def __init__(self) -> None:
        self._objects: dict[str, tuple[bytes, str]] = {}
        self._lock = threading.Lock()
        self.deleted_keys: list[str] = []
        self.signed_keys: list[str] = []

    def put_private(self, key: str, content: bytes, mime_type: str) -> None:
        with self._lock:
            if key in self._objects:
                raise ValueError(f"Immutable storage key already exists: {key}")
            self._objects[key] = (bytes(content), mime_type)

    def get_private(self, key: str) -> bytes:
        with self._lock:
            return self._objects[key][0]

    def exists(self, key: str) -> bool:
        with self._lock:
            return key in self._objects

    def delete_staged(self, key: str) -> bool:
        with self._lock:
            if key in self._objects:
                del self._objects[key]
                self.deleted_keys.append(key)
                return True
            return False

    def issue_signed_url(self, key: str, *, ttl_seconds: int) -> str:
        with self._lock:
            self.signed_keys.append(key)
        sig = secrets.token_urlsafe(12)
        return f"https://private-proof.local.invalid/signed/{sig}?ttl={ttl_seconds}"


class ProofAuthorizationError(PermissionError):
    """Raised when a caller attempts unauthorized proof upload or retrieval."""


def _build_scoped_idempotency_key(
    *,
    actor_id: str,
    case_id: str,
    package_id: str,
    package_version: int,
    attempt_number: int,
    action: str,
    raw_key: str,
) -> str:
    digest = hashlib.sha256(
        f"{actor_id}|{case_id}|{package_id}|{package_version}|{attempt_number}|{action}|{raw_key}".encode()
    ).hexdigest()
    return f"idem:{case_id}:{package_id}:v{package_version}:a{attempt_number}:{digest[:32]}"


def _compute_payload_fingerprint(
    *,
    raw_sha256: str,
    req: ProofPackageUploadRequest,
) -> str:
    material = (
        f"{raw_sha256}|{req.filename.strip()}|{req.declared_mime_type.strip().lower()}|"
        f"{req.source_role}|{req.cycle_id or ''}|{req.task_id or ''}|{int(req.finalize)}"
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _verify_image_metadata_stripped(sanitized_bytes: bytes) -> bool:
    """Confirm re-encoded derivative genuinely decodes with empty EXIF/GPS tags."""
    with Image.open(io.BytesIO(sanitized_bytes)) as img:
        img.verify()
    with Image.open(io.BytesIO(sanitized_bytes)) as img2:
        exif = img2.getexif()
        return len(exif) == 0


def _to_uuid_or_namespace(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-v4:{value}")


class PrivateProofIntakeService:
    """Manages private immutable proof packages, reuse checks, redaction, and cleanup."""

    def __init__(
        self,
        storage: PrivateProofStoragePort,
        *,
        repository: ProofRepositoryPort | None = None,
        clock: Callable[[], datetime] | None = None,
        max_image_size_mb: int = _DEFAULT_MAX_IMAGE_MB,
        max_image_dimension_px: int = _DEFAULT_MAX_DIMENSION_PX,
        signed_url_ttl_seconds: int = _DEFAULT_SIGNED_TTL_SECONDS,
    ) -> None:
        self._storage = storage
        self._repo: ProofRepositoryPort = repository or InMemoryProofRepository()
        self._clock = clock or (lambda: datetime.now(UTC))
        self._max_image_size_mb = max(1, max_image_size_mb)
        self._max_image_dimension_px = max(256, max_image_dimension_px)
        self._signed_url_ttl_seconds = max(60, signed_url_ttl_seconds)
        self._lock = threading.Lock()

    def register_package(
        self,
        *,
        package_id: str,
        version: int,
        case_id: str,
        attempt_number: int,
        incident_id: str | None = None,
        task_id: str | None = None,
        cycle_id: str | None = None,
        approved_shared_repair: bool = False,
        requires_photo: bool = True,
        no_photo_intake_note: str | None = None,
        consultation_due_at: datetime | None = None,
        legal_hold: bool = False,
    ) -> ProofPackageRecord:
        with self._lock:
            existing = self._repo.get_package(package_id)
            if existing is not None:
                return existing
            rec = ProofPackageRecord(
                package_id=package_id,
                version=version,
                case_id=case_id,
                incident_id=incident_id,
                task_id=task_id,
                attempt_number=attempt_number,
                cycle_id=cycle_id,
                approved_shared_repair=approved_shared_repair,
                requires_photo=requires_photo,
                no_photo_intake_note=no_photo_intake_note,
                consultation_due_at=consultation_due_at,
                legal_hold=legal_hold,
                created_at=self._clock(),
            )
            self._repo.save_package(rec)
            return rec

    def _validate_package_binding(
        self,
        package: ProofPackageRecord,
        req: ProofPackageUploadRequest,
    ) -> None:
        if req.case_id != package.case_id:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Evidence targets case {req.case_id}, package belongs to {package.case_id}.",
            )
        if req.package_version != package.version:
            raise ContractRejectionError(
                "STALE_REVISION",
                f"Package version {req.package_version} != active version {package.version}.",
            )
        if req.attempt_number != package.attempt_number:
            raise ContractRejectionError(
                "STALE_REVISION",
                f"Evidence attempt {req.attempt_number} != package attempt "
                f"{package.attempt_number}.",
            )
        if package.cycle_id is not None and req.cycle_id != package.cycle_id:
            raise ContractRejectionError(
                "STALE_REVISION",
                f"Evidence cycle {req.cycle_id!r} != active package cycle {package.cycle_id!r}.",
            )
        if package.task_id is not None and req.task_id not in (None, package.task_id):
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Evidence task {req.task_id} does not match package task {package.task_id}.",
            )

    def _check_reuse(
        self,
        *,
        digests: list[str],
        package: ProofPackageRecord,
    ) -> tuple[bool, str | None]:
        seen_ids: set[str] = set()
        for digest in digests:
            for prior in self._repo.list_finalized_by_sha256(digest):
                if prior.evidence_id in seen_ids:
                    continue
                seen_ids.add(prior.evidence_id)
                if (
                    prior.case_id == package.case_id
                    and prior.attempt_number == package.attempt_number
                ):
                    continue
                # Legitimate reuse strictly within the same approved shared repair incident.
                if (
                    package.approved_shared_repair
                    and package.incident_id is not None
                    and prior.incident_id == package.incident_id
                ):
                    continue
                # Never disclose the other case's ID, title, or metadata.
                return (
                    True,
                    "Matching content fingerprint detected on an unrelated evidence record; "
                    "flagged for human review without disclosing the prior case.",
                )
        return False, None

    def _store_redacted_derivatives(
        self,
        evidence: StoredProofEvidence,
        *,
        sanitized_bytes: bytes,
        canonical_ext: str,
        metadata_actually_stripped: bool,
    ) -> dict[AudienceScope, str]:
        mapping: dict[AudienceScope, str] = {}
        sanitized_sha = hashlib.sha256(sanitized_bytes).hexdigest()
        for scope in _ALL_AUDIENCES:
            deriv_id = f"drv_{uuid.uuid4().hex[:12]}"
            deriv_key = (
                f"private/derivatives/{scope}/{evidence.case_id}/"
                f"{evidence.evidence_id}-{deriv_id}.{canonical_ext}"
            )
            self._storage.put_private(deriv_key, sanitized_bytes, evidence.verified_mime_type)
            copy = RedactedEvidenceCopy(
                derivative_id=deriv_id,
                evidence_id=evidence.evidence_id,
                case_id=evidence.case_id,
                role_scope=scope,
                storage_key=deriv_key,
                verified_mime_type=evidence.verified_mime_type,
                content_sha256=sanitized_sha,
                file_size_bytes=len(sanitized_bytes),
                metadata_stripped=metadata_actually_stripped,
                contains_exif=False if metadata_actually_stripped else True,
                contains_precise_gps=False,
                contains_personal_contacts=False,
                contains_internal_storage_key=False,
                captured_or_received_at=evidence.received_at.isoformat(),
            )
            self._repo.save_derivative(copy)
            mapping[scope] = deriv_id
        return mapping

    def upload_evidence(
        self,
        req: ProofPackageUploadRequest,
        raw_bytes: bytes,
        *,
        actor_id: str,
        authorized_case_ids: set[str],
        caller_role_scope: AudienceScope | None = None,
        action: str | None = None,
    ) -> StoredProofEvidence:
        if req.case_id not in authorized_case_ids:
            raise ProofAuthorizationError(
                f"Caller is not authorized to upload proof for case {req.case_id}."
            )
        if not actor_id or not actor_id.strip():
            raise ProofAuthorizationError("Authenticated actor_id is required.")
        if caller_role_scope is not None:
            if caller_role_scope == "public_safe":
                raise ProofAuthorizationError(
                    "public_safe scope is read-only and cannot upload evidence."
                )
            if req.source_role != caller_role_scope:
                raise ProofAuthorizationError(
                    f"source_role '{req.source_role}' does not match "
                    f"authenticated scope '{caller_role_scope}'."
                )

        with self._lock:
            package = self._repo.get_package(req.package_id)
            if package is None:
                raise ContractRejectionError("SCOPE_MISMATCH", f"Unknown package {req.package_id}.")
            self._validate_package_binding(package, req)

            effective_action = action or ("upload_finalize" if req.finalize else "upload_stage")
            raw_sha = hashlib.sha256(raw_bytes or b"").hexdigest()
            payload_fp = _compute_payload_fingerprint(raw_sha256=raw_sha, req=req)
            scoped_key: str | None = None
            if req.idempotency_key:
                scoped_key = _build_scoped_idempotency_key(
                    actor_id=actor_id.strip(),
                    case_id=req.case_id,
                    package_id=package.package_id,
                    package_version=package.version,
                    attempt_number=package.attempt_number,
                    action=effective_action,
                    raw_key=req.idempotency_key.strip(),
                )
                existing = self._repo.find_by_scoped_idempotency_key(scoped_key)
                if existing is not None:
                    if existing.payload_fingerprint != payload_fp:
                        raise ContractRejectionError(
                            "DIGEST_MISMATCH",
                            "Idempotency key reused with a different payload or metadata.",
                        )
                    return existing

            now = self._clock()
            ev_id = f"ev_{uuid.uuid4().hex[:12]}"

            purpose_val = (
                "DISPUTE_EVIDENCE"
                if req.source_role == "citizen_owner"
                else "RESOLUTION_EVIDENCE"
            )
            try:
                validated = validate_lifecycle_media_payload(
                    raw_bytes=raw_bytes,
                    raw_filename=req.filename,
                    declared_mime_type=req.declared_mime_type,
                    purpose=purpose_val,
                    grievance_id=_to_uuid_or_namespace(package.case_id),
                    scope_id=_to_uuid_or_namespace(package.package_id),
                    max_image_size_mb=self._max_image_size_mb,
                    max_image_dimension_px=self._max_image_dimension_px,
                    video_enabled=False,
                    max_video_size_mb=1,
                    allow_pdf=True,
                )
                if validated.media_kind == "image":
                    if not _verify_image_metadata_stripped(validated.sanitized_bytes):
                        raise EvidenceValidationError(
                            "Derivative verification failed: residual EXIF metadata detected."
                        )
            except EvidenceValidationError as exc:
                q_key = f"quarantine/{package.case_id}/{ev_id}.bin"
                self._storage.put_private(q_key, raw_bytes, "application/octet-stream")
                rec = StoredProofEvidence(
                    evidence_id=ev_id,
                    package_id=package.package_id,
                    package_version=package.version,
                    case_id=package.case_id,
                    incident_id=package.incident_id,
                    task_id=package.task_id,
                    attempt_number=package.attempt_number,
                    cycle_id=package.cycle_id,
                    actor_id=actor_id.strip(),
                    source_role=req.source_role,
                    original_filename="quarantined.bin",
                    verified_mime_type="application/octet-stream",
                    file_size_bytes=len(raw_bytes),
                    original_content_sha256=raw_sha,
                    storage_key=q_key,
                    upload_state="QUARANTINED",
                    quarantine_reason=str(exc)[:300],
                    received_at=now,
                    claimed_capture_at=req.claimed_capture_at,
                    location_source=req.location_source,
                    location_accuracy_m=req.location_accuracy_m,
                    exif_stripped=False,
                    metadata_sanitized=False,
                    legal_hold=package.legal_hold,
                    scoped_idempotency_key=scoped_key,
                    payload_fingerprint=payload_fp,
                )
                self._repo.save_evidence(rec)
                return rec

            # Preserve raw original bytes privately & immutably.
            prefix = "private/originals" if req.finalize else "staged/originals"
            orig_key = (
                f"{prefix}/{package.case_id}/att-{package.attempt_number}/"
                f"{ev_id}.{validated.canonical_extension}"
            )
            self._storage.put_private(orig_key, raw_bytes, validated.verified_mime_type)

            flagged_reuse, reuse_reason = self._check_reuse(
                digests=[raw_sha, validated.sha256],
                package=package,
            )
            upload_state = "FINALIZED" if req.finalize else "STAGED"
            rec = StoredProofEvidence(
                evidence_id=ev_id,
                package_id=package.package_id,
                package_version=package.version,
                case_id=package.case_id,
                incident_id=package.incident_id,
                task_id=package.task_id,
                attempt_number=package.attempt_number,
                cycle_id=package.cycle_id,
                actor_id=actor_id.strip(),
                source_role=req.source_role,
                original_filename=validated.original_filename,
                verified_mime_type=validated.verified_mime_type,
                file_size_bytes=len(raw_bytes),
                original_content_sha256=raw_sha,
                sanitized_content_sha256=validated.sha256,
                storage_key=orig_key,
                upload_state=upload_state,
                received_at=now,
                claimed_capture_at=req.claimed_capture_at,
                location_source=req.location_source,
                location_accuracy_m=req.location_accuracy_m,
                image_width=validated.image_width,
                image_height=validated.image_height,
                exif_stripped=validated.exif_stripped,
                metadata_sanitized=validated.metadata_sanitized,
                flagged_reuse=flagged_reuse,
                reuse_reason=reuse_reason,
                legal_hold=package.legal_hold,
                scoped_idempotency_key=scoped_key,
                payload_fingerprint=payload_fp,
            )
            if upload_state == "FINALIZED":
                deriv_map = self._store_redacted_derivatives(
                    rec,
                    sanitized_bytes=validated.sanitized_bytes,
                    canonical_ext=validated.canonical_extension,
                    metadata_actually_stripped=validated.metadata_sanitized,
                )
                rec = rec.model_copy(update={"redacted_derivatives": deriv_map})
            self._repo.save_evidence(rec)
            return rec

    def ingest_correlated_attachment(
        self,
        req: ProofPackageUploadRequest,
        raw_bytes: bytes,
        *,
        actor_id: str,
        authorized_case_ids: set[str],
    ) -> EmailAttachmentIngestionResult:
        """Port consumed by A07 email reply processor (keyed by scope + content hash)."""
        raw_sha = hashlib.sha256(raw_bytes or b"").hexdigest()
        idem = (
            req.idempotency_key
            or f"email-att:{req.case_id}:{req.package_id}:{req.attempt_number}:"
            f"{req.filename}:{raw_sha[:16]}"
        )
        package = self._repo.get_package(req.package_id)
        if package is not None:
            scoped_key = _build_scoped_idempotency_key(
                actor_id=actor_id.strip(),
                case_id=req.case_id,
                package_id=package.package_id,
                package_version=package.version,
                attempt_number=package.attempt_number,
                action="ingest_email_attachment",
                raw_key=idem.strip(),
            )
            existing = self._repo.find_by_scoped_idempotency_key(scoped_key)
            if existing is not None:
                req_copy = req.model_copy(
                    update={"idempotency_key": idem, "source_role": "contractor_email"}
                )
                expected_fp = _compute_payload_fingerprint(raw_sha256=raw_sha, req=req_copy)
                if existing.payload_fingerprint != expected_fp:
                    return EmailAttachmentIngestionResult(
                        outcome="failed",
                        quarantine_reason=(
                            "Idempotency key reused with mismatched attachment bytes."
                        ),
                        idempotency_key=idem,
                    )
                return EmailAttachmentIngestionResult(
                    outcome="duplicate_ignored",
                    evidence_id=existing.evidence_id,
                    flagged_reuse=existing.flagged_reuse,
                    reuse_reason=existing.reuse_reason,
                    idempotency_key=idem,
                )
        try:
            stored = self.upload_evidence(
                req.model_copy(update={"idempotency_key": idem, "source_role": "contractor_email"}),
                raw_bytes,
                actor_id=actor_id,
                authorized_case_ids=authorized_case_ids,
                action="ingest_email_attachment",
            )
        except (ContractRejectionError, ProofAuthorizationError) as exc:
            return EmailAttachmentIngestionResult(
                outcome="failed",
                quarantine_reason=str(exc),
                idempotency_key=idem,
            )
        if stored.upload_state == "QUARANTINED":
            return EmailAttachmentIngestionResult(
                outcome="quarantined",
                evidence_id=stored.evidence_id,
                quarantine_reason=stored.quarantine_reason,
                idempotency_key=idem,
            )
        return EmailAttachmentIngestionResult(
            outcome="accepted",
            evidence_id=stored.evidence_id,
            flagged_reuse=stored.flagged_reuse,
            reuse_reason=stored.reuse_reason,
            idempotency_key=idem,
        )

    def refresh_signed_link(
        self,
        evidence_id: str,
        *,
        role_scope: AudienceScope,
        authorized_case_ids: set[str] | None,
    ) -> SignedProofLink:
        """Issue signed URL strictly for the authorized derivative key (never raw original)."""
        rec = self._repo.get_evidence(evidence_id)
        if rec is None:
            raise ProofAuthorizationError("Unauthorized or unknown proof evidence reference.")
        if role_scope != "public_safe" and (
            authorized_case_ids is None or rec.case_id not in authorized_case_ids
        ):
            raise ProofAuthorizationError("Unauthorized or unknown proof evidence reference.")
        if rec.upload_state != "FINALIZED":
            raise ProofAuthorizationError(
                f"Only finalized evidence may receive signed links (state={rec.upload_state})."
            )
        deriv_id = rec.redacted_derivatives.get(role_scope)
        copy = self._repo.get_derivative(deriv_id) if deriv_id else None
        if copy is None:
            raise ProofAuthorizationError("No sanitized derivative exists for requested scope.")
        if role_scope == "public_safe" and copy.storage_key == rec.storage_key:
            raise ProofAuthorizationError("Refusing to sign raw original for public_safe scope.")

        package = self._repo.get_package(rec.package_id)
        now = self._clock()
        return SignedProofLink(
            evidence_id=rec.evidence_id,
            derivative_id=copy.derivative_id,
            role_scope=role_scope,
            signed_url=self._storage.issue_signed_url(
                copy.storage_key, ttl_seconds=self._signed_url_ttl_seconds
            ),
            expires_at=now + timedelta(seconds=self._signed_url_ttl_seconds),
            consultation_due_at=package.consultation_due_at if package else None,
        )

    def get_redacted_copy(
        self,
        evidence_id: str,
        *,
        role_scope: AudienceScope,
        authorized_case_ids: set[str] | None = None,
    ) -> RedactedEvidenceCopy:
        rec = self._repo.get_evidence(evidence_id)
        if rec is None:
            raise ProofAuthorizationError("Unknown evidence ID.")
        if role_scope != "public_safe" and (
            authorized_case_ids is None or rec.case_id not in authorized_case_ids
        ):
            raise ProofAuthorizationError("Unauthorized access to scoped proof derivative.")
        deriv_id = rec.redacted_derivatives.get(role_scope)
        copy = self._repo.get_derivative(deriv_id) if deriv_id else None
        if copy is None:
            raise ProofAuthorizationError("No redacted derivative available for requested scope.")
        return copy

    def read_derivative_bytes(
        self,
        derivative_id: str,
        *,
        authorized_case_ids: set[str] | None = None,
    ) -> bytes:
        copy = self._repo.get_derivative(derivative_id)
        if copy is None:
            raise ProofAuthorizationError("Unknown derivative ID.")
        if copy.role_scope != "public_safe" and (
            authorized_case_ids is None or copy.case_id not in authorized_case_ids
        ):
            raise ProofAuthorizationError("Unauthorized access to derivative bytes.")
        return self._storage.get_private(copy.storage_key)

    def cleanup_staged_uploads(self, *, older_than_seconds: int = 3600) -> list[str]:
        """Remove stale STAGED uploads only; NEVER touch FINALIZED or legal_hold records."""
        cutoff = self._clock() - timedelta(seconds=older_than_seconds)
        removed: list[str] = []
        with self._lock:
            for rec in list(self._repo.list_all_evidence()):
                if rec.upload_state != "STAGED" or rec.legal_hold:
                    continue
                package = self._repo.get_package(rec.package_id)
                if package and package.legal_hold:
                    continue
                if rec.received_at <= cutoff:
                    self._storage.delete_staged(rec.storage_key)
                    self._repo.delete_staged_evidence(rec.evidence_id)
                    removed.append(rec.evidence_id)
        return removed

    def list_package_evidence(self, package_id: str) -> list[StoredProofEvidence]:
        return self._repo.list_package_evidence(package_id)

    def get_package(self, package_id: str) -> ProofPackageRecord | None:
        return self._repo.get_package(package_id)

    def list_packages_for_case(self, case_id: str) -> list[ProofPackageRecord]:
        return self._repo.list_packages_for_case(case_id)

    def export_c3_packet(
        self,
        package_id: str,
        *,
        role_scope: AudienceScope = "officer",
    ) -> C3ProofAssessmentPacket:
        package = self._repo.get_package(package_id)
        if package is None:
            raise ContractRejectionError("SCOPE_MISMATCH", f"Unknown package {package_id}.")
        items = self.list_package_evidence(package_id)
        finalized = [i for i in items if i.upload_state == "FINALIZED"]
        has_reuse = any(i.flagged_reuse for i in finalized)
        if not package.requires_photo and not finalized:
            verdict = "insufficient"
            next_check = "Operational continuity log or inspection required (photo not mandatory)."
        elif not finalized:
            verdict = "insufficient"
            next_check = "Upload valid post-repair evidence bound to this case and attempt."
        elif has_reuse:
            verdict = "contradictory"
            next_check = "Human review required for flagged content fingerprint reuse."
        else:
            verdict = "human_inspection_required"
            next_check = "Run B03 rubric assessment before citizen consultation."
        return build_c3_packet_from_package(
            package,
            items,
            role_scope=role_scope,
            verdict=verdict,
            limitations=(
                ["No photographic proof submitted at intake; intake remains valid."]
                if not finalized
                else []
            ),
            contradictions=(
                ["Flagged reuse across unrelated evidence records."] if has_reuse else []
            ),
            required_next_check=next_check,
            authorized_for_consultation=False,
        )
