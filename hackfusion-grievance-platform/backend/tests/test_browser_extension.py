"""Tests for stateless, zero-retention LokSuno browser extension endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def _make_client() -> TestClient:
    settings = Settings(llm_provider="", supabase_url=None)
    app = create_app(settings=settings)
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
