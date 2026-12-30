"""Tests for stateless, zero-retention LokSuno browser extension endpoints."""

from __future__ import annotations

import base64
import io
import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.browser_extension import router as extension_router
from app.features.browser_extension import service
from app.features.browser_extension.service import MAX_DOCUMENT_BYTES, is_secret_field
from app.main import create_app

EXTRACT = "/api/v1/extension/extract-document"


@pytest.fixture(autouse=True)
def _fresh_limits() -> Iterator[None]:
    for limiter in extension_router._local_limits.values():
        limiter._buckets.clear()
    yield


def _make_client(signed_in: bool = True, **over: Any) -> TestClient:
    values: dict[str, Any] = {"_env_file": None, "llm_provider": "", "supabase_url": None}
    app = create_app(settings=Settings(**(values | over)))
    if signed_in:
        app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
            user_id=uuid.UUID(int=1), email="synthetic@example.invalid"
        )
    return TestClient(app)


def test_extension_health_reports_zero_retention() -> None:
    client = _make_client()
    resp = client.get("/api/v1/extension/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["zero_retention"] is True
    assert body["server_storage"] is False
    assert body["llm_configured"] is False


def test_extract_document_txt_in_memory_and_flags_sensitive() -> None:
    client = _make_client()
    sample = (
        b"Full Name: Aarav Deshmukh\n"
        b"Date of Birth: 14/05/1998\n"
        b"Email: aarav@example.com\n"
        b"Mobile: 9876543210\n"
        b"Address: 12 Shivaji Nagar, Nanded\n"
        b"District: Nanded\n"
        b"Pincode: 431602\n"
        b"PAN: ABCDE1234F\n"
    )

    resp = client.post(
        "/api/v1/extension/extract-document",
        files={"file": ("citizen_doc.txt", sample, "text/plain")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["zero_retention"] is True
    assert body["stored_on_server"] is False
    by_key = {f["key"]: f for f in body["fields"]}
    assert by_key["full_name"]["value"] == "Aarav Deshmukh"
    assert by_key["email"]["value"] == "aarav@example.com"
    assert by_key["phone"]["value"] == "9876543210"
    assert by_key["pincode"]["value"] == "431602"
    assert by_key["pan_number"]["value"] == "ABCDE1234F"
    assert by_key["pan_number"]["sensitive"] is True
    assert by_key["pan_number"]["needs_review"] is True


def test_extract_document_rejects_unsupported_type() -> None:
    client = _make_client()
    resp = client.post(
        "/api/v1/extension/extract-document",
        files={"file": ("malware.exe", b"MZ123", "application/octet-stream")},
    )
    assert resp.status_code == 400


def test_extract_document_rejects_empty_file() -> None:
    client = _make_client()
    resp = client.post(
        "/api/v1/extension/extract-document",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert resp.status_code == 400


def test_map_fields_multilingual_and_skips_otp_password() -> None:
    client = _make_client()
    payload = {
        "page_url_host": "portal.maharashtra.gov.in",
        "vault_keys": ["full_name", "dob", "phone", "address", "aadhaar_number"],
        "fields": [
            {"field_id": "f1", "label": "पूर्ण नाव *", "field_type": "text", "required": True},
            {"field_id": "f2", "label": "जन्मतारीख", "field_type": "date", "required": True},
            {
                "field_id": "f3",
                "label": "मोबाईल",
                "placeholder": "+91",
                "field_type": "tel",
                "required": True,
            },
            {"field_id": "f4", "label": "Aadhaar Number", "field_type": "text", "required": False},
            {"field_id": "f5", "label": "Annual Income", "field_type": "text", "required": True},
            {
                "field_id": "f6",
                "label": "OTP Verification Code",
                "field_type": "text",
                "autocomplete": "one-time-code",
            },
            {"field_id": "f7", "label": "Password", "field_type": "password"},
        ],
    }

    resp = client.post("/api/v1/extension/map-fields", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["zero_retention"] is True
    assert body["raw_pii_received"] is False

    mappings = {m["field_id"]: m for m in body["mappings"]}
    assert mappings["f1"]["vault_key"] == "full_name"
    assert mappings["f2"]["vault_key"] == "dob"
    assert mappings["f2"]["format_hint"] == "YYYY-MM-DD"
    assert mappings["f3"]["vault_key"] == "phone"
    assert mappings["f3"]["format_hint"] == "+91"
    assert mappings["f4"]["vault_key"] == "aadhaar_number"
    assert mappings["f4"]["sensitive"] is True

    missing_by_id = {m["field_id"]: m for m in body["missing_fields"]}
    assert "f5" in missing_by_id
    assert missing_by_id["f5"]["recommended_document"] == "Income Certificate (उत्पन्न दाखला)"
    assert "f6" in body["skipped_fields"]
    assert "f7" in body["skipped_fields"]


def test_map_fields_rejects_unexpected_extra_fields() -> None:
    """Strict schema rejects unexpected keys (e.g. accidental raw PII payloads)."""
    client = _make_client()
    resp = client.post(
        "/api/v1/extension/map-fields",
        json={
            "fields": [{"field_id": "f1", "label": "Name", "value": "SECRET_PII"}],
            "vault_keys": ["full_name"],
        },
    )
    assert resp.status_code == 422


def test_map_fields_email_address_and_pincode_regressions() -> None:
    """'Email Address' must map to email (not address), and 'PIN Code' must not be skipped."""
    client = _make_client()
    payload = {
        "vault_keys": ["address", "email", "pincode"],
        "fields": [
            {"field_id": "f_email_typed", "label": "Email Address", "field_type": "email"},
            {"field_id": "f_email_text", "label": "Email Address", "field_type": "text"},
            {"field_id": "f_addr", "label": "Residential Address (पत्ता)", "field_type": "textarea"},
            {"field_id": "f_pin", "label": "PIN Code (पिनकोड)", "field_type": "text"},
            {"field_id": "f_atm_pin", "label": "ATM PIN", "field_type": "text"},
        ],
    }
    resp = client.post("/api/v1/extension/map-fields", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    mappings = {m["field_id"]: m["vault_key"] for m in body["mappings"]}
    assert mappings["f_email_typed"] == "email"
    assert mappings["f_email_text"] == "email"
    assert mappings["f_addr"] == "address"
    assert mappings["f_pin"] == "pincode"
    assert "f_atm_pin" in body["skipped_fields"]


def _photo(kind: str = "JPEG", **save: Any) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, format=kind, **save)
    return out.getvalue()


def _upload(
    client: TestClient, name: str, content: bytes, mime: str, **data: str
) -> httpx.Response:
    return client.post(EXTRACT, files={"file": (name, content, mime)}, data=data)


def test_sign_in_is_required_before_the_upload_is_read() -> None:
    client = _make_client(signed_in=False)
    assert _upload(client, "a.txt", b"Full Name: A B", "text/plain").status_code == 401
    # The size check would answer 413, so 401 shows that identity is checked first.
    assert (
        _upload(client, "a.txt", b"x" * (MAX_DOCUMENT_BYTES * 2), "text/plain").status_code == 401
    )
    fields = {"fields": [{"field_id": "f1", "label": "Name"}]}
    assert client.post("/api/v1/extension/map-fields", json=fields).status_code == 401
    assert client.get("/api/v1/extension/health").status_code == 200


def test_requests_are_limited_per_account() -> None:
    client = _make_client()
    codes = [
        _upload(client, "a.txt", b"Full Name: A B", "text/plain").status_code for _ in range(11)
    ]
    assert codes == [200] * 10 + [429]


@pytest.mark.parametrize(
    ("name", "content", "mime"),
    [
        ("photo.jpg", b"MZ" + b"\x00" * 64, "image/jpeg"),
        ("photo.jpg", _photo("PNG"), "image/jpeg"),
        ("photo.png", _photo("PNG"), "application/pdf"),
        ("photo.png", _photo("PNG")[:60], "image/png"),
        ("doc.pdf", b"%PDF-1.7 cut off before the end", "application/pdf"),
        ("doc.pdf", b"Full Name: A B", "application/pdf"),
        ("notes.txt", b"MZ\x00\x01\x02binary", "text/plain"),
        ("notes.txt", b"\xff\xfe\xfa", "text/plain"),
        ("run.exe", b"Full Name: A B", "text/plain"),
        ("../a.txt", b"Full Name: A B", "text/plain"),
    ],
)
def test_name_type_and_content_must_agree(name: str, content: bytes, mime: str) -> None:
    response = _upload(_make_client(), name, content, mime)
    assert response.status_code == 400
    assert isinstance(response.json()["detail"], str)


def test_oversized_upload_and_unknown_size_are_refused() -> None:
    client = _make_client()
    big = b"a" * (MAX_DOCUMENT_BYTES + 1)
    assert _upload(client, "a.txt", big, "text/plain").status_code == 413
    chunked = client.post(
        EXTRACT, content=iter([b"x"]), headers={"content-type": "multipart/form-data; boundary=x"}
    )
    assert chunked.status_code == 411


def test_unexpected_form_content_is_refused() -> None:
    client = _make_client()
    assert client.post(EXTRACT, data={"allow_ai": "true"}).status_code in {415, 422}
    assert _upload(client, "a.txt", b"A: b", "text/plain", allow_ai="yes").status_code == 422
    assert _upload(client, "a.txt", b"A: b", "text/plain", note="x").status_code == 422
    two = [("file", ("a.txt", b"A: b", "text/plain")), ("file", ("b.txt", b"A: b", "text/plain"))]
    assert client.post(EXTRACT, files=two).status_code == 400


def test_document_reaches_the_ai_only_with_consent(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        fields = (
            '{"fields": [{"key": "full_name", "value": "A B", "confidence": 0.9},'
            ' {"key": "login_password", "value": "hunter2", "confidence": 0.9}]}'
        )
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": fields}]}}]}
        )

    real = httpx.Client
    monkeypatch.setattr(
        service.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(answer), **kw)
    )
    client = _make_client(llm_provider="gemini", llm_api_key="test-key-not-real")
    exif = Image.Exif()
    exif[0x010E] = "SECRET-LOCATION"
    photo = _photo(exif=exif)
    assert b"SECRET-LOCATION" in photo

    refused = _upload(client, "id.jpg", photo, "image/jpeg")
    assert refused.status_code == 200 and refused.json()["fields"] == []
    assert _upload(client, "a.txt", b"Full Name: A B", "text/plain").json()["fields"]
    assert sent == []

    allowed = _upload(client, "id.jpg", photo, "image/jpeg", allow_ai="true").json()
    assert [f["key"] for f in allowed["fields"]] == ["full_name"]
    assert len(sent) == 1
    assert "test-key-not-real" not in str(sent[0].url)
    assert sent[0].headers["x-goog-api-key"] == "test-key-not-real"
    image = json.loads(sent[0].content)["contents"][0]["parts"][1]["inline_data"]["data"]
    assert b"SECRET-LOCATION" not in base64.b64decode(image)


def test_ai_failure_is_reported_without_details(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret-host refused", request=request)

    real = httpx.Client
    monkeypatch.setattr(
        service.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(down), **kw)
    )
    client = _make_client(llm_provider="gemini", llm_api_key="test-key-not-real")
    response = _upload(client, "id.png", _photo("PNG"), "image/png", allow_ai="true")
    assert response.status_code == 200
    assert response.json()["fields"] == [] and response.json()["warnings"]
    assert "secret-host" not in response.text


@pytest.mark.parametrize(
    "text",
    [
        "otp_code", "loginOtp", "mobileotp", "user_password", "txtCaptcha", "captcha-input",
        "CVV", "ATM PIN", "mpin", "One-Time Code", "Security answer", "auth_code", "newPasswd",
        "ओटीपी टाका", "पासवर्ड",
    ],
)  # fmt: skip
def test_secret_fields_are_recognised(text: str) -> None:
    assert is_secret_field(text)


@pytest.mark.parametrize(
    "text",
    ["PIN Code", "pincode", "Postal code", "Shipping address", "Stamping date", "Option",
     "Full name", "जन्मतारीख"],
)  # fmt: skip
def test_ordinary_fields_are_not_skipped(text: str) -> None:
    assert not is_secret_field(text)
