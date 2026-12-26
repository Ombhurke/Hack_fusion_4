"""B09b policy studio router + B04/B05/B07/B08 durable repository restart-survival tests."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features.v4_consultation import ConsultationCycleService
from app.features.v4_consultation.repository import InMemoryConsultationRepository
from app.features.v4_notices import MilestoneNoticeIntent, MilestoneNotificationService
from app.features.v4_notices.repository import InMemoryNoticeReceiptRepository
from app.features.v4_recurrence import QualifyingReportEvent, RecurrenceWatchService
from app.features.v4_recurrence.repository import InMemoryRecurrenceRepository
from app.features.v4_review import IndependentReviewDeskService
from app.features.v4_review.repository import InMemoryReviewDeskRepository
from app.features.v4_studio import (
    EmployeePolicyStudioService,
    StudioCallerAuthority,
    get_employee_revision_backend,
    get_studio_caller_authority,
)
from app.features.v4_studio.router import router as studio_router
from contracts.v4 import (
    C5DecisionPacket,
    ContractRejectionError,
    VirtualClock,
    compute_c5_packet_digest,
)


def test_presets_validation_publish_authorization_and_rollback() -> None:
    clock = VirtualClock()
    svc = EmployeePolicyStudioService(clock=clock.now)

    d002 = svc.get_preset("D002")
    assert d002.photo_required is False
    assert svc.validate(d002).valid is True

    bad = d002.model_copy(update={"model_name": "unsupported-model-x"})
    assert svc.validate(bad).valid is False

    sim = svc.simulate(d002)
    assert sim["simulated"] is True
    assert sim["is_production_effect"] is False
    assert sim["sensitive_auto_close_blocked"] is True

    with pytest.raises(ContractRejectionError) as exc_role:
        svc.publish(d002, actor_id="off-1", actor_role="officer")
    assert exc_role.value.code == "POLICY_RESTRICTED"

    v1 = svc.publish(d002, actor_id="adm-1", actor_role="platform_admin")
    v2 = svc.publish(
        d002.model_copy(update={"consultation_days": 10}),
        actor_id="adm-1",
        actor_role="platform_admin",
    )
    assert v1.version == 1
    assert v2.version == 2
    assert svc.get_active("D002") == v2

    rolled = svc.rollback(
        department_code="D002",
        target_revision_id=v1.revision_id,
        actor_role="platform_admin",
    )
    assert rolled.revision_id == v1.revision_id
    assert rolled.status == "ACTIVE"
    assert len(svc.list_revisions("D002")) == 2


def test_v4_studio_router_submodule_enforces_department_and_role_authority() -> None:
    svc = EmployeePolicyStudioService(clock=VirtualClock().now)
    app = FastAPI()
    app.include_router(studio_router, prefix="/api/v1")
    app.dependency_overrides[get_employee_revision_backend] = lambda: svc
    app.dependency_overrides[get_studio_caller_authority] = lambda: StudioCallerAuthority(
        actor_id="adm-d002",
        role="department_admin",
        allowed_department_codes={"D002"},
    )
    client = TestClient(app)

    d001_payload = svc.get_preset("D001").model_dump()
    assert client.post("/api/v1/v4/studio/publish", json=d001_payload).status_code == 403

    d002_payload = svc.get_preset("D002").model_dump()
    pub = client.post("/api/v1/v4/studio/publish", json=d002_payload)
    assert pub.status_code == 201
    rev_id = pub.json()["revision_id"]

    listed = client.get("/api/v1/v4/studio/D002/revisions")
    assert listed.status_code == 200
    assert listed.json()[0]["revision_id"] == rev_id

    missing_rb = client.post("/api/v1/v4/studio/D002/rollback/rev-missing")
    assert missing_rb.status_code == 404


def test_b04_b05_b07_b08_state_survives_service_restart_via_repository_ports() -> None:
    clock = VirtualClock()
    t0 = clock.now()

    # B04 restart survival
    n_repo = InMemoryNoticeReceiptRepository()
    n1 = MilestoneNotificationService(repository=n_repo, clock=clock.now)
    r_orig = n1.dispatch_intent(
        MilestoneNoticeIntent(
            event_id="evt-rs-1",
            case_id="case-rs-1",
            tracking_ref="LS-RS-1",
            milestone="consultation",
            recipient_key="cit-rs-1",
            recipient_role="citizen_owner",
            channel="in_app",
        )
    )
    n2 = MilestoneNotificationService(repository=n_repo, clock=clock.now)
    assert n2.list_receipts()[0].action_id == r_orig.action_id

    # B05 restart survival
    c_repo = InMemoryConsultationRepository()
    cs1 = ConsultationCycleService(repository=c_repo, clock=clock.now)
    cyc = cs1.open_cycle(
        case_id="case-rs-c",
        attempt_number=1,
        epoch=1,
        evidence_version=1,
        eligible_case_ids=["case-rs-c"],
        notice_verified_at=t0,
        proof_accessible_at=t0,
        official_sla_due_at=t0 + timedelta(days=5),
        acknowledgement_due_at=t0 + timedelta(hours=24),
        committed_completion_at=t0 + timedelta(days=4),
    )
    cs2 = ConsultationCycleService(repository=c_repo, clock=clock.now)
    assert cs2.get_cycle(cyc.cycle_id).cycle_id == cyc.cycle_id

    # B07 restart survival
    rev_repo = InMemoryReviewDeskRepository()
    rv1 = IndependentReviewDeskService(repository=rev_repo, clock=clock.now)
    pkt = C5DecisionPacket(
        packet_id="pkt-rs-1",
        version=1,
        case_id="case-rs-r",
        epoch=1,
        rule_id="R06",
        blockers=["DISSENT"],
        digest=compute_c5_packet_digest(
            packet_id="pkt-rs-1",
            version=1,
            case_id="case-rs-r",
            epoch=1,
            rule_id="R06",
            blockers=["DISSENT"],
        ),
        requires_independent_review=True,
    )
    rv1.enqueue_packet(pkt, prior_owner_ids={"off-1"}, eligible_reviewer_ids={"rev-2"})
    rv2 = IndependentReviewDeskService(repository=rev_repo, clock=clock.now)
    assert rv2.get_entry("pkt-rs-1").status == "PENDING"

    # B08 restart survival + dedupe
    rec_repo = InMemoryRecurrenceRepository()
    rc1 = RecurrenceWatchService(repository=rec_repo, clock=clock.now)
    w = rc1.open_watch(
        case_id="case-rs-w",
        prior_resolution_id="res-rs-1",
        prior_epoch=1,
        department_code="D001",
        category_id="C001",
        asset_or_segment_id="SEG-RS-1",
    )
    ev = QualifyingReportEvent(
        event_id="evt-rs-dup",
        case_id="case-rs-new",
        department_code="D001",
        category_id="C001",
        asset_or_segment_id="SEG-RS-1",
        occurred_at=t0 + timedelta(days=5),
    )
    m1 = rc1.evaluate_report(w.watch_id, ev)
    rc2 = RecurrenceWatchService(repository=rec_repo, clock=clock.now)
    m2 = rc2.evaluate_report(w.watch_id, ev)
    assert m1.candidate_event == m2.candidate_event
