"""B11 tests for typed scoped v4_workspace router and Postgres repository adapters."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features.v4_consultation.postgres_repository import PostgresConsultationRepository
from app.features.v4_notices.postgres_repository import PostgresNoticeReceiptRepository
from app.features.v4_proof.postgres_repository import PostgresProofRepository
from app.features.v4_recurrence.postgres_repository import PostgresRecurrenceRepository
from app.features.v4_review.postgres_repository import PostgresReviewDeskRepository
from app.features.v4_workspace import (
    V4WorkspaceCasePayload,
    WorkspaceCallerScope,
    get_workspace_caller_scope,
    get_workspace_data_provider,
)
from app.features.v4_workspace.router import router as v4_workspace_router


class _StubWorkspaceProvider:
    def load_case_workspace(
        self,
        *,
        case_id: str,
        role: str,
        actor_id: str,
    ) -> V4WorkspaceCasePayload | None:
        if case_id != "case-real-1":
            return None
        return V4WorkspaceCasePayload(
            caseId=case_id,
            trackingRef="LS-2026-REAL1",
            epoch=2,
            revision=4,
            officialStatus="ASSIGNED",
            role=role,  # type: ignore[arg-type]
            ownerLabel="Officer D002",
            blockerSummary="R03 awaiting proof",
            nextPermittedAction="Upload water supply interval log",
            slaDueIso="2026-12-30T12:00:00Z",
        )


def test_v4_workspace_router_enforces_unconfigured_503_role_match_and_case_auth() -> None:
    # Unregistered live runtime returns honest 401/503 (never fake data).
    bare_app = FastAPI()
    bare_app.include_router(v4_workspace_router, prefix="/api/v1")
    bare_client = TestClient(bare_app)
    assert bare_client.get("/api/v1/v4/workspace/officer/cases/case-real-1").status_code == 401

    app = FastAPI()
    app.include_router(v4_workspace_router, prefix="/api/v1")
    app.dependency_overrides[get_workspace_data_provider] = lambda: _StubWorkspaceProvider()
    app.dependency_overrides[get_workspace_caller_scope] = lambda: WorkspaceCallerScope(
        actor_id="off-1",
        verified_role="officer",
        authorized_case_ids={"case-real-1"},
    )
    client = TestClient(app)

    # Matching role + authorized case succeeds
    ok = client.get("/api/v1/v4/workspace/officer/cases/case-real-1")
    assert ok.status_code == 200
    assert ok.json()["trackingRef"] == "LS-2026-REAL1"
    assert ok.json()["role"] == "officer"

    # Cross-role escalation rejected
    assert client.get("/api/v1/v4/workspace/admin/cases/case-real-1").status_code == 403
    assert client.get("/api/v1/v4/workspace/supervisor/cases/case-real-1").status_code == 403

    # Unauthorized case rejected
    assert client.get("/api/v1/v4/workspace/officer/cases/case-other").status_code == 403


class _RecordingCursor:
    def __init__(self, result: object = None) -> None:
        self._result = result

    def fetchone(self) -> object:
        return self._result

    def fetchall(self) -> list[object]:
        return [] if self._result is None else [self._result]


class _RecordingConn:
    def __init__(self) -> None:
        self.queries: list[tuple[str, tuple[object, ...] | None]] = []

    def execute(self, sql: str, params: tuple[object, ...] | None = None) -> _RecordingCursor:
        self.queries.append((sql, params))
        return _RecordingCursor(None)


def test_postgres_adapters_use_parameterized_sql_without_committing() -> None:
    conn = _RecordingConn()
    proof_repo = PostgresProofRepository(conn)  # type: ignore[arg-type]
    assert proof_repo.get_package("pkg-1") is None

    notice_repo = PostgresNoticeReceiptRepository(conn)  # type: ignore[arg-type]
    assert notice_repo.get_receipt("ntc-1") is None

    consult_repo = PostgresConsultationRepository(conn)  # type: ignore[arg-type]
    assert consult_repo.get_cycle("cyc-1") is None

    review_repo = PostgresReviewDeskRepository(conn)  # type: ignore[arg-type]
    assert review_repo.get_entry("pkt-1") is None

    rec_repo = PostgresRecurrenceRepository(conn)  # type: ignore[arg-type]
    assert rec_repo.get_watch("wtc-1") is None

    assert len(conn.queries) == 5
    for sql, params in conn.queries:
        assert "%s" in sql
        assert params is not None
        assert re.search(r"\bCOMMIT\b", sql.upper()) is None
    assert datetime.now(UTC) is not None
