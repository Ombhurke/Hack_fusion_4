"""B05 scoped FastAPI router for consultation cycles and citizen replies.

Developer A registers this router in `backend/app/main.py` and overrides
`get_consultation_caller_scope` and `get_consultation_service`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.features.v4_consultation.service import (
    ConsultationCycleRecord,
    ConsultationCycleService,
    ConsultationReplyRecord,
    ReplySubmissionOutcome,
)
from contracts.v4 import CitizenConsultationOutcome, ContractRejectionError

router = APIRouter(prefix="/v4/consultation", tags=["v4-consultation"])

ConsultationRole = Literal["citizen_owner", "officer", "supervisor", "admin"]


@dataclass(frozen=True)
class ConsultationCallerScope:
    """Server-derived identity, verified role, and authorized case IDs."""

    actor_id: str
    role_scope: ConsultationRole
    authorized_case_ids: set[str]
    case_owner_ids: dict[str, str]


class ConsultationReplyRequest(BaseModel):
    """Client body for submitting a consultation response (never carries owner_user_id)."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=4, max_length=128)
    epoch: int = Field(ge=1)
    outcome: CitizenConsultationOutcome
    counter_evidence_package_id: str | None = Field(default=None, max_length=128)
    segment_hint: str | None = Field(default=None, max_length=160)
    note: str | None = Field(default=None, max_length=600)


class SanitizedConsultationReplyView(BaseModel):
    """Reply view hiding raw owner_user_id on shared/non-owner scopes."""

    model_config = ConfigDict(extra="forbid")

    reply_id: str
    cycle_id: str
    case_id: str
    epoch: int
    outcome: CitizenConsultationOutcome
    server_received_at: str
    is_late: bool
    is_effective: bool
    counter_evidence_package_id: str | None = None
    segment_hint: str | None = None
    note: str | None = None


def _to_reply_view(r: ConsultationReplyRecord) -> SanitizedConsultationReplyView:
    return SanitizedConsultationReplyView(
        reply_id=r.reply_id,
        cycle_id=r.cycle_id,
        case_id=r.case_id,
        epoch=r.epoch,
        outcome=r.outcome,
        server_received_at=r.server_received_at.isoformat(),
        is_late=r.is_late,
        is_effective=r.is_effective,
        counter_evidence_package_id=r.counter_evidence_package_id,
        segment_hint=r.segment_hint,
        note=r.note,
    )


def get_consultation_caller_scope() -> ConsultationCallerScope:
    """Developer A overrides with real authenticated DB scope resolver."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated consultation caller scope resolver is required.",
    )


def get_consultation_service() -> ConsultationCycleService:
    """Developer A overrides with durable Postgres-backed ConsultationCycleService."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_consultation durable repository adapter is pending Developer A registration.",
    )


@router.get("/cases/{case_id}/cycles", response_model=list[ConsultationCycleRecord])
def list_case_consultation_cycles_route(
    case_id: str,
    caller: ConsultationCallerScope = Depends(get_consultation_caller_scope),
    svc: ConsultationCycleService = Depends(get_consultation_service),
) -> list[ConsultationCycleRecord]:
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view consultation cycles for this case.",
        )
    return svc.list_cycles_for_case(case_id)


@router.get("/cycles/{cycle_id}/replies", response_model=list[SanitizedConsultationReplyView])
def list_cycle_replies_route(
    cycle_id: str,
    caller: ConsultationCallerScope = Depends(get_consultation_caller_scope),
    svc: ConsultationCycleService = Depends(get_consultation_service),
) -> list[SanitizedConsultationReplyView]:
    try:
        cycle = svc.get_cycle(cycle_id)
    except ContractRejectionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if cycle.case_id not in caller.authorized_case_ids and not (
        set(cycle.eligible_case_ids) & caller.authorized_case_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view replies for this consultation cycle.",
        )
    replies = svc.get_reply_history(cycle_id)
    if caller.role_scope == "citizen_owner":
        replies = [r for r in replies if r.case_id in caller.authorized_case_ids]
    return [_to_reply_view(r) for r in replies]


@router.post(
    "/cycles/{cycle_id}/replies",
    response_model=ReplySubmissionOutcome,
    status_code=status.HTTP_201_CREATED,
)
def submit_consultation_reply_route(
    cycle_id: str,
    body: ConsultationReplyRequest,
    caller: ConsultationCallerScope = Depends(get_consultation_caller_scope),
    svc: ConsultationCycleService = Depends(get_consultation_service),
) -> ReplySubmissionOutcome:
    if caller.role_scope != "citizen_owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the authenticated citizen_owner may submit consultation replies.",
        )
    if body.case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to reply on this grievance case.",
        )
    expected_owner = caller.case_owner_ids.get(body.case_id)
    if not expected_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authoritative case ownership could not be verified.",
        )
    try:
        res = svc.submit_reply(
            cycle_id=cycle_id,
            case_id=body.case_id,
            owner_user_id=caller.actor_id,
            expected_case_owner_id=expected_owner,
            epoch=body.epoch,
            outcome=body.outcome,
            counter_evidence_package_id=body.counter_evidence_package_id,
            segment_hint=body.segment_hint,
            note=body.note,
        )
    except ContractRejectionError as exc:
        http_status = (
            status.HTTP_409_CONFLICT
            if exc.code in {"STALE_REVISION", "STALE_CASE_EPOCH", "DUPLICATE_EVENT"}
            else status.HTTP_403_FORBIDDEN
        )
        raise HTTPException(status_code=http_status, detail=str(exc)) from exc

    from app.core.config import get_settings

    settings = get_settings()
    if settings.database_url:
        try:
            from app.features.v4_workspace.consultation_lifecycle import (
                reconcile_citizen_reply_effect,
            )

            reconcile_citizen_reply_effect(
                cycle_id=cycle_id,
                case_id=body.case_id,
                reply_id=res.reply.reply_id,
                epoch=res.reply.epoch,
                outcome=str(res.reply.outcome),
                is_late=bool(res.reply.is_late),
                note=res.reply.note,
                settings=settings,
            )
        except Exception:
            import logging

            logging.getLogger("loksuno.v4.consultation").exception(
                "Reply reconciliation deferred for cycle=%s reply=%s",
                cycle_id,
                res.reply.reply_id,
            )
    return res
