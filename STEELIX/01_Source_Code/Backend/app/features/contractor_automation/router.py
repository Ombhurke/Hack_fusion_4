"""API routes for Group 3 Contractor Assignment, Portal, Webhook & Verification."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.contractor_automation import offline_sandbox, service
from app.features.contractor_automation.schemas import (
    ContractorAssignmentItem,
    ContractorCompletionEvidenceItem,
    ContractorPortalAssignmentView,
    ContractorRespondRequest,
    ContractorWorkspaceResponse,
    CreateContractorAssignmentRequest,
    OfficerProofAssessment,
    OfficerVerifyEvidenceRequest,
    ReassignContractorRequest,
    SweepTimeoutsResponse,
)
from app.features.contractor_automation.transports import validate_twilio_signature
from app.features.officer_dashboard.service import resolve_staff_scopes
from app.services.evidence_service import read_bounded_upload
from app.services.evidence_validation import CAMERA_PHOTO_MAX_UPLOAD_MB

router = APIRouter(tags=["contractor-automation"])


@router.get("/officer/contractor-assignments", response_model=ContractorWorkspaceResponse)
def read_contractor_workspace(
    department_id: uuid.UUID | None = Query(default=None),
    grievance_ref_or_id: str | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorWorkspaceResponse:
    """Officer/Admin workspace summary, channel readiness, assignments, and delivery logs."""
    return service.get_contractor_workspace(
        actor,
        settings,
        department_id=department_id,
        grievance_ref_or_id=grievance_ref_or_id,
    )


@router.post(
    "/officer/contractor-assignments",
    response_model=ContractorAssignmentItem,
    status_code=status.HTTP_201_CREATED,
)
def create_assignment_route(
    payload: CreateContractorAssignmentRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorAssignmentItem:
    """Assign an active contractor and trigger multi-channel Email+WhatsApp dispatch."""
    return service.create_contractor_assignment(actor, payload, settings)


@router.post(
    "/officer/contractor-assignments/{assignment_id}/reassign",
    response_model=ContractorAssignmentItem,
)
def reassign_contractor_route(
    assignment_id: uuid.UUID,
    payload: ReassignContractorRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorAssignmentItem:
    """Reassign an assignment to another eligible contractor & update notifications."""
    return service.reassign_contractor(actor, assignment_id, payload, settings)


@router.post(
    "/officer/contractor-assignments/{assignment_id}/respond",
    response_model=ContractorAssignmentItem,
)
def staff_respond_assignment_route(
    assignment_id: uuid.UUID,
    payload: ContractorRespondRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorAssignmentItem:
    """Authorized staff endpoint to record confirmation/progress on an assignment."""
    return service.respond_with_token_or_staff(
        assignment_id=assignment_id, payload=payload, settings=settings, actor=actor
    )


@router.post(
    "/officer/contractor-assignments/{assignment_id}/evidence",
    response_model=ContractorCompletionEvidenceItem,
)
async def officer_upload_completion_evidence(
    assignment_id: uuid.UUID,
    file: UploadFile = File(...),
    completion_notes: str = Form(default=""),
    evidence_role: str = Form(default="AFTER"),
    device_latitude: float | None = Form(default=None),
    device_longitude: float | None = Form(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorCompletionEvidenceItem:
    """Upload BEFORE/AFTER completion photograph with EXIF GPS extraction under officer scope."""
    raw = await read_bounded_upload(file, max_mb=CAMERA_PHOTO_MAX_UPLOAD_MB)
    return service.upload_completion_evidence(
        assignment_id=assignment_id,
        filename=file.filename,
        content_type=file.content_type,
        raw_bytes=raw,
        completion_notes=completion_notes,
        evidence_role=evidence_role,
        device_latitude=device_latitude,
        device_longitude=device_longitude,
        settings=settings,
        actor=actor,
    )


@router.get(
    "/officer/contractor-assignments/{assignment_id}/proof-assessment",
    response_model=OfficerProofAssessment,
)
def read_proof_assessment(
    assignment_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> OfficerProofAssessment:
    """Advisory comparison of the newest BEFORE and AFTER photo, for the reviewing officer only."""
    return service.get_proof_assessment(actor, assignment_id, settings)


@router.post(
    "/officer/contractor-evidence/{evidence_id}/verify",
    response_model=ContractorCompletionEvidenceItem,
)
def verify_evidence_route(
    evidence_id: uuid.UUID,
    payload: OfficerVerifyEvidenceRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ContractorCompletionEvidenceItem:
    """Officer verification: approve (resolving grievance + citizen alert) or reject to rework."""
    return service.verify_completion_evidence(actor, evidence_id, payload, settings)


@router.post("/officer/contractor-evidence/{evidence_id}/signed-url")
def sign_contractor_evidence_url(
    evidence_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Issue short-lived signed URL for inspecting contractor completion photographs."""
    return service.get_evidence_signed_url(actor, evidence_id, settings)


@router.post("/officer/contractor-assignments/sweep-timeouts", response_model=SweepTimeoutsResponse)
def manual_sweep_timeouts(
    department_id: uuid.UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> SweepTimeoutsResponse:
    """Authorized trigger to evaluate due confirmation deadlines & voice fallbacks."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        if department_id is not None and department_id not in {s.department_id for s in scopes}:
            raise HTTPException(status_code=403, detail="Unauthorized department sweep.")
    return service.sweep_confirmation_timeouts_and_calls(settings, department_id=department_id)


# === Secure Tokenized Contractor Confirmation & Upload Portal ===


@router.get(
    "/contractor-portal/assignments/{assignment_id}",
    response_model=ContractorPortalAssignmentView,
)
def read_contractor_portal_assignment(
    assignment_id: uuid.UUID,
    token: str = Query(..., min_length=8, max_length=256),
    settings: Settings = Depends(get_settings),
) -> ContractorPortalAssignmentView:
    """Fetch assignment details & evidence for contractor holding the cryptographic token."""
    return service.get_contractor_portal_assignment(assignment_id, token, settings)


@router.post(
    "/contractor-portal/assignments/{assignment_id}/respond",
    response_model=ContractorAssignmentItem,
)
def contractor_token_respond(
    assignment_id: uuid.UUID,
    payload: ContractorRespondRequest,
    settings: Settings = Depends(get_settings),
) -> ContractorAssignmentItem:
    """Contractor confirms (ACCEPT), rejects (REJECT), or starts work using scoped token."""
    return service.respond_with_token_or_staff(
        assignment_id=assignment_id, payload=payload, settings=settings, actor=None
    )


@router.post("/contractor-portal/assignments/{assignment_id}/evidence", response_model=ContractorCompletionEvidenceItem)
async def contractor_token_upload_evidence(
    assignment_id: uuid.UUID,
    token: str = Form(..., min_length=8, max_length=256),
    file: UploadFile = File(...),
    completion_notes: str = Form(default=""),
    evidence_role: str = Form(default="AFTER"),
    device_latitude: float | None = Form(default=None),
    device_longitude: float | None = Form(default=None),
    settings: Settings = Depends(get_settings),
) -> ContractorCompletionEvidenceItem:
    """Contractor uploads genuine BEFORE/AFTER photograph & GPS metadata using scoped token."""
    raw = await read_bounded_upload(file, max_mb=CAMERA_PHOTO_MAX_UPLOAD_MB)
    return service.upload_completion_evidence(
        assignment_id=assignment_id,
        filename=file.filename,
        content_type=file.content_type,
        raw_bytes=raw,
        completion_notes=completion_notes,
        evidence_role=evidence_role,
        device_latitude=device_latitude,
        device_longitude=device_longitude,
        settings=settings,
        token=token,
    )


# === Strictly Local Dev-Only Offline Sandbox (HTTP 404 in production) ===


@router.get(
    "/contractor-portal/offline-sandbox/assignments/{assignment_id}",
    response_model=ContractorPortalAssignmentView,
)
def read_offline_sandbox_assignment_route(
    assignment_id: uuid.UUID,
    token: str = Query(..., min_length=8, max_length=512),
    settings: Settings = Depends(get_settings),
) -> ContractorPortalAssignmentView:
    """Read local in-memory contractor test assignment (zero DB/cloud writes)."""
    return offline_sandbox.get_offline_sandbox_assignment(assignment_id, token, settings)


@router.post(
    "/contractor-portal/offline-sandbox/assignments/{assignment_id}/respond",
    response_model=ContractorAssignmentItem,
)
def respond_offline_sandbox_assignment_route(
    assignment_id: uuid.UUID,
    payload: ContractorRespondRequest,
    settings: Settings = Depends(get_settings),
) -> ContractorAssignmentItem:
    """Apply ACCEPT / REJECT / START_WORK in memory for offline testing."""
    return offline_sandbox.respond_offline_sandbox_assignment(assignment_id, payload, settings)


@router.post(
    "/contractor-portal/offline-sandbox/assignments/{assignment_id}/evidence",
    response_model=ContractorCompletionEvidenceItem,
)
async def upload_offline_sandbox_evidence_route(
    assignment_id: uuid.UUID,
    token: str = Form(..., min_length=8, max_length=512),
    file: UploadFile = File(...),
    completion_notes: str = Form(default=""),
    evidence_role: str = Form(default="AFTER"),
    device_latitude: float | None = Form(default=None),
    device_longitude: float | None = Form(default=None),
    settings: Settings = Depends(get_settings),
) -> ContractorCompletionEvidenceItem:
    """Run real EXIF GPS extraction & BEFORE/AFTER distance check strictly in memory."""
    raw = await read_bounded_upload(file, max_mb=CAMERA_PHOTO_MAX_UPLOAD_MB)
    return offline_sandbox.upload_offline_sandbox_evidence(
        assignment_id=assignment_id,
        token=token,
        filename=file.filename,
        content_type=file.content_type,
        raw_bytes=raw,
        completion_notes=completion_notes,
        evidence_role=evidence_role,
        device_latitude=device_latitude,
        device_longitude=device_longitude,
        settings=settings,
    )


@router.get(
    "/contractor-portal/offline-sandbox/assignments/{assignment_id}/evidence/{evidence_id}/preview",
)
def preview_offline_sandbox_evidence_route(
    assignment_id: uuid.UUID,
    evidence_id: uuid.UUID,
    token: str = Query(..., min_length=8, max_length=512),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Serve sanitized in-memory photo preview for offline sandbox testing."""
    data, mime = offline_sandbox.get_offline_sandbox_preview(
        assignment_id, evidence_id, token, settings
    )
    return Response(content=data, media_type=mime)


@router.post(
    "/contractor-portal/offline-sandbox/assignments/{assignment_id}/reset",
    response_model=ContractorPortalAssignmentView,
)
def reset_offline_sandbox_route(
    assignment_id: uuid.UUID,
    token: str = Query(..., min_length=8, max_length=512),
    site_latitude: float | None = Query(default=None),
    site_longitude: float | None = Query(default=None),
    max_radius_meters: float | None = Query(default=None),
    clear_evidence: bool = Query(default=True),
    settings: Settings = Depends(get_settings),
) -> ContractorPortalAssignmentView:
    """Reset offline sandbox photos or update the reference site coordinates."""
    return offline_sandbox.reset_offline_sandbox(
        assignment_id,
        token,
        settings,
        site_latitude=site_latitude,
        site_longitude=site_longitude,
        max_radius_meters=max_radius_meters,
        clear_evidence=clear_evidence,
    )


# === Twilio Inbound WhatsApp Webhook (HMAC-SHA1 Verified) ===


@router.post("/webhooks/twilio/whatsapp/inbound")
async def twilio_whatsapp_inbound_webhook(
    request: Request,
    x_twilio_signature: str | None = Header(default=None, alias="X-Twilio-Signature"),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Verify Twilio HMAC-SHA1 signature and process contractor ACCEPT/REJECT WhatsApp reply."""
    form = await request.form()
    params = {str(k): str(v) for k, v in form.items()}
    public_url = (settings.twilio_webhook_inbound_url or str(request.url)).strip()
    if not validate_twilio_signature(
        settings, public_url=public_url, form_params=params, signature=x_twilio_signature
    ):
        raise HTTPException(status_code=403, detail="Invalid Twilio webhook signature.")

    service.handle_inbound_whatsapp_reply(
        from_address=params.get("From", ""),
        body_text=params.get("Body", ""),
        message_sid=params.get("MessageSid", ""),
        settings=settings,
    )
    return Response(
        content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
        media_type="application/xml",
    )


# === Citizen Live Status Tracking & Completion Receipt ===


@router.get("/citizen-track/{tracking_ref}")
def read_citizen_track_status_route(
    tracking_ref: str,
    token: str = Query(..., min_length=16, max_length=512),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Read privacy-safe live grievance status & timeline via signed `citizen_track` token."""
    return service.get_citizen_track_status(
        tracking_ref=tracking_ref,
        token=token,
        settings=settings,
    )


@router.get("/citizen-receipt/{tracking_ref}")
def read_citizen_receipt_route(
    tracking_ref: str,
    token: str = Query(..., min_length=16, max_length=512),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Read privacy-safe completion receipt using a signed token scoped to ref & epoch."""
    return service.get_citizen_completion_receipt(
        tracking_ref=tracking_ref,
        token=token,
        settings=settings,
    )


@router.post("/citizen-receipt/{tracking_ref}/feedback")
async def submit_citizen_receipt_feedback_route(
    tracking_ref: str,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Record explicit YES/NO resolution confirmation separately from optional 1–5 star rating."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Invalid JSON feedback payload.")
    return service.submit_citizen_completion_feedback(
        tracking_ref=tracking_ref,
        token=str(body.get("token") or ""),
        is_resolved=str(body.get("is_resolved") or "none"),
        rating=int(body["rating"]) if body.get("rating") is not None else None,
        comment=str(body.get("comment") or ""),
        settings=settings,
    )
