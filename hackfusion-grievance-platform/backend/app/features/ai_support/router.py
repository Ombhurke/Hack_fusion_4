"""FastAPI router for Citizen Support AI sessions, messages, and feedback (A01)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.dependencies import (
    get_optional_citizen,
    get_support_orchestrator,
    get_support_session_manager,
    get_support_telemetry,
)
from app.features.ai_support.errors import SupportRuntimeError, build_safe_error_envelope
from app.features.ai_support.orchestrator import CitizenSupportOrchestrator
from app.features.ai_support.schemas import (
    CreateSupportSessionRequest,
    SendSupportMessageRequest,
    SupportFeedbackRequest,
    SupportFeedbackResponse,
    SupportMessageResponse,
    SupportSessionResponse,
)
from app.features.ai_support.session_manager import SupportSessionManager
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter

router = APIRouter(prefix="/ai/support", tags=["ai-support"])


def _raise_http_for_runtime_error(exc: SupportRuntimeError, trace_id: str) -> HTTPException:
    envelope = build_safe_error_envelope(
        exc.code,
        trace_id=trace_id,
        locale=exc.locale,
        retryable=exc.retryable,
        user_message=exc.user_message,
    )
    return HTTPException(status_code=exc.http_status, detail=envelope.model_dump(mode="json"))


@router.post(
    "/sessions",
    response_model=SupportSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an authenticated or anonymous citizen support session",
)
def create_support_session(
    payload: CreateSupportSessionRequest,
    citizen: AuthenticatedCitizen | None = Depends(get_optional_citizen),
    sessions: SupportSessionManager = Depends(get_support_session_manager),
    telemetry: InMemoryTelemetryEmitter = Depends(get_support_telemetry),
) -> SupportSessionResponse:
    trace_id = f"tr_{uuid.uuid4().hex[:16]}"
    created = sessions.create_session(payload, citizen=citizen)
    telemetry.emit(
        "support.session.started",
        outcome="success",
        trace_id=trace_id,
        safe_dimensions={
            "owner_type": created.owner_type,
            "locale": created.preferred_language,
        },
    )
    return created


@router.get(
    "/sessions/{session_id}",
    response_model=SupportSessionResponse,
    summary="Resume an owned active support session",
)
def get_support_session(
    session_id: uuid.UUID,
    citizen: AuthenticatedCitizen | None = Depends(get_optional_citizen),
    x_support_session_token: str | None = Header(default=None),
    sessions: SupportSessionManager = Depends(get_support_session_manager),
) -> SupportSessionResponse:
    trace_id = f"tr_{uuid.uuid4().hex[:16]}"
    try:
        rec = sessions.load_owned_session(
            session_id,
            citizen=citizen,
            anon_token=x_support_session_token,
        )
    except SupportRuntimeError as exc:
        raise _raise_http_for_runtime_error(exc, trace_id) from exc

    return SupportSessionResponse(
        session_id=rec.session_id,
        owner_type=rec.owner_type,
        status=rec.status,
        preferred_language=rec.preferred_language,
        expires_at=rec.expires_at,
        messages=rec.messages,
    )


@router.post(
    "/sessions/{session_id}/messages",
    response_model=SupportMessageResponse,
    summary="Send a citizen support message through the A01 orchestrator",
)
async def send_support_message(
    session_id: uuid.UUID,
    payload: SendSupportMessageRequest,
    citizen: AuthenticatedCitizen | None = Depends(get_optional_citizen),
    x_support_session_token: str | None = Header(default=None),
    orchestrator: CitizenSupportOrchestrator = Depends(get_support_orchestrator),
) -> SupportMessageResponse:
    trace_id = f"tr_{uuid.uuid4().hex[:16]}"
    try:
        return await orchestrator.handle_message(
            session_id,
            payload,
            citizen=citizen,
            anon_token=x_support_session_token,
        )
    except SupportRuntimeError as exc:
        raise _raise_http_for_runtime_error(exc, trace_id) from exc


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Close an owned support session",
)
def close_support_session(
    session_id: uuid.UUID,
    citizen: AuthenticatedCitizen | None = Depends(get_optional_citizen),
    x_support_session_token: str | None = Header(default=None),
    sessions: SupportSessionManager = Depends(get_support_session_manager),
) -> Response:
    trace_id = f"tr_{uuid.uuid4().hex[:16]}"
    try:
        sessions.close_session(
            session_id,
            citizen=citizen,
            anon_token=x_support_session_token,
        )
    except SupportRuntimeError as exc:
        raise _raise_http_for_runtime_error(exc, trace_id) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/feedback",
    response_model=SupportFeedbackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit citizen support helpfulness feedback (A09 foundation)",
)
def submit_support_feedback(
    payload: SupportFeedbackRequest,
    citizen: AuthenticatedCitizen | None = Depends(get_optional_citizen),
    x_support_session_token: str | None = Header(default=None),
    sessions: SupportSessionManager = Depends(get_support_session_manager),
    telemetry: InMemoryTelemetryEmitter = Depends(get_support_telemetry),
) -> SupportFeedbackResponse:
    trace_id = f"tr_{uuid.uuid4().hex[:16]}"
    try:
        sessions.load_owned_session(
            payload.session_id,
            citizen=citizen,
            anon_token=x_support_session_token,
        )
    except SupportRuntimeError as exc:
        raise _raise_http_for_runtime_error(exc, trace_id) from exc

    event = telemetry.emit(
        "support.feedback.submitted",
        outcome="success",
        trace_id=trace_id,
        safe_dimensions={
            "helpful": payload.helpful,
            "reason_code": payload.reason_code,
        },
    )
    return SupportFeedbackResponse(recorded=True, event_id=event.event_id, trace_id=trace_id)
