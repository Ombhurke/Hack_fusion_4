"""FastAPI router for shared Twilio WhatsApp status, preferences, and signed webhooks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, field_validator

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.whatsapp.meta_webhook import parse_meta_webhook_payload
from app.features.whatsapp.phone_verification import (
    create_phone_verification_challenge_in_tx,
    get_phone_verification_status_in_tx,
    update_preferences_with_revocation_in_tx,
)
from app.features.whatsapp.repository import (
    build_inbound_attachment_view,
    persist_inbound_webhook_in_tx,
    persist_meta_webhook_envelope_in_tx,
    persist_status_callback_in_tx,
    recover_inbound_whatsapp_media,
    resolve_inbound_attachment_preview_object,
)
from app.features.whatsapp.schemas import (
    ChannelPreference,
    CitizenWhatsAppPreferencesDTO,
    UpdateCitizenWhatsAppPreferencesRequest,
    WhatsAppCaseStatusResponse,
    WhatsAppConfigStatus,
    WhatsAppInboundAttachmentView,
    WhatsAppMediaRetryResponse,
    WhatsAppMessageView,
    normalize_e164,
)
from app.features.whatsapp.service import WhatsAppCoordinationService
from app.features.whatsapp.signature import (
    mask_e164,
    verify_meta_hub_challenge,
    verify_meta_signature,
)
from app.features.whatsapp.transport import get_whatsapp_config_status

router = APIRouter(prefix="/whatsapp", tags=["WhatsApp Integration"])


class UpdateContractorWhatsAppRequest(BaseModel):
    """Authorized officer/admin update for departmental contractor WhatsApp contact metadata."""

    model_config = ConfigDict(extra="forbid")

    whatsapp_e164: str | None = None
    whatsapp_consent: bool = False
    preferred_channel: ChannelPreference = "email"

    @field_validator("whatsapp_e164")
    @classmethod
    def _validate_e164(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = normalize_e164(value)
        if normalized is None:
            raise ValueError("Phone number must be valid E.164 format (e.g. +919876543210).")
        return normalized


def _exact_webhook_url(request: Request, settings: Settings, suffix: str) -> str:
    base = (settings.twilio_whatsapp_webhook_base_url or "").strip().rstrip("/")
    if base:
        return f"{base}{suffix}"
    return str(request.url)


@router.get("/status", response_model=WhatsAppConfigStatus)
def read_whatsapp_status(
    _actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WhatsAppConfigStatus:
    """Return non-secret WhatsApp configuration readiness and missing keys."""
    return get_whatsapp_config_status(settings)


class StartWhatsAppVerificationRequest(BaseModel):
    """Authenticated citizen request to start inbound WhatsApp ownership verification."""

    model_config = ConfigDict(extra="forbid")

    whatsapp_e164: str

    @field_validator("whatsapp_e164")
    @classmethod
    def _validate_e164(cls, value: str) -> str:
        normalized = normalize_e164(value)
        if normalized is None:
            raise ValueError("Phone number must be valid E.164 format (e.g. +919876543210).")
        return normalized


@router.get("/preferences", response_model=CitizenWhatsAppPreferencesDTO)
def get_my_whatsapp_preferences(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> CitizenWhatsAppPreferencesDTO:
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable; could not load WhatsApp preferences.",
        )
    try:
        with open_rls_transaction(actor.user_id, settings=settings) as conn:
            row = conn.execute(
                """
                SELECT whatsapp_e164, whatsapp_verified, whatsapp_opt_in,
                       whatsapp_opted_out_at, preferred_language,
                       milestone_events_enabled, verification_requests_enabled
                FROM app.citizen_notification_preferences
                WHERE user_id = %s::uuid
                """,
                (str(actor.user_id),),
            ).fetchone()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not load WhatsApp preferences right now. Please retry.",
        ) from exc
    if row is None:
        return CitizenWhatsAppPreferencesDTO()
    return CitizenWhatsAppPreferencesDTO(
        whatsapp_e164=row[0],
        whatsapp_verified=bool(row[1]),
        whatsapp_opt_in=bool(row[2]),
        whatsapp_opted_out_at=row[3],
        preferred_language=str(row[4] or "en"),  # type: ignore[arg-type]
        milestone_events_enabled=bool(row[5]),
        verification_requests_enabled=bool(row[6]),
    )


@router.put("/preferences", response_model=CitizenWhatsAppPreferencesDTO)
def update_my_whatsapp_preferences(
    payload: UpdateCitizenWhatsAppPreferencesRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> CitizenWhatsAppPreferencesDTO:
    """Atomically update preferences, reset verification+consent on phone change, revoke challenges."""
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable; preferences could not be saved.",
        )
    try:
        # Single atomic transaction with canonical user->phone lock ordering;
        # revocation errors NEVER swallowed (entire transaction rolls back on failure).
        with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
            row, _phone_changed = update_preferences_with_revocation_in_tx(
                conn,
                user_id=str(actor.user_id),
                whatsapp_e164=payload.whatsapp_e164,
                whatsapp_opt_in=payload.whatsapp_opt_in,
                preferred_language=payload.preferred_language,
                milestone_events_enabled=payload.milestone_events_enabled,
                verification_requests_enabled=payload.verification_requests_enabled,
            )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not save WhatsApp preferences safely. Please retry.",
        ) from exc
    return CitizenWhatsAppPreferencesDTO(
        whatsapp_e164=row[0],
        whatsapp_verified=bool(row[1]),
        whatsapp_opt_in=bool(row[2]),
        whatsapp_opted_out_at=row[3],
        preferred_language=str(row[4] or "en"),  # type: ignore[arg-type]
        milestone_events_enabled=bool(row[5]),
        verification_requests_enabled=bool(row[6]),
    )


def _active_business_display_number(settings: Settings) -> str | None:
    if settings.whatsapp_provider == "meta_cloud":
        return settings.meta_whatsapp_display_number
    return settings.meta_whatsapp_display_number or settings.twilio_whatsapp_sender


@router.get("/verification/status")
def get_my_whatsapp_verification_status(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Return honest citizen WhatsApp phone-ownership verification status & availability."""
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable; verification status could not be loaded.",
        )
    try:
        with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
            st = get_phone_verification_status_in_tx(
                conn,
                user_id=str(actor.user_id),
                business_display_number=_active_business_display_number(settings),
            )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp verification status could not be loaded right now.",
        ) from exc
    return {
        "status": st["status"],
        "verification_available": bool(st["verification_available"]),
        "unavailable_reason": st["unavailable_reason"],
        "whatsapp_e164": st["whatsapp_e164"],
        "expires_at": st["expires_at"].isoformat() if st["expires_at"] else None,
        "verified_at": st["verified_at"].isoformat() if st["verified_at"] else None,
        "business_number": st["business_number"],
    }


@router.post("/verification/start")
def start_my_whatsapp_verification(
    payload: StartWhatsAppVerificationRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Issue a short-lived, single-use hashed challenge bound to account + exact E.164."""
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable; verification challenge could not be created.",
        )
    try:
        with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
            out = create_phone_verification_challenge_in_tx(
                conn,
                user_id=str(actor.user_id),
                whatsapp_e164=payload.whatsapp_e164,
                business_display_number=_active_business_display_number(settings),
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except RuntimeError as exc:
        msg = str(exc)
        if msg.startswith("RATE_LIMITED:"):
            wait_s = msg.split(":", 1)[1]
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Please wait {wait_s} seconds before requesting another verification code.",
            ) from exc
        if msg == "HOURLY_LIMIT_REACHED":
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Hourly verification code limit reached. Please try again later.",
            ) from exc
        if msg == "BUSINESS_NUMBER_UNCONFIGURED":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="WhatsApp verification is unavailable until the business display number is configured.",
            ) from exc
        if msg == "MIGRATION_PENDING":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="WhatsApp verification is unavailable until database migration 20261228001200 is applied.",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp verification could not be started.",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp verification service is temporarily unavailable.",
        ) from exc

    return {
        "status": out["status"],
        "verification_available": bool(out["verification_available"]),
        "unavailable_reason": out["unavailable_reason"],
        "whatsapp_e164": out["whatsapp_e164"],
        "verification_code": out["verification_code"],
        "expires_at": out["expires_at"].isoformat() if out["expires_at"] else None,
        "business_number": out["business_number"],
        "already_verified": bool(out["already_verified"]),
    }


@router.get("/cases/{case_id}/messages", response_model=WhatsAppCaseStatusResponse)
def list_case_whatsapp_messages(
    case_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WhatsAppCaseStatusResponse:
    """Officer/admin view of real case-linked WhatsApp messages & delivery status."""
    cfg_status = get_whatsapp_config_status(settings)
    if not settings.database_url:
        return WhatsAppCaseStatusResponse(case_id=case_id, config_status=cfg_status, messages=[])

    with open_backend_service_transaction(settings) as conn:
        g_row = conn.execute(
            """
            SELECT id::text, department_id::text, jurisdiction_id::text
            FROM app.grievances
            WHERE id::text = %s OR tracking_ref = %s
            LIMIT 1
            """,
            (case_id.strip(), case_id.strip()),
        ).fetchone()
        if g_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance case not found.",
            )
        gid, dept_id, jur_id = str(g_row[0]), str(g_row[1]), (str(g_row[2]) if g_row[2] else None)
        staff = conn.execute(
            """
            SELECT 1 FROM app.staff_assignments
            WHERE user_id = %s::uuid
              AND is_active = true
              AND (expires_at IS NULL OR expires_at > now())
              AND (
                  role = 'admin'
                  OR (role = 'supervisor' AND department_id = %s::uuid)
                  OR (
                      role = 'officer'
                      AND department_id = %s::uuid
                      AND (jurisdiction_id IS NULL OR jurisdiction_id = %s::uuid)
                  )
              )
            LIMIT 1
            """,
            (str(actor.user_id), dept_id, dept_id, jur_id),
        ).fetchone()
        if staff is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authorized department staff role required to inspect case WhatsApp logs.",
            )
        rows = conn.execute(
            """
            SELECT wd.id::text, wd.flow_kind, wd.tracking_ref, wd.work_order_id,
                   wd.consultation_cycle_id, wd.case_epoch, wd.case_version, wd.status,
                   wd.provider_message_sid, wd.template_content_sid,
                   wd.recipient_address, wd.body_text, wd.provider_error_code,
                   wd.estimated_cost_usd, wd.delivered_at, wd.read_at, wd.created_at
            FROM app.whatsapp_dispatches wd
            WHERE wd.grievance_id = %s::uuid OR wd.tracking_ref = %s
            ORDER BY wd.created_at DESC
            LIMIT 50
            """,
            (gid, case_id.strip()),
        ).fetchall()
        inbound_rows = conn.execute(
            """
            SELECT twe.id::text, twe.from_address, twe.message_sid, twe.num_media,
                   twe.processing_status, twe.payload_json, twe.received_at, twe.error_code,
                   twe.communication_id::text, c.delivery_status, c.interpretation
            FROM app.twilio_webhook_events twe
            LEFT JOIN app.field_work_communications c ON c.id = twe.communication_id
            WHERE twe.event_kind = 'inbound_message'
              AND twe.grievance_id = %s::uuid
            ORDER BY twe.received_at DESC
            LIMIT 25
            """,
            (gid,),
        ).fetchall()
        att_rows = conn.execute(
            """
            SELECT a.id::text, a.webhook_event_id::text, a.communication_id::text,
                   a.provider_media_id, a.filename, a.declared_mime_type,
                   a.verified_mime_type, a.size_bytes, a.sha256, a.exif_stripped,
                   a.storage_object_key, a.storage_bucket, a.validation_status,
                   a.rejection_reason
            FROM app.whatsapp_inbound_attachments a
            WHERE a.grievance_id = %s::uuid
            ORDER BY a.created_at ASC, a.media_index ASC
            """,
            (gid,),
        ).fetchall()

    atts_by_event: dict[str, list[tuple[object, ...]]] = {}
    for ar in att_rows:
        atts_by_event.setdefault(str(ar[1]), []).append(ar)

    def _map_outbound_status(raw: str) -> str:
        s = (raw or "").upper()
        if s in {"QUEUED", "SENT", "DELIVERED", "READ", "FAILED", "RECEIVED", "SUPPRESSED", "QUARANTINED"}:
            return s
        if s in {"BLOCKED", "AWAITING_TEMPLATE"}:
            return "SUPPRESSED"
        if s in {"UNDELIVERED", "UNKNOWN"}:
            return "FAILED"
        return "QUEUED"

    items: list[WhatsAppMessageView] = [
        WhatsAppMessageView(
            id=str(r[0]),
            direction="outbound",
            flow_kind=str(r[1] or "contractor_coordination"),  # type: ignore[arg-type]
            tracking_ref=r[2],
            work_order_task_id=r[3],
            consultation_cycle_id=r[4],
            workflow_epoch=r[5],
            case_version=r[6],
            delivery_status=_map_outbound_status(str(r[7])),  # type: ignore[arg-type]
            provider_message_sid=r[8],
            template_sid=r[9],
            masked_counterparty=mask_e164(r[10]),
            body_preview=str(r[11] or "")[:200],
            media_count=0,
            error_code=r[12],
            estimated_cost_usd=float(r[13] or 0.0),
            last_status_at=r[15] or r[14],
            created_at=r[16],
        )
        for r in rows
    ]
    any_cred_blocked = False
    for ir in inbound_rows:
        ev_id_s = str(ir[0])
        pj = ir[5] if isinstance(ir[5], dict) else {}
        proc_st = str(ir[4] or "")
        err_cd = str(ir[7]) if ir[7] else None
        ev_comm_id = str(ir[8]) if ir[8] else None
        comm_deliv = str(ir[9]) if ir[9] else None
        comm_interp = str(ir[10]) if ir[10] else None
        att_views: list[WhatsAppInboundAttachmentView] = [
            build_inbound_attachment_view(
                att_row=ar,
                payload_json=pj,
                event_processing_status=proc_st,
                event_error_code=err_cd,
                event_communication_id=ev_comm_id,
                comm_delivery_status=comm_deliv,
                comm_interpretation=comm_interp,
            )
            for ar in atts_by_event.get(ev_id_s, [])
        ]
        if any(a.credential_blocked for a in att_views):
            any_cred_blocked = True
        msg_blocked = (
            proc_st.upper() in {"UNMATCHED", "FAILED"}
            or (comm_deliv or "").upper() == "QUARANTINED"
            or (err_cd or "").lower()
            in {"unrelated", "wrong_case", "guardrail_blocked_pending_review", "auto_reply"}
            or (comm_interp or "").lower() == "spoofed_or_ambiguous"
        )
        items.append(
            WhatsAppMessageView(
                id=ev_id_s,
                direction="inbound",
                flow_kind=str(pj.get("flow_kind") or "uncorrelated"),  # type: ignore[arg-type]
                tracking_ref=case_id.strip(),
                delivery_status="QUARANTINED" if proc_st == "FAILED" else "RECEIVED",
                provider_message_sid=ir[2],
                masked_counterparty=mask_e164(ir[1]),
                body_preview=str(pj.get("body_text") or "")[:200],
                media_count=max(int(ir[3] or 0), len(att_views)),
                attachments=att_views,
                message_blocked=msg_blocked,
                error_code=err_cd,
                estimated_cost_usd=0.0,
                last_status_at=ir[6],
                created_at=ir[6],
            )
        )
    items.sort(key=lambda x: x.created_at or 0, reverse=True)
    return WhatsAppCaseStatusResponse(
        case_id=case_id,
        config_status=cfg_status,
        meta_credential_blocked=any_cred_blocked,
        messages=items,
    )


def _authorize_staff_case_id(
    conn: object,
    *,
    actor: AuthenticatedCitizen,
    case_id: str,
) -> str:
    g_row = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT id::text, department_id::text, jurisdiction_id::text
        FROM app.grievances
        WHERE id::text = %s OR tracking_ref = %s
        LIMIT 1
        """,
        (case_id.strip(), case_id.strip()),
    ).fetchone()
    if g_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grievance case not found.",
        )
    gid, dept_id, jur_id = str(g_row[0]), str(g_row[1]), (str(g_row[2]) if g_row[2] else None)
    staff = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT 1 FROM app.staff_assignments
        WHERE user_id = %s::uuid
          AND is_active = true
          AND (expires_at IS NULL OR expires_at > now())
          AND (
              role = 'admin'
              OR (role = 'supervisor' AND department_id = %s::uuid)
              OR (
                  role = 'officer'
                  AND department_id = %s::uuid
                  AND (jurisdiction_id IS NULL OR jurisdiction_id = %s::uuid)
              )
          )
        LIMIT 1
        """,
        (str(actor.user_id), dept_id, dept_id, jur_id),
    ).fetchone()
    if staff is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authorized department staff role required for case WhatsApp attachments.",
        )
    return gid


@router.post(
    "/cases/{case_id}/attachments/{attachment_id}/retry",
    response_model=WhatsAppMediaRetryResponse,
)
def retry_case_whatsapp_attachment(
    case_id: str,
    attachment_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WhatsAppMediaRetryResponse:
    """Bounded, idempotent retry of one persisted failed inbound Meta media attachment.

    Preserves the original immutable `app.whatsapp_inbound_attachments` attempt, never
    replays text decisions, never wakes waits, never sends outbound messages, and keeps
    malicious/unrelated messages blocked even when the JPEG validates cleanly.
    """
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable; media recovery cannot run.",
        )
    with open_backend_service_transaction(settings) as conn:
        gid = _authorize_staff_case_id(conn, actor=actor, case_id=case_id)
    results = recover_inbound_whatsapp_media(
        settings,
        grievance_id=gid,
        attachment_id=attachment_id.strip(),
        actor_user_id=str(actor.user_id),
    )
    if not results:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inbound WhatsApp attachment not found for this case.",
        )
    return results[0]


@router.post("/cases/{case_id}/attachments/{attachment_id}/signed-url")
def sign_case_whatsapp_attachment_preview(
    case_id: str,
    attachment_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    """Issue a 60s signed private preview URL for one VALIDATED inbound WhatsApp attachment."""
    from app.services.evidence_service import create_signed_url_server_side

    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable; preview link cannot be issued.",
        )
    with open_backend_service_transaction(settings) as conn:
        gid = _authorize_staff_case_id(conn, actor=actor, case_id=case_id)
        resolved = resolve_inbound_attachment_preview_object(
            conn,
            grievance_id=gid,
            attachment_id=attachment_id.strip(),
        )
    if resolved is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Validated private attachment object not found for this case.",
        )
    bucket, obj_key, filename, mime_type = resolved
    ttl_seconds = 60
    signed_url = create_signed_url_server_side(
        settings=settings,
        bucket=bucket,
        object_key=obj_key,
        expires_in_seconds=ttl_seconds,
    )
    return {
        "signed_url": signed_url,
        "expires_at": (datetime.now(UTC) + timedelta(seconds=ttl_seconds)).isoformat(),
        "filename": filename,
        "mime_type": mime_type,
    }


@router.patch("/contacts/{contact_id}")
def update_contractor_whatsapp_contact(
    contact_id: str,
    payload: UpdateContractorWhatsAppRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Authorized officer/supervisor/admin update for contractor WhatsApp number & consent.

    Changing `whatsapp_e164` always revokes `whatsapp_verified` until re-verified.
    """
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable.",
        )
    with open_backend_service_transaction(settings) as conn:
        contact_row = conn.execute(
            """
            SELECT id::text, department_id::text, whatsapp_phone, whatsapp_phone_valid,
                   whatsapp_opt_in_status
            FROM app.field_contacts
            WHERE id = %s::uuid
            LIMIT 1
            """,
            (contact_id.strip(),),
        ).fetchone()
        if contact_row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found.")
        dept_id = str(contact_row[1])
        staff = conn.execute(
            """
            SELECT 1 FROM app.staff_assignments
            WHERE user_id = %s::uuid
              AND is_active = true
              AND (expires_at IS NULL OR expires_at > now())
              AND (
                  role = 'admin'
                  OR (role IN ('officer', 'supervisor') AND department_id = %s::uuid)
              )
            LIMIT 1
            """,
            (str(actor.user_id), dept_id),
        ).fetchone()
        if staff is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authorized department officer, supervisor, or admin role required.",
            )
        phone_changed = (contact_row[2] or None) != (payload.whatsapp_e164 or None)
        next_opt_in = (
            "unknown"
            if phone_changed
            else ("opted_in" if payload.whatsapp_consent else "opted_out")
        )
        upd = conn.execute(
            """
            UPDATE app.field_contacts
            SET whatsapp_phone = %s,
                whatsapp_phone_valid = CASE
                    WHEN whatsapp_phone IS DISTINCT FROM %s THEN false
                    ELSE whatsapp_phone_valid
                END,
                whatsapp_opt_in_status = %s,
                whatsapp_opted_in_at = CASE
                    WHEN %s = 'opted_in' THEN now()
                    ELSE NULL
                END,
                preferred_channel = %s
            WHERE id = %s::uuid
            RETURNING id::text, whatsapp_phone, whatsapp_phone_valid,
                      whatsapp_opt_in_status, preferred_channel
            """,
            (
                payload.whatsapp_e164,
                payload.whatsapp_e164,
                next_opt_in,
                next_opt_in,
                payload.preferred_channel,
                contact_id.strip(),
            ),
        ).fetchone()
    return {
        "id": str(upd[0]),
        "whatsapp_e164_masked": mask_e164(upd[1]),
        "whatsapp_verified": bool(upd[2]),
        "whatsapp_consent": str(upd[3]) == "opted_in",
        "whatsapp_opt_in_status": str(upd[3]),
        "preferred_channel": str(upd[4]),
    }


@router.post("/webhooks/inbound")
async def whatsapp_inbound_webhook(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Signature-verified Twilio inbound WhatsApp webhook.

    Returns 200 TwiML ONLY after durable DB intake & worker job enqueue commit.
    Returns 503 if database intake is unavailable so Twilio retries safely.
    """
    form = await request.form()
    params = {str(k): str(v) for k, v in form.items()}
    sig = request.headers.get("X-Twilio-Signature")
    svc = WhatsAppCoordinationService(settings)
    full_url = _exact_webhook_url(request, settings, "/api/v1/whatsapp/webhooks/inbound")
    if not svc.validate_webhook(full_url=full_url, form_params=params, signature=sig):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Twilio webhook signature.",
        )
    msg_sid = params.get("MessageSid") or params.get("SmsMessageSid") or ""
    if not msg_sid:
        raise HTTPException(status_code=400, detail="Missing MessageSid.")
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Durable webhook storage unavailable.",
        )
    try:
        with open_backend_service_transaction(settings) as conn:
            persist_inbound_webhook_in_tx(
                conn,
                settings,
                message_sid=msg_sid,
                form_params=params,
            )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to persist inbound WhatsApp webhook durably.",
        ) from exc
    return Response(content="<Response></Response>", media_type="application/xml")


@router.post("/webhooks/status")
async def whatsapp_status_callback_webhook(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Signature-verified Twilio delivery receipt callback webhook (monotonic DB update)."""
    form = await request.form()
    params = {str(k): str(v) for k, v in form.items()}
    sig = request.headers.get("X-Twilio-Signature")
    svc = WhatsAppCoordinationService(settings)
    full_url = _exact_webhook_url(request, settings, "/api/v1/whatsapp/webhooks/status")
    if not svc.validate_webhook(full_url=full_url, form_params=params, signature=sig):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Twilio webhook signature.",
        )
    msg_sid = params.get("MessageSid") or ""
    msg_status = params.get("MessageStatus") or params.get("SmsStatus") or ""
    if not msg_sid or not msg_status:
        raise HTTPException(status_code=400, detail="Missing MessageSid or MessageStatus.")
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Durable webhook storage unavailable.",
        )
    try:
        with open_backend_service_transaction(settings) as conn:
            persist_status_callback_in_tx(
                conn,
                message_sid=msg_sid,
                message_status=msg_status,
                error_code=(params.get("ErrorCode") or "").strip() or None,
            )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to persist WhatsApp status callback durably.",
        ) from exc
    return Response(content="<Response></Response>", media_type="application/xml")


@router.get("/webhooks/meta")
async def meta_whatsapp_webhook_verify(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    """Meta Cloud API webhook GET subscription challenge (`hub.verify_token` constant-time check)."""
    qp = request.query_params
    challenge = verify_meta_hub_challenge(
        mode=qp.get("hub.mode"),
        verify_token=qp.get("hub.verify_token"),
        expected_token=settings.meta_whatsapp_verify_token,
        challenge=qp.get("hub.challenge"),
    )
    if challenge is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Meta webhook verification failed.",
        )
    return Response(content=challenge, media_type="text/plain")


@router.post("/webhooks/meta")
async def meta_whatsapp_webhook_receive(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Raw-body `X-Hub-Signature-256` verified Meta Cloud API webhook endpoint.

    Verifies exact `metadata.phone_number_id`, deduplicates by provider message ID (`wamid.*`),
    and persists durably in canonical tables BEFORE acknowledging HTTP 200. Returns 503 on DB
    failure so Meta retries cleanly without losing messages or delivery receipts.
    """
    raw_body = await request.body()
    sig_header = request.headers.get("X-Hub-Signature-256")
    if not verify_meta_signature(
        app_secret=settings.meta_whatsapp_app_secret,
        raw_body=raw_body,
        provided_signature=sig_header,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Meta webhook signature.",
        )
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON webhook body.",
        ) from exc

    envelope = parse_meta_webhook_payload(
        payload,
        expected_phone_number_id=settings.meta_whatsapp_phone_number_id,
    )
    if not envelope.accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Rejected Meta webhook payload: {envelope.reason}",
        )
    if not envelope.inbound_messages and not envelope.status_events:
        return {
            "accepted": True,
            "inbound_persisted": 0,
            "duplicates": 0,
            "statuses_processed": 0,
            "ignored_mismatched_phone_ids": envelope.ignored_mismatched_phone_ids,
        }
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Durable webhook storage unavailable.",
        )
    try:
        with open_backend_service_transaction(settings) as conn:
            summary = persist_meta_webhook_envelope_in_tx(
                conn,
                settings,
                envelope=envelope,
            )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to persist Meta WhatsApp webhook durably.",
        ) from exc
    return {
        **summary,
        "ignored_mismatched_phone_ids": envelope.ignored_mismatched_phone_ids,
    }
