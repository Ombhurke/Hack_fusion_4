"""Pre-strip EXIF GPS & timestamp verification for staff closure proof (#1).

Verifies in memory BEFORE Pillow strips EXIF metadata that a staff closure
photo was captured on-site (within 150m of the grievance pin) and after the
grievance was filed. Strips EXIF before storing in private Storage, never
logs raw photo GPS coordinates, and flags off-site/stale/EXIF-missing proofs
for Supervisor Review.
"""

from __future__ import annotations

import io
import math
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import HTTPException, status
from PIL import ExifTags, Image
from pydantic import BaseModel

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event, staff_actor_kind
from app.services import evidence_service
from app.services.evidence_service import StorageGateway

VerificationStatus = Literal[
    "VERIFIED_ONSITE",
    "FLAGGED_OFFSITE",
    "FLAGGED_STALE_PHOTO",
    "MISSING_EXIF_METADATA",
]

MAX_ONSITE_DISTANCE_METERS = 150
CLOCK_SKEW_TOLERANCE = timedelta(minutes=5)

_GPS_TAG_ID = 34853
_EXIF_IFD_TAG_ID = 34665
_DATETIME_ORIGINAL_TAG = 36867
_DATETIME_DIGITIZED_TAG = 36868
_DATETIME_TAG = 306


class ClosureProofVerificationResponse(BaseModel):
    """Result of in-memory pre-strip closure photo verification."""

    grievance_id: uuid.UUID
    attachment_id: uuid.UUID
    verification_status: VerificationStatus
    distance_meters: int | None = None
    captured_at: datetime | None = None
    requires_supervisor_review: bool
    exif_stripped: bool = True
    summary: str


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_radius_m = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return earth_radius_m * c


def _rational_to_float(val: object) -> float:
    if isinstance(val, tuple) and len(val) == 2:
        num, den = val
        return float(num) / float(den) if den else 0.0
    return float(val)  # type: ignore[arg-type]


def _dms_to_decimal(dms: object, ref: object) -> float | None:
    if not isinstance(dms, (tuple, list)) or len(dms) != 3:
        return None
    deg = _rational_to_float(dms[0])
    minutes = _rational_to_float(dms[1])
    seconds = _rational_to_float(dms[2])
    decimal = deg + minutes / 60.0 + seconds / 3600.0
    ref_str = str(ref or "").strip().upper()
    if ref_str in {"S", "W"}:
        decimal = -abs(decimal)
    return decimal


def _extract_raw_exif(raw_bytes: bytes) -> tuple[float | None, float | None, datetime | None]:
    """Read raw GPS coordinates and capture timestamp from image EXIF in memory."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            exif = img.getexif()
            if not exif:
                return None, None, None

            # Parse capture timestamp (prefer DateTimeOriginal in ExifIFD)
            captured_at: datetime | None = None
            raw_dt: object = None
            try:
                exif_ifd = exif.get_ifd(_EXIF_IFD_TAG_ID)
            except Exception:
                exif_ifd = {}
            if isinstance(exif_ifd, dict):
                raw_dt = exif_ifd.get(_DATETIME_ORIGINAL_TAG) or exif_ifd.get(
                    _DATETIME_DIGITIZED_TAG
                )
            if raw_dt is None:
                raw_dt = exif.get(_DATETIME_TAG)
            if isinstance(raw_dt, bytes):
                raw_dt = raw_dt.decode("ascii", errors="ignore")
            if isinstance(raw_dt, str) and raw_dt.strip():
                try:
                    naive = datetime.strptime(raw_dt.strip()[:19], "%Y:%m:%d %H:%M:%S")
                    captured_at = naive.replace(tzinfo=UTC)
                except ValueError:
                    captured_at = None

            # Parse GPSInfo IFD
            try:
                gps_ifd = exif.get_ifd(_GPS_TAG_ID)
            except Exception:
                gps_ifd = {}
            if not isinstance(gps_ifd, dict) or not gps_ifd:
                return None, None, captured_at

            named_gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
            lat = _dms_to_decimal(named_gps.get("GPSLatitude"), named_gps.get("GPSLatitudeRef"))
            lon = _dms_to_decimal(named_gps.get("GPSLongitude"), named_gps.get("GPSLongitudeRef"))
            return lat, lon, captured_at
    except Exception:
        return None, None, None


def verify_closure_photo_bytes(
    raw_bytes: bytes,
    *,
    grievance_lat: float | None,
    grievance_lon: float | None,
    grievance_created_at: datetime,
    max_distance_meters: int = MAX_ONSITE_DISTANCE_METERS,
) -> tuple[VerificationStatus, int | None, datetime | None, bool, str]:
    """Verify EXIF GPS & timestamp against grievance location and filing time."""
    photo_lat, photo_lon, captured_at = _extract_raw_exif(raw_bytes)

    if photo_lat is None or photo_lon is None or captured_at is None:
        return (
            "MISSING_EXIF_METADATA",
            None,
            captured_at,
            True,
            "Photo is missing GPS or capture-time EXIF metadata (e.g. gallery/WhatsApp image). Routed to Supervisor Review.",
        )

    # Timestamp check: must be captured after grievance filing (with tolerance)
    filing_utc = (
        grievance_created_at.astimezone(UTC)
        if grievance_created_at.tzinfo is not None
        else grievance_created_at.replace(tzinfo=UTC)
    )
    if captured_at < (filing_utc - CLOCK_SKEW_TOLERANCE):
        return (
            "FLAGGED_STALE_PHOTO",
            None,
            captured_at,
            True,
            "Flagged: Photo capture timestamp is earlier than grievance filing time (possible old photo). Routed to Supervisor Review.",
        )

    if grievance_lat is None or grievance_lon is None:
        return (
            "VERIFIED_ONSITE",
            None,
            captured_at,
            False,
            "Photo timestamp verified after grievance filing (grievance has no GPS pin to compare).",
        )

    dist_m = round(_haversine_meters(grievance_lat, grievance_lon, photo_lat, photo_lon))
    if dist_m > max_distance_meters:
        return (
            "FLAGGED_OFFSITE",
            dist_m,
            captured_at,
            True,
            f"Flagged: Photo was captured {dist_m}m away from the grievance location (limit {max_distance_meters}m). Routed to Supervisor Review.",
        )

    return (
        "VERIFIED_ONSITE",
        dist_m,
        captured_at,
        False,
        f"Verified On-Site: Captured {dist_m}m from grievance pin after filing.",
    )


def upload_and_verify_closure_proof(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    *,
    raw_bytes: bytes,
    filename: str,
    content_type: str | None,
    settings: Settings,
    storage_gateway: StorageGateway,
) -> ClosureProofVerificationResponse:
    """Verify closure photo EXIF in memory, strip EXIF, store safely, and record audit event."""
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded closure proof image is empty.",
        )

    with open_rls_transaction(actor.user_id, settings) as conn:
        # Verify active staff role and grievance visibility under RLS
        role_row = conn.execute(
            """
            SELECT role
            FROM app.staff_assignments
            WHERE user_id = %s AND is_active = true AND role IN ('officer', 'supervisor', 'admin')
            LIMIT 1;
            """,
            (actor.user_id,),
        ).fetchone()
        if role_row is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active officer or supervisor role required.",
            )
        actor_role = str(role_row[0])

        parsed_id: uuid.UUID | None = None
        try:
            parsed_id = uuid.UUID(ref_or_id)
        except ValueError:
            parsed_id = None

        g_row = conn.execute(
            """
            SELECT
                g.id,
                g.created_at,
                CASE
                    WHEN gl.exact_point IS NOT NULL
                        THEN extensions.ST_Y(gl.exact_point::extensions.geometry)
                    ELSE NULL
                END AS lat,
                CASE
                    WHEN gl.exact_point IS NOT NULL
                        THEN extensions.ST_X(gl.exact_point::extensions.geometry)
                    ELSE NULL
                END AS lon
            FROM app.grievances g
            LEFT JOIN app.grievance_locations gl ON gl.grievance_id = g.id
            WHERE g.id = %s OR g.tracking_ref = %s
            LIMIT 1;
            """,
            (parsed_id, ref_or_id),
        ).fetchone()
        if g_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )

        grievance_id: uuid.UUID = g_row[0]
        created_at: datetime = g_row[1]
        g_lat = float(g_row[2]) if g_row[2] is not None else None
        g_lon = float(g_row[3]) if g_row[3] is not None else None

    # 1. Verify raw EXIF in memory BEFORE stripping
    ver_status, dist_m, captured_at, needs_review, summary = verify_closure_photo_bytes(
        raw_bytes,
        grievance_lat=g_lat,
        grievance_lon=g_lon,
        grievance_created_at=created_at,
    )

    # 2. Validate, strip EXIF, and store safe derivative
    validated = evidence_service.validate_and_prepare_upload(
        raw_bytes=raw_bytes,
        declared_filename=filename,
        declared_mime_type=content_type,
        settings=settings,
    )
    if not validated.verified_mime_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Closure proof must be a JPG, PNG, or WebP image.",
        )

    attachment_id = uuid.uuid4()
    storage_key = f"closure-proof/{grievance_id}/{attachment_id}-{validated.safe_filename}"
    storage_gateway.upload_bytes(
        bucket=settings.evidence_storage_bucket,
        object_key=storage_key,
        content=validated.safe_bytes,
        mime_type=validated.verified_mime_type,
    )

    with open_rls_transaction(actor.user_id, settings) as conn:
        conn.execute(
            """
            INSERT INTO app.grievance_attachments (
                id,
                grievance_id,
                uploaded_by,
                storage_bucket,
                storage_object_key,
                original_filename,
                declared_mime_type,
                verified_mime_type,
                file_size_bytes,
                sha256,
                scan_status,
                visibility,
                exif_stripped
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'SCAN_UNAVAILABLE', 'CASE_RESTRICTED', %s);
            """,
            (
                attachment_id,
                grievance_id,
                actor.user_id,
                settings.evidence_storage_bucket,
                storage_key,
                validated.safe_filename,
                content_type or validated.verified_mime_type,
                validated.verified_mime_type,
                validated.byte_size,
                validated.sha256,
                validated.exif_stripped,
            ),
        )
        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=grievance_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="CLOSURE_PROOF_FLAGGED" if needs_review else "CLOSURE_PROOF_VERIFIED",
                target_table="app.grievance_attachments",
                target_id=str(attachment_id),
                outcome="SUCCEEDED",
                safe_metadata={
                    "verification_status": ver_status,
                    "distance_meters": dist_m,
                    "requires_supervisor_review": needs_review,
                },
            ),
        )

    return ClosureProofVerificationResponse(
        grievance_id=grievance_id,
        attachment_id=attachment_id,
        verification_status=ver_status,
        distance_meters=dist_m,
        captured_at=captured_at,
        requires_supervisor_review=needs_review,
        exif_stripped=validated.exif_stripped,
        summary=summary,
    )
