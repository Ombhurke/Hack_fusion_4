"""Tests for #1 Desk-Closure EXIF GPS & Timestamp Proof Verification."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from app.features.status_transitions.schemas import TransitionRequest
from app.features.status_transitions.service import apply_status_transition_in_tx
from app.services.closure_proof_service import verify_closure_photo_bytes


def _make_jpeg_with_exif(
    *,
    lat: float | None = None,
    lon: float | None = None,
    captured_at: datetime | None = None,
) -> bytes:
    img = Image.new("RGB", (64, 64), color=(120, 180, 90))
    exif = Image.Exif()
    if captured_at is not None:
        exif[306] = captured_at.strftime("%Y:%m:%d %H:%M:%S")
    if lat is not None and lon is not None:
        def _to_dms(val: float) -> tuple[IFDRational, IFDRational, IFDRational]:
            av = abs(val)
            deg = int(av)
            rem = (av - deg) * 60.0
            mins = int(rem)
            secs = round((rem - mins) * 60.0 * 100)
            return (IFDRational(deg, 1), IFDRational(mins, 1), IFDRational(secs, 100))

        exif[34853] = {
            1: "N" if lat >= 0 else "S",
            2: _to_dms(lat),
            3: "E" if lon >= 0 else "W",
            4: _to_dms(lon),
        }
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def test_closure_proof_verified_onsite_and_fresh() -> None:
    filed_at = datetime(2026, 12, 24, 9, 0, 0, tzinfo=UTC)
    photo_time = filed_at + timedelta(hours=2)
    raw = _make_jpeg_with_exif(lat=19.1616, lon=77.3113, captured_at=photo_time)

    status_code, dist_m, captured, needs_review, summary = verify_closure_photo_bytes(
        raw,
        grievance_lat=19.1615,
        grievance_lon=77.3112,
        grievance_created_at=filed_at,
    )
    assert status_code == "VERIFIED_ONSITE"
    assert dist_m is not None and dist_m < 50
    assert captured == photo_time
    assert needs_review is False
    assert "Verified On-Site" in summary


def test_closure_proof_flags_offsite_photo() -> None:
    filed_at = datetime(2026, 12, 24, 9, 0, 0, tzinfo=UTC)
    raw = _make_jpeg_with_exif(
        lat=19.1900,
        lon=77.3500,
        captured_at=filed_at + timedelta(hours=1),
    )

    status_code, dist_m, _, needs_review, _ = verify_closure_photo_bytes(
        raw,
        grievance_lat=19.1615,
        grievance_lon=77.3112,
        grievance_created_at=filed_at,
    )
    assert status_code == "FLAGGED_OFFSITE"
    assert dist_m is not None and dist_m > 150
    assert needs_review is True


def test_closure_proof_flags_stale_old_photo() -> None:
    filed_at = datetime(2026, 12, 24, 9, 0, 0, tzinfo=UTC)
    raw = _make_jpeg_with_exif(
        lat=19.1615,
        lon=77.3112,
        captured_at=filed_at - timedelta(days=10),
    )

    status_code, _, _, needs_review, _ = verify_closure_photo_bytes(
        raw,
        grievance_lat=19.1615,
        grievance_lon=77.3112,
        grievance_created_at=filed_at,
    )
    assert status_code == "FLAGGED_STALE_PHOTO"
    assert needs_review is True


def test_closure_proof_flags_missing_exif() -> None:
    raw = _make_jpeg_with_exif(lat=None, lon=None, captured_at=None)
    status_code, dist_m, _, needs_review, _ = verify_closure_photo_bytes(
        raw,
        grievance_lat=19.1615,
        grievance_lon=77.3112,
        grievance_created_at=datetime(2026, 12, 24, 9, 0, 0, tzinfo=UTC),
    )
    assert status_code == "MISSING_EXIF_METADATA"
    assert dist_m is None
    assert needs_review is True


def test_officer_resolved_transition_auto_routes_to_supervisor_when_proof_flagged() -> None:
    grievance_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    now = datetime.now(UTC)

    mock_conn = MagicMock()
    cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = cur
    cur.fetchone.side_effect = [
        (
            grievance_id,
            "GRV-2026-0777",
            "IN_PROGRESS",
            2,
            True,
            None,
            None,
            uuid.uuid4(),
            uuid.uuid4(),
            False,
        ),
        (3, now),
        (uuid.uuid4(),),
    ]
    mock_conn.execute.return_value.fetchone.return_value = ("CLOSURE_PROOF_FLAGGED",)

    res = apply_status_transition_in_tx(
        mock_conn,
        grievance_lookup_sql="g.id = %s",
        grievance_lookup_val=grievance_id,
        actor_user_id=actor_id,
        actor_role="officer",
        payload=TransitionRequest(
            to_status="RESOLVED",
            reason_code="WORK_DONE",
            safe_note="Fixed pipe",
            expected_version=2,
        ),
    )

    assert res.to_status == "RESOLUTION_PENDING_REVIEW"
