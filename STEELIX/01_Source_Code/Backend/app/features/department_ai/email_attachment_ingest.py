"""Shared safe Gmail attachment fetch, MIME/size/EXIF/SHA-256 validation, and storage upload.

Reused identically by `email_sync_service.py` and `v4_workspace/reply_lifecycle.py` so there is
one single security boundary for inbound email attachments:
- Never invents statuses outside the DB CHECK (`VALIDATED`, `REJECTED`, `FAILED_FETCH`,
  `FAILED_UPLOAD`).
- Never labels unverified or failed bytes as `VALIDATED`.
- Isolates every attachment error so one bad/unavailable attachment NEVER discards the reply
  message itself.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.config import Settings
from app.features.department_ai.gmail_client import (
    EmailError,
    GmailAttachmentMeta,
    GmailTransport,
    safe_attachment_name,
)
from app.services.evidence_service import (
    EvidenceValidationError,
    StorageGateway,
    SupabaseStorageGateway,
    validate_evidence_payload,
)

INBOX_SYSTEM_PLACEHOLDER_GRIEVANCE = UUID("00000000-0000-0000-0000-000000000001")


def classify_attachment_evidence_kind(mime_type: str | None, filename: str | None) -> str:
    """Distinguish photos vs documents vs other attachments honestly."""
    mt = (mime_type or "").strip().lower()
    fn = (filename or "").strip().lower()
    if mt.startswith("image/") or fn.endswith((".jpg", ".jpeg", ".png", ".webp")):
        return "photo"
    if mt == "application/pdf" or fn.endswith(".pdf"):
        return "document"
    return "other"


def fetch_validate_and_store_single_attachment(
    *,
    att: GmailAttachmentMeta,
    provider_message_id: str,
    department_id: UUID,
    gmail: GmailTransport,
    access_token: str,
    storage_gateway: StorageGateway | None,
    settings: Settings,
) -> dict[str, Any]:
    """Fetch, validate, sanitize (EXIF strip), and store one Gmail attachment safely."""
    raw_bytes: bytes | None = att.inline_bytes
    if raw_bytes is None and att.provider_attachment_id:
        try:
            raw_bytes = gmail.get_attachment(
                access_token=access_token,
                message_id=provider_message_id,
                attachment_id=att.provider_attachment_id,
            )
        except EmailError as exc:
            return {
                "provider_attachment_id": att.provider_attachment_id,
                "filename": safe_attachment_name(att.filename),
                "declared_mime_type": att.declared_mime_type,
                "size_bytes": max(0, int(att.size_bytes or 0)),
                "validation_status": "FAILED_FETCH",
                "rejection_reason": str(exc)[:400],
            }
        except Exception as exc:
            return {
                "provider_attachment_id": att.provider_attachment_id,
                "filename": safe_attachment_name(att.filename),
                "declared_mime_type": att.declared_mime_type,
                "size_bytes": max(0, int(att.size_bytes or 0)),
                "validation_status": "FAILED_FETCH",
                "rejection_reason": f"Attachment fetch error: {type(exc).__name__}"[:400],
            }

    if raw_bytes is None:
        return {
            "provider_attachment_id": att.provider_attachment_id,
            "filename": safe_attachment_name(att.filename),
            "declared_mime_type": att.declared_mime_type,
            "size_bytes": max(0, int(att.size_bytes or 0)),
            "validation_status": "FAILED_FETCH",
            "rejection_reason": "Attachment bytes were unavailable from Gmail.",
        }

    try:
        res = validate_evidence_payload(
            raw_bytes=raw_bytes,
            raw_filename=att.filename,
            declared_mime_type=att.declared_mime_type,
            user_id=department_id,
            grievance_id=INBOX_SYSTEM_PLACEHOLDER_GRIEVANCE,
            allowed_mime_types=settings.evidence_allowed_mime_types,
            max_file_size_mb=settings.evidence_max_file_size_mb,
        )
    except EvidenceValidationError as exc:
        return {
            "provider_attachment_id": att.provider_attachment_id,
            "filename": safe_attachment_name(att.filename),
            "declared_mime_type": att.declared_mime_type,
            "size_bytes": max(0, len(raw_bytes)),
            "validation_status": "REJECTED",
            "rejection_reason": str(exc)[:400],
        }

    storage_key: str | None = f"email-intake/{department_id}/{res.storage_object_key}"
    storage_bucket: str | None = settings.evidence_storage_bucket
    upload_status = "VALIDATED"
    upload_err: str | None = None
    service_token = (settings.supabase_secret_key or "").strip()

    if storage_gateway is not None:
        token_to_use = service_token or "worker-storage-token"
        if isinstance(storage_gateway, SupabaseStorageGateway) and not service_token:
            upload_status = "FAILED_UPLOAD"
            storage_key = None
            storage_bucket = None
            upload_err = "Evidence storage secret token is unavailable for email worker upload."
        else:
            try:
                storage_gateway.upload_object(
                    bucket=settings.evidence_storage_bucket,
                    object_key=storage_key,
                    data=res.sanitized_bytes,
                    content_type=res.verified_mime_type,
                    citizen_token=token_to_use,
                )
            except Exception as up_exc:
                upload_status = "FAILED_UPLOAD"
                storage_key = None
                storage_bucket = None
                upload_err = f"Evidence upload failed: {type(up_exc).__name__}: {up_exc}"[:400]
    elif settings.app_env == "production":
        upload_status = "FAILED_UPLOAD"
        storage_key = None
        storage_bucket = None
        upload_err = "Evidence storage gateway is not configured."
    else:
        # Never persist a storage key when bytes were not actually uploaded.
        storage_key = None
        storage_bucket = None

    return {
        "provider_attachment_id": att.provider_attachment_id,
        "filename": res.original_filename,
        "declared_mime_type": res.declared_mime_type,
        "verified_mime_type": res.verified_mime_type,
        "size_bytes": res.file_size_bytes,
        "sha256": res.sha256,
        "exif_stripped": res.exif_stripped,
        "storage_object_key": storage_key,
        "storage_bucket": storage_bucket,
        "validation_status": upload_status,
        "rejection_reason": upload_err,
    }


def fetch_validate_and_store_gmail_attachments(
    *,
    attachments: list[GmailAttachmentMeta],
    provider_message_id: str,
    department_id: UUID,
    gmail: GmailTransport,
    access_token: str,
    storage_gateway: StorageGateway | None,
    settings: Settings,
) -> list[dict[str, Any]]:
    """Safely ingest all attachments on a Gmail message without discarding the message."""
    return [
        fetch_validate_and_store_single_attachment(
            att=att,
            provider_message_id=provider_message_id,
            department_id=department_id,
            gmail=gmail,
            access_token=access_token,
            storage_gateway=storage_gateway,
            settings=settings,
        )
        for att in attachments
    ]
