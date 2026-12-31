"""Comprehensive tests for LokSuno Nyaya — Module 2: Coordination Unit, Assignment & Directory."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.directory import (
    NyayaReferralDirectoryService,
    is_eligible_for_live_referral,
)
from app.features.nyaya.module2_router import (
    get_coordination_service,
    get_directory_service,
)
from app.features.nyaya.module2_router import (
    router as module2_router,
)
from app.features.nyaya.module2_schemas import (
    AssignmentRequest,
    ConflictDeclarationRequest,
    NyayaOfficerProfileConfig,
    ReferralPartnerCreate,
)
from app.features.nyaya.schemas import ProtectedIntakeRequest
from app.features.nyaya.service import NyayaProtectedCaseService, get_nyaya_service


def _seed_case(case_svc: NyayaProtectedCaseService, text: str) -> uuid.UUID:
    view = case_svc.submit_protected_intake(
        citizen_user_id=uuid.uuid4(),
        payload=ProtectedIntakeRequest(complaint_text=text),
    )
    return view.case_id


def _build_client(
    *,
    enabled: bool,
    actor: AuthenticatedCitizen,
    case_svc: NyayaProtectedCaseService,
    coord_svc: NyayaCoordinationUnitService,
    dir_svc: NyayaReferralDirectoryService,
) -> TestClient:
    app = FastAPI()
    settings = Settings(nyaya_module1_enabled=True, nyaya_module2_enabled=enabled)
    app.include_router(module2_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_citizen] = lambda: actor
    app.dependency_overrides[get_nyaya_service] = lambda: case_svc
    app.dependency_overrides[get_coordination_service] = lambda: coord_svc
    app.dependency_overrides[get_directory_service] = lambda: dir_svc
    return TestClient(app)


def test_deterministic_assignment_ranks_specialization_and_workload() -> None:
    cases = NyayaProtectedCaseService()
    coord = NyayaCoordinationUnitService(cases)
    case_id = _seed_case(cases, "Cyber harassment and morphed photo blackmail online.")

    off_unauth = uuid.uuid4()
    off_general = uuid.uuid4()
    off_spec = uuid.uuid4()

    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=off_unauth,
            display_name="Ordinary Officer",
            can_handle_sensitive_cases=False,
        )
    )
    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=off_general,
            display_name="General Specialist",
            can_handle_sensitive_cases=True,
            specializations=["domestic_abuse"],
        )
    )
    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=off_spec,
            display_name="Cyber Specialist",
            can_handle_sensitive_cases=True,
            specializations=["cyber_harassment"],
        )
    )

    res = coord.assign_case(AssignmentRequest(protected_case_id=case_id, jurisdiction="Nanded"))
    assert res.assigned is True
    assert res.assignment is not None
    assert res.assignment.officer_user_id == off_spec
    assert any(r["officer_user_id"] == str(off_unauth) for r in res.rejected_candidates)


def test_conflict_of_interest_blocks_assignment_and_escalates_when_none_left() -> None:
    cases = NyayaProtectedCaseService()
    coord = NyayaCoordinationUnitService(cases)
    case_id = _seed_case(cases, "Workplace harassment and threats from supervisor.")

    off_a = uuid.uuid4()
    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=off_a,
            display_name="Specialist A",
            can_handle_sensitive_cases=True,
            specializations=["workplace_harassment"],
        )
    )
    coord.declare_conflict(
        actor_user_id=off_a,
        payload=ConflictDeclarationRequest(
            protected_case_id=case_id,
            officer_user_id=off_a,
            conflict_type="NAMED_IN_COMPLAINT",
            reason_redacted="Named in complaint",
        ),
    )

    res = coord.assign_case(AssignmentRequest(protected_case_id=case_id))
    assert res.assigned is False
    assert res.assignment is None
    assert res.escalated_unassigned is True
    assert res.escalation_event is not None
    assert res.escalation_event["event_type"] == "nyaya.assignment.no_eligible_officer_escalated"
    assert len(coord.list_escalations()) == 1


def test_concurrent_assignment_idempotency_and_reassignment() -> None:
    cases = NyayaProtectedCaseService()
    coord = NyayaCoordinationUnitService(cases)
    case_id = _seed_case(cases, "Domestic abuse report needing urgent review.")

    off1 = uuid.uuid4()
    off2 = uuid.uuid4()
    for uid, name in ((off1, "Officer 1"), (off2, "Officer 2")):
        coord.upsert_officer_profile(
            NyayaOfficerProfileConfig(
                officer_user_id=uid,
                display_name=name,
                can_handle_sensitive_cases=True,
                specializations=["domestic_abuse"],
            )
        )

    req = AssignmentRequest(
        protected_case_id=case_id,
        idempotency_key="assign-idem-99999999",
    )
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: coord.assign_case(req), range(5)))

    ids = {r.assignment.assignment_id for r in results if r.assignment}
    assert len(ids) == 1
    first_owner = results[0].assignment.officer_user_id  # type: ignore[union-attr]
    other_owner = off2 if first_owner == off1 else off1

    reassign = coord.assign_case(
        AssignmentRequest(
            protected_case_id=case_id,
            preferred_officer_user_id=other_owner,
            reason_code="REASSIGN_REQUESTED",
        )
    )
    assert reassign.assigned is True
    assert reassign.assignment is not None
    assert reassign.assignment.assignment_kind == "REASSIGN"
    assert reassign.assignment.previous_officer_user_id == first_owner
    assert reassign.assignment.case_version == 2
    assert len(coord.get_assignment_history(case_id)) == 2


def test_private_notes_and_directory_manager_cannot_read_complaints() -> None:
    cases = NyayaProtectedCaseService()
    coord = NyayaCoordinationUnitService(cases)
    directory = NyayaReferralDirectoryService(seed_synthetic=True)
    case_id = _seed_case(cases, "Child protection concern reported confidentially.")

    assigned_id = uuid.uuid4()
    dir_mgr_id = uuid.uuid4()
    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=assigned_id,
            display_name="Assigned Specialist",
            can_handle_sensitive_cases=True,
            specializations=["child_protection"],
        )
    )
    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=dir_mgr_id,
            display_name="Directory Manager",
            can_handle_sensitive_cases=False,
            can_manage_directory=True,
        )
    )
    coord.assign_case(AssignmentRequest(protected_case_id=case_id))

    assigned_client = _build_client(
        enabled=True,
        actor=AuthenticatedCitizen(user_id=assigned_id, email="spec@example.com"),
        case_svc=cases,
        coord_svc=coord,
        dir_svc=directory,
    )
    mgr_client = _build_client(
        enabled=True,
        actor=AuthenticatedCitizen(user_id=dir_mgr_id, email="mgr@example.com"),
        case_svc=cases,
        coord_svc=coord,
        dir_svc=directory,
    )

    # Assigned specialist can write & read private notes + Module 3 context
    note_resp = assigned_client.post(
        f"/api/v1/nyaya/coordination/cases/{case_id}/notes",
        json={"note_text": "Initial confidential safety check done."},
    )
    assert note_resp.status_code == 201
    m3 = assigned_client.get(f"/api/v1/nyaya/coordination/cases/{case_id}/module3-context")
    assert m3.status_code == 200
    assert m3.json()["live_referrals_enabled"] is False
    assert m3.json()["eligible_partner_count"] >= 1

    # Directory manager CAN search partners, CANNOT read assigned cases or private notes
    assert mgr_client.get("/api/v1/nyaya/coordination/partners").status_code == 200
    assert mgr_client.get("/api/v1/nyaya/coordination/my-assigned-cases").status_code == 403
    assert mgr_client.get(f"/api/v1/nyaya/coordination/cases/{case_id}/notes").status_code == 403
    assert mgr_client.get(f"/api/v1/nyaya/coordination/cases/{case_id}/module3-context").status_code == 403


def test_referral_partner_directory_synthetic_guard_and_csv_import() -> None:
    directory = NyayaReferralDirectoryService(seed_synthetic=True)
    # Seeded synthetic partners are NEVER eligible for live referral
    all_seeded = directory.search_partners()
    assert len(all_seeded) >= 7
    assert directory.search_partners(only_live_eligible=True) == []

    # Support partner cannot be marked as determining legal outcomes
    with pytest.raises(ValueError, match="SUPPORT_PARTNER"):
        directory.upsert_partner(
            ReferralPartnerCreate(
                partner_code="BAD-SUP-01",
                organization_name="Bad Support Org",
                partner_class="SUPPORT_PARTNER",
                authority_type="Counselling",
                can_determine_legal_outcome=True,
                legal_jurisdiction="Nanded",
                data_origin="VERIFIED_REAL",
                verification_status="VERIFIED",
                is_active=True,
            ),
            actor_user_id=None,
        )

    # Expired real partner is NOT eligible for live referral
    expired = directory.upsert_partner(
        ReferralPartnerCreate(
            partner_code="REAL-EXP-01",
            organization_name="Expired Authority",
            partner_class="STATUTORY_AUTHORITY",
            authority_type="Police Unit",
            can_determine_legal_outcome=True,
            legal_jurisdiction="Nanded",
            complaint_types_handled=["threats_intimidation"],
            data_origin="VERIFIED_REAL",
            verification_status="VERIFIED",
            is_active=True,
            expires_at=datetime.now(UTC) - timedelta(days=1),
        ),
        actor_user_id=None,
    )
    assert is_eligible_for_live_referral(expired) is False

    # CSV preview + duplicate detection + commit
    csv_data = "\n".join(
        [
            "partner_code,organization_name,partner_class,authority_type,can_determine_legal_outcome,legal_jurisdiction,geographic_coverage,complaint_types_handled,eligibility_requirements,authorized_referral_channels,official_email,official_phone,source_url,verification_status,is_active,data_origin",
            "SYN-STAT-POLICE-01,Updated Demo Police,STATUTORY_AUTHORITY,Police Unit,true,Nanded District,Nanded|Nanded Waghala,physical_abuse|threats_intimidation,District jurisdiction,official_portal,demo@example.invalid,0000000000,,VERIFIED,true,SYNTHETIC_DEMO",
            "NEW-SUP-01,New Verified Support,SUPPORT_PARTNER,Counselling,false,Nanded District,Nanded,domestic_abuse,Voluntary,warm_handoff,support@example.gov.in,181,https://example.gov.in,VERIFIED,true,VERIFIED_REAL",
        ]
    )
    preview = directory.import_csv(csv_data, commit=False)
    assert preview.valid_rows == 2
    assert preview.invalid_rows == 0
    assert preview.would_create == 1
    assert preview.would_update == 1
    assert "SYN-STAT-POLICE-01" in preview.duplicates_detected
    assert preview.committed is False

    committed = directory.import_csv(csv_data, commit=True)
    assert committed.committed is True
    live = directory.search_partners(only_live_eligible=True)
    assert len(live) == 1
    assert live[0].partner_code == "NEW-SUP-01"


def test_module2_feature_flag_disabled_fails_closed() -> None:
    cases = NyayaProtectedCaseService()
    coord = NyayaCoordinationUnitService(cases)
    directory = NyayaReferralDirectoryService(seed_synthetic=True)
    client = _build_client(
        enabled=False,
        actor=AuthenticatedCitizen(user_id=uuid.uuid4(), email="x@example.com"),
        case_svc=cases,
        coord_svc=coord,
        dir_svc=directory,
    )
    resp = client.get("/api/v1/nyaya/coordination/my-assigned-cases")
    assert resp.status_code == 503
    assert resp.json()["detail"]["error_code"] == "NYAYA_MODULE2_DISABLED"
