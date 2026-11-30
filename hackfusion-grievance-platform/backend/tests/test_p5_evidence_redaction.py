"""Tests for P5 Evidence Redaction Workflow and Audit."""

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
            email="officer@nanded.gov.in",
        )
    return TestClient(app)


def _create_test_image_b64(width: int = 500, height: int = 400) -> str:
    img = Image.new("RGB", (width, height), color=(200, 100, 50))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_p5_unauthenticated_request_rejected_401() -> None:
    client = _make_client()
    res = client.post(
        "/api/v1/evidence/redact",
        json={
            "attachment_id": str(uuid.uuid4()),
            "reason": "Redacting faces",
            "bounding_boxes": [{"x": 10, "y": 10, "width": 50, "height": 50}],
            "image_base64": "AAAA",
        },
    )
    assert res.status_code == 401


def test_p5_solid_black_redaction_applies_cleanly() -> None:
    user_id = uuid.uuid4()
    att_id = uuid.uuid4()
    client = _make_client(user_id)
    b64 = _create_test_image_b64(400, 300)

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

    with patch("app.features.evidence_redaction.service.open_rls_transaction", _fake_rls):
        res = client.post(
            "/api/v1/evidence/redact",
            json={
                "attachment_id": str(att_id),
                "reason": "Redact license plate on vehicle",
                "redaction_style": "SOLID_BLACK",
                "bounding_boxes": [{"x": 50, "y": 50, "width": 100, "height": 80}],
                "image_base64": b64,
            },
        )

    assert res.status_code == 200
    data = res.json()
    assert data["attachment_id"] == str(att_id)
    assert data["boxes_applied"] == 1
    assert data["storage_mode"] == "migration_pending"
    assert len(data["redacted_sha256"]) == 64

    # Verify the redacted base64 is a valid image
    redacted_bytes = base64.b64decode(data["redacted_image_base64"])
    with Image.open(io.BytesIO(redacted_bytes)) as check_img:
        assert check_img.size == (400, 300)


def test_p5_blur_and_pixelate_redaction_styles() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)
    b64 = _create_test_image_b64(200, 200)

    class _FakeCursor:
        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: object = None) -> None:
            return None

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.evidence_redaction.service.open_rls_transaction", _fake_rls):
        for style in ("BLUR", "PIXELATE"):
            res = client.post(
                "/api/v1/evidence/redact",
                json={
                    "attachment_id": str(uuid.uuid4()),
                    "reason": f"Testing {style} style",
                    "redaction_style": style,
                    "bounding_boxes": [{"x": 10, "y": 10, "width": 40, "height": 40}],
                    "image_base64": b64,
                },
            )
            assert res.status_code == 200
            assert res.json()["boxes_applied"] == 1


def test_p5_invalid_reason_or_empty_boxes_rejected_422() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)
    b64 = _create_test_image_b64(100, 100)

    # Empty bounding boxes
    res = client.post(
        "/api/v1/evidence/redact",
        json={
            "attachment_id": str(uuid.uuid4()),
            "reason": "Valid reason",
            "bounding_boxes": [],
            "image_base64": b64,
        },
    )
    assert res.status_code == 422


def test_p5_list_redactions_fallback_when_migration_pending() -> None:
    user_id = uuid.uuid4()
    att_id = uuid.uuid4()
    client = _make_client(user_id)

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

    with patch("app.features.evidence_redaction.service.open_rls_transaction", _fake_rls):
        res = client.get(f"/api/v1/evidence/{att_id}/redactions")
        assert res.status_code == 200
        data = res.json()
        assert data["attachment_id"] == str(att_id)
        assert data["storage_mode"] == "migration_pending"
        assert data["events"] == []
