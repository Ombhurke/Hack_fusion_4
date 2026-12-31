"""B02 PostgreSQL repository adapter implementing ProofRepositoryPort.

Operates inside a caller-managed RLS/service `psycopg.Connection` transaction
(never calls `commit()` directly). Targets `docs/v4/B02/draft_migration.sql`.
"""

from __future__ import annotations

from typing import Any

import psycopg

from app.features.v4_proof.schemas import (
    AudienceScope,
    ProofPackageRecord,
    RedactedEvidenceCopy,
    StoredProofEvidence,
)


class PostgresProofRepository:
    """Durable psycopg repository for proof packages, evidence, and sanitized derivatives."""

    def __init__(self, conn: psycopg.Connection[Any]) -> None:
        self._conn = conn

    def save_package(self, package: ProofPackageRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO app.v4_proof_packages (
                package_id, version, case_id, incident_id, task_id,
                attempt_number, cycle_id, approved_shared_repair,
                requires_photo, no_photo_intake_note, consultation_due_at,
                legal_hold, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (package_id) DO NOTHING
            """,
            (
                package.package_id,
                package.version,
                package.case_id,
                package.incident_id,
                package.task_id,
                package.attempt_number,
                package.cycle_id,
                package.approved_shared_repair,
                package.requires_photo,
                package.no_photo_intake_note,
                package.consultation_due_at,
                package.legal_hold,
                package.created_at,
            ),
        )

    def get_package(self, package_id: str) -> ProofPackageRecord | None:
        row = self._conn.execute(
            """
            SELECT package_id, version, case_id::text, incident_id, task_id,
                   attempt_number, cycle_id, approved_shared_repair,
                   requires_photo, no_photo_intake_note, consultation_due_at,
                   legal_hold, created_at
            FROM app.v4_proof_packages
            WHERE package_id = %s
            """,
            (package_id,),
        ).fetchone()
        if row is None:
            return None
        return ProofPackageRecord(
            package_id=row[0],
            version=int(row[1]),
            case_id=row[2],
            incident_id=row[3],
            task_id=row[4],
            attempt_number=int(row[5]),
            cycle_id=row[6],
            approved_shared_repair=bool(row[7]),
            requires_photo=bool(row[8]),
            no_photo_intake_note=row[9],
            consultation_due_at=row[10],
            legal_hold=bool(row[11]),
            created_at=row[12],
        )

    def _hydrate_derivatives(self, evidence_id: str) -> dict[AudienceScope, str]:
        rows = self._conn.execute(
            """
            SELECT role_scope, derivative_id
            FROM app.v4_proof_derivatives
            WHERE evidence_id = %s
            """,
            (evidence_id,),
        ).fetchall()
        return {str(r[0]): str(r[1]) for r in rows}  # type: ignore[misc]

    def _row_to_evidence(self, row: tuple[Any, ...]) -> StoredProofEvidence:
        ev_id = str(row[0])
        return StoredProofEvidence(
            evidence_id=ev_id,
            package_id=row[1],
            package_version=int(row[2]),
            case_id=row[3],
            incident_id=row[4],
            task_id=row[5],
            attempt_number=int(row[6]),
            cycle_id=row[7],
            actor_id=row[8],
            source_role=row[9],
            original_filename=row[10],
            verified_mime_type=row[11],
            file_size_bytes=int(row[12]),
            original_content_sha256=row[13],
            sanitized_content_sha256=row[14],
            storage_key=row[15],
            upload_state=row[16],
            quarantine_reason=row[17],
            received_at=row[18],
            claimed_capture_at=row[19],
            location_source=row[20],
            location_accuracy_m=row[21],
            image_width=row[22],
            image_height=row[23],
            exif_stripped=bool(row[24]),
            metadata_sanitized=bool(row[25]),
            flagged_reuse=bool(row[26]),
            reuse_reason=row[27],
            legal_hold=bool(row[28]),
            scoped_idempotency_key=row[29],
            payload_fingerprint=row[30],
            redacted_derivatives=self._hydrate_derivatives(ev_id),
        )

    _EVIDENCE_COLS = """
        evidence_id, package_id, package_version, case_id::text, incident_id,
        task_id, attempt_number, cycle_id, actor_id::text, source_role,
        original_filename, verified_mime_type, file_size_bytes,
        original_content_sha256, sanitized_content_sha256, storage_key,
        upload_state, quarantine_reason, received_at, claimed_capture_at,
        location_source, location_accuracy_m, image_width, image_height,
        exif_stripped, metadata_sanitized, flagged_reuse, reuse_reason,
        legal_hold, scoped_idempotency_key, payload_fingerprint
    """

    def save_evidence(self, evidence: StoredProofEvidence) -> None:
        self._conn.execute(
            """
            INSERT INTO app.v4_proof_evidence (
                evidence_id, package_id, package_version, case_id, incident_id,
                task_id, attempt_number, cycle_id, actor_id, source_role,
                original_filename, verified_mime_type, file_size_bytes,
                original_content_sha256, sanitized_content_sha256, storage_key,
                upload_state, quarantine_reason, received_at, claimed_capture_at,
                location_source, location_accuracy_m, image_width, image_height,
                exif_stripped, metadata_sanitized, flagged_reuse, reuse_reason,
                legal_hold, scoped_idempotency_key, payload_fingerprint
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s
            )
            ON CONFLICT (evidence_id) DO NOTHING
            """,
            (
                evidence.evidence_id,
                evidence.package_id,
                evidence.package_version,
                evidence.case_id,
                evidence.incident_id,
                evidence.task_id,
                evidence.attempt_number,
                evidence.cycle_id,
                evidence.actor_id,
                evidence.source_role,
                evidence.original_filename,
                evidence.verified_mime_type,
                evidence.file_size_bytes,
                evidence.original_content_sha256,
                evidence.sanitized_content_sha256,
                evidence.storage_key,
                evidence.upload_state,
                evidence.quarantine_reason,
                evidence.received_at,
                evidence.claimed_capture_at,
                evidence.location_source,
                evidence.location_accuracy_m,
                evidence.image_width,
                evidence.image_height,
                evidence.exif_stripped,
                evidence.metadata_sanitized,
                evidence.flagged_reuse,
                evidence.reuse_reason,
                evidence.legal_hold,
                evidence.scoped_idempotency_key,
                evidence.payload_fingerprint,
            ),
        )

    def get_evidence(self, evidence_id: str) -> StoredProofEvidence | None:
        row = self._conn.execute(
            f"SELECT {self._EVIDENCE_COLS} FROM app.v4_proof_evidence WHERE evidence_id = %s",
            (evidence_id,),
        ).fetchone()
        return self._row_to_evidence(row) if row else None

    def find_by_scoped_idempotency_key(self, scoped_key: str) -> StoredProofEvidence | None:
        row = self._conn.execute(
            f"SELECT {self._EVIDENCE_COLS} FROM app.v4_proof_evidence "
            "WHERE scoped_idempotency_key = %s",
            (scoped_key,),
        ).fetchone()
        return self._row_to_evidence(row) if row else None

    def list_finalized_by_sha256(self, sha256_hex: str) -> list[StoredProofEvidence]:
        rows = self._conn.execute(
            f"SELECT {self._EVIDENCE_COLS} FROM app.v4_proof_evidence "
            "WHERE upload_state = 'FINALIZED' "
            "AND (original_content_sha256 = %s OR sanitized_content_sha256 = %s)",
            (sha256_hex, sha256_hex),
        ).fetchall()
        return [self._row_to_evidence(r) for r in rows]

    def list_package_evidence(self, package_id: str) -> list[StoredProofEvidence]:
        rows = self._conn.execute(
            f"SELECT {self._EVIDENCE_COLS} FROM app.v4_proof_evidence "
            "WHERE package_id = %s ORDER BY received_at ASC",
            (package_id,),
        ).fetchall()
        return [self._row_to_evidence(r) for r in rows]

    def list_packages_for_case(self, case_id: str) -> list[ProofPackageRecord]:
        rows = self._conn.execute(
            """
            SELECT package_id, version, case_id::text, incident_id, task_id,
                   attempt_number, cycle_id, approved_shared_repair,
                   requires_photo, no_photo_intake_note, consultation_due_at,
                   legal_hold, created_at
            FROM app.v4_proof_packages
            WHERE case_id = %s
            ORDER BY version DESC, created_at DESC
            """,
            (case_id,),
        ).fetchall()
        return [
            ProofPackageRecord(
                package_id=row[0],
                version=int(row[1]),
                case_id=row[2],
                incident_id=row[3],
                task_id=row[4],
                attempt_number=int(row[5]),
                cycle_id=row[6],
                approved_shared_repair=bool(row[7]),
                requires_photo=bool(row[8]),
                no_photo_intake_note=row[9],
                consultation_due_at=row[10],
                legal_hold=bool(row[11]),
                created_at=row[12],
            )
            for row in rows
        ]

    def list_all_evidence(self) -> list[StoredProofEvidence]:
        rows = self._conn.execute(
            f"SELECT {self._EVIDENCE_COLS} FROM app.v4_proof_evidence "
            "WHERE upload_state = 'STAGED' ORDER BY received_at ASC"
        ).fetchall()
        return [self._row_to_evidence(r) for r in rows]

    def delete_staged_evidence(self, evidence_id: str) -> None:
        self._conn.execute(
            "DELETE FROM app.v4_proof_evidence "
            "WHERE evidence_id = %s AND upload_state = 'STAGED' AND legal_hold = false",
            (evidence_id,),
        )

    def save_derivative(self, copy: RedactedEvidenceCopy) -> None:
        self._conn.execute(
            """
            INSERT INTO app.v4_proof_derivatives (
                derivative_id, evidence_id, case_id, role_scope, storage_key,
                verified_mime_type, content_sha256, file_size_bytes,
                metadata_stripped, contains_exif, contains_precise_gps,
                contains_personal_contacts, contains_internal_storage_key,
                captured_or_received_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (evidence_id, role_scope) DO NOTHING
            """,
            (
                copy.derivative_id,
                copy.evidence_id,
                copy.case_id,
                copy.role_scope,
                copy.storage_key,
                copy.verified_mime_type,
                copy.content_sha256,
                copy.file_size_bytes,
                copy.metadata_stripped,
                copy.contains_exif,
                copy.contains_precise_gps,
                copy.contains_personal_contacts,
                copy.contains_internal_storage_key,
                copy.captured_or_received_at,
            ),
        )

    def get_derivative(self, derivative_id: str) -> RedactedEvidenceCopy | None:
        row = self._conn.execute(
            """
            SELECT derivative_id, evidence_id, case_id::text, role_scope, storage_key,
                   verified_mime_type, content_sha256, file_size_bytes,
                   metadata_stripped, contains_exif, contains_precise_gps,
                   contains_personal_contacts, contains_internal_storage_key,
                   captured_or_received_at
            FROM app.v4_proof_derivatives
            WHERE derivative_id = %s
            """,
            (derivative_id,),
        ).fetchone()
        if row is None:
            return None
        return RedactedEvidenceCopy(
            derivative_id=row[0],
            evidence_id=row[1],
            case_id=row[2],
            role_scope=row[3],
            storage_key=row[4],
            verified_mime_type=row[5],
            content_sha256=row[6],
            file_size_bytes=int(row[7]),
            metadata_stripped=bool(row[8]),
            contains_exif=bool(row[9]),
            contains_precise_gps=bool(row[10]),
            contains_personal_contacts=bool(row[11]),
            contains_internal_storage_key=bool(row[12]),
            captured_or_received_at=row[13].isoformat()
            if hasattr(row[13], "isoformat")
            else str(row[13]),
        )
