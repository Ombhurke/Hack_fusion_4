"""B02 Private Proof Intake service extending lifecycle validation & redaction rules.

Reuses `app.services.evidence_validation.detect_mime_by_signature` and
`sanitize_display_filename` for magic-byte/filename safety without duplicating
storage infrastructure. Provides an in-memory adapter strictly for isolated tests.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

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
    detect_mime_by_signature,
    sanitize_display_filename,
)
from contracts.v4 import C3ProofAssessmentPacket, ContractRejectionError

_ALLOWED_PROOF_EXTS = {"jpg", "jpeg", "png", "webp", "pdf"}
_ALLOWED_PROOF_MIMES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}
_DEFAULT_MAX_BYTES = 10 * 1024 * 1024
_DEFAULT_SIGNED_TTL_SECONDS = 900


class PrivateProofStoragePort(Protocol):
    """Storage abstraction keeping originals private and immutable."""

    def put_private(self, key: str, content: bytes, mime_type: str) -> None: ...
    def exists(self, key: str) -> bool: ...
    def delete_staged(self, key: str) -> bool: ...
    def issue_signed_url(self, key: str, *, ttl_seconds: int) -> str: ...


class InMemoryPrivateProofStorage:
    """Isolated test-only storage adapter (never registered as production fallback)."""

    def __init__(self) -> None:
        self._objects: dict[str, tuple[bytes, str]] = {}
        self.deleted_keys: list[str] = []

    def put_private(self, key: str, content: bytes, mime_type: str) -> None:
        if key in self._objects:
            raise ValueError(f"Immutable storage key already exists: {key}")
        self._objects[key] = (bytes(content), mime_type)

    def exists(self, key: str) -> bool:
        return key in self._objects

    def delete_staged(self, key: str) -> bool:
        if key in self._objects:
            del self._objects[key]
            self.deleted_keys.append(key)
            return True
        return False

    def issue_signed_url(self, key: str, *, ttl_seconds: int) -> str:
        sig = secrets.token_urlsafe(12)
        return f"https://private-proof.local.invalid/signed/{sig}?ttl={ttl_seconds}"


class ProofAuthorizationError(PermissionError):
    """Raised when a caller attempts unauthorized proof upload or retrieval."""


class PrivateProofIntakeService:
    """Manages private immutable proof packages, reuse checks, redaction, and cleanup."""

    def __init__(
        self,
        storage: PrivateProofStoragePort,
        *,
        clock: Callable[[], datetime] | None = None,
        max_file_bytes: int = _DEFAULT_MAX_BYTES,
        signed_url_ttl_seconds: int = _DEFAULT_SIGNED_TTL_SECONDS,
    ) -> None:
        self._storage = storage
        self._clock = clock or (lambda: datetime.now(UTC))
        self._max_file_bytes = max(1024, max_file_bytes)
        self._signed_url_ttl_seconds = max(60, signed_url_ttl_seconds)
        self._packages: dict[str, ProofPackageRecord] = {}
        self._evidence: dict[str, StoredProofEvidence] = {}
        self._derivatives: dict[str, RedactedEvidenceCopy] = {}
        self._by_idempotency: dict[str, str] = {}
        self._by_sha256: dict[str, list[str]] = {}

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
        if package_id in self._packages:
            return self._packages[package_id]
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
        self._packages[package_id] = rec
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
        sha256: str,
        package: ProofPackageRecord,
    ) -> tuple[bool, str | None]:
        prior_ids = self._by_sha256.get(sha256, [])
        for prior_id in prior_ids:
            prior = self._evidence.get(prior_id)
            if prior is None or prior.upload_state != "FINALIZED":
                continue
            if prior.case_id == package.case_id and prior.attempt_number == package.attempt_number:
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

    def _build_redacted_derivatives(
        self,
        evidence: StoredProofEvidence,
    ) -> dict[AudienceScope, str]:
        mapping: dict[AudienceScope, str] = {}
        for scope in ("citizen_owner", "officer", "supervisor", "public_safe"):
            deriv_id = f"drv_{uuid.uuid4().hex[:12]}"
            self._derivatives[deriv_id] = RedactedEvidenceCopy(
                derivative_id=deriv_id,
                evidence_id=evidence.evidence_id,
                role_scope=scope,
                verified_mime_type=evidence.verified_mime_type,
                content_sha256=evidence.content_sha256,
                metadata_stripped=True,
                contains_exif=False,
                contains_precise_gps=(scope == "officer"),
                contains_personal_contacts=False,
                contains_internal_storage_key=False,
                captured_or_received_at=evidence.received_at.isoformat(),
            )
            mapping[scope] = deriv_id
        return mapping

    def upload_evidence(
        self,
        req: ProofPackageUploadRequest,
        raw_bytes: bytes,
        *,
        authorized_case_ids: set[str],
    ) -> StoredProofEvidence:
        if req.case_id not in authorized_case_ids:
            raise ProofAuthorizationError(
                f"Caller is not authorized to upload proof for case {req.case_id}."
            )
        package = self._packages.get(req.package_id)
        if package is None:
            raise ContractRejectionError("SCOPE_MISMATCH", f"Unknown package {req.package_id}.")
        self._validate_package_binding(package, req)

        # Idempotent replay (e.g., interrupted retry or duplicate email attachment).
        if req.idempotency_key and req.idempotency_key in self._by_idempotency:
            return self._evidence[self._by_idempotency[req.idempotency_key]]

        now = self._clock()
        ev_id = f"ev_{uuid.uuid4().hex[:12]}"
        sha = hashlib.sha256(raw_bytes or b"").hexdigest()

        quarantine_reason: str | None = None
        safe_name = "quarantined.bin"
        verified_mime = "application/octet-stream"

        if len(raw_bytes) > self._max_file_bytes:
            quarantine_reason = f"File exceeds max allowed size ({self._max_file_bytes} bytes)."
        else:
            try:
                safe_name, _ext = sanitize_display_filename(
                    req.filename,
                    allowed_extensions=_ALLOWED_PROOF_EXTS,
                )
                verified_mime = detect_mime_by_signature(raw_bytes)
                if verified_mime not in _ALLOWED_PROOF_MIMES:
                    quarantine_reason = f"Unsupported verified MIME type: {verified_mime}."
                elif req.declared_mime_type.lower().strip() != verified_mime:
                    quarantine_reason = (
                        f"Declared MIME {req.declared_mime_type!r} does not match "
                        f"binary signature {verified_mime!r}."
                    )
            except EvidenceValidationError as exc:
                quarantine_reason = str(exc)

        if quarantine_reason is not None:
            storage_key = f"quarantine/{package.case_id}/{ev_id}"
            self._storage.put_private(storage_key, raw_bytes, "application/octet-stream")
            rec = StoredProofEvidence(
                evidence_id=ev_id,
                package_id=package.package_id,
                case_id=package.case_id,
                incident_id=package.incident_id,
                task_id=package.task_id,
                attempt_number=package.attempt_number,
                cycle_id=package.cycle_id,
                source_role=req.source_role,
                original_filename=safe_name,
                verified_mime_type=verified_mime,
                file_size_bytes=len(raw_bytes),
                content_sha256=sha,
                storage_key=storage_key,
                upload_state="QUARANTINED",
                quarantine_reason=quarantine_reason,
                received_at=now,
                claimed_capture_at=req.claimed_capture_at,
                location_source=req.location_source,
                location_accuracy_m=req.location_accuracy_m,
                exif_stripped=False,
                metadata_sanitized=False,
                legal_hold=package.legal_hold,
                idempotency_key=req.idempotency_key,
            )
            self._evidence[ev_id] = rec
            if req.idempotency_key:
                self._by_idempotency[req.idempotency_key] = ev_id
            return rec

        flagged_reuse, reuse_reason = self._check_reuse(sha256=sha, package=package)
        upload_state = "FINALIZED" if req.finalize else "STAGED"
        prefix = "private" if req.finalize else "staged"
        storage_key = f"{prefix}/{package.case_id}/att-{package.attempt_number}/{ev_id}"
        self._storage.put_private(storage_key, raw_bytes, verified_mime)

        rec = StoredProofEvidence(
            evidence_id=ev_id,
            package_id=package.package_id,
            case_id=package.case_id,
            incident_id=package.incident_id,
            task_id=package.task_id,
            attempt_number=package.attempt_number,
            cycle_id=package.cycle_id,
            source_role=req.source_role,
            original_filename=safe_name,
            verified_mime_type=verified_mime,
            file_size_bytes=len(raw_bytes),
            content_sha256=sha,
            storage_key=storage_key,
            upload_state=upload_state,
            received_at=now,
            claimed_capture_at=req.claimed_capture_at,
            location_source=req.location_source,
            location_accuracy_m=req.location_accuracy_m,
            exif_stripped=(verified_mime.startswith("image/")),
            metadata_sanitized=True,
            flagged_reuse=flagged_reuse,
            reuse_reason=reuse_reason,
            legal_hold=package.legal_hold,
            idempotency_key=req.idempotency_key,
        )
        if upload_state == "FINALIZED":
            rec = rec.model_copy(
                update={"redacted_derivatives": self._build_redacted_derivatives(rec)}
            )
            self._by_sha256.setdefault(sha, []).append(ev_id)
        self._evidence[ev_id] = rec
        if req.idempotency_key:
            self._by_idempotency[req.idempotency_key] = ev_id
        return rec

    def ingest_correlated_attachment(
        self,
        req: ProofPackageUploadRequest,
        raw_bytes: bytes,
        *,
        authorized_case_ids: set[str],
    ) -> EmailAttachmentIngestionResult:
        """Port consumed by A07 email reply processor (returns explicit outcome)."""
        idem = req.idempotency_key or f"email-att:{req.package_id}:{req.filename}:{len(raw_bytes)}"
        if idem in self._by_idempotency:
            existing = self._evidence[self._by_idempotency[idem]]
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
                authorized_case_ids=authorized_case_ids,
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
        authorized_case_ids: set[str],
    ) -> SignedProofLink:
        rec = self._evidence.get(evidence_id)
        if rec is None or rec.case_id not in authorized_case_ids:
            raise ProofAuthorizationError("Unauthorized or unknown proof evidence reference.")
        if rec.upload_state != "FINALIZED":
            raise ProofAuthorizationError(
                f"Only finalized evidence may receive signed links (state={rec.upload_state})."
            )
        package = self._packages[rec.package_id]
        now = self._clock()
        # Refreshing the signed URL strictly preserves package.consultation_due_at unchanged.
        return SignedProofLink(
            evidence_id=rec.evidence_id,
            role_scope=role_scope,
            signed_url=self._storage.issue_signed_url(
                rec.storage_key, ttl_seconds=self._signed_url_ttl_seconds
            ),
            expires_at=now + timedelta(seconds=self._signed_url_ttl_seconds),
            consultation_due_at=package.consultation_due_at,
        )

    def get_redacted_copy(
        self,
        evidence_id: str,
        *,
        role_scope: AudienceScope,
        authorized_case_ids: set[str] | None = None,
    ) -> RedactedEvidenceCopy:
        rec = self._evidence.get(evidence_id)
        if rec is None:
            raise ProofAuthorizationError("Unknown evidence ID.")
        if role_scope != "public_safe" and (
            authorized_case_ids is None or rec.case_id not in authorized_case_ids
        ):
            raise ProofAuthorizationError("Unauthorized access to scoped proof derivative.")
        deriv_id = rec.redacted_derivatives.get(role_scope)
        if deriv_id is None or deriv_id not in self._derivatives:
            raise ProofAuthorizationError("No redacted derivative available for requested scope.")
        return self._derivatives[deriv_id]

    def cleanup_staged_uploads(self, *, older_than_seconds: int = 3600) -> list[str]:
        """Remove stale STAGED uploads only; NEVER touch FINALIZED or legal_hold records."""
        cutoff = self._clock() - timedelta(seconds=older_than_seconds)
        removed: list[str] = []
        for ev_id, rec in list(self._evidence.items()):
            if rec.upload_state != "STAGED" or rec.legal_hold:
                continue
            package = self._packages.get(rec.package_id)
            if package and package.legal_hold:
                continue
            if rec.received_at <= cutoff:
                self._storage.delete_staged(rec.storage_key)
                del self._evidence[ev_id]
                removed.append(ev_id)
        return removed

    def list_package_evidence(self, package_id: str) -> list[StoredProofEvidence]:
        return [e for e in self._evidence.values() if e.package_id == package_id]

    def export_c3_packet(
        self,
        package_id: str,
        *,
        role_scope: AudienceScope = "officer",
    ) -> C3ProofAssessmentPacket:
        package = self._packages[package_id]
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
