"""Strictly local, in-memory contractor portal sandbox for offline EXIF GPS testing.

Safety invariants:
- Refuses all requests (HTTP 404) when `APP_ENV == "production"`.
- Zero Supabase DB connections, zero Storage uploads, zero WhatsApp/Email/Voice calls.
- Runs the real EXIF extractor, image validator/stripper, site proximity check,
  and BEFORE <-> AFTER pairwise distance comparison on real uploaded photographs.
"""

from __future__ import annotations

import hashlib
import math
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import HTTPException, status

from app.core.config import Settings
from app.features.contractor_automation.safety_helpers import (
    build_google_maps_url,
    build_signed_action_token,
    evaluate_gps_proximity,
    sanitize_action_token,
    select_latest_before_after_comparison,
    verify_signed_action_token,
)
from app.features.contractor_automation.schemas import (
    AssignmentLifecycleState,
    BeforeAfterLocationComparison,
    ContractorAssignmentItem,
    ContractorCompletionEvidenceItem,
    ContractorPortalAssignmentView,
    ContractorRespondRequest,
)
from app.features.contractor_automation.transports import (
    extract_exif_metadata_from_image_bytes,
)
from app.services.evidence_validation import (
    CAMERA_PHOTO_MAX_UPLOAD_MB,
    EvidenceValidationError,
    validate_lifecycle_media_payload,
)

OFFLINE_SANDBOX_ASSIGNMENT_ID = uuid.UUID("00000000-0000-0000-0000-00000000d001")
OFFLINE_SANDBOX_GRIEVANCE_ID = uuid.UUID("00000000-0000-0000-0000-00000000e001")
OFFLINE_SANDBOX_DEPT_ID = uuid.UUID("00000000-0000-0000-0000-00000000c001")
OFFLINE_SANDBOX_CONTACT_ID = uuid.UUID("00000000-0000-0000-0000-00000000b001")
_SANDBOX_DEV_SECRET = "loksuno-offline-local-sandbox-secret-2026"
_MAX_SANDBOX_PHOTOS = 20

# Default Nanded city center test pin (can be updated via /reset for live field testing)
DEFAULT_SANDBOX_SITE_LAT = 19.166321
DEFAULT_SANDBOX_SITE_LON = 77.310412


@dataclass
class _SandboxState:
    assignment_status: AssignmentLifecycleState = "IN_PROGRESS"
    case_latitude: float | None = DEFAULT_SANDBOX_SITE_LAT
    case_longitude: float | None = DEFAULT_SANDBOX_SITE_LON
    max_radius_meters: float = 150.0
    location_label: str = "Local Test Site, Nanded (offline sandbox)"
    confirmation_decision_note: str | None = "Accepted for offline GPS & EXIF photo test."
    confirmed_at: datetime | None = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    evidence: list[ContractorCompletionEvidenceItem] = field(default_factory=list)
    image_blobs: dict[str, tuple[bytes, str]] = field(default_factory=dict)


_LOCK = threading.Lock()
_STATE = _SandboxState()


def _require_non_production(settings: Settings) -> None:
    if (settings.app_env or "").strip().lower() == "production":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Offline sandbox is disabled in production.",
        )


def issue_offline_sandbox_token(*, ttl_seconds: int = 86_400 * 30) -> str:
    """Issue a deterministic-secret HMAC token for the offline local contractor test link."""
    return build_signed_action_token(
        secret=_SANDBOX_DEV_SECRET,
        purpose="contractor_portal",
        target_id=str(OFFLINE_SANDBOX_ASSIGNMENT_ID),
        epoch=1,
        ttl_seconds=ttl_seconds,
    )


def _require_sandbox_assignment_and_token(
    assignment_id: uuid.UUID,
    token: str | None,
) -> None:
    if assignment_id != OFFLINE_SANDBOX_ASSIGNMENT_ID:
        raise HTTPException(status_code=404, detail="Sandbox assignment not found.")
    cleaned = sanitize_action_token(token)
    if not cleaned:
        raise HTTPException(status_code=401, detail="Confirmation token is required.")
    ok, reason = verify_signed_action_token(
        secret=_SANDBOX_DEV_SECRET,
        token=cleaned,
        expected_purpose="contractor_portal",
        expected_target_id=str(OFFLINE_SANDBOX_ASSIGNMENT_ID),
    )
    if not ok:
        raise HTTPException(
            status_code=403,
            detail=f"Invalid confirmation token ({reason}).",
        )


def _comparison_dto(
    evidence: list[ContractorCompletionEvidenceItem],
    max_radius_meters: float,
) -> BeforeAfterLocationComparison | None:
    raw = select_latest_before_after_comparison(evidence, max_radius_meters=max_radius_meters)
    return BeforeAfterLocationComparison(**asdict(raw)) if raw is not None else None


def _build_portal_view(state: _SandboxState) -> ContractorPortalAssignmentView:
    today = date.today()
    now = datetime.now(UTC)
    comp = _comparison_dto(state.evidence, state.max_radius_meters)
    return ContractorPortalAssignmentView(
        assignment_id=OFFLINE_SANDBOX_ASSIGNMENT_ID,
        tracking_ref="LS-TEST-OFFLINE",
        grievance_title="Offline EXIF GPS & Before/After Verification Test",
        grievance_summary=(
            "Local sandbox assignment for testing real photo GPS extraction, "
            "site proximity range, and BEFORE-to-AFTER distance with zero cloud writes."
        ),
        location_label=state.location_label,
        case_latitude=state.case_latitude,
        case_longitude=state.case_longitude,
        google_maps_url=build_google_maps_url(state.case_latitude, state.case_longitude),
        max_gps_distance_meters=state.max_radius_meters,
        department_name="Local Test Works Cell",
        contractor_name="Offline Tester",
        assignment_status=state.assignment_status,
        work_instructions=(
            "Upload one BEFORE photo and one AFTER photo taken with Location enabled "
            "in your camera. Compare the extracted coordinates and distance between photos."
        ),
        visit_date=today,
        visit_window_start=time(9, 0),
        visit_window_end=time(18, 0),
        resolution_deadline=now + timedelta(hours=24),
        confirmation_deadline=now + timedelta(hours=4),
        confirmation_decision_note=state.confirmation_decision_note,
        confirmed_at=state.confirmed_at,
        evidence=list(state.evidence),
        before_after_comparison=comp,
    )


def _build_assignment_item(state: _SandboxState) -> ContractorAssignmentItem:
    today = date.today()
    now = datetime.now(UTC)
    comp = _comparison_dto(state.evidence, state.max_radius_meters)
    return ContractorAssignmentItem(
        id=OFFLINE_SANDBOX_ASSIGNMENT_ID,
        grievance_id=OFFLINE_SANDBOX_GRIEVANCE_ID,
        tracking_ref="LS-TEST-OFFLINE",
        grievance_title="Offline EXIF GPS & Before/After Verification Test",
        grievance_summary="Local sandbox assignment (zero database or messaging writes).",
        location_label=state.location_label,
        department_id=OFFLINE_SANDBOX_DEPT_ID,
        department_name="Local Test Works Cell",
        contractor_contact_id=OFFLINE_SANDBOX_CONTACT_ID,
        contractor_name="Offline Tester",
        contractor_field_team="Sandbox Unit",
        contractor_email_masked="te***@local.test",
        contractor_phone_masked="+9100***0000",
        field_visit_schedule_id=None,
        assignment_status=state.assignment_status,
        work_instructions="Upload BEFORE and AFTER photos to inspect EXIF GPS and range match.",
        visit_date=today,
        visit_window_start=time(9, 0),
        visit_window_end=time(18, 0),
        resolution_deadline=now + timedelta(hours=24),
        confirmation_deadline=now + timedelta(hours=4),
        confirmation_decision_note=state.confirmation_decision_note,
        confirmed_at=state.confirmed_at,
        started_at=state.started_at,
        completed_at=state.completed_at,
        reassigned_from_id=None,
        phone_fallback_attempts=0,
        phone_fallback_max_attempts=0,
        phone_fallback_next_at=None,
        phone_fallback_last_status=None,
        confirmation_link_preview=None,
        communications=[],
        evidence=list(state.evidence),
        before_after_comparison=comp,
        created_at=state.created_at,
        updated_at=state.updated_at,
    )


def get_offline_sandbox_assignment(
    assignment_id: uuid.UUID,
    token: str,
    settings: Settings,
) -> ContractorPortalAssignmentView:
    """Return the in-memory offline sandbox assignment view."""
    _require_non_production(settings)
    _require_sandbox_assignment_and_token(assignment_id, token)
    with _LOCK:
        return _build_portal_view(_STATE)


def respond_offline_sandbox_assignment(
    assignment_id: uuid.UUID,
    payload: ContractorRespondRequest,
    settings: Settings,
) -> ContractorAssignmentItem:
    """Apply ACCEPT / REJECT / START_WORK in memory for offline testing."""
    _require_non_production(settings)
    _require_sandbox_assignment_and_token(assignment_id, payload.token)
    now = datetime.now(UTC)
    with _LOCK:
        if payload.decision == "ACCEPT":
            _STATE.assignment_status = "ACCEPTED"
            _STATE.confirmed_at = now
        elif payload.decision == "REJECT":
            _STATE.assignment_status = "REJECTED"
        elif payload.decision == "START_WORK":
            _STATE.assignment_status = "IN_PROGRESS"
            _STATE.started_at = now
        if payload.note.strip():
            _STATE.confirmation_decision_note = payload.note.strip()[:500]
        _STATE.updated_at = now
        return _build_assignment_item(_STATE)


def upload_offline_sandbox_evidence(
    *,
    assignment_id: uuid.UUID,
    token: str,
    filename: str | None,
    content_type: str | None,
    raw_bytes: bytes,
    completion_notes: str,
    evidence_role: str,
    device_latitude: float | None,
    device_longitude: float | None,
    settings: Settings,
) -> ContractorCompletionEvidenceItem:
    """Run real EXIF GPS extraction, sanitization, and distance checks strictly in memory."""
    _require_non_production(settings)
    _require_sandbox_assignment_and_token(assignment_id, token)
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Uploaded photo cannot be empty.")
    norm_role = "BEFORE" if str(evidence_role or "AFTER").strip().upper() == "BEFORE" else "AFTER"
    if (device_latitude is None) != (device_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Both device latitude and longitude are required when sending GPS coordinates.",
        )
    if device_latitude is not None and device_longitude is not None:
        if (
            not math.isfinite(float(device_latitude))
            or not math.isfinite(float(device_longitude))
            or not (-90.0 <= float(device_latitude) <= 90.0)
            or not (-180.0 <= float(device_longitude) <= 180.0)
        ):
            raise HTTPException(status_code=422, detail="Invalid GPS coordinate bounds.")

    # Step 1: extract raw EXIF GPS & capture timestamp BEFORE Pillow strips metadata.
    exif_lat, exif_lon, gps_source, exif_captured_at, exif_integrity = (
        extract_exif_metadata_from_image_bytes(raw_bytes)
    )
    if exif_lat is None and device_latitude is not None and device_longitude is not None:
        exif_lat = round(float(device_latitude), 6)
        exif_lon = round(float(device_longitude), 6)
        gps_source = "device_reported"

    # Step 2: run the exact production image validation + metadata stripping pipeline.
    try:
        validated = validate_lifecycle_media_payload(
            raw_bytes=raw_bytes,
            raw_filename=filename,
            declared_mime_type=content_type,
            purpose="RESOLUTION_EVIDENCE",
            grievance_id=OFFLINE_SANDBOX_GRIEVANCE_ID,
            scope_id=OFFLINE_SANDBOX_ASSIGNMENT_ID,
            max_image_size_mb=settings.resolution_image_max_file_size_mb,
            max_upload_size_mb=CAMERA_PHOTO_MAX_UPLOAD_MB,
            max_image_dimension_px=settings.resolution_image_max_dimension_px,
            video_enabled=False,
            max_video_size_mb=settings.resolution_video_max_file_size_mb,
        )
    except EvidenceValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Keep the original SHA-256 note or sanitized SHA-256 (matching production service.py).
    sha_hex = validated.sha256 or hashlib.sha256(validated.sanitized_bytes).hexdigest()
    now = datetime.now(UTC)
    ev_id = uuid.uuid4()

    with _LOCK:
        if len(_STATE.evidence) >= _MAX_SANDBOX_PHOTOS:
            raise HTTPException(
                status_code=409,
                detail="Offline sandbox holds up to 20 photos. Click Reset test to clear.",
            )
        prox = evaluate_gps_proximity(
            photo_lat=exif_lat,
            photo_lon=exif_lon,
            case_lat=_STATE.case_latitude,
            case_lon=_STATE.case_longitude,
            max_radius_meters=_STATE.max_radius_meters,
        )
        dup_warning: str | None = None
        if any(ev.sha256 == sha_hex for ev in _STATE.evidence):
            dup_warning = "DUPLICATE_PREVIOUS_COMPLETION_PHOTO"

        item = ContractorCompletionEvidenceItem(
            id=ev_id,
            assignment_id=OFFLINE_SANDBOX_ASSIGNMENT_ID,
            grievance_id=OFFLINE_SANDBOX_GRIEVANCE_ID,
            original_filename=validated.original_filename,
            verified_mime_type=validated.verified_mime_type,
            file_size_bytes=validated.file_size_bytes,
            sha256=sha_hex,
            gps_latitude=exif_lat,
            gps_longitude=exif_lon,
            gps_source=gps_source,  # type: ignore[arg-type]
            gps_distance_meters=prox.distance_meters,
            gps_verification_status=prox.status,
            evidence_role=norm_role,  # type: ignore[arg-type]
            exif_captured_at=exif_captured_at,
            exif_integrity_status=exif_integrity,
            duplicate_match_warning=dup_warning,
            completion_notes=completion_notes.strip()[:500],
            verification_status="PENDING_REVIEW",
            review_reason=None,
            reviewed_at=None,
            submitted_at=now,
        )
        _STATE.evidence.insert(0, item)
        _STATE.image_blobs[str(ev_id)] = (validated.sanitized_bytes, validated.verified_mime_type)
        if norm_role == "AFTER":
            _STATE.assignment_status = "COMPLETED"
            _STATE.completed_at = _STATE.completed_at or now
        _STATE.updated_at = now
        return item


def get_offline_sandbox_preview(
    assignment_id: uuid.UUID,
    evidence_id: uuid.UUID,
    token: str,
    settings: Settings,
) -> tuple[bytes, str]:
    """Return the in-memory sanitized bytes for previewing uploaded sandbox images."""
    _require_non_production(settings)
    _require_sandbox_assignment_and_token(assignment_id, token)
    with _LOCK:
        blob = _STATE.image_blobs.get(str(evidence_id))
    if blob is None:
        raise HTTPException(status_code=404, detail="Sandbox preview image not found.")
    return blob


def reset_offline_sandbox(
    assignment_id: uuid.UUID,
    token: str,
    settings: Settings,
    *,
    site_latitude: float | None = None,
    site_longitude: float | None = None,
    max_radius_meters: float | None = None,
    clear_evidence: bool = True,
) -> ContractorPortalAssignmentView:
    """Reset offline sandbox photos or update the reference site coordinates."""
    _require_non_production(settings)
    _require_sandbox_assignment_and_token(assignment_id, token)
    if (site_latitude is None) != (site_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Provide both site_latitude and site_longitude together.",
        )
    if site_latitude is not None and site_longitude is not None:
        if not (-90.0 <= float(site_latitude) <= 90.0 and -180.0 <= float(site_longitude) <= 180.0):
            raise HTTPException(status_code=422, detail="Site coordinates out of valid bounds.")
    if max_radius_meters is not None and not (10.0 <= float(max_radius_meters) <= 5000.0):
        raise HTTPException(
            status_code=422,
            detail="Allowed GPS range must be between 10 m and 5000 m.",
        )
    with _LOCK:
        if clear_evidence:
            _STATE.evidence.clear()
            _STATE.image_blobs.clear()
            _STATE.assignment_status = "IN_PROGRESS"
            _STATE.completed_at = None
        if site_latitude is not None and site_longitude is not None:
            _STATE.case_latitude = round(float(site_latitude), 6)
            _STATE.case_longitude = round(float(site_longitude), 6)
            _STATE.location_label = (
                f"Custom Test Site ({_STATE.case_latitude:.6f}, {_STATE.case_longitude:.6f})"
            )
            # Re-evaluate existing evidence proximity against the updated pin.
            recomputed: list[ContractorCompletionEvidenceItem] = []
            for ev in _STATE.evidence:
                prox = evaluate_gps_proximity(
                    photo_lat=ev.gps_latitude,
                    photo_lon=ev.gps_longitude,
                    case_lat=_STATE.case_latitude,
                    case_lon=_STATE.case_longitude,
                    max_radius_meters=(
                        float(max_radius_meters)
                        if max_radius_meters is not None
                        else _STATE.max_radius_meters
                    ),
                )
                recomputed.append(
                    ev.model_copy(
                        update={
                            "gps_distance_meters": prox.distance_meters,
                            "gps_verification_status": prox.status,
                        }
                    )
                )
            _STATE.evidence = recomputed
        if max_radius_meters is not None:
            _STATE.max_radius_meters = float(max_radius_meters)
        _STATE.updated_at = datetime.now(UTC)
        return _build_portal_view(_STATE)


def get_offline_sandbox_links(base_url: str = "http://127.0.0.1:5173") -> dict[str, Any]:
    """Helper for local CLI scripts to print ready-to-open sandbox test URLs."""
    tok = issue_offline_sandbox_token()
    clean_base = base_url.rstrip("/")
    return {
        "assignment_id": str(OFFLINE_SANDBOX_ASSIGNMENT_ID),
        "token": tok,
        "url": f"{clean_base}/contractor/respond?assignment={OFFLINE_SANDBOX_ASSIGNMENT_ID}&token={tok}&sandbox=1",
    }
