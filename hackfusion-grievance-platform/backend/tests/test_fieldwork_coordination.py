"""Regression tests for Phase 1 defect fixes & Phases 2-5 fieldwork coordination helpers."""

from __future__ import annotations

import io
import zipfile
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.features.department_ai.action_policy_and_execution import PHASE4_TOOL_SCHEMAS
from app.features.department_ai.fieldwork_contacts import (
    build_contact_candidates,
    compute_directory_diff,
    interpret_field_reply,
    is_auto_reply_or_loop,
    is_valid_email,
    neutralize_csv_cell,
    parse_contact_document,
)
from app.features.department_ai.incident_repository import PostgresIncidentRepository
from app.features.department_ai.tools import PHASE2_READ_TOOLS, SearchGrievancesArgs


def test_canonical_status_excludes_invalid_triaged() -> None:
    search_spec = PHASE2_READ_TOOLS["case.search"]
    assert "TRIAGED" not in search_spec.description
    assert "TRIAGE_PENDING" in search_spec.description
    assert "NEEDS_CLARIFICATION" in search_spec.description
    assert "ASSIGNED" in search_spec.description
    status_desc = PHASE4_TOOL_SCHEMAS["status.propose"].description
    assert "Never propose TRIAGED" in status_desc or "TRIAGED" in status_desc
    assert "NEEDS_CLARIFICATION" in status_desc
    assert "ASSIGNED" in status_desc
    assert SearchGrievancesArgs is not None


def test_system_worker_incident_lookup_requires_pinned_department() -> None:
    repo = PostgresIncidentRepository(settings=MagicMock())
    with pytest.raises(HTTPException) as exc:
        repo.load_source_and_candidates(
            uuid4(),
            ref_or_id="LS-2026-TEST0001",
            pinned_department_id=None,
            is_system_worker=True,
        )
    assert exc.value.status_code == 403


def test_csv_arbitrary_multilingual_headers_validation_duplicates_and_conflicts() -> None:
    csv_text = (
        "संपर्क नाव,अधिकृत ईमेल,पथक,तालुका,Extra Note\n"
        "Ramesh Patil,ramesh@nagpur.gov.in,Water Pathak,Nagpur Urban,Ward 12\n"
        "Suresh Kale,invalid-email,Drainage,Nagpur Rural,Check valve\n"
        "Ramesh Patil,ramesh@nagpur.gov.in,Water Pathak,Nagpur Urban,Duplicate row\n"
        "Different Name,ramesh@nagpur.gov.in,Sewer Team,Kamptee,Conflict row\n"
        '=HYPERLINK("http://evil"),safe@nagpur.gov.in,Road Team,Hingna,+SUM(1)\n'
    )
    mime, sha, sheets = parse_contact_document("contacts_mr.csv", csv_text.encode("utf-8-sig"))
    assert mime == "text/csv"
    assert len(sha) == 64
    assert len(sheets) == 1

    candidates, stats = build_contact_candidates(sheets)
    assert stats["row_count"] == 5
    assert stats["valid_contact_count"] == 4
    assert stats["invalid_row_count"] == 1
    assert stats["duplicate_count"] == 2
    assert stats["conflict_count"] == 1

    # Formula injection must be neutralized on untrusted fields & extra columns
    formula_row = candidates[4]
    assert formula_row.full_name is not None and formula_row.full_name.startswith("'")
    assert formula_row.extra_attributes["Extra Note"].startswith("'")
    # Extra unmapped column is preserved
    assert candidates[0].extra_attributes["Extra Note"] == "Ward 12"


def test_xlsx_multisheet_parsing_and_xml_entity_guard() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>"
            '<sheet name="Water" sheetId="1" r:id="rId1"/>'
            '<sheet name="Roads" sheetId="2" r:id="rId2"/>'
            "</sheets></workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>नाम</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>ईमेल</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>Amit Sharma</t></is></c>'
            '<c r="B2" t="inlineStr"><is><t>amit.water@gov.in</t></is></c></row>'
            "</sheetData></worksheet>",
        )
        zf.writestr(
            "xl/worksheets/sheet2.xml",
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>Officer</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>Mail ID</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>Priya Joshi</t></is></c>'
            '<c r="B2" t="inlineStr"><is><t>priya.roads@gov.in</t></is></c></row>'
            "</sheetData></worksheet>",
        )

    mime, _, sheets = parse_contact_document("dept_directory.xlsx", buf.getvalue())
    assert "spreadsheetml" in mime
    assert [s.name for s in sheets] == ["Water", "Roads"]
    candidates, stats = build_contact_candidates(sheets)
    assert stats["valid_contact_count"] == 2
    assert {c.email for c in candidates} == {"amit.water@gov.in", "priya.roads@gov.in"}

    # XML entity declaration must be rejected
    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<!DOCTYPE foo [<!ENTITY xxe "boom">]><workbook/>',
        )
    with pytest.raises(ValueError, match="Unsafe XML"):
        parse_contact_document("evil.xlsx", evil.getvalue())


def test_directory_diff_and_csv_neutralizer() -> None:
    prev = [
        {"email": "keep@gov.in", "full_name": "A", "designation": "JE", "field_team": "T1"},
        {"email": "remove@gov.in", "full_name": "B", "designation": "JE", "field_team": "T1"},
        {"email": "change@gov.in", "full_name": "C", "designation": "JE", "field_team": "T1"},
    ]
    _, _, sheets = parse_contact_document(
        "new.csv",
        (
            b"Name,Email,Designation,Team\n"
            b"A,keep@gov.in,JE,T1\n"
            b"C,change@gov.in,AE,T2\n"
            b"D,add@gov.in,JE,T3\n"
        ),
    )
    cands, _ = build_contact_candidates(sheets)
    diff = compute_directory_diff(prev, cands)
    assert diff["added_count"] == 1
    assert diff["removed_count"] == 1
    assert diff["changed_count"] == 1
    assert diff["unchanged_count"] == 1
    assert neutralize_csv_cell("=CMD|'/C calc'!A0").startswith("'")
    assert neutralize_csv_cell("Normal value") == "Normal value"
    assert is_valid_email("user@municipality.gov.in") is True
    assert is_valid_email("bad..email@gov.in") is False


def test_auto_reply_detection_and_reply_interpretation() -> None:
    assert is_auto_reply_or_loop(
        sender_email="mailer-daemon@googlemail.com",
        subject="Delivery Status Notification",
        body_text="Bounced",
    )
    assert is_auto_reply_or_loop(
        sender_email="je@nagpur.gov.in",
        subject="Re: Task",
        body_text="Back Monday",
        auto_submitted_header="auto-replied",
    )
    assert is_auto_reply_or_loop(
        sender_email="water@dept.gov.in",
        subject="Re: Task",
        body_text="Echo",
        department_mailbox_email="water@dept.gov.in",
    )
    assert not is_auto_reply_or_loop(
        sender_email="je.water@nagpur.gov.in",
        subject="Re: Valve repaired",
        body_text="Valve repaired and tested.",
        department_mailbox_email="water@dept.gov.in",
    )

    interp1, _ = interpret_field_reply(
        subject="Re: Leak", body_text="Work completed and photo attached.", attachment_count=0
    )
    assert interp1 == "missing_evidence"

    interp2, _ = interpret_field_reply(
        subject="Re: Leak", body_text="दुरुस्ती पूर्ण झाली आहे.", attachment_count=1
    )
    assert interp2 == "claimed_completion"

    interp3, _ = interpret_field_reply(
        subject="Re: Leak", body_text="Please clarify the exact location landmark."
    )
    assert interp3 == "clarification_requested"

    interp4, _ = interpret_field_reply(
        subject="Re: Leak", body_text="Unable to repair without spare pipe."
    )
    assert interp4 == "unsuccessful_repair"
