"""B02 Private Proof Intake tests covering G01, G05, and X28."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.features.v4_proof import (
    InMemoryPrivateProofStorage,
    PrivateProofIntakeService,
    ProofAuthorizationError,
    ProofPackageUploadRequest,
)
from contracts.v4 import ContractRejectionError, VirtualClock

# Minimal valid PNG & JPEG magic headers for signature checks.
_PNG_A = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR-road-repair-a"
_PNG_B = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR-road-repair-b"
_FAKE_EXE = b"MZ\x90\x00\x03\x00\x00\x00not-an-image"


def _make_service() -> tuple[PrivateProofIntakeService, InMemoryPrivateProofStorage, VirtualClock]:
    clock = VirtualClock()
    storage = InMemoryPrivateProofStorage()
    svc = PrivateProofIntakeService(storage, clock=clock.now)
    return svc, storage, clock


def test_no_photo_intake_is_accepted_but_unsupported_completion_stays_insufficient() -> None:
    svc, _storage, _clock = _make_service()
    svc.register_package(
        package_id="pkg-water-1",
        version=1,
        case_id="case-water-1",
        attempt_number=1,
        requires_photo=False,
        no_photo_intake_note="Citizen filed without photo; valid intake.",
    )
    c3 = svc.export_c3_packet("pkg-water-1")
    assert c3.verdict == "insufficient"
    assert c3.authorized_for_consultation is False
    assert c3.evidence_refs == []


def test_upload_wrong_case_wrong_cycle_and_unauthorized_read_are_rejected() -> None:
    svc, _storage, clock = _make_service()
    due_at = clock.now() + timedelta(days=7)
    svc.register_package(
        package_id="pkg-1",
        version=1,
        case_id="case-1",
        attempt_number=2,
        cycle_id="cyc-2",
        consultation_due_at=due_at,
    )

    with pytest.raises(ProofAuthorizationError):
        svc.upload_evidence(
            ProofPackageUploadRequest(
                package_id="pkg-1",
                case_id="case-1",
                attempt_number=2,
                cycle_id="cyc-2",
                source_role="officer",
                filename="repair.png",
                declared_mime_type="image/png",
            ),
            _PNG_A,
            authorized_case_ids={"other-case"},
        )

    with pytest.raises(ContractRejectionError) as exc_cycle:
        svc.upload_evidence(
            ProofPackageUploadRequest(
                package_id="pkg-1",
                case_id="case-1",
                attempt_number=2,
                cycle_id="cyc-stale",
                source_role="officer",
                filename="repair.png",
                declared_mime_type="image/png",
            ),
            _PNG_A,
            authorized_case_ids={"case-1"},
        )
    assert exc_cycle.value.code == "STALE_REVISION"

    ev = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-1",
            case_id="case-1",
            attempt_number=2,
            cycle_id="cyc-2",
            source_role="officer",
            filename="repair.png",
            declared_mime_type="image/png",
        ),
        _PNG_A,
        authorized_case_ids={"case-1"},
    )

    # Unauthorized read denied
    with pytest.raises(ProofAuthorizationError):
        svc.refresh_signed_link(
            ev.evidence_id, role_scope="citizen_owner", authorized_case_ids={"other-case"}
        )

    # Expired-link refresh issues new URL without extending consultation_due_at
    clock.advance(hours=2)
    refreshed = svc.refresh_signed_link(
        ev.evidence_id, role_scope="citizen_owner", authorized_case_ids={"case-1"}
    )
    assert refreshed.consultation_due_at == due_at
    assert refreshed.expires_at > clock.now()

    # Public-safe derivative strips EXIF, GPS, contacts, and internal storage key
    public_copy = svc.get_redacted_copy(ev.evidence_id, role_scope="public_safe")
    assert public_copy.metadata_stripped is True
    assert public_copy.contains_exif is False
    assert public_copy.contains_precise_gps is False
    assert public_copy.contains_personal_contacts is False
    assert public_copy.contains_internal_storage_key is False


def test_x28_reuse_distinguishes_approved_shared_repair_from_unrelated_case() -> None:
    svc, _storage, _clock = _make_service()
    svc.register_package(
        package_id="pkg-shared-1",
        version=1,
        case_id="case-r1",
        incident_id="inc-shared-01",
        attempt_number=1,
        approved_shared_repair=True,
    )
    svc.register_package(
        package_id="pkg-shared-2",
        version=1,
        case_id="case-r2",
        incident_id="inc-shared-01",
        attempt_number=1,
        approved_shared_repair=True,
    )
    svc.register_package(
        package_id="pkg-unrelated",
        version=1,
        case_id="case-unrel",
        incident_id="inc-other-99",
        attempt_number=1,
        approved_shared_repair=False,
    )

    ev1 = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-shared-1",
            case_id="case-r1",
            attempt_number=1,
            source_role="officer",
            filename="shared.png",
            declared_mime_type="image/png",
        ),
        _PNG_A,
        authorized_case_ids={"case-r1"},
    )
    ev2 = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-shared-2",
            case_id="case-r2",
            attempt_number=1,
            source_role="officer",
            filename="shared.png",
            declared_mime_type="image/png",
        ),
        _PNG_A,
        authorized_case_ids={"case-r2"},
    )
    ev_unrel = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-unrelated",
            case_id="case-unrel",
            attempt_number=1,
            source_role="officer",
            filename="stolen.png",
            declared_mime_type="image/png",
        ),
        _PNG_A,
        authorized_case_ids={"case-unrel"},
    )

    assert ev1.flagged_reuse is False
    assert ev2.flagged_reuse is False
    assert ev_unrel.flagged_reuse is True
    # Must never leak prior case ID
    assert "case-r1" not in (ev_unrel.reuse_reason or "")
    c3_unrel = svc.export_c3_packet("pkg-unrelated")
    assert c3_unrel.verdict == "contradictory"


def test_quarantine_duplicate_email_attachment_and_cleanup_skips_finalized_and_legal_hold() -> None:
    svc, storage, clock = _make_service()
    svc.register_package(
        package_id="pkg-mail",
        version=1,
        case_id="case-mail",
        attempt_number=1,
        legal_hold=False,
    )
    svc.register_package(
        package_id="pkg-hold",
        version=1,
        case_id="case-hold",
        attempt_number=1,
        legal_hold=True,
    )

    bad = svc.ingest_correlated_attachment(
        ProofPackageUploadRequest(
            package_id="pkg-mail",
            case_id="case-mail",
            attempt_number=1,
            source_role="contractor_email",
            filename="virus.png",
            declared_mime_type="image/png",
            idempotency_key="mail-bad-1",
        ),
        _FAKE_EXE,
        authorized_case_ids={"case-mail"},
    )
    assert bad.outcome == "quarantined"

    good = svc.ingest_correlated_attachment(
        ProofPackageUploadRequest(
            package_id="pkg-mail",
            case_id="case-mail",
            attempt_number=1,
            source_role="contractor_email",
            filename="after.png",
            declared_mime_type="image/png",
            idempotency_key="mail-good-1",
        ),
        _PNG_B,
        authorized_case_ids={"case-mail"},
    )
    dup = svc.ingest_correlated_attachment(
        ProofPackageUploadRequest(
            package_id="pkg-mail",
            case_id="case-mail",
            attempt_number=1,
            source_role="contractor_email",
            filename="after.png",
            declared_mime_type="image/png",
            idempotency_key="mail-good-1",
        ),
        _PNG_B,
        authorized_case_ids={"case-mail"},
    )
    assert good.outcome == "accepted"
    assert dup.outcome == "duplicate_ignored"

    staged_free = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-mail",
            case_id="case-mail",
            attempt_number=1,
            source_role="officer",
            filename="staged.png",
            declared_mime_type="image/png",
            finalize=False,
        ),
        _PNG_A,
        authorized_case_ids={"case-mail"},
    )
    staged_held = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-hold",
            case_id="case-hold",
            attempt_number=1,
            source_role="officer",
            filename="held.png",
            declared_mime_type="image/png",
            finalize=False,
        ),
        _PNG_A,
        authorized_case_ids={"case-hold"},
    )

    clock.advance(hours=3)
    removed = svc.cleanup_staged_uploads(older_than_seconds=3600)
    assert removed == [staged_free.evidence_id]
    assert storage.exists(staged_held.storage_key) is True
    assert good.evidence_id not in removed
