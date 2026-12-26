"""B06 scoped FastAPI router for read-only frozen response coverage snapshots.

Developer A registers this router in `backend/app/main.py` and overrides
`get_coverage_caller_scope` and `get_coverage_repository`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status

from app.features.v4_coverage.repository import CoverageSnapshotRepositoryPort
from app.features.v4_coverage.service import CoverageEvaluationResult

router = APIRouter(prefix="/v4/coverage", tags=["v4-coverage"])

CoverageCallerRole = Literal["citizen_owner", "officer", "supervisor", "admin"]


@dataclass(frozen=True)
class CoverageCallerScope:
    """Server-derived caller scope; coverage counters are staff-only."""

    actor_id: str
    role_scope: CoverageCallerRole
    authorized_cycle_ids: set[str]


def get_coverage_caller_scope() -> CoverageCallerScope:
    """Developer A overrides with real authenticated DB scope resolver."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authenticated coverage caller scope resolver is required.",
    )


def get_coverage_repository() -> CoverageSnapshotRepositoryPort:
    """Developer A overrides with PostgresCoverageSnapshotRepository(conn)."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="v4_coverage durable repository adapter is pending Developer A registration.",
    )


@router.get("/cycles/{cycle_id}/snapshots", response_model=list[CoverageEvaluationResult])
def list_cycle_coverage_snapshots_route(
    cycle_id: str,
    caller: CoverageCallerScope = Depends(get_coverage_caller_scope),
    repo: CoverageSnapshotRepositoryPort = Depends(get_coverage_repository),
) -> list[CoverageEvaluationResult]:
    if caller.role_scope == "citizen_owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cohort response coverage snapshots are restricted to authorized staff.",
        )
    if cycle_id not in caller.authorized_cycle_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view coverage for this consultation cycle.",
        )
    return repo.list_snapshots_for_cycle(cycle_id)


@router.get("/cycles/{cycle_id}/latest", response_model=CoverageEvaluationResult | None)
def get_latest_cycle_coverage_snapshot_route(
    cycle_id: str,
    caller: CoverageCallerScope = Depends(get_coverage_caller_scope),
    repo: CoverageSnapshotRepositoryPort = Depends(get_coverage_repository),
) -> CoverageEvaluationResult | None:
    if caller.role_scope == "citizen_owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cohort response coverage snapshots are restricted to authorized staff.",
        )
    if cycle_id not in caller.authorized_cycle_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Caller is not authorized to view coverage for this consultation cycle.",
        )
    items = repo.list_snapshots_for_cycle(cycle_id)
    return items[0] if items else None
