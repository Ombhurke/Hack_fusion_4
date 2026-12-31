"""Offline tests for EXIF GPS extraction, BEFORE/AFTER distance, mobile tokens & sandbox."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from PIL import ExifTags, Image
from PIL.TiffImagePlugin import IFDRational

from app.core.config import Settings
from app.features.contractor_automation import offline_sandbox
from app.features.contractor_automation.safety_helpers import (
    build_signed_action_token,
    evaluate_before_after_proximity,
    sanitize_action_token,
    select_latest_before_after_comparison,
    verify_signed_action_token,
)
from app.features.contractor_automation.schemas import ContractorCompletionEvidenceItem
from app.features.contractor_automation.transports import extract_exif_metadata_from_image_bytes
from app.main import create_app


def _deg_to_dms_rationals(deg_abs: float) -> tuple[IFDRational, IFDRational, IFDRational]:
    d = int(deg_abs)
    rem_min = (deg_abs - d) * 60.0
    m = int(rem_min)
    s = (rem_min - m) * 60.0
    return (IFDRational(d, 1), IFDRational(m, 1), IFDRational(round(s * 10000), 10000))


def _make_jpeg_bytes(
    *,
    color: tuple[int, int, int] = (40, 120, 160),
    lat: float | None = None,
    lon: float | None = None,
    date_time_original: str | None = None,
    gps_date: str | None = None,
    gps_time: tuple[IFDRational, IFDRational, IFDRational] | None = None,
) -> bytes:
    img = Image.new("RGB", (64, 64), color=color)
    exif = Image.Exif()
    if date_time_original:
        exif[306] = date_time_original
        exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
        exif_ifd[36867] = date_time_original
    if lat is not None and lon is not None:
        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        gps_ifd[1] = "N" if lat >= 0 else "S"
        gps_ifd[2] = _deg_to_dms_rationals(abs(lat))
        gps_ifd[3] = "E" if lon >= 0 else "W"
        gps_ifd[4] = _deg_to_dms_rationals(abs(lon))
    if gps_date:
        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        gps_ifd[29] = gps_date
        if gps_time:
            gps_ifd[7] = gps_time
    buf = io.BytesIO()
    if lat is not None or date_time_original or gps_date:
        img.save(buf, format="JPEG", exif=exif.tobytes())
    else:
        img.save(buf, format="JPEG")
    return buf.getvalue()


def test_exif_gps_extraction_positive_negative_fallback_and_errors() -> None:
    # Nanded site (N, E) with DateTimeOriginal
    raw_ne = _make_jpeg_bytes(
        lat=19.166321,
        lon=77.310412,
        date_time_original="2026:12:31 10:15:30",
    )
    lat, lon, src, ts, integrity = extract_exif_metadata_from_image_bytes(raw_ne)
    assert src == "exif"
    assert integrity == "VALID"
    assert ts == "2026-12-31T10:15:30"
    assert lat is not None and abs(lat - 19.166321) < 1e-4
    assert lon is not None and abs(lon - 77.310412) < 1e-4

    # Southern / Western hemisphere (S, W) with GPSDateStamp fallback
    raw_sw = _make_jpeg_bytes(
        lat=-33.86882,
        lon=-122.419416,
        gps_date="2026:12:31",
        gps_time=(IFDRational(4, 1), IFDRational(30, 1), IFDRational(5, 1)),
    )
    lat_s, lon_w, src_s, ts_s, int_s = extract_exif_metadata_from_image_bytes(raw_sw)
    assert src_s == "exif"
    assert int_s == "VALID"
    assert ts_s == "2026-12-31T04:30:05"
    assert lat_s is not None and abs(lat_s - (-33.86882)) < 1e-4
    assert lon_w is not None and abs(lon_w - (-122.419416)) < 1e-4

    # Null Island (0, 0) rejected cleanly
    raw_zero = _make_jpeg_bytes(lat=0.0, lon=0.0)
    assert extract_exif_metadata_from_image_bytes(raw_zero)[2:] == ("unavailable", None, "GPS_INVALID_ZERO")

    # Missing EXIF
    raw_no_exif = _make_jpeg_bytes()
    assert extract_exif_metadata_from_image_bytes(raw_no_exif) == (
        None,
        None,
        "unavailable",
        None,
        "MISSING_EXIF",
    )

    # Corrupted bytes
    assert extract_exif_metadata_from_image_bytes(b"not-an-image")[4] == "CORRUPTED_OR_UNREADABLE"


def test_before_after_proximity_and_latest_selection() -> None:
    same = evaluate_before_after_proximity(
        before_lat=19.166321,
        before_lon=77.310412,
        after_lat=19.166500,
        after_lon=77.310500,
        max_radius_meters=150.0,
    )
    assert same.status == "MATCHED"
    assert same.flag_for_review is False
    assert same.distance_meters is not None and 15.0 < same.distance_meters < 30.0

    far = evaluate_before_after_proximity(
        before_lat=19.166321,
        before_lon=77.310412,
        after_lat=19.171000,
        after_lon=77.310412,
        max_radius_meters=150.0,
    )
    assert far.status == "OUTSIDE_RANGE"
    assert far.flag_for_review is True
    assert far.distance_meters is not None and far.distance_meters > 400.0

    missing_b = evaluate_before_after_proximity(
        before_lat=None, before_lon=None, after_lat=19.1665, after_lon=77.3105
    )
    assert missing_b.status == "MISSING_BEFORE_GPS"

    import uuid

    base_kw = dict(
        assignment_id=offline_sandbox.OFFLINE_SANDBOX_ASSIGNMENT_ID,
        grievance_id=offline_sandbox.OFFLINE_SANDBOX_GRIEVANCE_ID,
        verified_mime_type="image/jpeg",
        file_size_bytes=1234,
        sha256="abc",
        completion_notes="",
    )
    ev_before_rej = ContractorCompletionEvidenceItem(
        id=uuid.uuid4(),
        original_filename="old-bad-before.jpg",
        evidence_role="BEFORE",
        gps_latitude=10.0,
        gps_longitude=20.0,
        gps_source="exif",
        verification_status="REJECTED",
        submitted_at=datetime(2026, 12, 31, 9, 0, tzinfo=UTC),
        **base_kw,
    )
    ev_before_ok = ContractorCompletionEvidenceItem(
        id=uuid.uuid4(),
        original_filename="before.jpg",
        evidence_role="BEFORE",
        gps_latitude=19.166321,
        gps_longitude=77.310412,
        gps_source="exif",
        verification_status="PENDING_REVIEW",
        submitted_at=datetime(2026, 12, 31, 8, 0, tzinfo=UTC),
        **base_kw,
    )
    ev_after_ok = ContractorCompletionEvidenceItem(
        id=uuid.uuid4(),
        original_filename="after.jpg",
        evidence_role="AFTER",
        gps_latitude=19.166450,
        gps_longitude=77.310412,
        gps_source="exif",
        verification_status="PENDING_REVIEW",
        submitted_at=datetime(2026, 12, 31, 10, 0, tzinfo=UTC),
        **base_kw,
    )
    comp = select_latest_before_after_comparison(
        [ev_before_rej, ev_before_ok, ev_after_ok], max_radius_meters=150.0
    )
    assert comp is not None
    assert comp.before_filename == "before.jpg"
    assert comp.after_filename == "after.jpg"
    assert comp.status == "MATCHED"


def test_contractor_portal_token_mobile_sanitization_and_secret_mismatch() -> None:
    aid = "00000000-0000-0000-0000-00000000d001"
    secret = "super_secret_local_key_123456"
    tok = build_signed_action_token(
        secret=secret,
        purpose="contractor_portal",
        target_id=aid,
        ttl_seconds=3600,
    )
    # Trailing punctuation & zero-width space from mobile chat copy/paste
    dirty = f"\u200b{tok}.,)\u00a0"
    assert sanitize_action_token(dirty) == tok
    assert verify_signed_action_token(
        secret=secret,
        token=dirty,
        expected_purpose="contractor_portal",
        expected_target_id=aid.upper(),
    ) == (True, "OK")
    # Different secret (e.g. Render vs local .env) must fail cleanly
    assert verify_signed_action_token(
        secret="different_render_secret_99999",
        token=tok,
        expected_purpose="contractor_portal",
        expected_target_id=aid,
    ) == (False, "INVALID_SIGNATURE")


def test_offline_sandbox_disabled_in_production_and_works_in_dev() -> None:
    aid = str(offline_sandbox.OFFLINE_SANDBOX_ASSIGNMENT_ID)
    tok = offline_sandbox.issue_offline_sandbox_token()

    prod_app = create_app(Settings(app_env="production"))
    prod_client = TestClient(prod_app)
    r_prod = prod_client.get(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}?token={tok}"
    )
    assert r_prod.status_code == 404

    dev_app = create_app(Settings(app_env="development"))
    dev_client = TestClient(dev_app)

    # Reset cleanly before testing
    r_reset = dev_client.post(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}/reset",
        params={
            "token": tok,
            "site_latitude": 19.166321,
            "site_longitude": 77.310412,
            "max_radius_meters": 150,
            "clear_evidence": True,
        },
    )
    assert r_reset.status_code == 200

    # Bad token rejected
    r_bad = dev_client.get(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}?token=bad_token_12345"
    )
    assert r_bad.status_code == 403

    before_bytes = _make_jpeg_bytes(
        color=(180, 40, 40),
        lat=19.166321,
        lon=77.310412,
        date_time_original="2026:12:31 10:00:00",
    )
    after_near_bytes = _make_jpeg_bytes(
        color=(40, 180, 40),
        lat=19.166600,
        lon=77.310500,
        date_time_original="2026:12:31 11:00:00",
    )
    after_far_bytes = _make_jpeg_bytes(
        color=(40, 40, 180),
        lat=19.172000,
        lon=77.310412,
        date_time_original="2026:12:31 11:30:00",
    )

    up_b = dev_client.post(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}/evidence",
        data={"token": tok, "evidence_role": "BEFORE", "completion_notes": "Initial"},
        files={"file": ("before.jpg", before_bytes, "image/jpeg")},
    )
    assert up_b.status_code == 200
    b_json = up_b.json()
    assert b_json["gps_source"] == "exif"
    assert b_json["gps_verification_status"] == "WITHIN_RADIUS"
    assert b_json["exif_captured_at"] == "2026-12-31T10:00:00"

    up_a = dev_client.post(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}/evidence",
        data={"token": tok, "evidence_role": "AFTER", "completion_notes": "Done near"},
        files={"file": ("after-near.jpg", after_near_bytes, "image/jpeg")},
    )
    assert up_a.status_code == 200

    view = dev_client.get(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}?token={tok}"
    ).json()
    comp = view["before_after_comparison"]
    assert comp["status"] == "MATCHED"
    assert comp["distance_meters"] is not None and 25.0 < comp["distance_meters"] < 40.0

    # Preview endpoint returns sanitized image bytes
    prev = dev_client.get(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}/evidence/{b_json['id']}/preview?token={tok}"
    )
    assert prev.status_code == 200
    assert prev.headers["content-type"] == "image/jpeg"

    # Uploading a far AFTER photo flips comparison to OUTSIDE_RANGE
    up_far = dev_client.post(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}/evidence",
        data={"token": tok, "evidence_role": "AFTER", "completion_notes": "Far away"},
        files={"file": ("after-far.jpg", after_far_bytes, "image/jpeg")},
    )
    assert up_far.status_code == 200
    assert up_far.json()["gps_verification_status"] == "OUTSIDE_RADIUS"

    view_far = dev_client.get(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}?token={tok}"
    ).json()
    assert view_far["before_after_comparison"]["status"] == "OUTSIDE_RANGE"
    assert view_far["before_after_comparison"]["distance_meters"] > 500.0

    # Clean up sandbox memory after test
    dev_client.post(
        f"/api/v1/contractor-portal/offline-sandbox/assignments/{aid}/reset",
        params={"token": tok, "clear_evidence": True},
    )
