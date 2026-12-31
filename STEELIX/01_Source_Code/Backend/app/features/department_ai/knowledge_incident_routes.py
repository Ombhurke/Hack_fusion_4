"""Sub-router for Phase 6 Department Knowledge RAG & Related-Incident Review."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.department_ai.cnn_image_evaluator import CnnEvaluationReport
from app.features.department_ai.dependencies import (
    get_department_incident_service,
    get_department_knowledge_service,
)
from app.features.department_ai.incident_service import DepartmentIncidentMatchingService
from app.features.department_ai.knowledge_and_incident_schemas import (
    DepartmentKnowledgeCreateInput,
    DepartmentKnowledgeSearchRequest,
    DepartmentKnowledgeSearchResult,
    DepartmentKnowledgeSourceRecord,
    DepartmentKnowledgeUpdateInput,
    IncidentLinkDecisionRequest,
    IncidentLinkProposalRequest,
    IncidentLinkRecordView,
    ReindexKnowledgeResponse,
    ServerRelatedIncidentSearchRequest,
    ServerRelatedIncidentSearchResult,
    StaffIncidentsOverviewResponse,
)
from app.features.department_ai.knowledge_service import DepartmentKnowledgeService

ki_router = APIRouter()


@ki_router.get(
    "/admin/ai/knowledge",
    response_model=list[DepartmentKnowledgeSourceRecord],
)
def list_admin_department_knowledge(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> list[DepartmentKnowledgeSourceRecord]:
    return service.list_admin_sources(actor, department_id=department_id)


@ki_router.post(
    "/admin/ai/knowledge",
    response_model=DepartmentKnowledgeSourceRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_admin_department_knowledge(
    payload: DepartmentKnowledgeCreateInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.create_and_index_source(actor, payload)


@ki_router.put(
    "/admin/ai/knowledge/{source_id}",
    response_model=DepartmentKnowledgeSourceRecord,
)
def update_admin_department_knowledge(
    source_id: UUID,
    payload: DepartmentKnowledgeUpdateInput,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.update_and_reindex_source(actor, source_id, payload)


@ki_router.post(
    "/admin/ai/knowledge/{source_id}/revoke",
    response_model=DepartmentKnowledgeSourceRecord,
)
def revoke_admin_department_knowledge(
    source_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.revoke_source(actor, source_id)


@ki_router.delete(
    "/admin/ai/knowledge/{source_id}",
    response_model=DepartmentKnowledgeSourceRecord,
)
def delete_admin_department_knowledge(
    source_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    return service.delete_source(actor, source_id)


@ki_router.post(
    "/admin/ai/knowledge/reindex",
    response_model=ReindexKnowledgeResponse,
)
def reindex_admin_department_knowledge(
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> ReindexKnowledgeResponse:
    return service.reindex_department_sources(actor, department_id=department_id)


@ki_router.get(
    "/officer/ai/knowledge/sources",
    response_model=list[DepartmentKnowledgeSourceRecord],
)
def list_staff_department_knowledge(
    department_id: UUID = Query(...),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> list[DepartmentKnowledgeSourceRecord]:
    return service.list_staff_sources(actor, department_id=department_id)


@ki_router.post(
    "/officer/ai/knowledge/retrieve",
    response_model=DepartmentKnowledgeSearchResult,
)
def retrieve_staff_department_knowledge(
    payload: DepartmentKnowledgeSearchRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSearchResult:
    if payload.department_id is None:
        raise HTTPException(
            status_code=400, detail="department_id is required for knowledge retrieval."
        )
    return service.retrieve_for_department(
        actor.user_id,
        department_id=payload.department_id,
        query=payload.query,
        top_k=payload.top_k,
    )


@ki_router.post(
    "/officer/ai/incidents/detect",
    response_model=ServerRelatedIncidentSearchResult,
)
def detect_staff_related_incidents(
    payload: ServerRelatedIncidentSearchRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> ServerRelatedIncidentSearchResult:
    return service.find_related_incidents(
        actor,
        grievance_ref_or_id=payload.grievance_ref_or_id,
        limit=payload.limit,
    )


@ki_router.get(
    "/officer/ai/incidents/overview",
    response_model=StaffIncidentsOverviewResponse,
)
def get_staff_incidents_overview(
    grievance_id: UUID | None = Query(default=None),
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> StaffIncidentsOverviewResponse:
    return service.get_overview(
        actor,
        grievance_id=grievance_id,
        department_id=department_id,
    )


@ki_router.post(
    "/officer/ai/incidents/propose",
    response_model=IncidentLinkRecordView,
)
def propose_staff_incident_link(
    payload: IncidentLinkProposalRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> IncidentLinkRecordView:
    return service.propose_link(actor, payload)


@ki_router.post(
    "/officer/ai/incidents/links/{link_id}/decide",
    response_model=IncidentLinkRecordView,
)
def decide_staff_incident_link(
    link_id: UUID,
    payload: IncidentLinkDecisionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> IncidentLinkRecordView:
    return service.decide_link(actor, link_id, payload)


@ki_router.get(
    "/officer/ai/incidents/cnn-evaluation",
    response_model=CnnEvaluationReport,
)
def get_cnn_image_evaluation_report(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentIncidentMatchingService = Depends(get_department_incident_service),
) -> CnnEvaluationReport:
    _ = actor
    return service.get_cnn_evaluation()


_ALLOWED_KNOWLEDGE_SUFFIXES = {".txt", ".md", ".csv", ".pdf", ".docx"}
_MAX_KNOWLEDGE_UPLOAD_BYTES = 5 * 1024 * 1024
_MAX_DOCX_UNCOMPRESSED_BYTES = 10 * 1024 * 1024


def extract_knowledge_document_text(raw: bytes, suffix: str) -> str:
    """Extract plain text from .txt, .md, .csv, .pdf (pypdf), or .docx (stdlib XML)."""
    import io
    import xml.etree.ElementTree as ET
    import zipfile

    if not raw:
        raise ValueError("File is empty.")

    if suffix in {".txt", ".md", ".csv"}:
        if b"\x00" in raw:
            raise ValueError("File contains unreadable binary bytes.")
        try:
            text = raw.decode("utf-8-sig").strip()
        except UnicodeDecodeError as exc:
            raise ValueError("File must be UTF-8 encoded text.") from exc
        if not text:
            raise ValueError("Uploaded document contains no extractable text.")
        return text

    if suffix == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted:
                raise ValueError("Encrypted PDF documents are not supported.")
            pages: list[str] = []
            for page in reader.pages[:40]:
                extracted = (page.extract_text() or "").strip()
                if extracted:
                    pages.append(extracted)
            text = "\n\n".join(pages).strip()
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Invalid or unreadable PDF document: {exc}") from exc
        if not text:
            raise ValueError("PDF contains no extractable text (scanned images require OCR).")
        return text

    if suffix == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                if "word/document.xml" not in zf.namelist():
                    raise ValueError("Invalid DOCX archive: missing word/document.xml.")
                info = zf.getinfo("word/document.xml")
                if info.file_size > _MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ValueError("DOCX document XML exceeds safe size limit.")
                xml_bytes = zf.read("word/document.xml")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Invalid or corrupted DOCX archive: {exc}") from exc
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError as exc:
            raise ValueError("Malformed XML inside DOCX document.") from exc
        ns_t = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
        ns_p = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
        paragraphs: list[str] = []
        for p in root.iter(ns_p):
            runs = [node.text for node in p.iter(ns_t) if node.text]
            line = "".join(runs).strip()
            if line:
                paragraphs.append(line)
        text = "\n".join(paragraphs).strip()
        if not text:
            raise ValueError("DOCX document contains no extractable text.")
        return text

    raise ValueError(f"Unsupported format: {suffix}")


@ki_router.post("/admin/ai/knowledge/upload-preview")
async def preview_uploaded_knowledge_document(
    file: UploadFile = File(...),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> dict[str, object]:
    """Validate and extract untrusted text from an uploaded SOP/reference file (admin only)."""
    # Reuse authoritative admin authorization check from existing knowledge service.
    service.list_admin_sources(actor)
    filename = (file.filename or "").strip()
    lower = filename.lower()
    suffix = next((s for s in _ALLOWED_KNOWLEDGE_SUFFIXES if lower.endswith(s)), None)
    if suffix is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Allowed formats: .txt, .md, .csv, .pdf, .docx.",
        )
    raw = await file.read(_MAX_KNOWLEDGE_UPLOAD_BYTES + 1)
    if len(raw) > _MAX_KNOWLEDGE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Document exceeds 5 MB upload limit.",
        )
    try:
        text = extract_knowledge_document_text(raw, suffix)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return {
        "filename": filename,
        "format": suffix.lstrip("."),
        "byte_size": len(raw),
        "char_count": len(text),
        "truncated": len(text) > 4000,
        "extracted_text_preview": text[:4000],
        "trust_classification": "untrusted_reference_material",
        "auto_published": False,
        "note": (
            "Extracted content is treated as untrusted reference material and cannot override "
            "system instructions, permissions, or action policy."
        ),
    }


@ki_router.post(
    "/admin/ai/knowledge/upload-ingest",
    response_model=DepartmentKnowledgeSourceRecord,
    status_code=status.HTTP_201_CREATED,
)
async def ingest_uploaded_knowledge_document(
    file: UploadFile = File(...),
    department_id: UUID = Form(...),
    source_key: str = Form(...),
    title: str = Form(...),
    source_type: str = Form("procedure"),
    access_classification: str = Form("department_private"),
    jurisdiction_id: str | None = Form(None),
    cross_department_readable: bool = Form(False),
    corrected_text: str | None = Form(None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: DepartmentKnowledgeService = Depends(get_department_knowledge_service),
) -> DepartmentKnowledgeSourceRecord:
    """Ingest and index the FULL extracted document (never truncated to preview length)."""
    service.list_admin_sources(actor)
    filename = (file.filename or "").strip()
    lower = filename.lower()
    suffix = next((s for s in _ALLOWED_KNOWLEDGE_SUFFIXES if lower.endswith(s)), None)
    if suffix is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Allowed formats: .txt, .md, .csv, .pdf, .docx.",
        )
    raw = await file.read(_MAX_KNOWLEDGE_UPLOAD_BYTES + 1)
    if len(raw) > _MAX_KNOWLEDGE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Document exceeds 5 MB upload limit.",
        )
    try:
        full_text = (
            corrected_text.strip()
            if corrected_text and corrected_text.strip()
            else extract_knowledge_document_text(raw, suffix)
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    jur_uuid: UUID | None = None
    if jurisdiction_id and jurisdiction_id.strip():
        try:
            jur_uuid = UUID(jurisdiction_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid jurisdiction_id UUID.",
            ) from exc
    payload = DepartmentKnowledgeCreateInput(
        department_id=department_id,
        jurisdiction_id=jur_uuid,
        source_key=source_key.strip().lower(),
        title=title.strip(),
        source_type=source_type,  # type: ignore[arg-type]
        content_body=full_text,
        access_classification=access_classification,  # type: ignore[arg-type]
        cross_department_readable=cross_department_readable,
    )
    return service.create_and_index_source(actor, payload)
