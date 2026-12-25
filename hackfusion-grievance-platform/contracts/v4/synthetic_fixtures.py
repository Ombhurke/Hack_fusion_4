"""Synthetic fixtures & XLSX reader for C1-C7 and SIM-CITY Roads/Water datasets (A01)."""

from __future__ import annotations

import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from contracts.v4.c1_events import C1EventEnvelope
from contracts.v4.c2_cases_and_tasks import C2CaseTaskPacket, C2ContractorRecord, C2RequiredTaskSpec
from contracts.v4.c3_proof_and_assessment import C3EvidenceRef, C3ProofAssessmentPacket
from contracts.v4.c4_consultation_and_coverage import (
    C4ConsultationCoverageSnapshot,
    C4ParticipantResponse,
)
from contracts.v4.c5_decisions_and_reviews import (
    C5DecisionPacket,
    C5ReviewDecisionReceipt,
    compute_c5_packet_digest,
)
from contracts.v4.c6_recurrence_and_reopen import C6RecurrenceOrDisputeEvent
from contracts.v4.c7_notices_and_traces import C7ExternalSanitizedTrace, C7NotificationReceipt
from contracts.v4.common import VirtualClock

TEMPLATE_22_COLUMNS: tuple[str, ...] = (
    "full_name",
    "email",
    "designation",
    "field_team",
    "responsibilities",
    "jurisdiction_label",
    "zone_or_ward",
    "contractor_id",
    "department_id",
    "contract_id",
    "valid_from",
    "valid_to",
    "status",
    "availability",
    "max_jobs",
    "active_jobs",
    "equipment",
    "owner_id",
    "authority_ref",
    "contact_version",
    "source_ref",
    "workload_as_of",
)


def _col_letters_to_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _parse_excel_or_iso_date(raw: str, *, date1904: bool = False) -> date:
    """Parse YYYY-MM-DD strings or Excel serial integers respecting workbook date1904 flag."""
    cleaned = raw.strip()
    if "-" in cleaned and len(cleaned) >= 10:
        return date.fromisoformat(cleaned[:10])
    serial = int(float(cleaned))
    if date1904:
        return date(1904, 1, 1) + timedelta(days=serial)
    # Standard 1900 Excel serial calendar (Lotus 1900 leap-year offset -> base 1899-12-30)
    return date(1899, 12, 30) + timedelta(days=serial)


def read_xlsx_sheets_readonly(xlsx_path: Path) -> tuple[dict[str, list[dict[str, str]]], bool]:
    """Read XLSX sheets safely using stdlib without writes; also return date1904 setting."""
    ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rel_ns = {"rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
    sheets_out: dict[str, list[dict[str, str]]] = {}

    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst_root.findall("main:si", ns):
                text_parts = [t.text or "" for t in si.findall(".//main:t", ns)]
                shared_strings.append("".join(text_parts))

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        wb_pr = wb_root.find("main:workbookPr", ns)
        date1904 = bool(
            wb_pr is not None and wb_pr.attrib.get("date1904", "").lower() in {"1", "true"}
        )
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        target_by_rid = {
            rel.attrib["Id"]: rel.attrib["Target"].lstrip("/")
            for rel in rels_root.findall("rel:Relationship", rel_ns)
        }

        for sheet_el in wb_root.findall(".//main:sheet", ns):
            name = sheet_el.attrib["name"]
            rid = None
            for attr_k, attr_v in sheet_el.attrib.items():
                if attr_k.endswith("id"):
                    rid = attr_v
                    break
            target = target_by_rid.get(rid or "", "")
            if target and not target.startswith("xl/"):
                target = f"xl/{target}"
            ws_root = ET.fromstring(zf.read(target))

            rows_raw: list[list[str]] = []
            for row_el in ws_root.findall(".//main:sheetData/main:row", ns):
                row_vals: dict[int, str] = {}
                max_col = -1
                for c_el in row_el.findall("main:c", ns):
                    col_idx = _col_letters_to_index(c_el.attrib.get("r", "A1"))
                    max_col = max(max_col, col_idx)
                    c_type = c_el.attrib.get("t", "")
                    val_el = c_el.find("main:v", ns)
                    inline_el = c_el.find("main:is/main:t", ns)
                    if c_type == "inlineStr" and inline_el is not None:
                        val = inline_el.text or ""
                    elif val_el is not None and val_el.text is not None:
                        if c_type == "s":
                            val = shared_strings[int(val_el.text)]
                        else:
                            val = val_el.text
                    else:
                        val = ""
                    row_vals[col_idx] = val
                if max_col >= 0:
                    rows_raw.append([row_vals.get(i, "") for i in range(max_col + 1)])

            if not rows_raw:
                sheets_out[name] = []
                continue
            headers = rows_raw[0]
            records: list[dict[str, str]] = []
            for row_data in rows_raw[1:]:
                if not any(cell.strip() for cell in row_data):
                    continue
                padded = row_data + [""] * max(0, len(headers) - len(row_data))
                records.append({headers[i]: padded[i] for i in range(len(headers))})
            sheets_out[name] = records

    return sheets_out, date1904


def load_synthetic_contractors_from_workbook(
    xlsx_path: Path,
    *,
    sheet_name: str,
) -> list[C2ContractorRecord]:
    """Parse synthetic contractor sheet rows into strictly validated C2ContractorRecord models."""
    sheets, date1904 = read_xlsx_sheets_readonly(xlsx_path)
    raw_rows = sheets.get(sheet_name, [])
    out: list[C2ContractorRecord] = []
    for row in raw_rows:
        out.append(
            C2ContractorRecord(
                full_name=row["full_name"],
                email=row["email"],
                designation=row["designation"],
                field_team=row["field_team"],
                responsibilities=row["responsibilities"],
                jurisdiction_label=row["jurisdiction_label"],
                zone_or_ward=row["zone_or_ward"],
                contractor_id=row["contractor_id"],
                department_id=row["department_id"],
                contract_id=row["contract_id"],
                valid_from=_parse_excel_or_iso_date(row["valid_from"], date1904=date1904),
                valid_to=_parse_excel_or_iso_date(row["valid_to"], date1904=date1904),
                status=row["status"],  # type: ignore[arg-type]
                availability=row["availability"],  # type: ignore[arg-type]
                max_jobs=int(row["max_jobs"]) if row.get("max_jobs", "").strip() else None,
                active_jobs=int(row["active_jobs"]) if row.get("active_jobs", "").strip() else None,
                equipment=row["equipment"],
                owner_id=row["owner_id"],
                authority_ref=row["authority_ref"],
                contact_version=row["contact_version"],
                source_ref=row["source_ref"],
                workload_as_of=_parse_excel_or_iso_date(row["workload_as_of"], date1904=date1904),
            )
        )
    return out


def build_sim_city_roads_and_water_dataset(
    clock: VirtualClock | None = None,
) -> dict[str, Any]:
    """Generate fictional SIM-CITY Roads (D001) & Water (D002) C1-C7 contract fixture suite."""
    vclock = clock or VirtualClock()
    now = vclock.now()
    later = now + timedelta(minutes=1)
    due = now + timedelta(days=7)

    c1_positive = C1EventEnvelope(
        event_id="evt-sim-0001",
        kind="intake.committed",
        case_id="case-sim-roads-01",
        epoch=1,
        revision=1,
        occurred_at=now,
        received_at=later,
        correlation_id="corr-sim-roads-01",
        policy_version="CATEGORY_MASTER_V1",
        department_code="D001",
        idempotency_key="intake:case-sim-roads-01:e1:r1",
    )
    c1_stale = c1_positive.model_copy(
        update={
            "event_id": "evt-sim-0000-stale",
            "revision": 1,
            "idempotency_key": "intake:case-sim-roads-01:stale",
        }
    )

    roads_task_inspect = C2RequiredTaskSpec(
        task_id="task-roads-inspect-1",
        title="Inspect cratered pavement in SIM-CITY W01",
        work_code="POTHOLE",
        owning_officer_id="officer-sim-d001",
        rubric_id="RUBRIC_ROADS_V1",
        due_at=now + timedelta(days=2),
    )
    roads_task_resurface = C2RequiredTaskSpec(
        task_id="task-roads-resurface-2",
        title="Complete hot-mix patching after inspection",
        work_code="RESURFACE",
        owning_officer_id="officer-sim-d001",
        rubric_id="RUBRIC_ROADS_V1",
        due_at=now + timedelta(days=4),
        depends_on_task_ids=["task-roads-inspect-1"],
        prerequisite_revisions={"task-roads-inspect-1": 1},
    )

    c2_roads = C2CaseTaskPacket(
        packet_id="pkt-c2-roads-01",
        case_id="case-sim-roads-01",
        tracking_ref="LS-SIM-ROADS-01",
        epoch=1,
        department_id="D001",
        asset_or_zone="SIM-ROAD-W01-SEG-12",
        scope_jurisdiction="SIM-CITY / W01",
        risk_level="HIGH",
        owner_id="officer-sim-d001",
        required_tasks=[roads_task_inspect, roads_task_resurface],
        due_at=due,
        proof_requirements=["before_after_road_photo", "contractor_completion_note"],
        exclusions=["DO_NOT_AUTO_CLOSE_IF_CONTRADICTION"],
    )

    c2_water = C2CaseTaskPacket(
        packet_id="pkt-c2-water-01",
        case_id="case-sim-water-01",
        tracking_ref="LS-SIM-WATER-01",
        epoch=1,
        department_id="D002",
        asset_or_zone="SIM-WATER-W02-BRANCH-B",
        scope_jurisdiction="SIM-CITY / W02",
        risk_level="HIGH",
        owner_id="officer-sim-d002",
        required_tasks=[
            C2RequiredTaskSpec(
                task_id="task-water-valve-1",
                title="Verify Zone W02 Branch B valve schedule & pressure",
                work_code="PIPE_LEAK",
                owning_officer_id="officer-sim-d002",
                rubric_id="RUBRIC_WATER_V1",
                due_at=now + timedelta(days=1),
            )
        ],
        due_at=due,
        proof_requirements=["authorized_supply_log_or_inspection"],
        exclusions=["NO_PHOTO_REQUIRED_AT_INTAKE"],
    )

    c3_proof = C3ProofAssessmentPacket(
        package_id="pkg-c3-roads-01",
        version=1,
        case_id="case-sim-roads-01",
        task_id="task-roads-resurface-2",
        evidence_refs=[
            C3EvidenceRef(
                evidence_id="ev-sim-after-01",
                derivative_id="deriv-redacted-01",
                role_scope="public_safe",
                content_sha256="deadbeef12345678deadbeef12345678",
                captured_or_received_at=now.isoformat(),
            )
        ],
        verdict="sufficient",
        limitations=["Before/after daylight pair only; load deflection not measured."],
        rubric_version="RUBRIC_ROADS_V1",
        model_version="fake-vision-v1",
        prompt_version="b03-v4-roads-1",
        authorized_for_consultation=True,
    )

    c4_water_coverage = C4ConsultationCoverageSnapshot(
        snapshot_id="snap-c4-water-01",
        cycle_id="cyc-sim-water-e1",
        evidence_version=1,
        due_at=now + timedelta(days=7),
        frozen_at=now + timedelta(days=7),
        eligible_cohort_count=5,
        contacted_count=5,
        delivered_count=4,
        responded_count=4,
        confirmed_count=3,
        partial_count=0,
        denied_count=1,
        unsure_count=0,
        invalid_count=0,
        timed_out_count=1,
        unreachable_count=0,
        coverage_ratio=0.8,
        latest_responses=[
            C4ParticipantResponse(
                case_id="case-sim-water-01",
                cycle_id="cyc-sim-water-e1",
                epoch=1,
                outcome="confirm",
                responded_at=now + timedelta(days=2),
            )
        ],
        unresolved_segments=["SIM-WATER-W02-BRANCH-B"],
    )

    c5_blockers = ["BRANCH_DISSENT_ON_W02"]
    c5_digest = compute_c5_packet_digest(
        packet_id="pkt-c5-water-01",
        version=1,
        case_id="case-sim-water-01",
        epoch=1,
        rule_id="R04",
        blockers=c5_blockers,
    )
    c5_packet = C5DecisionPacket(
        packet_id="pkt-c5-water-01",
        version=1,
        case_id="case-sim-water-01",
        epoch=1,
        rule_id="R04",
        blockers=c5_blockers,
        allowed_actions=["request_correction", "require_site_inspection"],
        digest=c5_digest,
        requires_independent_review=True,
    )
    c5_receipt = C5ReviewDecisionReceipt(
        packet_id="pkt-c5-water-01",
        version=1,
        reviewer_id="reviewer-independent-01",
        reviewer_role="independent_reviewer",
        decision="require_site_inspection",
        decided_at=now + timedelta(days=7, hours=1),
        expires_at=now + timedelta(days=9),
        matching_digest=c5_digest,
        rationale="One branch still reports dry taps; inspect Branch B before closing.",
        blocker_codes=c5_blockers,
    )

    c6_reopen = C6RecurrenceOrDisputeEvent(
        dispute_or_recurrence_id="disp-sim-roads-01",
        kind="citizen_dispute",
        case_id="case-sim-roads-01",
        prior_resolution_id="res-sim-roads-e1",
        prior_epoch=1,
        current_epoch=2,
        eligible_owner_id="officer-sim-d001-alt",
        prior_owner_excluded=True,
        outcome="REOPENED_NEW_EPOCH",
        cancelled_work_order_ids=["task-roads-old-e1"],
        recorded_at=now + timedelta(days=10),
    )

    c7_sent = C7NotificationReceipt(
        action_id="act-c7-notice-01",
        logical_notice_id="notice:case-sim-water-01:cyc1:citizen",
        channel="in_app",
        audience_key="citizen:sim-01",
        visibility="citizen_owner",
        redacted_facts={"tracking_ref": "LS-SIM-WATER-01", "milestone": "repair_reported"},
        receipt_status="sent",
        recorded_at=now + timedelta(hours=1),
        template_revision="v4-notice-1",
    )
    c7_trace = C7ExternalSanitizedTrace(
        action_id="act-c7-trace-01",
        trace_id="tr-sim-public-01",
        epoch=1,
        redacted_summary="SIM-CITY Roads W01 verified under rubric RUBRIC_ROADS_V1.",
        executed_tools=["case.get", "find_eligible_contractors"],
        decision_rule_id="R09",
        occurred_at=now + timedelta(hours=2),
    )

    return {
        "c1_positive": c1_positive,
        "c1_stale": c1_stale,
        "c2_roads": c2_roads,
        "c2_water": c2_water,
        "c3_proof": c3_proof,
        "c4_water_coverage": c4_water_coverage,
        "c5_packet": c5_packet,
        "c5_receipt": c5_receipt,
        "c6_reopen": c6_reopen,
        "c7_sent": c7_sent,
        "c7_trace": c7_trace,
    }
