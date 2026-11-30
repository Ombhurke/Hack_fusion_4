"""Service layer for C2 Evidence Validation, EXIF Stripping, and Safe Derivatives."""

from __future__ import annotations

import base64
import hashlib
import io
import re
import uuid
from typing import Any

from fastapi import HTTPException, status
from PIL import Image, ImageOps, UnidentifiedImageError
from psycopg import Connection

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.evidence_derivatives.schemas import (
    AttachmentDerivativesResponse,
    DerivativeSpec,
    EvidenceValidationResponse,
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "pdf"}
_EXT_TO_MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
}
_MIME_TO_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
}

MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB limit


def sanitize_filename(filename: str) -> tuple[str, str]:
    """Validate filename against path traversal and return sanitized name + extension."""
    if not filename or not filename.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Filename must not be empty.",
        )
    trimmed = filename.strip()
    if _CONTROL_CHARS_RE.search(trimmed):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Filename contains forbidden control characters.",
        )
    if "/" in trimmed or "\\" in trimmed or ".." in trimmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Filename contains invalid path characters.",
        )
    if "." not in trimmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Filename must include an extension.",
        )
    ext = trimmed.rsplit(".", 1)[-1].lower()
    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension '{ext}'. Allowed: JPEG, PNG, WebP, PDF.",
        )
    safe_name = re.sub(r"[^A-Za-z0-9._ -]", "_", trimmed)
    return safe_name, ext


def detect_mime(raw_bytes: bytes) -> str:
    """Inspect binary magic numbers to determine true container type."""
    if len(raw_bytes) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty or truncated.",
        )
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    head = raw_bytes[:1024].lstrip(b"\xef\xbb\xbf\x00\t\n\r ")
    if head.startswith(b"%PDF-1.") or head.startswith(b"%PDF-2."):
        return "application/pdf"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unrecognized file header. Only JPEG, PNG, WebP, and PDF are allowed.",
    )


def _render_image_to_bytes(img: Image.Image, format_name: str = "WEBP", quality: int = 85) -> bytes:
    buf = io.BytesIO()
    if format_name.upper() == "WEBP":
        img.save(buf, format="WEBP", quality=quality, method=4)
    elif format_name.upper() == "JPEG":
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=quality, optimize=True)
    else:
        img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def process_and_derive_image(
    raw_bytes: bytes,
    verified_mime: str,
) -> tuple[list[int], bool, bool, list[DerivativeSpec]]:
    """Decode, auto-orient, strip EXIF metadata, and produce safe derivatives."""
    if verified_mime == "application/pdf":
        sha = hashlib.sha256(raw_bytes).hexdigest()
        spec = DerivativeSpec(
            derivative_type="CLEAN_FULL",
            mime_type="application/pdf",
            width=1,
            height=1,
            file_size_bytes=len(raw_bytes),
            sha256=sha,
            content_base64=base64.b64encode(raw_bytes).decode("ascii"),
        )
        return [1, 1], False, False, [spec]

    try:
        with Image.open(io.BytesIO(raw_bytes)) as src:
            src.verify()

        with Image.open(io.BytesIO(raw_bytes)) as src:
            has_exif = bool(src.getexif())
            # Auto-orient based on EXIF tag 274 before stripping
            oriented = ImageOps.exif_transpose(src)
            orig_w, orig_h = oriented.size

            # Normalize color mode
            if oriented.mode not in ("RGB", "RGBA"):
                oriented = oriented.convert("RGBA" if "A" in oriented.getbands() else "RGB")

            # Clean full: metadata-free duplicate
            clean_full_img = Image.new(oriented.mode, oriented.size)
            clean_full_img.putdata(list(oriented.get_flattened_data()))
            clean_full_bytes = _render_image_to_bytes(clean_full_img, "WEBP", quality=90)
            clean_full_sha = hashlib.sha256(clean_full_bytes).hexdigest()

            # Thumbnail: max 200x200
            thumb_img = clean_full_img.copy()
            thumb_img.thumbnail((200, 200), Image.Resampling.LANCZOS)
            thumb_bytes = _render_image_to_bytes(thumb_img, "WEBP", quality=80)
            thumb_sha = hashlib.sha256(thumb_bytes).hexdigest()

            # Preview: max 800x800
            preview_img = clean_full_img.copy()
            preview_img.thumbnail((800, 800), Image.Resampling.LANCZOS)
            preview_bytes = _render_image_to_bytes(preview_img, "WEBP", quality=85)
            preview_sha = hashlib.sha256(preview_bytes).hexdigest()

    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Malformed or corrupt image binary: {exc}",
        ) from exc

    derivatives = [
        DerivativeSpec(
            derivative_type="THUMBNAIL",
            mime_type="image/webp",
            width=thumb_img.width,
            height=thumb_img.height,
            file_size_bytes=len(thumb_bytes),
            sha256=thumb_sha,
            content_base64=base64.b64encode(thumb_bytes).decode("ascii"),
        ),
        DerivativeSpec(
            derivative_type="PREVIEW",
            mime_type="image/webp",
            width=preview_img.width,
            height=preview_img.height,
            file_size_bytes=len(preview_bytes),
            sha256=preview_sha,
            content_base64=base64.b64encode(preview_bytes).decode("ascii"),
        ),
        DerivativeSpec(
            derivative_type="CLEAN_FULL",
            mime_type="image/webp",
            width=clean_full_img.width,
            height=clean_full_img.height,
            file_size_bytes=len(clean_full_bytes),
            sha256=clean_full_sha,
            content_base64=base64.b64encode(clean_full_bytes).decode("ascii"),
        ),
    ]

    return [orig_w, orig_h], True, has_exif, derivatives


def persist_derivatives_if_possible(
    conn: Connection[Any],
    attachment_id: uuid.UUID,
    derivatives: list[DerivativeSpec],
) -> str:
    """Save derivatives to app.grievance_attachment_derivatives if table exists."""
    with conn.cursor() as cur:
        try:
            cur.execute("SAVEPOINT c2_derivatives_sp;")
            for d in derivatives:
                obj_key = d.storage_object_key or f"derivatives/{attachment_id}/{uuid.uuid4()}.webp"
                cur.execute(
                    """
                    INSERT INTO app.grievance_attachment_derivatives (
                        attachment_id, derivative_type, storage_bucket,
                        storage_object_key, mime_type, width, height,
                        file_size_bytes, sha256, exif_stripped, orientation_corrected
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        attachment_id,
                        d.derivative_type,
                        "evidence_derivatives",
                        obj_key,
                        d.mime_type,
                        d.width,
                        d.height,
                        d.file_size_bytes,
                        d.sha256,
                        True,
                        True,
                    ),
                )
            cur.execute("RELEASE SAVEPOINT c2_derivatives_sp;")
            return "persisted"
        except Exception:
            cur.execute("ROLLBACK TO SAVEPOINT c2_derivatives_sp;")
            return "migration_pending"


def validate_and_generate_derivatives(
    user_id: uuid.UUID,
    filename: str,
    declared_mime: str | None,
    content_base64: str,
    attachment_id: uuid.UUID | None,
    settings: Settings,
) -> EvidenceValidationResponse:
    """Validate uploaded file bytes, sanitize metadata, auto-orient and build derivatives."""
    _, ext = sanitize_filename(filename)
    try:
        raw_bytes = base64.b64decode(content_base64)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid base64 payload.",
        ) from exc

    if len(raw_bytes) > MAX_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File exceeds maximum size of {MAX_FILE_BYTES // (1024 * 1024)}MB.",
        )

    verified_mime = detect_mime(raw_bytes)
    dims, exif_stripped, orientation_corrected, derivatives = process_and_derive_image(
        raw_bytes, verified_mime
    )

    storage_mode: Any = "in_memory"
    if attachment_id is not None:
        with open_rls_transaction(user_id, settings=settings) as conn:
            storage_mode = persist_derivatives_if_possible(conn, attachment_id, derivatives)

    return EvidenceValidationResponse(
        is_valid=True,
        verified_mime_type=verified_mime,
        canonical_extension=_MIME_TO_EXT.get(verified_mime, ext),
        original_size_bytes=len(raw_bytes),
        original_dimensions=dims,
        exif_stripped=exif_stripped,
        orientation_corrected=orientation_corrected,
        derivatives=derivatives,
        storage_mode=storage_mode,
    )


def list_attachment_derivatives(
    user_id: uuid.UUID,
    attachment_id: uuid.UUID,
    settings: Settings,
) -> AttachmentDerivativesResponse:
    """Fetch derivatives for an attachment with savepoint-isolated fallback."""
    with open_rls_transaction(user_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT c2_query_sp;")
                cur.execute(
                    """
                    SELECT derivative_type, mime_type, width, height,
                           file_size_bytes, sha256, storage_object_key
                    FROM app.grievance_attachment_derivatives
                    WHERE attachment_id = %s
                    ORDER BY width ASC
                    """,
                    (attachment_id,),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT c2_query_sp;")
                derivatives = [
                    DerivativeSpec(
                        derivative_type=r[0],
                        mime_type=r[1],
                        width=r[2],
                        height=r[3],
                        file_size_bytes=r[4],
                        sha256=r[5],
                        storage_object_key=r[6],
                    )
                    for r in rows
                ]
                return AttachmentDerivativesResponse(
                    attachment_id=attachment_id,
                    derivatives=derivatives,
                    storage_mode="persisted",
                )
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT c2_query_sp;")
                return AttachmentDerivativesResponse(
                    attachment_id=attachment_id,
                    derivatives=[],
                    storage_mode="migration_pending",
                )
