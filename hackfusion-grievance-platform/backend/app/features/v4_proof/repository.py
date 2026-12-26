"""B02 durable repository port (for Developer A Postgres/RLS adapter)."""

from __future__ import annotations

from typing import Protocol

from app.features.v4_proof.schemas import (
    ProofPackageRecord,
    RedactedEvidenceCopy,
    StoredProofEvidence,
)


class ProofRepositoryPort(Protocol):
    """Durable persistence port; live runtime must inject a Postgres/RLS implementation."""

    def save_package(self, package: ProofPackageRecord) -> None: ...
    def get_package(self, package_id: str) -> ProofPackageRecord | None: ...
    def save_evidence(self, evidence: StoredProofEvidence) -> None: ...
    def get_evidence(self, evidence_id: str) -> StoredProofEvidence | None: ...
    def find_by_scoped_idempotency_key(self, scoped_key: str) -> StoredProofEvidence | None: ...
    def list_finalized_by_sha256(self, sha256_hex: str) -> list[StoredProofEvidence]: ...
    def list_package_evidence(self, package_id: str) -> list[StoredProofEvidence]: ...
    def list_packages_for_case(self, case_id: str) -> list[ProofPackageRecord]: ...
    def list_all_evidence(self) -> list[StoredProofEvidence]: ...
    def delete_staged_evidence(self, evidence_id: str) -> None: ...
    def save_derivative(self, copy: RedactedEvidenceCopy) -> None: ...
    def get_derivative(self, derivative_id: str) -> RedactedEvidenceCopy | None: ...


class InMemoryProofRepository:
    """Isolated test-only repository adapter (never used as live production fallback)."""

    def __init__(self) -> None:
        self._packages: dict[str, ProofPackageRecord] = {}
        self._evidence: dict[str, StoredProofEvidence] = {}
        self._by_scoped_key: dict[str, str] = {}
        self._by_sha256: dict[str, list[str]] = {}
        self._derivatives: dict[str, RedactedEvidenceCopy] = {}

    def save_package(self, package: ProofPackageRecord) -> None:
        self._packages[package.package_id] = package

    def get_package(self, package_id: str) -> ProofPackageRecord | None:
        return self._packages.get(package_id)

    def save_evidence(self, evidence: StoredProofEvidence) -> None:
        self._evidence[evidence.evidence_id] = evidence
        if evidence.scoped_idempotency_key:
            self._by_scoped_key[evidence.scoped_idempotency_key] = evidence.evidence_id
        if evidence.upload_state == "FINALIZED":
            for digest in {evidence.original_content_sha256, evidence.sanitized_content_sha256}:
                if digest:
                    bucket = self._by_sha256.setdefault(digest, [])
                    if evidence.evidence_id not in bucket:
                        bucket.append(evidence.evidence_id)

    def get_evidence(self, evidence_id: str) -> StoredProofEvidence | None:
        return self._evidence.get(evidence_id)

    def find_by_scoped_idempotency_key(self, scoped_key: str) -> StoredProofEvidence | None:
        ev_id = self._by_scoped_key.get(scoped_key)
        return self._evidence.get(ev_id) if ev_id else None

    def list_finalized_by_sha256(self, sha256_hex: str) -> list[StoredProofEvidence]:
        return [
            self._evidence[eid]
            for eid in self._by_sha256.get(sha256_hex, [])
            if eid in self._evidence and self._evidence[eid].upload_state == "FINALIZED"
        ]

    def list_package_evidence(self, package_id: str) -> list[StoredProofEvidence]:
        return [e for e in self._evidence.values() if e.package_id == package_id]

    def list_packages_for_case(self, case_id: str) -> list[ProofPackageRecord]:
        return [p for p in self._packages.values() if p.case_id == case_id]

    def list_all_evidence(self) -> list[StoredProofEvidence]:
        return list(self._evidence.values())

    def delete_staged_evidence(self, evidence_id: str) -> None:
        ev = self._evidence.pop(evidence_id, None)
        if ev and ev.scoped_idempotency_key:
            self._by_scoped_key.pop(ev.scoped_idempotency_key, None)

    def save_derivative(self, copy: RedactedEvidenceCopy) -> None:
        self._derivatives[copy.derivative_id] = copy

    def get_derivative(self, derivative_id: str) -> RedactedEvidenceCopy | None:
        return self._derivatives.get(derivative_id)
