"""FastAPI router for the stateless LokSuno browser extension API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.core.config import Settings, get_settings
from app.features.browser_extension.schemas import (
    DocumentExtractionResponse,
    ExtensionHealthResponse,
    MapFieldsRequest,
    MapFieldsResponse,
)
from app.features.browser_extension.service import (
    ALLOWED_EXTENSIONS,
    ALLOWED_MIME_TYPES,
    MAX_DOCUMENT_BYTES,
    extract_document_stateless,
    map_form_fields_privacy_safe,
)

router = APIRouter(prefix="/extension", tags=["browser-extension"])


@router.get("/health", response_model=ExtensionHealthResponse)
def extension_health(settings: Settings = Depends(get_settings)) -> ExtensionHealthResponse:
    """Confirm stateless extension service availability and zero-retention contract."""
    provider = settings.llm_provider.strip() or None
    return ExtensionHealthResponse(
        llm_configured=bool(provider),
        llm_provider=provider,
    )


@router.post("/extract-document", response_model=DocumentExtractionResponse)
async def extract_document(
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> DocumentExtractionResponse:
    """Extract structured fields from an uploaded document purely in memory (zero retention)."""
    filename = file.filename or "document"
    lower_name = filename.lower()
    content_type = (file.content_type or "").lower().split(";")[0].strip()

    has_allowed_ext = any(lower_name.endswith(ext) for ext in ALLOWED_EXTENSIONS)
    has_allowed_mime = content_type in ALLOWED_MIME_TYPES
    if not (has_allowed_ext or has_allowed_mime):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Upload PDF, JPG, PNG, WebP, or TXT.",
        )

    raw_bytes = await file.read(MAX_DOCUMENT_BYTES + 1)
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )
    if len(raw_bytes) > MAX_DOCUMENT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File exceeds the 10 MB limit for in-memory extraction.",
        )

    return extract_document_stateless(
        raw_bytes=raw_bytes,
        filename=filename,
        content_type=content_type,
        settings=settings,
    )


@router.post("/map-fields", response_model=MapFieldsResponse)
def map_fields(
    payload: MapFieldsRequest,
    settings: Settings = Depends(get_settings),
) -> MapFieldsResponse:
    """Map form schema metadata to vault key names only (no raw PII accepted)."""
    return map_form_fields_privacy_safe(payload=payload, settings=settings)
