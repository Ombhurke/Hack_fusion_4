"""A01 Contract & Compatibility Verification Suite (C1-C7 + Synthetic Workbooks)."""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from contracts.v4 import (  # noqa: E402
    TEMPLATE_22_COLUMNS,
    V4_CONTRACT_VERSION,
    C1ConsumerGuard,
    C1EventConsumerCompat,
    C1EventEnvelope,
    C2PacketConsumerCompat,
    C2RequiredTaskSpec,
    C3ProofConsumerCompat,
    C4CoverageConsumerCompat,
    C5DecisionPacket,
    C5PacketConsumerCompat,
    C6ConsumerCompat,
    C7ConsumerCompat,
    C7NotificationReceipt,
    ContractRejectionError,
    VirtualClock,
    build_sim_city_roads_and_water_dataset,
    evaluate_contractor_eligibility,
    load_synthetic_contractors_from_workbook,
    read_xlsx_sheets_readonly,
    validate_c2_task_dag,
    verify_c5_review_against_packet,
)

MANIFEST_PATH = REPO_ROOT / "contracts" / "v4" / "schemas" / "c1_c7_contracts_v1.json"
TEMPLATE_XLSX = REPO_ROOT / "LokSuno_Contractors_Template.xlsx"
SYNTHETIC_XLSX = REPO_ROOT / "LokSuno_Contractors_Synthetic.xlsx"


def test_a01_manifest_and_all_c1_c7_examples_parse_cleanly() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["contract_version"] == V4_CONTRACT_VERSION
    assert [p["id"] for p in manifest["ports"]] == ["C1", "C2", "C3", "C4", "C5", "C6", "C7"]

    clock = VirtualClock()
    dataset = build_sim_city_roads_and_water_dataset(clock)
    assert dataset["c1_positive"].epoch == 1
    assert dataset["c2_roads"].department_id == "D001"
    assert dataset["c2_water"].department_id == "D002"
    assert dataset["c3_proof"].verdict == "sufficient"
    assert dataset["c4_water_coverage"].coverage_ratio == 0.8
    assert dataset["c5_packet"].rule_id == "R04"
    assert dataset["c6_reopen"].current_epoch == 2
    assert dataset["c7_sent"].receipt_status == "sent"
    assert dataset["c7_trace"].no_private_payload is True


def test_old_consumers_accept_additive_non_breaking_fields_across_c1_c7() -> None:
    dataset = build_sim_city_roads_and_water_dataset()

    c1_ext = {**dataset["c1_positive"].model_dump(mode="json"), "future_trace_tag": "x1"}
    c2_ext = {**dataset["c2_roads"].model_dump(mode="json"), "future_budget_hint": 25000}
    c3_ext = {**dataset["c3_proof"].model_dump(mode="json"), "future_exif_score": 0.9}
    c4_ext = {**dataset["c4_water_coverage"].model_dump(mode="json"), "future_zone_note": "ok"}
    c5_ext = {**dataset["c5_packet"].model_dump(mode="json"), "future_advisory_flag": True}
    c6_ext = {**dataset["c6_reopen"].model_dump(mode="json"), "future_appeal_tier": 2}
    c7_ext = {**dataset["c7_sent"].model_dump(mode="json"), "future_retry_budget": 1}

    assert C1EventConsumerCompat.model_validate(c1_ext).event_id == "evt-sim-0001"
    assert C2PacketConsumerCompat.model_validate(c2_ext).packet_id == "pkt-c2-roads-01"
    assert C3ProofConsumerCompat.model_validate(c3_ext).verdict == "sufficient"
    assert C4CoverageConsumerCompat.model_validate(c4_ext).read_only_counters is True
    assert C5PacketConsumerCompat.model_validate(c5_ext).rule_id == "R04"
    assert C6ConsumerCompat.model_validate(c6_ext).no_fanout_reopening is True
    assert C7ConsumerCompat.model_validate(c7_ext).receipt_status == "sent"


def test_unknown_required_enum_and_invalid_c7_states_block_decisions() -> None:
    dataset = build_sim_city_roads_and_water_dataset()

    # Unknown required enum in C1, C3, C5 must fail closed
    bad_c1 = {**dataset["c1_positive"].model_dump(mode="json"), "kind": "unknown.custom_event"}
    with pytest.raises(ValidationError):
        C1EventEnvelope.model_validate(bad_c1)

    bad_c3 = {**dataset["c3_proof"].model_dump(mode="json"), "verdict": "auto_magic_pass"}
    with pytest.raises(ValidationError):
        C3ProofConsumerCompat.model_validate(bad_c3)

    bad_c5 = {**dataset["c5_packet"].model_dump(mode="json"), "rule_id": "R77"}
    with pytest.raises(ValidationError):
        C5DecisionPacket.model_validate(bad_c5)

    # C7 must strictly separate 'sent' from 'delivered'
    sent_payload = dataset["c7_sent"].model_dump(mode="json")
    with pytest.raises(ValidationError):
        C7NotificationReceipt.model_validate(
            {**sent_payload, "delivered_at": sent_payload["recorded_at"]}
        )
    with pytest.raises(ValidationError):
        C7NotificationReceipt.model_validate(
            {**sent_payload, "receipt_status": "delivered", "delivered_at": None}
        )


def test_c1_consumer_guard_c2_dag_and_c5_review_fail_closed() -> None:
    clock = VirtualClock()
    dataset = build_sim_city_roads_and_water_dataset(clock)

    guard = C1ConsumerGuard()
    guard.validate_and_record(
        dataset["c1_positive"],
        expected_case_id="case-sim-roads-01",
        min_epoch=1,
        min_revision=1,
        allowed_department_code="D001",
    )

    # Duplicate rejected
    with pytest.raises(ContractRejectionError) as dup_exc:
        guard.validate_and_record(
            dataset["c1_positive"],
            expected_case_id="case-sim-roads-01",
            min_epoch=1,
            min_revision=1,
        )
    assert dup_exc.value.code == "DUPLICATE_EVENT"

    # Stale revision rejected
    with pytest.raises(ContractRejectionError) as stale_exc:
        guard.validate_and_record(
            dataset["c1_stale"],
            expected_case_id="case-sim-roads-01",
            min_epoch=1,
            min_revision=2,
        )
    assert stale_exc.value.code == "STALE_REVISION"

    # C2 DAG cycle detection
    now = clock.now()
    t_a = C2RequiredTaskSpec(
        task_id="tA",
        title="Inspect",
        work_code="POTHOLE",
        owning_officer_id="off-1",
        rubric_id="RUBRIC_ROADS_V1",
        due_at=now + timedelta(days=1),
        depends_on_task_ids=["tB"],
    )
    t_b = C2RequiredTaskSpec(
        task_id="tB",
        title="Patch",
        work_code="RESURFACE",
        owning_officer_id="off-1",
        rubric_id="RUBRIC_ROADS_V1",
        due_at=now + timedelta(days=2),
        depends_on_task_ids=["tA"],
    )
    with pytest.raises(ContractRejectionError) as cyc_exc:
        validate_c2_task_dag([t_a, t_b])
    assert cyc_exc.value.code == "DEPENDENCY_CYCLE_DETECTED"

    # C5 valid receipt succeeds, expired/digest-mismatch/conflicted-owner fail closed
    verify_c5_review_against_packet(
        dataset["c5_packet"],
        dataset["c5_receipt"],
        now=now + timedelta(days=8),
        prior_owner_ids={"officer-sim-d002"},
    )
    with pytest.raises(ContractRejectionError) as exp_exc:
        verify_c5_review_against_packet(
            dataset["c5_packet"],
            dataset["c5_receipt"],
            now=now + timedelta(days=10),
        )
    assert exp_exc.value.code == "CONTRACT_EXPIRED"

    with pytest.raises(ContractRejectionError) as dig_exc:
        verify_c5_review_against_packet(
            dataset["c5_packet"],
            dataset["c5_receipt"].model_copy(update={"matching_digest": "0" * 64}),
            now=now + timedelta(days=8),
        )
    assert dig_exc.value.code == "DIGEST_MISMATCH"

    with pytest.raises(ContractRejectionError) as conf_exc:
        verify_c5_review_against_packet(
            dataset["c5_packet"],
            dataset["c5_receipt"],
            now=now + timedelta(days=8),
            prior_owner_ids={"reviewer-independent-01"},
        )
    assert conf_exc.value.code == "POLICY_RESTRICTED"


def test_contractor_template_and_synthetic_workbook_routing_rules() -> None:
    clock = VirtualClock()
    as_of = clock.now().date()

    # Verify 22 exact columns across all 4 template tabs
    template_sheets, _ = read_xlsx_sheets_readonly(TEMPLATE_XLSX)
    assert list(template_sheets.keys()) == ["Roads", "Water", "Sanitation", "Electricity"]
    import zipfile
    from xml.etree import ElementTree as ET

    with zipfile.ZipFile(TEMPLATE_XLSX, "r") as zf:
        ws1 = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        strings = [
            "".join(t.text or "" for t in si.findall(".//main:t", ns))
            for si in sst.findall("main:si", ns)
        ]
        first_row = ws1.find(".//main:sheetData/main:row", ns)
        assert first_row is not None
        headers = [
            strings[int(c.find("main:v", ns).text)]  # type: ignore[union-attr]
            if c.attrib.get("t") == "s"
            else (c.find("main:v", ns).text or "")  # type: ignore[union-attr]
            for c in first_row.findall("main:c", ns)
        ]
        assert tuple(headers) == TEMPLATE_22_COLUMNS

    # Verify all 72 fictional records in LokSuno_Contractors_Synthetic.xlsx (18 x 4 tabs)
    dept_work = [
        ("Roads", "D001", "POTHOLE"),
        ("Water", "D002", "PIPE_LEAK"),
        ("Sanitation", "D003", "WASTE_PICKUP"),
        ("Electricity", "D005", "STREETLIGHT"),
    ]
    total_rows = 0
    for sheet, dept_id, primary_work in dept_work:
        records = load_synthetic_contractors_from_workbook(SYNTHETIC_XLSX, sheet_name=sheet)
        assert len(records) == 18
        total_rows += len(records)

        # W01 & W02 must yield exact 2 eligible pairs per Playbook p. 34
        w01_ok = [
            r.contractor_id
            for r in records
            if evaluate_contractor_eligibility(
                r,
                department_id=dept_id,
                jurisdiction_label="SIM-CITY",
                zone_or_ward="W01",
                work_code=primary_work,
                as_of_date=as_of,
            )[0]
        ]
        assert w01_ok == [f"SIM-{dept_id}-01", f"SIM-{dept_id}-17"]

        w02_ok = [
            r.contractor_id
            for r in records
            if evaluate_contractor_eligibility(
                r,
                department_id=dept_id,
                jurisdiction_label="SIM-CITY",
                zone_or_ward="W02",
                work_code=primary_work,
                as_of_date=as_of,
            )[0]
        ]
        assert w02_ok == [f"SIM-{dept_id}-03", f"SIM-{dept_id}-18"]

        # W03..W08 negative/capacity checks must block primary assignment with explicit reasons
        expected_blocks = {
            "W03": "CONTRACT_EXPIRED",
            "W04": "CONTRACT_NOT_STARTED",
            "W05": "CONTRACT_SUSPENDED",
            "W06": "TEAM_UNAVAILABLE",
            "W07": "NO_SPARE_CAPACITY",
            "W08": "CAPACITY_UNKNOWN",
        }
        for ward, expected_reason in expected_blocks.items():
            ward_primary = [
                r for r in records if r.zone_or_ward == ward and r.responsibilities == primary_work
            ]
            assert len(ward_primary) == 1
            ok, reasons = evaluate_contractor_eligibility(
                ward_primary[0],
                department_id=dept_id,
                jurisdiction_label="SIM-CITY",
                zone_or_ward=ward,
                work_code=primary_work,
                as_of_date=as_of,
            )
            assert ok is False
            assert expected_reason in reasons

    assert total_rows == 72
