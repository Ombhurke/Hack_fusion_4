"""B08 scoped FastAPI router for read-only recurrence watches & candidate events.

Developer A registers this router in `backend/app/main.py` and overrides
`get_recurrence_caller_scope` and `get_recurrence_service`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status

from app.features.v4_recurrence.service import (
    RecurrenceMatchOutcome,
    RecurrenceWatchRecord,
    RecurrenceWatchService,
)

router = APIRouter(prefix="/v4/recurrence", tags=["v4-recurrence"])

RecurrenceCallerRole = Literal["citizen_owner", "officer", "supervisor", "admin"]


@dataclass(frozen=True)
class RecurrenceCallerScope:
    """Server-derived identity; recurrence watch internals are staff-only."""

    actor_id: str
    role_scope: RecurrenceCallerRole
    authorized_case_ids: set[str]


def get_recurrence_caller_scope() -> RecurrenceCallerScope:
    """Developer A overrides with real authenticated DB scope resolver."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated recurrence caller scope resolver is required.",
    )


def get_recurrence_service() -> RecurrenceWatchService:
    """Developer A overrides with durable Postgres-backed RecurrenceWatchService."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_recurrence durable repository adapter is pending Developer A registration.",
    )


@router.get("/cases/{case_id}/watches", response_model=list[RecurrenceWatchRecord])
def list_case_recurrence_watches_route(
    case_id: str,
    caller: RecurrenceCallerScope = Depends(get_recurrence_caller_scope),
    svc: RecurrenceWatchService = Depends(get_recurrence_service),
) -> list[RecurrenceWatchRecord]:
    if caller.role_scope == "citizen_owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Recurrence watch records are restricted to authorized staff.",
        )
    if case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view recurrence watches for this case.",
        )
    return svc.list_watches_for_case(case_id)


@router.get("/watches/{watch_id}/candidates", response_model=list[RecurrenceMatchOutcome])
def list_watch_candidates_route(
    watch_id: str,
    caller: RecurrenceCallerScope = Depends(get_recurrence_caller_scope),
    svc: RecurrenceWatchService = Depends(get_recurrence_service),
) -> list[RecurrenceMatchOutcome]:
    if caller.role_scope == "citizen_owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Recurrence candidate signals are restricted to authorized staff.",
        )
    watch = svc.get_watch(watch_id)
    if watch is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recurrence watch '{watch_id}' not found.",
        )
    if watch.case_id not in caller.authorized_case_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view candidates for this recurrence watch.",
        )
    return svc.list_candidates_for_watch(watch_id)
