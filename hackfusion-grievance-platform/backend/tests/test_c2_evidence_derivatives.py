"""Tests for C2 Evidence Validation, EXIF Stripping, and Safe Derivatives."""

from __future__ import annotations

import base64
import io
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


def _make_client(user_id: uuid.UUID | None = None) -> TestClient:
    app = create_app(
        Settings(
            app_env="test",
            supabase_url="https://example.supabase.co",
            supabase_project_ref="example",
        )
    )
    if user_id is not None:
        app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
            user_id=user_id,
            email="citizen@example.gov.in",
        )
    return TestClient(app)


def _create_test_image_b64(width: int = 1000, height: int = 800) -> str:
    img = Image.new("RGB", (width, height), color=(73, 109, 137))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_c2_unauthenticated_request_rejected_401() -> None:
    client = _make_client()
    res = client.post(
        "/api/v1/evidence/validate-and-derive",
        json={"filename": "photo.jpg", "content_base64": "AAAA"},
    )
    assert res.status_code == 401


def test_c2_validate_image_strips_exif_and_generates_derivatives() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)
    b64_data = _create_test_image_b64(1200, 900)

    res = client.post(
        "/api/v1/evidence/validate-and-derive",
        json={
            "filename": "street_damage.jpg",
            "declared_mime_type": "image/jpeg",
            "content_base64": b64_data,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_valid"] is True
    assert data["verified_mime_type"] == "image/jpeg"
    assert data["canonical_extension"] == "jpg"
    assert data["exif_stripped"] is True
    assert data["original_dimensions"] == [1200, 900]

    types = [d["derivative_type"] for d in data["derivatives"]]
    assert "THUMBNAIL" in types
    assert "PREVIEW" in types
    assert "CLEAN_FULL" in types

    thumb = next(d for d in data["derivatives"] if d["derivative_type"] == "THUMBNAIL")
    assert thumb["width"] <= 200
    assert thumb["height"] <= 200


def test_c2_path_traversal_filename_rejected_400() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)
    b64_data = _create_test_image_b64(100, 100)

    res = client.post(
        "/api/v1/evidence/validate-and-derive",
        json={
            "filename": "../../secret.jpg",
            "content_base64": b64_data,
        },
    )
    assert res.status_code == 400
    assert "path characters" in res.json()["detail"].lower()


def test_c2_malformed_image_rejected_400() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)
    corrupted_b64 = base64.b64encode(b"not_a_real_image_binary_content").decode("ascii")

    res = client.post(
        "/api/v1/evidence/validate-and-derive",
        json={
            "filename": "corrupted.jpg",
            "content_base64": corrupted_b64,
        },
    )
    assert res.status_code == 400


def test_c2_get_derivatives_returns_fallback_when_migration_pending() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)
    att_id = uuid.uuid4()

    class _FakeCursor:
        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: object = None) -> None:
            if "SAVEPOINT" in sql:
                return
            raise RuntimeError("Table does not exist")

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.evidence_derivatives.service.open_rls_transaction", _fake_rls):
        res = client.get(f"/api/v1/evidence/{att_id}/derivatives")
        assert res.status_code == 200
        data = res.json()
        assert data["attachment_id"] == str(att_id)
        assert data["storage_mode"] == "migration_pending"
        assert data["derivatives"] == []
