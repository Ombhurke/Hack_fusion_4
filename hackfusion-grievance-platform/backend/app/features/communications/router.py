"""FastAPI routers for n8n communication orchestration, signed actions & webhooks."""

from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status

from app.core.config import Settings, get_settings
from app.features.communications.n8n_client import EventPayloadConflictError
from app.features.communications.schemas import (
    CommunicationEventAck,
    CommunicationEventPayload,
    CommunicationReadinessResponse,
    DeliveryStatusWebhookRequest,
    DeliveryStatusWebhookResponse,
    ElevenLabsCallOutcomeRequest,
    EscalationRequest,
    EscalationResponse,
    RecordWorkerAckRequest,
    RecordWorkerAckResponse,
    ResolveDispatchRequest,
    ResolveDispatchResponse,
    VerifyWebhookRequest,
    VerifyWebhookResponse,
    WorkerAckStateResponse,
)
from app.features.communications.security import (
    CommunicationAuthError,
    verify_elevenlabs_signature,
    verify_internal_service_token,
    verify_twilio_signature,
)
from app.features.communications.service import CommunicationOrchestrationService

internal_router = APIRouter(prefix="/internal", tags=["Internal Communications"])
public_router = APIRouter(prefix="/communications", tags=["Communications Webhooks"])


@lru_cache(maxsize=1)
def _default_service() -> CommunicationOrchestrationService:
    return CommunicationOrchestrationService(get_settings())


def get_communication_service(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> CommunicationOrchestrationService:
    svc = getattr(request.app.state, "communication_service", None)
    if svc is None:
        svc = (
            _default_service()
            if settings is get_settings()
            else CommunicationOrchestrationService(settings)
        )
        request.app.state.communication_service = svc
    return svc


def _require_internal_auth(
    authorization: str | None = Header(default=None),
    x_internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
    settings: Settings = Depends(get_settings),
) -> None:
    try:
        verify_internal_service_token(
            expected=settings.communications_internal_token,
            provided=x_internal_token or authorization,
        )
    except CommunicationAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Internal service-to-service endpoints (Python <-> n8n)
# ---------------------------------------------------------------------------
@internal_router.post(
    "/communications/verify-webhook",
    response_model=VerifyWebhookResponse,
    dependencies=[Depends(_require_internal_auth)],
)
def post_verify_webhook(
    payload: VerifyWebhookRequest,
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> VerifyWebhookResponse:
    """Verify HMAC-SHA256 `X-LokSuno-Signature` and durable event_id/payload-hash idempotency."""
    try:
        return svc.verify_inbound_webhook(payload)
    except CommunicationAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except EventPayloadConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@internal_router.post(
    "/communications/resolve-dispatch",
    response_model=ResolveDispatchResponse,
    dependencies=[Depends(_require_internal_auth)],
)
def post_resolve_dispatch(
    payload: ResolveDispatchRequest,
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> ResolveDispatchResponse:
    """Resolve an authorized recipient strictly from PostgreSQL (zero caller PII trusted)."""
    try:
        return svc.resolve_dispatch(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@internal_router.post(
    "/communications/events",
    response_model=CommunicationEventAck,
    dependencies=[Depends(_require_internal_auth)],
)
def ingest_communication_event(
    payload: CommunicationEventPayload,
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> CommunicationEventAck:
    try:
        return svc.emit_event(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@internal_router.get(
    "/assignments/{assignment_id}/communication-state",
    response_model=WorkerAckStateResponse,
    dependencies=[Depends(_require_internal_auth)],
)
def read_assignment_communication_state(
    assignment_id: str,
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> WorkerAckStateResponse:
    return svc.get_worker_state(assignment_id)


@internal_router.post(
    "/assignments/{assignment_id}/acknowledgement",
    response_model=RecordWorkerAckResponse,
    dependencies=[Depends(_require_internal_auth)],
)
def post_worker_acknowledgement(
    assignment_id: str,
    payload: RecordWorkerAckRequest,
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> RecordWorkerAckResponse:
    return svc.record_worker_acknowledgement(assignment_id, payload)


@internal_router.post(
    "/communications/delivery-status",
    response_model=DeliveryStatusWebhookResponse,
    dependencies=[Depends(_require_internal_auth)],
)
def post_delivery_status(
    payload: DeliveryStatusWebhookRequest,
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> DeliveryStatusWebhookResponse:
    return svc.record_delivery_status(payload)


@internal_router.post(
    "/communications/escalation",
    response_model=EscalationResponse,
    dependencies=[Depends(_require_internal_auth)],
)
def post_communication_escalation(
    payload: EscalationRequest,
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> EscalationResponse:
    return svc.escalate_unacknowledged(payload)


# ---------------------------------------------------------------------------
# Signed worker email links & verified provider webhooks
# ---------------------------------------------------------------------------
@public_router.get("/readiness", response_model=CommunicationReadinessResponse)
def get_communication_readiness(
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> CommunicationReadinessResponse:
    """Return boolean-only readiness flags without exposing secrets."""
    return svc.readiness()


@public_router.get("/worker-action", response_model=RecordWorkerAckResponse)
@public_router.post("/worker-action", response_model=RecordWorkerAckResponse)
def execute_signed_worker_action(
    token: str = Query(..., min_length=10, max_length=1024),
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> RecordWorkerAckResponse:
    try:
        return svc.handle_signed_worker_action(token)
    except CommunicationAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc


def _twilio_callback_url(request: Request, settings: Settings) -> str:
    """Reconstruct exact callback URL without trusting spoofable X-Forwarded-Host headers."""
    configured = (settings.public_api_base_url or "").strip().rstrip("/")
    low = configured.lower()
    is_local_default = (
        not configured or "127.0.0.1" in low or "localhost" in low or "0.0.0.0" in low
    )
    env = (settings.app_env or "").strip().lower()
    if env in {"production", "staging"} and low.startswith("https://") and not is_local_default:
        base = configured
        path = request.url.path
        query = request.url.query
        return f"{base}{path}?{query}" if query else f"{base}{path}"
    # Local/test fallback strictly uses the socket-level URL (ignores untrusted forwarded host).
    return str(request.url)


@public_router.post("/webhooks/twilio/whatsapp")
async def twilio_inbound_whatsapp(
    request: Request,
    x_twilio_signature: str | None = Header(default=None, alias="X-Twilio-Signature"),
    settings: Settings = Depends(get_settings),
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> dict[str, object]:
    form = await request.form()
    params = {str(k): str(v) for k, v in form.items()}
    if not verify_twilio_signature(
        auth_token=settings.twilio_auth_token,
        url=_twilio_callback_url(request, settings),
        params=params,
        signature_header=x_twilio_signature,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Twilio webhook signature.",
        )
    res = svc.handle_inbound_whatsapp(
        from_phone=params.get("From", ""),
        body=params.get("Body", ""),
        message_sid=params.get("MessageSid", ""),
    )
    if res is None:
        return {"processed": False, "reason": "no_matching_pending_assignment_or_keyword"}
    return {"processed": True, "result": res.model_dump(mode="json")}


@public_router.post("/webhooks/twilio/status")
async def twilio_delivery_status_callback(
    request: Request,
    x_twilio_signature: str | None = Header(default=None, alias="X-Twilio-Signature"),
    settings: Settings = Depends(get_settings),
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> DeliveryStatusWebhookResponse:
    form = await request.form()
    params = {str(k): str(v) for k, v in form.items()}
    if not verify_twilio_signature(
        auth_token=settings.twilio_auth_token,
        url=_twilio_callback_url(request, settings),
        params=params,
        signature_header=x_twilio_signature,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Twilio webhook signature.",
        )
    raw_status = (params.get("MessageStatus") or params.get("CallStatus") or "queued").lower()
    mapped_status = {
        "queued": "QUEUED",
        "sending": "QUEUED",
        "sent": "SENT",
        "delivered": "DELIVERED",
        "read": "READ",
        "failed": "FAILED",
        "undelivered": "FAILED",
    }.get(raw_status, "SENT")
    sid = params.get("MessageSid") or params.get("CallSid") or "unknown"
    return svc.record_delivery_status(
        DeliveryStatusWebhookRequest(
            idempotency_key=f"twilio-cb:{sid}:{mapped_status}",
            assignment_id=params.get("assignment_id") or None,
            channel="voice_call" if "CallSid" in params else "whatsapp",
            delivery_status=mapped_status,  # type: ignore[arg-type]
            provider_message_id=params.get("MessageSid") or None,
            call_sid=params.get("CallSid") or None,
            error_code=params.get("ErrorCode") or None,
        )
    )


@public_router.post("/webhooks/elevenlabs/decision", response_model=RecordWorkerAckResponse)
@public_router.post("/webhooks/elevenlabs/post-call", response_model=RecordWorkerAckResponse)
async def elevenlabs_outcome_webhook(
    request: Request,
    payload: ElevenLabsCallOutcomeRequest,
    elevenlabs_signature: str | None = Header(default=None, alias="ElevenLabs-Signature"),
    settings: Settings = Depends(get_settings),
    svc: CommunicationOrchestrationService = Depends(get_communication_service),
) -> RecordWorkerAckResponse:
    raw_body = await request.body()
    if not verify_elevenlabs_signature(
        webhook_secret=settings.elevenlabs_webhook_secret,
        raw_body=raw_body,
        signature_header=elevenlabs_signature,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid ElevenLabs webhook signature.",
        )
    return svc.handle_elevenlabs_outcome(payload)
