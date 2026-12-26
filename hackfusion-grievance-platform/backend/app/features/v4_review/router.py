"""B07 scoped FastAPI router for independent review desk queue & decisions.

Developer A registers this router in `backend/app/main.py` and overrides
`get_review_caller_scope` and `get_review_service`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.features.v4_review.service import IndependentReviewDeskService, ReviewQueueEntry
from contracts.v4 import C5ReviewDecisionReceipt, ContractRejectionError, ReviewDecisionKind

router = APIRouter(prefix="/v4/review", tags=["v4-review"])

ReviewRole = Literal["supervisor", "independent_reviewer", "platform_admin"]


@dataclass(frozen=True)
class ReviewCallerScope:
    """Server-derived reviewer identity & verified role (never taken from request body)."""

    actor_id: str
    reviewer_role: ReviewRole
    authorized_case_ids: set[str]


class SubmitReviewDecisionRequest(BaseModel):
    """Client payload bound strictly to current C5 packet version & digest."""

    model_config = ConfigDict(extra="forbid")

    decision: ReviewDecisionKind
    rationale: str = Field(min_length=3, max_length=600)
    matching_digest: str = Field(min_length=32, max_length=128)
    packet_version: int = Field(ge=1)
    ttl_hours: int = Field(default=24, ge=1, le=168)
    blocker_codes: list[str] = Field(default_factory=list)


def get_review_caller_scope() -> ReviewCallerScope:
    """Developer A overrides with real authenticated DB reviewer scope resolver."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated independent reviewer scope resolver is required.",
    )


def get_review_service() -> IndependentReviewDeskService:
    """Developer A overrides with durable Postgres-backed IndependentReviewDeskService."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_review durable repository adapter is pending Developer A registration.",
    )


@router.get("/queue", response_model=list[ReviewQueueEntry])
def list_review_queue_route(
    entry_status: str | None = Query(default=None, alias="status"),
    caller: ReviewCallerScope = Depends(get_review_caller_scope),
    svc: IndependentReviewDeskService = Depends(get_review_service),
) -> list[ReviewQueueEntry]:
    entries = svc.list_queue_entries(status=entry_status)
    return [e for e in entries if e.packet.case_id in caller.authorized_case_ids]


@router.get("/cases/{case_id}/entries", response_model=list[ReviewQueueEntry])
def list_case_review_entries_route(
    case_id: str,
    caller: ReviewCallerScope = Depends(get_review_caller_scope),
    svc: IndependentReviewDeskService = Depends(get_review_service),
) -> list[ReviewQueueEntry]:
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view review entries for this case.",
        )
    return svc.list_entries_for_case(case_id)


@router.post(
    "/packets/{packet_id}/decisions",
    response_model=C5ReviewDecisionReceipt,
    status_code=status.HTTP_201_CREATED,
)
def submit_review_decision_route(
    packet_id: str,
    body: SubmitReviewDecisionRequest,
    caller: ReviewCallerScope = Depends(get_review_caller_scope),
    svc: IndependentReviewDeskService = Depends(get_review_service),
) -> C5ReviewDecisionReceipt:
    try:
        entry = svc.get_entry(packet_id)
    except ContractRejectionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if entry.packet.case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to decide on this grievance review packet.",
        )
    try:
        return svc.submit_decision(
            packet_id=packet_id,
            reviewer_id=caller.actor_id,
            reviewer_role=caller.reviewer_role,
            decision=body.decision,
            rationale=body.rationale,
            matching_digest=body.matching_digest,
            packet_version=body.packet_version,
            ttl_hours=body.ttl_hours,
            blocker_codes=body.blocker_codes,
        )
    except ContractRejectionError as exc:
        if exc.code in {"STALE_REVISION", "DIGEST_MISMATCH", "CONTRACT_EXPIRED"}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
