"""B11 comprehensive tests for scoped B feature routers and Postgres repository round-trips."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features.v4_consultation.postgres_repository import PostgresConsultationRepository
from app.features.v4_consultation.router import (
    ConsultationCallerScope,
    get_consultation_caller_scope,
    get_consultation_service,
)
from app.features.v4_consultation.router import router as consultation_router
from app.features.v4_consultation.service import ConsultationCycleService
from app.features.v4_coverage.postgres_repository import PostgresCoverageSnapshotRepository
from app.features.v4_coverage.repository import InMemoryCoverageSnapshotRepository
from app.features.v4_coverage.router import (
    CoverageCallerScope,
    get_coverage_caller_scope,
    get_coverage_repository,
)
from app.features.v4_coverage.router import router as coverage_router
from app.features.v4_coverage.service import compute_coverage_snapshot
from app.features.v4_notices.postgres_repository import PostgresNoticeReceiptRepository
from app.features.v4_notices.router import (
    NoticesCallerScope,
    get_notices_caller_scope,
    get_notices_service,
)
from app.features.v4_notices.router import router as notices_router
from app.features.v4_notices.service import MilestoneNoticeIntent, MilestoneNotificationService
from app.features.v4_proof.postgres_repository import PostgresProofRepository
from app.features.v4_proof.router import (
    ProofCallerScope,
    get_proof_caller_scope,
    get_v4_proof_service,
)
from app.features.v4_proof.router import router as proof_router
from app.features.v4_proof.service import InMemoryPrivateProofStorage, PrivateProofIntakeService
from app.features.v4_recurrence.postgres_repository import PostgresRecurrenceRepository
from app.features.v4_recurrence.router import (
    RecurrenceCallerScope,
    get_recurrence_caller_scope,
    get_recurrence_service,
)
from app.features.v4_recurrence.router import router as recurrence_router
from app.features.v4_recurrence.service import QualifyingReportEvent, RecurrenceWatchService
from app.features.v4_review.postgres_repository import PostgresReviewDeskRepository
from app.features.v4_review.router import (
    ReviewCallerScope,
    get_review_caller_scope,
    get_review_service,
)
from app.features.v4_review.router import router as review_router
from app.features.v4_review.service import IndependentReviewDeskService
from contracts.v4 import (
    C4ParticipantResponse,
    C5DecisionPacket,
    C7NotificationReceipt,
    compute_c5_packet_digest,
)

_NOW = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)
_CASE_A = "11111111-1111-1111-1111-111111111111"
_CASE_B = "22222222-2222-2222-2222-222222222222"


class _RecordingCursor:
    def __init__(self, one: object = None, many: list[object] | None = None) -> None:
        self._one = one
        self._many = many if many is not None else ([] if one is None else [one])

    def fetchone(self) -> object:
        return self._one

    def fetchall(self) -> list[object]:
        return self._many


class _RecordingConn:
    def __init__(self, next_one: object = None, next_many: list[object] | None = None) -> None:
        self.queries: list[tuple[str, tuple[object, ...] | None]] = []
        self._next_one = next_one
        self._next_many = next_many

    def execute(self, sql: str, params: tuple[object, ...] | None = None) -> _RecordingCursor:
        self.queries.append((sql, params))
        return _RecordingCursor(one=self._next_one, many=self._next_many)


def test_b04_postgres_notice_repository_requires_grievance_id_and_uses_param() -> None:
    conn = _RecordingConn()
    repo = PostgresNoticeReceiptRepository(conn)  # type: ignore[arg-type]
    receipt = C7NotificationReceipt(
        action_id="act_123456",
        logical_notice_id="ntc:ev1:cit1:in_app:cyc1",
        channel="in_app",
        audience_key="cit-1",
        visibility="citizen_owner",
        redacted_facts={"milestone": "consultation", "message": "Repair reported"},
        receipt_status="delivered",
        recorded_at=_NOW,
        delivered_at=_NOW,
        template_revision="v4-notice-tpl-1.0.0",
    )
    # Missing grievance_id must fail loudly instead of passing NULL into NOT NULL.
    with pytest.raises(ValueError, match="grievance_id"):
        repo.save_receipt(receipt, frozen_template_rev="v4-notice-tpl-1.0.0")

    repo.save_receipt(receipt, frozen_template_rev="v4-notice-tpl-1.0.0", grievance_id=_CASE_A)
    assert len(conn.queries) == 1
    sql, params = conn.queries[0]
    assert params is not None and params[2] == _CASE_A
    assert re.search(r"\bCOMMIT\b", sql.upper()) is None


def test_b07_postgres_review_repository_round_trips_packet_and_suppresses_stale_receipt() -> None:
    digest = compute_c5_packet_digest(
        packet_id="pkt-901",
        version=2,
        case_id=_CASE_A,
        epoch=3,
        rule_id="R01",
        blockers=["SENSITIVE_HUMAN_REVIEW"],
    )
    pkt = C5DecisionPacket(
        packet_id="pkt-901",
        version=2,
        case_id=_CASE_A,
        epoch=3,
        rule_id="R01",
        blockers=["SENSITIVE_HUMAN_REVIEW"],
        allowed_actions=["escalate"],
        digest=digest,
        requires_independent_review=False,
    )
    svc = IndependentReviewDeskService(clock=lambda: _NOW)
    entry = svc.enqueue_packet(pkt, prior_owner_ids={"off-1"}, eligible_reviewer_ids={"sup-1"})

    write_conn = _RecordingConn()
    repo = PostgresReviewDeskRepository(write_conn)  # type: ignore[arg-type]
    repo.save_entry(entry)
    assert "packet_payload" in write_conn.queries[0][0]
    saved_json = json.loads(str(write_conn.queries[0][1][5]))  # type: ignore[index]
    assert saved_json["rule_id"] == "R01"
    assert saved_json["requires_independent_review"] is False

    # Reload STALE row: must NOT execute receipt SELECT or resurrect old receipts.
    stale_row = (
        pkt.packet_id,
        pkt.version,
        pkt.case_id,
        pkt.epoch,
        pkt.digest,
        json.dumps(pkt.model_dump(mode="json")),
        ["off-1"],
        ["sup-1"],
        0,
        "STALE",
        True,
        False,
    )
    stale_conn = _RecordingConn(next_one=stale_row)
    stale_repo = PostgresReviewDeskRepository(stale_conn)  # type: ignore[arg-type]
    loaded = stale_repo.get_entry(pkt.packet_id)
    assert loaded is not None
    assert loaded.packet.rule_id == "R01"
    assert loaded.packet.requires_independent_review is False
    assert loaded.latest_receipt is None
    assert len(stale_conn.queries) == 1  # receipt table was not queried for STALE entry


def test_b06_coverage_and_b02_b05_b08_postgres_sql_parameterized_no_commit() -> None:
    conn = _RecordingConn()
    assert PostgresProofRepository(conn).list_packages_for_case(_CASE_A) == []  # type: ignore[arg-type]
    assert PostgresConsultationRepository(conn).list_cycles_for_case(_CASE_A) == []  # type: ignore[arg-type]
    assert PostgresCoverageSnapshotRepository(conn).list_snapshots_for_cycle("cyc-1") == []  # type: ignore[arg-type]
    assert PostgresRecurrenceRepository(conn).list_watches_for_case(_CASE_A) == []  # type: ignore[arg-type]
    assert PostgresRecurrenceRepository(conn).list_candidates_for_watch("wtc-1") == []  # type: ignore[arg-type]
    assert len(conn.queries) == 5
    for sql, params in conn.queries:
        assert "%s" in sql
        assert params is not None
        assert re.search(r"\bCOMMIT\b", sql.upper()) is None


def test_scoped_b_routers_enforce_unconfigured_auth_role_and_case_isolation() -> None:
    # Unregistered defaults fail closed with 401/503 (zero fake data).
    bare = FastAPI()
    for r in (
        proof_router,
        consultation_router,
        notices_router,
        coverage_router,
        review_router,
        recurrence_router,
    ):
        bare.include_router(r, prefix="/api/v1")
    bc = TestClient(bare)
    assert bc.get(f"/api/v1/v4/proof/cases/{_CASE_A}/packages").status_code == 401
    assert bc.get(f"/api/v1/v4/consultation/cases/{_CASE_A}/cycles").status_code == 401
    assert bc.get(f"/api/v1/v4/notices/cases/{_CASE_A}/receipts").status_code == 401
    assert bc.get("/api/v1/v4/coverage/cycles/cyc-1/latest").status_code == 401
    assert bc.get("/api/v1/v4/review/queue").status_code == 401
    assert bc.get(f"/api/v1/v4/recurrence/cases/{_CASE_A}/watches").status_code == 401

    # Wire isolated services
    proof_svc = PrivateProofIntakeService(InMemoryPrivateProofStorage(), clock=lambda: _NOW)
    proof_svc.register_package(
        package_id="pkg-101", version=1, case_id=_CASE_A, attempt_number=1, cycle_id="cyc-101"
    )
    consult_svc = ConsultationCycleService(clock=lambda: _NOW)
    cycle = consult_svc.open_cycle(
        cycle_id="cyc-101",
        case_id=_CASE_A,
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=[_CASE_A],
        notice_verified_at=_NOW,
        proof_accessible_at=_NOW,
        official_sla_due_at=_NOW + timedelta(days=10),
        acknowledgement_due_at=_NOW + timedelta(days=1),
        committed_completion_at=_NOW + timedelta(days=5),
    )
    notice_svc = MilestoneNotificationService(clock=lambda: _NOW)
    notice_svc.dispatch_intent(
        MilestoneNoticeIntent(
            event_id="ev-n1",
            case_id=_CASE_A,
            tracking_ref="LS-TEST-1",
            cycle_id=cycle.cycle_id,
            milestone="consultation",
            recipient_key="cit-1",
            recipient_role="citizen_owner",
            channel="in_app",
        )
    )
    cov_repo = InMemoryCoverageSnapshotRepository()
    cov_repo.save_result(
        compute_coverage_snapshot(
            cycle_id=cycle.cycle_id,
            evidence_version=1,
            due_at=cycle.citizen_due_at,
            frozen_at=_NOW,
            eligible_case_ids=[_CASE_A],
            contacted_case_ids=[_CASE_A],
            delivered_case_ids=[_CASE_A],
            raw_responses=[
                C4ParticipantResponse(
                    case_id=_CASE_A,
                    cycle_id=cycle.cycle_id,
                    epoch=1,
                    outcome="confirm",
                    responded_at=_NOW,
                )
            ],
        )
    )
    review_svc = IndependentReviewDeskService(clock=lambda: _NOW)
    pkt_digest = compute_c5_packet_digest(
        packet_id="pkt-101",
        version=1,
        case_id=_CASE_A,
        epoch=1,
        rule_id="R06",
        blockers=["REUSE_FLAG"],
    )
    review_svc.enqueue_packet(
        C5DecisionPacket(
            packet_id="pkt-101",
            version=1,
            case_id=_CASE_A,
            epoch=1,
            rule_id="R06",
            blockers=["REUSE_FLAG"],
            allowed_actions=["accept", "request_correction"],
            digest=pkt_digest,
            requires_independent_review=True,
        ),
        prior_owner_ids={"off-1"},
        eligible_reviewer_ids={"sup-2"},
    )
    rec_svc = RecurrenceWatchService(clock=lambda: _NOW)
    watch = rec_svc.open_watch(
        case_id=_CASE_A,
        prior_resolution_id="res-1",
        prior_epoch=1,
        department_code="D001",
        category_id="C001",
        asset_or_segment_id="RD-SEG-9",
    )
    rec_svc.evaluate_report(
        watch.watch_id,
        QualifyingReportEvent(
            event_id="evt-rec-1",
            case_id=_CASE_A,
            department_code="D001",
            category_id="C001",
            asset_or_segment_id="RD-SEG-9",
            location_accuracy_m=15.0,
            occurred_at=_NOW + timedelta(days=2),
        ),
    )

    app = FastAPI()
    for r in (
        proof_router,
        consultation_router,
        notices_router,
        coverage_router,
        review_router,
        recurrence_router,
    ):
        app.include_router(r, prefix="/api/v1")

    app.dependency_overrides[get_v4_proof_service] = lambda: proof_svc
    app.dependency_overrides[get_proof_caller_scope] = lambda: ProofCallerScope(
        actor_id="cit-1", role_scope="citizen_owner", authorized_case_ids={_CASE_A}
    )
    app.dependency_overrides[get_consultation_service] = lambda: consult_svc
    app.dependency_overrides[get_consultation_caller_scope] = lambda: ConsultationCallerScope(
        actor_id="cit-1",
        role_scope="citizen_owner",
        authorized_case_ids={_CASE_A},
        case_owner_ids={_CASE_A: "cit-1"},
    )
    app.dependency_overrides[get_notices_service] = lambda: notice_svc
    app.dependency_overrides[get_notices_caller_scope] = lambda: NoticesCallerScope(
        actor_id="cit-1", role_scope="citizen_owner", authorized_case_ids={_CASE_A}
    )
    app.dependency_overrides[get_coverage_repository] = lambda: cov_repo
    app.dependency_overrides[get_coverage_caller_scope] = lambda: CoverageCallerScope(
        actor_id="cit-1", role_scope="citizen_owner", authorized_cycle_ids={cycle.cycle_id}
    )
    app.dependency_overrides[get_review_service] = lambda: review_svc
    app.dependency_overrides[get_review_caller_scope] = lambda: ReviewCallerScope(
        actor_id="off-1", reviewer_role="supervisor", authorized_case_ids={_CASE_A}
    )
    app.dependency_overrides[get_recurrence_service] = lambda: rec_svc
    app.dependency_overrides[get_recurrence_caller_scope] = lambda: RecurrenceCallerScope(
        actor_id="cit-1", role_scope="citizen_owner", authorized_case_ids={_CASE_A}
    )

    client = TestClient(app)

    # Proof listing scoped to authorized case
    assert len(client.get(f"/api/v1/v4/proof/cases/{_CASE_A}/packages").json()) == 1
    assert client.get(f"/api/v1/v4/proof/cases/{_CASE_B}/packages").status_code == 403
    assert client.get("/api/v1/v4/proof/packages/pkg-101/evidence").status_code == 200

    # Consultation reply by verified citizen owner succeeds; cross-case denied
    r_ok = client.post(
        f"/api/v1/v4/consultation/cycles/{cycle.cycle_id}/replies",
        json={"case_id": _CASE_A, "epoch": 1, "outcome": "confirm"},
    )
    assert r_ok.status_code == 201
    assert r_ok.json()["reply"]["outcome"] == "confirm"
    assert (
        client.post(
            f"/api/v1/v4/consultation/cycles/{cycle.cycle_id}/replies",
            json={"case_id": _CASE_B, "epoch": 1, "outcome": "confirm"},
        ).status_code
        == 403
    )

    # Notices returned for citizen owner only
    n_res = client.get(f"/api/v1/v4/notices/cases/{_CASE_A}/receipts")
    assert n_res.status_code == 200 and len(n_res.json()) == 1

    # Coverage & Recurrence blocked for citizens (staff-only)
    assert client.get(f"/api/v1/v4/coverage/cycles/{cycle.cycle_id}/latest").status_code == 403
    assert client.get(f"/api/v1/v4/recurrence/cases/{_CASE_A}/watches").status_code == 403

    # Conflicted prior owner blocked from independent review decision
    rev_conflict = client.post(
        "/api/v1/v4/review/packets/pkt-101/decisions",
        json={
            "decision": "accept",
            "rationale": "Trying to self-approve",
            "matching_digest": pkt_digest,
            "packet_version": 1,
        },
    )
    assert rev_conflict.status_code == 403

    # Non-conflicted supervisor succeeds; staff can view coverage & recurrence candidates
    app.dependency_overrides[get_review_caller_scope] = lambda: ReviewCallerScope(
        actor_id="sup-2", reviewer_role="supervisor", authorized_case_ids={_CASE_A}
    )
    app.dependency_overrides[get_coverage_caller_scope] = lambda: CoverageCallerScope(
        actor_id="sup-2", role_scope="supervisor", authorized_cycle_ids={cycle.cycle_id}
    )
    app.dependency_overrides[get_recurrence_caller_scope] = lambda: RecurrenceCallerScope(
        actor_id="sup-2", role_scope="supervisor", authorized_case_ids={_CASE_A}
    )

    rev_ok = client.post(
        "/api/v1/v4/review/packets/pkt-101/decisions",
        json={
            "decision": "accept",
            "rationale": "Verified independent inspection receipt",
            "matching_digest": pkt_digest,
            "packet_version": 1,
        },
    )
    assert rev_ok.status_code == 201
    assert rev_ok.json()["reviewer_id"] == "sup-2"

    cov_ok = client.get(f"/api/v1/v4/coverage/cycles/{cycle.cycle_id}/latest")
    assert cov_ok.status_code == 200
    assert cov_ok.json()["snapshot"]["confirmed_count"] == 1

    rec_watches = client.get(f"/api/v1/v4/recurrence/cases/{_CASE_A}/watches")
    assert rec_watches.status_code == 200 and len(rec_watches.json()) == 1
    cand_res = client.get(f"/api/v1/v4/recurrence/watches/{watch.watch_id}/candidates")
    assert cand_res.status_code == 200
    assert cand_res.json()[0]["classification"] == "possible_recurrence"
