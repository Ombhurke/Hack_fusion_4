"""Router for P5 Evidence Redaction Workflow and Audit."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.evidence_redaction.schemas import (
    AttachmentRedactionHistoryResponse,
    EvidenceRedactionRequest,
    EvidenceRedactionResponse,
)
from app.features.evidence_redaction.service import (
    get_attachment_redactions,
    process_redaction,
)

router = APIRouter(prefix="/evidence", tags=["Evidence Redaction"])


@router.post("/redact", response_model=EvidenceRedactionResponse)
def redact_evidence(
    payload: EvidenceRedactionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> EvidenceRedactionResponse:
    """Apply privacy redaction across bounding boxes and store an immutable audit log."""
    return process_redaction(
        user_id=actor.user_id,
        payload=payload,
        settings=settings,
    )


@router.get("/{attachment_id}/redactions", response_model=AttachmentRedactionHistoryResponse)
def list_redactions(
    attachment_id: uuid.UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AttachmentRedactionHistoryResponse:
    """Retrieve audit history of visual redaction operations on this attachment."""
    return get_attachment_redactions(
        user_id=actor.user_id,
        attachment_id=attachment_id,
        settings=settings,
    )
