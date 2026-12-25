"""Comprehensive A05 verification suite (Playbook pp. 14, 31-35 & G04)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.features.v4_eligibility import (
    ContractorEligibilityRegistry,
    DispatchBlockedError,
    parse_and_stage_contractor_batch,
)
from contracts.v4 import PILOT_FREEZE_INSTANT, C2CaseTaskPacket, C2ContractorRecord, VirtualClock

REPO_ROOT = Path(__file__).resolve().parents[4]
SYNTHETIC_XLSX = REPO_ROOT / "LokSuno_Contractors_Synthetic.xlsx"
TEMPLATE_XLSX = REPO_ROOT / "LokSuno_Contractors_Template.xlsx"


def test_synthetic_workbook_all_4_departments_and_wards_w01_to_w08() -> None:
    """Verify all 72 synthetic records & W01-W08 rules across D001/D002/D003/D005."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    registry = ContractorEligibilityRegistry(environment_scope="staging", clock=clock)
    batches = registry.seed_synthetic_workbook(SYNTHETIC_XLSX, directory_version="sim-v1")
    assert len(batches) == 4
    assert sum(b.valid_count for b in batches) == 72

    dept_work = (
        ("D001", "POTHOLE", "RESURFACE"),
        ("D002", "PIPE_LEAK", "VALVE_REPAIR"),
        ("D003", "WASTE_PICKUP", "DRAIN_CLEAR"),
        ("D005", "STREETLIGHT", "POLE_REPAIR"),
    )

    for dept_id, primary_work, secondary_work in dept_work:
        owner = f"SIM-{dept_id}"
        # W01 -> suffixes 01 and 17
        w01 = registry.find_eligible_contractors(
            case_id=f"case-{dept_id}-w01",
            tracking_ref=f"LS-2026-{dept_id}01",
            municipality_code="SIM-CITY",
            department_id=dept_id,
            zone_or_ward="W01",
            work_code=primary_work,
            expected_owner_id=owner,
        )
        assert w01.outcome == "ELIGIBLE"
        assert w01.selection_required_among_ties is True
        assert {r.contractor_id for r in w01.eligible_records} == {
            f"SIM-{dept_id}-01",
            f"SIM-{dept_id}-17",
        }
        assert isinstance(w01.c2_packet, C2CaseTaskPacket)
        # Contact email masked on card display outside dispatch
        assert "@" in w01.eligible_cards[0].masked_email
        assert "sim-" not in w01.eligible_cards[0].masked_email

        # W02 -> suffixes 03 and 18
        w02 = registry.find_eligible_contractors(
            case_id=f"case-{dept_id}-w02",
            tracking_ref=f"LS-2026-{dept_id}02",
            municipality_code="SIM-CITY",
            department_id=dept_id,
            zone_or_ward="W02",
            work_code=primary_work,
            expected_owner_id=owner,
        )
        assert {r.contractor_id for r in w02.eligible_records} == {
            f"SIM-{dept_id}-03",
            f"SIM-{dept_id}-18",
        }

        # Negative wards W03-W08
        expected_blocks = (
            ("W03", f"SIM-{dept_id}-05", "CONTRACT_EXPIRED"),
            ("W04", f"SIM-{dept_id}-07", "CONTRACT_NOT_STARTED"),
            ("W05", f"SIM-{dept_id}-09", "CONTRACT_SUSPENDED"),
            ("W06", f"SIM-{dept_id}-11", "TEAM_UNAVAILABLE"),
            ("W07", f"SIM-{dept_id}-13", "NO_SPARE_CAPACITY"),
            ("W08", f"SIM-{dept_id}-15", "CAPACITY_UNKNOWN"),
        )
        for ward, contractor_id, expected_reason in expected_blocks:
            blocked = registry.find_eligible_contractors(
                case_id=f"case-{dept_id}-{ward}",
                tracking_ref=f"LS-2026-{dept_id}{ward}",
                municipality_code="SIM-CITY",
                department_id=dept_id,
                zone_or_ward=ward,
                work_code=primary_work,
                expected_owner_id=owner,
            )
            assert blocked.outcome == "NO_MATCH_MANUAL_TASK"
            assert blocked.manual_routing_task is not None
            ex = next(e for e in blocked.exclusions if e.contractor_id == contractor_id)
            assert expected_reason in ex.reason_codes

        # Secondary work across W01-W08 returns exact 1 qualified contractor per ward (02..16)
        for idx in range(1, 9):
            ward = f"W0{idx}"
            sec_id = f"SIM-{dept_id}-{idx * 2:02d}"
            sec = registry.find_eligible_contractors(
                case_id=f"case-sec-{dept_id}-{ward}",
                tracking_ref=f"LS-2026-S{dept_id}{ward}",
                municipality_code="SIM-CITY",
                department_id=dept_id,
                zone_or_ward=ward,
                work_code=secondary_work,
                expected_owner_id=owner,
            )
            assert sec.outcome == "ELIGIBLE"
            assert [r.contractor_id for r in sec.eligible_records] == [sec_id]


def test_negative_fixtures_crew_roster_and_revoked_contact_blocks_dispatch() -> None:
    """Revoking contact after approval blocks dispatch; unknown ward/dept opens manual task."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    registry = ContractorEligibilityRegistry(environment_scope="staging", clock=clock)
    crew_record = C2ContractorRecord(
        full_name="Municipal Emergency Crew",
        email="crew.roads@nanded.gov.in",
        designation="Junior Engineer",
        field_team="NMC-CREW-01",
        responsibilities="POTHOLE",
        jurisdiction_label="NNW-CITY",
        zone_or_ward="W01",
        contractor_id="CREW-RDS-01",
        department_id="D001",
        contract_id="MUNICIPAL_CREW_ROSTER_2026",
        valid_from=date(2026, 1, 1),
        valid_to=date(2027, 12, 31),
        status="ACTIVE",
        availability="AVAILABLE",
        max_jobs=10,
        active_jobs=2,
        equipment="Hotmix Van",
        owner_id="OWN-D001",
        authority_ref="RES-NMC-2026-04",
        contact_version="V1",
        source_ref="ROSTER-2026",
        workload_as_of=date(2026, 12, 25),
    )
    registry.load_approved_records([crew_record], directory_version="live-d001-v1")

    approved = registry.find_eligible_contractors(
        case_id="case-crew-1",
        tracking_ref="LS-2026-CREW1",
        municipality_code="NNW-CITY",
        department_id="D001",
        zone_or_ward="W01",
        work_code="POTHOLE",
    )
    assert approved.outcome == "ELIGIBLE"
    assert approved.eligible_cards[0].is_internal_crew is True

    ok = registry.revalidate_before_dispatch(
        approved_lookup=approved,
        selected_contractor_id="CREW-RDS-01",
        selected_contact_version="V1",
    )
    assert ok.valid is True

    # Unknown ward & unauthorized department yield NO_MATCH_MANUAL_TASK
    unk_ward = registry.find_eligible_contractors(
        case_id="case-bad-ward",
        tracking_ref="LS-2026-BW1",
        municipality_code="NNW-CITY",
        department_id="D001",
        zone_or_ward="W99",
        work_code="POTHOLE",
    )
    assert unk_ward.outcome == "NO_MATCH_MANUAL_TASK"
    assert unk_ward.manual_routing_task is not None

    unk_dept = registry.find_eligible_contractors(
        case_id="case-bad-dept",
        tracking_ref="LS-2026-BD1",
        municipality_code="NNW-CITY",
        department_id="D999",
        zone_or_ward="W01",
        work_code="POTHOLE",
    )
    assert unk_dept.outcome == "NO_MATCH_MANUAL_TASK"

    # Revoke contact AFTER approval -> blocked cleanly before dispatch
    registry.revoke_contact("CREW-RDS-01", "V1", actor_id="supervisor-1")
    with pytest.raises(DispatchBlockedError):
        registry.revalidate_before_dispatch(
            approved_lookup=approved,
            selected_contractor_id="CREW-RDS-01",
            selected_contact_version="V1",
        )


def test_22col_validation_batch_replay_template_production_isolation_and_cutover() -> None:
    """Validate Page 33 import errors, batch replay, Page 35 isolation & rollback drill."""
    assert TEMPLATE_XLSX.exists()
    bad_csv = (
        b"full_name,email,designation,field_team,responsibilities,jurisdiction_label,"
        b"zone_or_ward,contractor_id,department_id,contract_id,valid_from,valid_to,status,"
        b"availability,max_jobs,active_jobs,equipment,owner_id,authority_ref,contact_version,"
        b"source_ref,workload_as_of\n"
        b"=CMD(),bad-email,Lead,Team A,POTHOLE,NNW-CITY,W01,001,D001,CT-1,2026-12-30,"
        b"2026-01-01,BOGUS,MAYBE,-1,2,Roller,OWN-1,AUTH-1,V1,DOC-1,2026-12-25\n"
    )

    bad_batch = parse_and_stage_contractor_batch(
        "bad.csv",
        bad_csv,
        environment_scope="staging",
        directory_version="v-bad",
    )
    assert bad_batch.status == "REJECTED"
    codes = {e.code for e in bad_batch.errors}
    assert {"FORMULA_NOT_ALLOWED", "INVALID_EMAIL", "REVERSED_DATE_RANGE"} <= codes

    # Production environment blocks synthetic seed & synthetic CSV rows, never falls back
    prod = ContractorEligibilityRegistry(
        environment_scope="production",
        clock=VirtualClock(PILOT_FREEZE_INSTANT),
    )
    with pytest.raises(PermissionError):
        prod.seed_synthetic_workbook(SYNTHETIC_XLSX)

    empty_live = prod.find_eligible_contractors(
        case_id="case-prod-empty",
        tracking_ref="LS-2026-PROD0",
        municipality_code="NNW-CITY",
        department_id="D001",
        zone_or_ward="W01",
        work_code="POTHOLE",
    )
    assert empty_live.outcome == "NO_MATCH_MANUAL_TASK"
    assert empty_live.eligible_records == []

    # Load isolated clean municipal versions v1 -> v2 -> rehearse cutover & rollback to v1
    live_v1_csv = (
        b"full_name,email,designation,field_team,responsibilities,jurisdiction_label,"
        b"zone_or_ward,contractor_id,department_id,contract_id,valid_from,valid_to,status,"
        b"availability,max_jobs,active_jobs,equipment,owner_id,authority_ref,contact_version,"
        b"source_ref,workload_as_of\n"
        b"Asha Deshmukh,asha.pothole@nanded.gov.in,Site Eng,NMC North,POTHOLE,NNW-CITY,W01,"
        b"0042,D001,CT-NMC-01,2026-01-01,2027-06-30,ACTIVE,AVAILABLE,6,1,JCB,OWN-D001,"
        b"AUTH-NMC-1,V1,GAZ-2026-01,2026-12-25\n"
    )

    b1 = prod.stage_upload("nmc_d001_v1.csv", live_v1_csv, directory_version="nmc-d001-v1")
    assert b1.valid_count == 1
    assert b1.records[0].contractor_id == "0042"  # Leading zeros preserved!
    prod.publish_staged_batch(
        b1.batch_sha256,
        first_reviewer_id="custodian-1",
        second_reviewer_id="supervisor-1",
        reason="Initial D001 municipal cutover",
    )
    # Replaying identical batch yields zero duplicate rows
    replay = prod.stage_upload("nmc_d001_v1.csv", live_v1_csv, directory_version="nmc-d001-v1")
    assert replay.replayed_duplicate_batch is True

    # Activate v2 and drill rollback back to v1
    b2_rec = b1.records[0].model_copy(update={"zone_or_ward": "W02", "contact_version": "V2"})
    prod.load_approved_records([b2_rec], directory_version="nmc-d001-v2", actor_id="custodian-1")
    drill = prod.rehearse_cutover(
        department_id="D001",
        required_wards=["W01", "W02"],
        rollback_target_version="nmc-d001-v1",
    )
    assert drill.demo_contamination_blocked == 0
    assert "W01" in drill.uncovered_wards
    assert drill.rollback_tested_version == "nmc-d001-v1"
    restored = prod.find_eligible_contractors(
        case_id="case-after-rb",
        tracking_ref="LS-2026-RB1",
        municipality_code="NNW-CITY",
        department_id="D001",
        zone_or_ward="W01",
        work_code="POTHOLE",
    )
    assert restored.directory_version == "nmc-d001-v1"
    assert restored.eligible_records[0].contractor_id == "0042"
