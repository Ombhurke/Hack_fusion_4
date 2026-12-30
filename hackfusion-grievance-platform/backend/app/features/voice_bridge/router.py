"""FastAPI router mounting Stage 7 Voice Integration under /api/v1/voice.

Default dependencies wire the real `PostgresCoreCaseReader`, `PostgresIntakeDependencies`,
`PostgresStatusReader`, `CoreWhatsAppHandoffAdapter`, and durable `SqliteVoiceBridgeStore`
(or `PostgresVoiceBridgeStore` once the additive migration is approved and applied).
"""

from __future__ import annotations

import json
import uuid
from functools import lru_cache

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.voice_bridge.adapters import (
    CoreInboundIntakeAdapter,
    CoreInboundStatusAdapter,
    CoreWhatsAppHandoffAdapter,
    PostgresCoreCaseReader,
    PostgresEmployeeReviewSink,
    PostgresIntakeDependencies,
    PostgresStatusReader,
)
from app.features.voice_bridge.contracts import (
    CitizenPredefinedCallRequest,
    CitizenPredefinedCallResponse,
    CitizenVoiceSessionRequest,
    ConfirmVoiceDraftSubmitRequest,
    OfficerSuggestionDecisionRequest,
    OfficerVoiceCommandRequest,
    OfficerVoiceSessionRequest,
    UnifiedOutreachApproveRequest,
    UnifiedOutreachPreviewRequest,
    VoiceAdminOperationsResponse,
    VoiceCallSuggestionRequest,
    VoiceCaseOverviewResponse,
    VoiceClarificationResultInput,
    VoiceIntakeDraftRequest,
    VoiceIntakeDraftResponse,
    VoiceReadinessResponse,
    VoiceSessionBindRequest,
    VoiceSessionTokenResponse,
    VoiceToolConsentRequest,
    VoiceToolStatusRequest,
    VoiceToolWhatsAppHandoffRequest,
    VoiceVerificationResultInput,
)
from app.features.voice_bridge.service import VoiceIntegrationService
from app.features.voice_bridge.store import DEFAULT_VOICE_BRIDGE_DB, create_default_voice_store
from app.features.voice_bridge.unified_outreach import (
    UnifiedCitizenOutreachStore,
    decide_citizen_outreach_plan,
)
from app.services import admin_service, officer_queue_service

router = APIRouter(prefix="/voice", tags=["voice-bridge"])


@lru_cache(maxsize=4)
def _build_default_service_cached(db_backend: str, db_path: str) -> VoiceIntegrationService:
    settings = get_settings()
    _ = (db_backend, db_path)
    return VoiceIntegrationService(
        case_reader=PostgresCoreCaseReader(settings),
        intake_adapter=CoreInboundIntakeAdapter(deps=PostgresIntakeDependencies()),
        status_adapter=CoreInboundStatusAdapter(reader=PostgresStatusReader()),
        wa_adapter=CoreWhatsAppHandoffAdapter(),
        review_sink=PostgresEmployeeReviewSink(settings),
        store=create_default_voice_store(settings),
    )


def get_voice_integration_service(
    settings: Settings = Depends(get_settings),
) -> VoiceIntegrationService:
    return _build_default_service_cached(
        settings.voice_bridge_store_backend,
        settings.voice_bridge_db_path,
    )


def get_officer_department_scope(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> tuple[AuthenticatedCitizen, set[str]]:
    """Verify active officer/supervisor role & load authoritative department IDs/codes from DB."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = officer_queue_service._load_active_staff_scope(conn, actor.user_id)
    allowed: set[str] = set()
    for dept in scopes:
        allowed.add(str(dept.department_id))
        if dept.department_code:
            allowed.add(str(dept.department_code))
    return actor, allowed


def require_voice_admin(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AuthenticatedCitizen:
    """Verify active platform administrator access using canonical admin_service."""
    admin_service.verify_admin_session(actor, settings)
    return actor


def _validate_requested_dept(department_id: str | None, allowed: set[str]) -> str | None:
    if department_id is not None and department_id not in allowed:
        raise HTTPException(status_code=403, detail="Cross-department access denied.")
    return department_id


def _extract_tool_cap(
    x_voice_objective_cap: str | None = Header(default=None),
    x_voice_inbound_cap: str | None = Header(default=None),
) -> str | None:
    return x_voice_objective_cap or x_voice_inbound_cap


@router.get("/readiness", response_model=VoiceReadinessResponse)
def get_voice_readiness(
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceReadinessResponse:
    return VoiceReadinessResponse(**svc.get_readiness(settings))


@router.post("/citizen/call-me", response_model=CitizenPredefinedCallResponse)
def call_predefined_citizen_number(
    payload: CitizenPredefinedCallRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    return svc.place_predefined_citizen_call(
        settings,
        actor_user_id=citizen.user_id,
        consent_confirmed=payload.consent_confirmed,
        language=payload.language,
        case_ref=payload.case_ref,
    )


@router.post("/citizen/session", response_model=VoiceSessionTokenResponse)
def create_citizen_voice_session(
    payload: CitizenVoiceSessionRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceSessionTokenResponse:
    res = svc.issue_scoped_token(
        settings,
        actor_user_id=citizen.user_id,
        actor_role="citizen",
        department_id=None,
        objective_type=payload.mode,
        case_ref=payload.case_ref,
        case_version=payload.case_version,
        cycle_id=payload.cycle_id,
        language=payload.language,
        consent_confirmed=payload.consent_confirmed,
        identity_verified=True,  # Verified via Supabase JWT!
        reserve_budget=True,
        mint_live_url=True,
    )
    return VoiceSessionTokenResponse(**res)


@router.post("/sessions/{session_id}/bind")
def bind_voice_session_conversation(
    session_id: str,
    payload: VoiceSessionBindRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    return svc.bind_session_conversation(
        session_id,
        payload.conversation_id,
        actor_user_id=actor.user_id,
    )


@router.post("/sessions/{session_id}/end")
def end_voice_session(
    session_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    return svc.end_session(session_id, actor_user_id=actor.user_id)


@router.post("/citizen/drafts", response_model=VoiceIntakeDraftResponse)
def save_citizen_voice_draft(
    payload: VoiceIntakeDraftRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceIntakeDraftResponse:
    return VoiceIntakeDraftResponse(**svc.save_confirmed_voice_draft(settings, citizen, payload))


@router.post("/citizen/drafts/{draft_id}/confirm-submit", response_model=VoiceIntakeDraftResponse)
def confirm_submit_citizen_voice_draft(
    draft_id: str,
    payload: ConfirmVoiceDraftSubmitRequest,
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceIntakeDraftResponse:
    res = svc.confirm_submit_voice_draft(
        settings,
        citizen,
        draft_id,
        human_confirmed=payload.human_confirmed,
        idempotency_key=payload.idempotency_key,
    )
    return VoiceIntakeDraftResponse(**res)


@router.get("/officer/cases/{case_ref}", response_model=VoiceCaseOverviewResponse)
def get_officer_voice_case(
    case_ref: str,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceCaseOverviewResponse:
    _officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    return VoiceCaseOverviewResponse(
        **svc.get_officer_case_overview(
            case_ref,
            officer_department_id=verified_dept,
            allowed_department_ids=allowed,
        )
    )


@router.post("/officer/cases/{case_ref}/suggest")
def suggest_officer_voice_call(
    case_ref: str,
    payload: VoiceCallSuggestionRequest,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    _officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    return svc.suggest_call(
        settings,
        case_ref=case_ref,
        officer_department_id=verified_dept,
        allowed_department_ids=allowed,
        req=payload,
    )


@router.post("/officer/cases/{case_ref}/evaluate-followup")
def evaluate_officer_voice_followup(
    case_ref: str,
    auto_persist: bool = Query(default=True),
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    _officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    return svc.evaluate_and_suggest_followup(
        settings,
        case_ref=case_ref,
        officer_department_id=verified_dept,
        allowed_department_ids=allowed,
        auto_persist=auto_persist,
    )


@router.post("/officer/command")
def handle_officer_voice_command(
    payload: OfficerVoiceCommandRequest,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    _officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    return svc.handle_officer_voice_command(
        settings,
        message=payload.message,
        attached_case_ref=payload.attached_case_ref,
        officer_department_id=verified_dept,
        allowed_department_ids=allowed,
        auto_create_suggestion=payload.auto_create_suggestion,
    )


def _get_outreach_store(svc: VoiceIntegrationService) -> UnifiedCitizenOutreachStore:
    db_path = getattr(svc.store, "db_path", DEFAULT_VOICE_BRIDGE_DB)
    return UnifiedCitizenOutreachStore(db_path)


@router.get("/officer/cases/{case_ref}/outreach")
def list_unified_citizen_outreach(
    case_ref: str,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    _officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    svc.get_officer_case_overview(case_ref, officer_department_id=verified_dept, allowed_department_ids=allowed)
    store = _get_outreach_store(svc)
    return {"case_ref": case_ref, "requests": store.list_requests_for_case(case_ref)}


@router.post("/officer/cases/{case_ref}/outreach/preview")
def create_unified_citizen_outreach_preview(
    case_ref: str,
    payload: UnifiedOutreachPreviewRequest,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    svc.assert_enabled(settings)
    _officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    snap = svc.case_reader.get_case_snapshot(case_ref) if svc.case_reader else None
    if snap is None:
        raise HTTPException(status_code=404, detail="Case not found.")
    svc._assert_department_scope(snap, verified_dept, allowed)
    cycle_id = payload.cycle_id or snap.get("cycle_id")
    if payload.objective_type == "resolution_feedback" and not cycle_id:
        raise HTTPException(status_code=409, detail="Active verification cycle required for resolution feedback.")
    # Server enforces canonical consent from app.consent_records (NEVER lets UI checkbox forge consent!).
    db_voice_consent = bool(snap.get("voice_consent_active", False))
    plan = decide_citizen_outreach_plan(
        case_ref=case_ref,
        case_version=int(snap.get("version") or snap.get("case_version") or 1),
        objective_type=payload.objective_type,
        requested_channel=payload.channel,
        recipient_e164=payload.recipient_e164,
        whatsapp_opt_in=bool(payload.whatsapp_opt_in),
        voice_consent_active=db_voice_consent,
        voice_opted_out=bool(snap.get("voice_opted_out", False)),
        meaningful_update=payload.meaningful_update,
        citizen_requested_voice=payload.citizen_requested_voice,
        summary=str(snap.get("summary") or ""),
        language=str(snap.get("preferred_language") or "en"),
        deadline_hours=payload.deadline_hours,
        cycle_id=cycle_id,
        missing_fields=payload.missing_fields or list(snap.get("missing_fields") or []),
    )
    store = _get_outreach_store(svc)
    req = store.create_preview_request(
        idempotency_key=payload.idempotency_key,
        department_id=snap.get("department_id"),
        citizen_user_id=snap.get("owner_user_id"),
        plan=plan,
    )
    return {"request": req, "live_whatsapp_enabled": bool(settings.whatsapp_send_enabled), "live_pstn_enabled": bool(settings.voice_live_calls_enabled)}


@router.post("/officer/outreach/{request_id}/approve")
def approve_unified_citizen_outreach(
    request_id: str,
    payload: UnifiedOutreachApproveRequest,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    svc.assert_enabled(settings)
    officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    store = _get_outreach_store(svc)
    existing = store.get_request(request_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Unified outreach request not found.")
    item_dept = existing.get("department_id")
    if item_dept and item_dept not in allowed:
        raise HTTPException(status_code=403, detail="Cross-department access denied.")
    if verified_dept and item_dept and verified_dept != item_dept:
        raise HTTPException(status_code=403, detail="Cross-department access denied.")
    # Re-verify canonical live case_version, cycle_id, opt-out, consent & phone BEFORE arming/dispatch!
    snap = svc.case_reader.get_case_snapshot(str(existing["case_ref"])) if svc.case_reader else None
    if snap is None:
        raise HTTPException(status_code=404, detail="Case not found.")
    live_ver = int(snap.get("version") or snap.get("case_version") or 1)
    if int(existing["case_version"]) != live_ver:
        raise HTTPException(
            status_code=409,
            detail=f"STALE_OUTREACH_CASE_VERSION: preview is v{existing['case_version']}, live case is v{live_ver}.",
        )
    if existing.get("cycle_id") and str(existing["cycle_id"]) != str(snap.get("cycle_id") or ""):
        raise HTTPException(status_code=409, detail="STALE_VERIFICATION_CYCLE: active cycle changed.")
    canonical_phone = snap.get("citizen_phone_e164") or snap.get("verified_phone_e164")
    if canonical_phone and existing.get("recipient_e164") and str(canonical_phone) != str(existing["recipient_e164"]):
        raise HTTPException(status_code=409, detail="RECIPIENT_PHONE_MISMATCH: phone does not match verified citizen record.")

    selected = list(existing.get("selected_channels") or [])
    if "voice" in selected:
        if bool(snap.get("voice_opted_out", False)):
            raise HTTPException(status_code=409, detail="CITIZEN_OPTED_OUT: voice outreach revoked.")
        if not bool(snap.get("voice_consent_active", False)):
            raise HTTPException(status_code=409, detail="VOICE_CONSENT_MISSING: canonical voice consent required.")

    # Queue voice intent inside the authoritative CallPlannerStore ledger (never dials directly!).
    voice_intent_id: str | None = None
    if "voice" in selected and payload.fresh_call_consent_confirmed and hasattr(svc.store, "enqueue_and_optionally_approve_intent"):
        ev_kind = "resolution_verification" if existing["objective_type"] == "resolution_feedback" else "missing_essential_info"
        planned = svc.store.enqueue_and_optionally_approve_intent(  # type: ignore[attr-defined]
            case_ref=str(existing["case_ref"]),
            case_version=live_ver,
            event_kind=ev_kind,
            cycle_id=existing.get("cycle_id"),
            authorized_phone=existing.get("recipient_e164"),
            consent_active=bool(snap.get("voice_consent_active", False)),
            opted_out=bool(snap.get("voice_opted_out", False)),
            declined_before=bool(snap.get("voice_declined", False)),
            already_answered=bool(snap.get("verification_answered", False)),
            case_status="active" if snap.get("status") not in ("CLOSED", "RESOLVED", "REJECTED") else "closed",
            deadline_epoch=snap.get("deadline_epoch"),
            high_risk_or_sensitive=bool(snap.get("sensitive") or snap.get("identity_hiding")),
            summary=str(snap.get("summary") or ""),
            approve=True,
        )
        voice_intent_id = str(planned.get("intent_id") or "")

    # Never claim SENT_LIVE / PLACED_LIVE unless an actual provider acceptance receipt is returned!
    updated = store.approve_and_arm_request(
        request_id,
        approved_by_user_id=str(officer.user_id),
        fresh_call_consent_confirmed=payload.fresh_call_consent_confirmed,
        live_whatsapp_allowed=False,
        live_voice_allowed=False,
    )
    wa_gated = "whatsapp" in selected and not bool(settings.whatsapp_send_enabled)
    voice_gated = "voice" in selected and not bool(settings.voice_live_calls_enabled)
    return {
        "request": updated,
        "voice_intent_id": voice_intent_id,
        "live_send_executed": False,
        "whatsapp_dispatch_status": "GATED_SEND_DISABLED" if wa_gated else ("QUEUED_NO_RECEIPT" if "whatsapp" in selected else "NOT_SELECTED"),
        "voice_dispatch_status": "GATED_PSTN_DISABLED" if voice_gated else ("INTENT_QUEUED_NO_CALL" if "voice" in selected else "NOT_SELECTED"),
        "notice": "Shared durable wait armed with canonical version/consent checks. No live message or paid call dispatched (live flags remain disabled or awaiting provider receipt).",
    }


@router.post("/officer/outreach/{request_id}/cancel")
def cancel_unified_citizen_outreach(
    request_id: str,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    _officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    store = _get_outreach_store(svc)
    existing = store.get_request(request_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Unified outreach request not found.")
    item_dept = existing.get("department_id")
    if item_dept and item_dept not in allowed:
        raise HTTPException(status_code=403, detail="Cross-department access denied.")
    if verified_dept and item_dept and verified_dept != item_dept:
        raise HTTPException(status_code=403, detail="Cross-department access denied.")
    return {"request": store.cancel_request(request_id)}


@router.post("/officer/suggestions/{suggestion_id}/decision")
def decide_officer_voice_suggestion(
    suggestion_id: str,
    payload: OfficerSuggestionDecisionRequest,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    return svc.decide_suggestion(
        settings,
        suggestion_id=suggestion_id,
        officer_department_id=verified_dept,
        allowed_department_ids=allowed,
        decided_by_user_id=officer.user_id,
        decision=payload.decision,
        note=payload.note,
    )


@router.post("/officer/cases/{case_ref}/session", response_model=VoiceSessionTokenResponse)
def create_officer_voice_session(
    case_ref: str,
    payload: OfficerVoiceSessionRequest,
    department_id: str | None = Query(default=None),
    officer_scope: tuple[AuthenticatedCitizen, set[str]] = Depends(get_officer_department_scope),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceSessionTokenResponse:
    officer, allowed = officer_scope
    verified_dept = _validate_requested_dept(department_id, allowed)
    overview = svc.get_officer_case_overview(
        case_ref,
        officer_department_id=verified_dept,
        allowed_department_ids=allowed,
    )
    res = svc.issue_scoped_token(
        settings,
        actor_user_id=officer.user_id,
        actor_role="officer",
        department_id=verified_dept or overview.get("department_id"),
        objective_type=payload.mode,
        case_ref=case_ref,
        case_version=payload.case_version,
        cycle_id=payload.cycle_id,
        language=payload.language,
        consent_confirmed=payload.consent_confirmed,
        identity_verified=True,
        reserve_budget=True,
        mint_live_url=True,
    )
    return VoiceSessionTokenResponse(**res)


# ---- Unified capability-scoped tools shared by PSTN phone & browser voice ----


@router.post("/tools/context")
def tool_voice_context(
    cap: str | None = Depends(_extract_tool_cap),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    svc.assert_enabled(settings)
    sess = svc.verify_tool_capability(cap)
    case_ref = sess.get("case_ref")
    obj = svc.source_adapter.load_objective(case_ref) if (case_ref and svc.source_adapter) else None
    citizen_summary = None
    if (
        sess.get("actor_role") == "citizen"
        and sess.get("consent_confirmed")
        and sess.get("identity_verified")
        and sess.get("actor_user_id")
    ):
        try:
            from app.features.voice_bridge.citizen_lookup import load_citizen_grievance_summary

            citizen_summary = load_citizen_grievance_summary(
                settings,
                uuid.UUID(str(sess["actor_user_id"])),
            )
        except Exception:
            citizen_summary = None
    return {
        "session_id": sess["session_id"],
        "objective_type": sess["objective_type"],
        "language": sess.get("language", "en"),
        "consent_confirmed": bool(sess.get("consent_confirmed")),
        "identity_verified": bool(sess.get("identity_verified")),
        "objective": obj,
        "citizen_grievances_summary": citizen_summary,
    }


@router.post("/tools/consent")
def tool_voice_consent(
    payload: VoiceToolConsentRequest,
    cap: str | None = Depends(_extract_tool_cap),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    svc.assert_enabled(settings)
    sess = svc.verify_tool_capability(cap)
    updated = svc.store.mark_session_consent(sess["session_id"], payload.consent_confirmed)
    if not payload.consent_confirmed:
        svc.end_session(sess["session_id"], final_outcome="released")
    return {"session_id": sess["session_id"], "consent_confirmed": bool(updated and updated.get("consent_confirmed"))}


@router.post("/tools/clarification")
def tool_voice_clarification(
    payload: VoiceClarificationResultInput,
    cap: str | None = Depends(_extract_tool_cap),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    sess = svc.verify_tool_capability(cap)
    if not sess.get("consent_confirmed"):
        raise HTTPException(status_code=403, detail="Explicit session consent required.")
    if sess.get("case_ref") and sess["case_ref"] != payload.case_ref:
        raise HTTPException(status_code=403, detail="Capability not scoped to requested case_ref.")
    return svc.ingest_clarification_result(settings, payload)


@router.post("/tools/verification")
def tool_voice_verification(
    payload: VoiceVerificationResultInput,
    cap: str | None = Depends(_extract_tool_cap),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    sess = svc.verify_tool_capability(cap)
    if not sess.get("consent_confirmed"):
        raise HTTPException(status_code=403, detail="Explicit session consent required.")
    if sess.get("case_ref") and sess["case_ref"] != payload.case_ref:
        raise HTTPException(status_code=403, detail="Capability not scoped to requested case_ref.")
    if sess.get("cycle_id") and str(sess["cycle_id"]) != payload.cycle_id:
        raise HTTPException(status_code=403, detail="Capability not scoped to requested verification cycle.")
    return svc.ingest_verification_result(settings, payload)


@router.post("/tools/intake", response_model=VoiceIntakeDraftResponse)
def tool_voice_intake_draft(
    payload: VoiceIntakeDraftRequest,
    cap: str | None = Depends(_extract_tool_cap),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceIntakeDraftResponse:
    sess = svc.verify_tool_capability(cap)
    if not sess.get("consent_confirmed") or not sess.get("identity_verified") or not sess.get("actor_user_id"):
        raise HTTPException(status_code=401, detail="Verified identity and explicit consent required for draft creation.")
    citizen = AuthenticatedCitizen(user_id=uuid.UUID(str(sess["actor_user_id"])), email=None)
    return VoiceIntakeDraftResponse(**svc.save_confirmed_voice_draft(settings, citizen, payload))


@router.post("/tools/status")
def tool_voice_status(
    payload: VoiceToolStatusRequest,
    cap: str | None = Depends(_extract_tool_cap),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    svc.assert_enabled(settings)
    sess = svc.verify_tool_capability(cap)
    if not sess.get("consent_confirmed") or not sess.get("identity_verified") or not sess.get("actor_user_id"):
        raise HTTPException(status_code=401, detail="Verified identity required before case status disclosure.")
    uid = uuid.UUID(str(sess["actor_user_id"]))
    raw_id = (payload.grievance_id or "").strip()
    try:
        parsed_uuid = uuid.UUID(raw_id)
    except ValueError:
        parsed_uuid = None

    if parsed_uuid is not None:
        citizen = AuthenticatedCitizen(user_id=uid, email=None)
        try:
            return svc.status_adapter.get_citizen_safe_status(
                settings,
                citizen=citizen,
                grievance_id=parsed_uuid,
            )
        except HTTPException:
            raise
        except Exception:
            pass

    from app.features.voice_bridge.citizen_lookup import (
        load_citizen_grievance_summary,
        resolve_citizen_grievance_status,
    )

    found = resolve_citizen_grievance_status(settings, uid, raw_id)
    if found is not None:
        return found
    summary = load_citizen_grievance_summary(settings, uid, recent_limit=5)
    raise HTTPException(
        status_code=404,
        detail=f"No grievance matching '{raw_id}' found on your account (you have {summary['total_count']} submitted grievances).",
    )


@router.post("/tools/whatsapp-handoff")
def tool_voice_whatsapp_handoff(
    payload: VoiceToolWhatsAppHandoffRequest,
    cap: str | None = Depends(_extract_tool_cap),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    svc.assert_enabled(settings)
    sess = svc.verify_tool_capability(cap)
    if not sess.get("consent_confirmed") or not sess.get("identity_verified"):
        raise HTTPException(status_code=401, detail="Verified identity and session consent required.")
    return svc.evaluate_whatsapp_handoff(
        settings,
        recipient_e164=payload.recipient_e164,
        explicit_channel_consent=payload.explicit_channel_consent,
        has_verified_consented_whatsapp=False,
    )


# ---- Admin Voice Operations (genuine persisted data, department-filtered) ----


@router.get("/admin/operations", response_model=VoiceAdminOperationsResponse)
def get_admin_voice_operations(
    department_id: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=100),
    _admin: AuthenticatedCitizen = Depends(require_voice_admin),
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> VoiceAdminOperationsResponse:
    return VoiceAdminOperationsResponse(**svc.get_admin_operations(settings, department_id=department_id, limit=limit))


@router.get("/admin/events")
def get_admin_voice_events(
    department_id: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=100),
    _admin: AuthenticatedCitizen = Depends(require_voice_admin),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    return {"events": svc.list_admin_events(department_id=department_id, limit=limit)}


@router.post("/webhooks/callback")
async def voice_provider_callback(
    request: Request,
    settings: Settings = Depends(get_settings),
    svc: VoiceIntegrationService = Depends(get_voice_integration_service),
) -> dict:
    raw = await request.body()
    if len(raw) > 2_000_000:
        raise HTTPException(status_code=413, detail="Callback payload too large.")
    try:
        parsed = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON callback payload.") from None
    return svc.handle_provider_callback(
        settings,
        signature_header=request.headers.get("elevenlabs-signature", ""),
        raw_body=raw,
        payload=parsed,
    )
