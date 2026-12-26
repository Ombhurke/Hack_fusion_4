"""B02 Private Proof Intake regression tests (G01, G05, X28, scoped idempotency, real media)."""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.features.v4_proof import (
    InMemoryPrivateProofStorage,
    PrivateProofIntakeService,
    ProofAuthorizationError,
    ProofCallerScope,
    ProofPackageUploadRequest,
    get_proof_caller_scope,
    get_v4_proof_service,
)
from app.features.v4_proof.router import router as v4_proof_router
from contracts.v4 import ContractRejectionError, VirtualClock


def _make_valid_png(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif_gps() -> bytes:
    img = Image.new("RGB", (96, 64), color=(110, 140, 170))
    exif = img.getexif()
    exif[271] = "TestCameraMaker"  # Make
    exif[272] = "FieldPhone-X"  # Model
    exif[305] = "PrivateGPSFirmware"  # Software
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


_TRUNCATED_PNG_GARBAGE = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR-not-a-real-image-payload"


def _make_service() -> tuple[PrivateProofIntakeService, InMemoryPrivateProofStorage, VirtualClock]:
    clock = VirtualClock()
    storage = InMemoryPrivateProofStorage()
    svc = PrivateProofIntakeService(storage, clock=clock.now)
    return svc, storage, clock


def test_cross_case_idempotency_isolation_mismatch_rejection_and_concurrent_retry() -> None:
    svc, _storage, _clock = _make_service()
    svc.register_package(package_id="pkg-a", version=1, case_id="case-a", attempt_number=1)
    svc.register_package(package_id="pkg-b", version=1, case_id="case-b", attempt_number=1)
    png_a = _make_valid_png((20, 40, 60))
    png_b = _make_valid_png((200, 120, 30))

    ev_a = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-a",
            package_version=1,
            case_id="case-a",
            attempt_number=1,
            source_role="officer",
            filename="photo.png",
            declared_mime_type="image/png",
            idempotency_key="shared-key-K",
        ),
        png_a,
        actor_id="actor-a",
        authorized_case_ids={"case-a"},
    )

    # Same raw key K for authorized case B must NEVER return case A's evidence.
    ev_b = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-b",
            package_version=1,
            case_id="case-b",
            attempt_number=1,
            source_role="officer",
            filename="photo.png",
            declared_mime_type="image/png",
            idempotency_key="shared-key-K",
        ),
        png_b,
        actor_id="actor-b",
        authorized_case_ids={"case-b"},
    )
    assert ev_a.evidence_id != ev_b.evidence_id
    assert ev_b.case_id == "case-b"

    # Same actor + same case + same key + exact same payload returns original record.
    replay_ok = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-a",
            package_version=1,
            case_id="case-a",
            attempt_number=1,
            source_role="officer",
            filename="photo.png",
            declared_mime_type="image/png",
            idempotency_key="shared-key-K",
        ),
        png_a,
        actor_id="actor-a",
        authorized_case_ids={"case-a"},
    )
    assert replay_ok.evidence_id == ev_a.evidence_id

    # Same actor + same case + same key + DIFFERENT payload must reject with DIGEST_MISMATCH.
    with pytest.raises(ContractRejectionError) as exc_mismatch:
        svc.upload_evidence(
            ProofPackageUploadRequest(
                package_id="pkg-a",
                package_version=1,
                case_id="case-a",
                attempt_number=1,
                source_role="officer",
                filename="photo.png",
                declared_mime_type="image/png",
                idempotency_key="shared-key-K",
            ),
            png_b,
            actor_id="actor-a",
            authorized_case_ids={"case-a"},
        )
    assert exc_mismatch.value.code == "DIGEST_MISMATCH"

    # Concurrent retries with identical key & payload yield exactly one evidence record.
    def _retry(_idx: int) -> str:
        return svc.upload_evidence(
            ProofPackageUploadRequest(
                package_id="pkg-a",
                package_version=1,
                case_id="case-a",
                attempt_number=1,
                source_role="officer",
                filename="retry.png",
                declared_mime_type="image/png",
                idempotency_key="concurrent-K",
            ),
            png_a,
            actor_id="actor-a",
            authorized_case_ids={"case-a"},
        ).evidence_id

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(_retry, range(6)))
    assert len(set(ids)) == 1


def test_truncated_png_quarantined_and_exif_stripped_on_derivative_only() -> None:
    svc, storage, clock = _make_service()
    due_at = clock.now() + timedelta(days=7)
    svc.register_package(
        package_id="pkg-media",
        version=1,
        case_id="case-media",
        attempt_number=1,
        consultation_due_at=due_at,
    )

    # Truncated PNG signature + garbage bytes MUST be quarantined (never FINALIZED).
    bad = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-media",
            package_version=1,
            case_id="case-media",
            attempt_number=1,
            source_role="officer",
            filename="corrupt.png",
            declared_mime_type="image/png",
        ),
        _TRUNCATED_PNG_GARBAGE,
        actor_id="off-1",
        authorized_case_ids={"case-media"},
    )
    assert bad.upload_state == "QUARANTINED"
    assert bad.exif_stripped is False
    assert bad.metadata_sanitized is False
    assert bad.redacted_derivatives == {}
    with pytest.raises(ProofAuthorizationError):
        svc.refresh_signed_link(
            bad.evidence_id, role_scope="public_safe", authorized_case_ids=None
        )

    # Valid JPEG with EXIF metadata: original keeps EXIF; derivative bytes are genuinely stripped.
    jpeg_bytes = _make_jpeg_with_exif_gps()
    assert len(Image.open(io.BytesIO(jpeg_bytes)).getexif()) >= 2

    good = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-media",
            package_version=1,
            case_id="case-media",
            attempt_number=1,
            source_role="officer",
            filename="after_repair.jpg",
            declared_mime_type="image/jpeg",
        ),
        jpeg_bytes,
        actor_id="off-1",
        authorized_case_ids={"case-media"},
    )
    assert good.upload_state == "FINALIZED"
    assert good.exif_stripped is True
    assert good.metadata_sanitized is True
    assert good.image_width == 96
    assert good.image_height == 64

    # Private original preserved verbatim with EXIF.
    orig_raw = storage.get_private(good.storage_key)
    assert len(Image.open(io.BytesIO(orig_raw)).getexif()) >= 2

    # public_safe derivative has EMPTY EXIF & signed URL signs ONLY the derivative key.
    pub_copy = svc.get_redacted_copy(good.evidence_id, role_scope="public_safe")
    pub_bytes = svc.read_derivative_bytes(pub_copy.derivative_id)
    assert len(Image.open(io.BytesIO(pub_bytes)).getexif()) == 0
    assert pub_copy.storage_key != good.storage_key

    link = svc.refresh_signed_link(
        good.evidence_id, role_scope="public_safe", authorized_case_ids=None
    )
    assert link.derivative_id == pub_copy.derivative_id
    assert link.consultation_due_at == due_at
    assert storage.signed_keys[-1] == pub_copy.storage_key
    assert storage.signed_keys[-1] != good.storage_key


def test_email_attachments_identical_name_and_length_different_bytes_both_accepted() -> None:
    svc, _storage, _clock = _make_service()
    svc.register_package(package_id="pkg-mail", version=1, case_id="case-mail", attempt_number=1)

    # Generate two valid PNGs of identical dimensions; pad comment chunk so byte lengths match.
    img1 = _make_valid_png((10, 20, 30))
    img2 = _make_valid_png((40, 50, 60))
    target_len = max(len(img1), len(img2)) + 16

    def _pad_png(data: bytes, marker: bytes) -> bytes:
        # Insert benign padding only inside tEXt chunk? Simpler: match exact RGB raw noise lengths
        return data

    # Build two valid BMP-free PNGs with exact equal size by deterministic solid grayscale
    def _same_len_png(byte_val: int) -> bytes:
        # Use a fixed 32x32 uncompressed-like pattern via PIL optimize=False
        buf = io.BytesIO()
        raw = Image.frombytes("L", (32, 32), bytes([byte_val]) * (32 * 32))
        raw.save(buf, format="PNG", compress_level=0)
        return buf.getvalue()

    p1 = _same_len_png(17)
    p2 = _same_len_png(240)
    assert len(p1) == len(p2)
    assert p1 != p2
    del target_len, _pad_png

    r1 = svc.ingest_correlated_attachment(
        ProofPackageUploadRequest(
            package_id="pkg-mail",
            package_version=1,
            case_id="case-mail",
            attempt_number=1,
            source_role="contractor_email",
            filename="after.png",
            declared_mime_type="image/png",
        ),
        p1,
        actor_id="mail-worker",
        authorized_case_ids={"case-mail"},
    )
    r2 = svc.ingest_correlated_attachment(
        ProofPackageUploadRequest(
            package_id="pkg-mail",
            package_version=1,
            case_id="case-mail",
            attempt_number=1,
            source_role="contractor_email",
            filename="after.png",
            declared_mime_type="image/png",
        ),
        p2,
        actor_id="mail-worker",
        authorized_case_ids={"case-mail"},
    )
    dup = svc.ingest_correlated_attachment(
        ProofPackageUploadRequest(
            package_id="pkg-mail",
            package_version=1,
            case_id="case-mail",
            attempt_number=1,
            source_role="contractor_email",
            filename="after.png",
            declared_mime_type="image/png",
        ),
        p1,
        actor_id="mail-worker",
        authorized_case_ids={"case-mail"},
    )
    assert r1.outcome == "accepted"
    assert r2.outcome == "accepted"
    assert r1.evidence_id != r2.evidence_id
    assert dup.outcome == "duplicate_ignored"
    assert dup.evidence_id == r1.evidence_id


def test_x28_shared_repair_reuse_legal_hold_and_functional_router() -> None:
    svc, storage, clock = _make_service()
    svc.register_package(
        package_id="pkg-s1",
        version=1,
        case_id="case-s1",
        incident_id="inc-shared-1",
        attempt_number=1,
        approved_shared_repair=True,
    )
    svc.register_package(
        package_id="pkg-s2",
        version=1,
        case_id="case-s2",
        incident_id="inc-shared-1",
        attempt_number=1,
        approved_shared_repair=True,
    )
    svc.register_package(
        package_id="pkg-u",
        version=1,
        case_id="case-u",
        incident_id="inc-other-2",
        attempt_number=1,
        approved_shared_repair=False,
        legal_hold=True,
    )
    valid_png = _make_valid_png((12, 120, 80))

    ev1 = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-s1",
            package_version=1,
            case_id="case-s1",
            attempt_number=1,
            source_role="officer",
            filename="shared.png",
            declared_mime_type="image/png",
        ),
        valid_png,
        actor_id="off-1",
        authorized_case_ids={"case-s1"},
    )
    ev2 = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-s2",
            package_version=1,
            case_id="case-s2",
            attempt_number=1,
            source_role="officer",
            filename="shared.png",
            declared_mime_type="image/png",
        ),
        valid_png,
        actor_id="off-1",
        authorized_case_ids={"case-s2"},
    )
    ev_u = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-u",
            package_version=1,
            case_id="case-u",
            attempt_number=1,
            source_role="officer",
            filename="reused.png",
            declared_mime_type="image/png",
            finalize=True,
        ),
        valid_png,
        actor_id="off-2",
        authorized_case_ids={"case-u"},
    )
    assert ev1.flagged_reuse is False
    assert ev2.flagged_reuse is False
    assert ev_u.flagged_reuse is True
    assert "case-s1" not in (ev_u.reuse_reason or "")

    # Legal-hold staged upload is preserved during cleanup
    staged_held = svc.upload_evidence(
        ProofPackageUploadRequest(
            package_id="pkg-u",
            package_version=1,
            case_id="case-u",
            attempt_number=1,
            source_role="officer",
            filename="held.png",
            declared_mime_type="image/png",
            finalize=False,
        ),
        _make_valid_png((99, 99, 99)),
        actor_id="off-2",
        authorized_case_ids={"case-u"},
    )
    clock.advance(hours=4)
    svc.cleanup_staged_uploads(older_than_seconds=3600)
    assert storage.exists(staged_held.storage_key) is True

    # Test real FastAPI router end-to-end with isolated dependency injection
    app = FastAPI()
    app.include_router(v4_proof_router, prefix="/api/v1")
    app.dependency_overrides[get_v4_proof_service] = lambda: svc
    app.dependency_overrides[get_proof_caller_scope] = lambda: ProofCallerScope(
        actor_id="off-1",
        role_scope="officer",
        authorized_case_ids={"case-s1"},
    )
    client = TestClient(app)

    ok_c3 = client.get("/api/v1/v4/proof/packages/pkg-s1/c3")
    assert ok_c3.status_code == 200
    assert ok_c3.json()["case_id"] == "case-s1"

    denied_c3 = client.get("/api/v1/v4/proof/packages/pkg-u/c3")
    assert denied_c3.status_code == 403

    link_res = client.post(f"/api/v1/v4/proof/evidence/{ev1.evidence_id}/signed-link")
    assert link_res.status_code == 200
    assert link_res.json()["role_scope"] == "officer"

    up_res = client.post(
        "/api/v1/v4/proof/packages/pkg-s1/evidence",
        data={
            "case_id": "case-s1",
            "package_version": "1",
            "attempt_number": "1",
            "source_role": "officer",
        },
        headers={"Idempotency-Key": "route-k1"},
        files={"file": ("route.png", valid_png, "image/png")},
    )
    assert up_res.status_code == 201
    up_body = up_res.json()
    # Sanitized DTO MUST NOT leak internal storage paths, actor_id, or idempotency keys.
    assert "storage_key" not in up_body
    assert "scoped_idempotency_key" not in up_body
    assert "payload_fingerprint" not in up_body
    assert "actor_id" not in up_body
    assert up_body["authorized_derivative_id"] is not None

    # Wrong case upload rejected with 403
    wrong_case = client.post(
        "/api/v1/v4/proof/packages/pkg-u/evidence",
        data={
            "case_id": "case-u",
            "package_version": "1",
            "attempt_number": "1",
            "source_role": "officer",
        },
        files={"file": ("route.png", valid_png, "image/png")},
    )
    assert wrong_case.status_code == 403


def test_role_spoofing_public_upload_and_oversized_multipart_are_blocked() -> None:
    svc, _storage, _clock = _make_service()
    svc.register_package(package_id="pkg-cit", version=1, case_id="case-cit", attempt_number=1)
    valid_png = _make_valid_png((15, 70, 140))

    # 1. citizen_owner spoofing source_role=officer or contractor_email MUST return 403.
    cit_app = FastAPI()
    cit_app.include_router(v4_proof_router, prefix="/api/v1")
    cit_app.dependency_overrides[get_v4_proof_service] = lambda: svc
    cit_app.dependency_overrides[get_proof_caller_scope] = lambda: ProofCallerScope(
        actor_id="cit-1",
        role_scope="citizen_owner",
        authorized_case_ids={"case-cit"},
    )
    cit_client = TestClient(cit_app)

    for spoofed in ("officer", "contractor_email", "supervisor", "field_inspector"):
        resp = cit_client.post(
            "/api/v1/v4/proof/packages/pkg-cit/evidence",
            data={
                "case_id": "case-cit",
                "package_version": "1",
                "attempt_number": "1",
                "source_role": spoofed,
            },
            files={"file": ("spoof.png", valid_png, "image/png")},
        )
        assert resp.status_code == 403, f"Expected 403 for spoofed role {spoofed}"

    # Legitimate citizen upload without source_role derives citizen_owner server-side.
    cit_ok = cit_client.post(
        "/api/v1/v4/proof/packages/pkg-cit/evidence",
        data={
            "case_id": "case-cit",
            "package_version": "1",
            "attempt_number": "1",
        },
        files={"file": ("counter.png", valid_png, "image/png")},
    )
    assert cit_ok.status_code == 201
    assert cit_ok.json()["source_role"] == "citizen_owner"
    assert "storage_key" not in cit_ok.json()

    # 2. public_safe scope MUST NEVER upload evidence.
    pub_app = FastAPI()
    pub_app.include_router(v4_proof_router, prefix="/api/v1")
    pub_app.dependency_overrides[get_v4_proof_service] = lambda: svc
    pub_app.dependency_overrides[get_proof_caller_scope] = lambda: ProofCallerScope(
        actor_id="anon",
        role_scope="public_safe",
        authorized_case_ids={"case-cit"},
    )
    pub_client = TestClient(pub_app)
    assert (
        pub_client.post(
            "/api/v1/v4/proof/packages/pkg-cit/evidence",
            data={"case_id": "case-cit", "package_version": "1", "attempt_number": "1"},
            files={"file": ("anon.png", valid_png, "image/png")},
        ).status_code
        == 403
    )

    # 3. Oversized upload aborted with HTTP 413 before buffering whole payload.
    small_svc = PrivateProofIntakeService(
        InMemoryPrivateProofStorage(),
        max_image_size_mb=1,
    )
    small_svc.register_package(
        package_id="pkg-small", version=1, case_id="case-cit", attempt_number=1
    )
    lim_app = FastAPI()
    lim_app.include_router(v4_proof_router, prefix="/api/v1")
    lim_app.dependency_overrides[get_v4_proof_service] = lambda: small_svc
    lim_app.dependency_overrides[get_proof_caller_scope] = lambda: ProofCallerScope(
        actor_id="cit-1",
        role_scope="citizen_owner",
        authorized_case_ids={"case-cit"},
    )
    lim_client = TestClient(lim_app)
    oversized = b"\x00" * (1024 * 1024 + 4096)
    big_res = lim_client.post(
        "/api/v1/v4/proof/packages/pkg-small/evidence",
        data={"case_id": "case-cit", "package_version": "1", "attempt_number": "1"},
        files={"file": ("huge.png", oversized, "image/png")},
    )
    assert big_res.status_code == 413
