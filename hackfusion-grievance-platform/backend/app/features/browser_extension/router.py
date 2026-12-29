"""FastAPI router for the LokSuno browser extension API. Nothing sent here is stored."""

from __future__ import annotations

import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.browser_extension.schemas import (
    DocumentExtractionResponse,
    ExtensionHealthResponse,
    MapFieldsRequest,
    MapFieldsResponse,
)
from app.features.browser_extension.service import (
    MAX_DOCUMENT_BYTES,
    extract_document_stateless,
    map_form_fields_privacy_safe,
    validate_document,
)
from app.services.evidence_validation import EvidenceValidationError
from app.services.public_rate_limiter import (
    InMemorySlidingWindowRateLimiter,
    PostgresSharedRateLimiter,
)

router = APIRouter(prefix="/extension", tags=["browser-extension"])

EXTRACT_PER_MINUTE = 10
MAP_PER_MINUTE = 30
# Room for the multipart boundaries, headers and the consent field around the file itself.
MAX_REQUEST_BYTES = MAX_DOCUMENT_BYTES + 16 * 1024
_TOO_LARGE = "The file is larger than 10 MB."

# shortcut: each API process counts separately, set PUBLIC_RATE_LIMITER_BACKEND=postgres when
# more than one process serves the API.
_local_limits = {
    "extract-document": InMemorySlidingWindowRateLimiter(EXTRACT_PER_MINUTE),
    "map-fields": InMemorySlidingWindowRateLimiter(MAP_PER_MINUTE),
}

Actor = Annotated[AuthenticatedCitizen, Depends(get_current_citizen)]
Config = Annotated[Settings, Depends(get_settings)]


def _limit(name: str, per_minute: int, actor: AuthenticatedCitizen, settings: Settings) -> None:
    key = hashlib.sha256(str(actor.user_id).encode()).hexdigest()[:16]
    limiter: InMemorySlidingWindowRateLimiter | PostgresSharedRateLimiter = _local_limits[name]
    if settings.public_rate_limiter_backend == "postgres":
        limiter = PostgresSharedRateLimiter(settings, limit_per_minute=per_minute)
    limiter.check_and_consume(key, f"extension:{name}")


@router.get("/health", response_model=ExtensionHealthResponse)
def extension_health(settings: Config) -> ExtensionHealthResponse:
    """Report whether the extension service is reachable and an AI provider is configured."""
    provider = settings.llm_provider.strip() or None
    return ExtensionHealthResponse(llm_configured=bool(provider), llm_provider=provider)


@router.post(
    "/extract-document",
    response_model=DocumentExtractionResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "allow_ai": {"type": "string", "enum": ["true", "false"]},
                        },
                    }
                }
            },
        }
    },
)
async def extract_document(
    request: Request, actor: Actor, settings: Config
) -> DocumentExtractionResponse:
    """Extract form fields from one document. AI is used only when the person agreed to it.

    The body is parsed here and not by FastAPI, because FastAPI would read the whole upload
    before it checks who is asking.
    """
    await run_in_threadpool(_limit, "extract-document", EXTRACT_PER_MINUTE, actor, settings)
    declared = request.headers.get("content-length", "")
    if not declared.isdigit():
        raise HTTPException(411, "The upload size is missing.")
    if int(declared) > MAX_REQUEST_BYTES:
        raise HTTPException(413, _TOO_LARGE)
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise HTTPException(415, "Send the document as a form upload.")
    async with request.form(max_files=1, max_fields=1, max_part_size=1024) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise HTTPException(422, "Choose one document to upload.")
        allow_ai = form.get("allow_ai", "false")
        if set(form) - {"file", "allow_ai"} or allow_ai not in {"true", "false"}:
            raise HTTPException(422, "The upload has an unexpected field.")
        raw = await upload.read(MAX_DOCUMENT_BYTES + 1)
        filename, content_type = upload.filename, upload.content_type
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise HTTPException(413, _TOO_LARGE)
    try:
        document = await run_in_threadpool(validate_document, raw, filename, content_type)
    except EvidenceValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    return await run_in_threadpool(
        extract_document_stateless, document, settings, allow_ai=allow_ai == "true"
    )


@router.post("/map-fields", response_model=MapFieldsResponse)
def map_fields(payload: MapFieldsRequest, actor: Actor, settings: Config) -> MapFieldsResponse:
    """Map form labels to vault key names. Field values are refused by the schema."""
    _limit("map-fields", MAP_PER_MINUTE, actor, settings)
    return map_form_fields_privacy_safe(payload=payload, settings=settings)
