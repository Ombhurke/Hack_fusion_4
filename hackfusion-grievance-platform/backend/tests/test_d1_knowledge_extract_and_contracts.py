"""D1 Knowledge Document Extraction & D2/D3 Contract Boundary Regression Tests."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.features.department_ai.classification_schemas import TriageExecutionEventSummary
from app.features.department_ai.knowledge_incident_routes import extract_knowledge_document_text
from app.features.department_ai.official_directory import load_official_department_directory
from app.features.department_ai.proactive_monitoring import ProactiveCaseSnapshot


def _make_docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_extract_txt_md_csv_utf8() -> None:
    assert extract_knowledge_document_text(b"SOP Rule 1", ".txt") == "SOP Rule 1"
    assert extract_knowledge_document_text(b"# Water Policy", ".md") == "# Water Policy"
    assert extract_knowledge_document_text(b"id,name\nD002,Water", ".csv").startswith("id,name")


def test_extract_docx_paragraphs() -> None:
    raw = _make_docx(["Water Supply SOP", "Escalate burst mains within 4 hours."])
    text = extract_knowledge_document_text(raw, ".docx")
    assert "Water Supply SOP" in text
    assert "Escalate burst mains within 4 hours." in text


def test_extract_rejects_corrupt_pdf_and_docx_and_empty() -> None:
    with pytest.raises(ValueError, match="empty"):
        extract_knowledge_document_text(b"", ".txt")
    with pytest.raises(ValueError, match="PDF"):
        extract_knowledge_document_text(b"not-a-real-pdf", ".pdf")
    with pytest.raises(ValueError, match="DOCX"):
        extract_knowledge_document_text(b"not-a-zip", ".docx")
    with pytest.raises(ValueError, match="binary"):
        extract_knowledge_document_text(b"abc\x00def", ".txt")


def test_execution_event_summary_supports_optional_identity_fields() -> None:
    run_id = uuid4()
    g_id = uuid4()
    corr_id = uuid4()
    ev = TriageExecutionEventSummary(
        seq_id=1,
        event_type="supervisor.started",
        actor_kind="agent",
        occurred_at=datetime.now(UTC),
        workflow_run_id=run_id,
        grievance_id=g_id,
        correlation_id=corr_id,
    )
    assert ev.workflow_run_id == run_id
    assert ev.grievance_id == g_id
    assert ev.correlation_id == corr_id

    # Backward-compatible without identity fields
    legacy = TriageExecutionEventSummary(
        seq_id=2,
        event_type="legacy.event",
        actor_kind="system",
        occurred_at=datetime.now(UTC),
    )
    assert legacy.workflow_run_id is None


def test_official_directory_and_proactive_boundary() -> None:
    directory = load_official_department_directory()
    assert len(directory) == 20
    snap = ProactiveCaseSnapshot(
        grievance_id="G-BOUNDARY",
        grievance_version=1,
        department_id="D002",
        category_id="CAT_WATER",
        status="TRIAGED",
        assigned_officer_id=None,
        is_sensitive=False,
        identity_hiding=False,
        remaining_hours=10.0,
        sla_total_hours=48.0,
    )
    assert snap.department_id == "D002"
