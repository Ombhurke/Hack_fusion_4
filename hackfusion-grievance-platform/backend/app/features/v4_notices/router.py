"""B04 scoped FastAPI router for milestone notification receipts.

Developer A registers this router in `backend/app/main.py` and overrides
`get_notices_caller_scope` and `get_notices_service`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status

from app.features.v4_notices.service import MilestoneNotificationService
from contracts.v4 import C7NotificationReceipt

router = APIRouter(prefix="/v4/notices", tags=["v4-notices"])

NoticeCallerRole = Literal["citizen_owner", "officer", "supervisor", "admin"]


@dataclass(frozen=True)
class NoticesCallerScope:
    """Server-derived identity, verified role, and authorized case IDs."""

    actor_id: str
    role_scope: NoticeCallerRole
    authorized_case_ids: set[str]


def get_notices_caller_scope() -> NoticesCallerScope:
    """Developer A overrides with real authenticated DB scope resolver."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated notices caller scope resolver is required.",
    )


def get_notices_service() -> MilestoneNotificationService:
    """Developer A overrides with durable Postgres-backed MilestoneNotificationService."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_notices durable repository adapter is pending Developer A registration.",
    )


@router.get("/cases/{case_id}/receipts", response_model=list[C7NotificationReceipt])
def list_case_notice_receipts_route(
    case_id: str,
    caller: NoticesCallerScope = Depends(get_notices_caller_scope),
    svc: MilestoneNotificationService = Depends(get_notices_service),
) -> list[C7NotificationReceipt]:
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to read notification receipts for this case.",
        )
    receipts = svc.list_receipts_for_case(case_id)
    if caller.role_scope == "citizen_owner":
        receipts = [
            r
            for r in receipts
            if r.visibility == "citizen_owner" and r.audience_key == caller.actor_id
        ]
    return receipts
