"""Trusted server-side evidence file validation and EXIF stripping for LokSuno C1.

Reuses and adapts binary signature inspection & EXIF stripping from FixMyStreet
(`FixMyStreet::PhotoStorage::detect_type`, `FixMyStreet::ImageMagick::auto_orient/strip`),
static extension allowlists & traversal guards from `agent-flow/app/src/static.ts`, and
document attachment metadata patterns from Sahana Eden (`eden/modules/s3db/doc.py`).
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from PIL import Image, ImageOps, UnidentifiedImageError

_MIME_TO_CANONICAL_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
}

_EXT_TO_MIME: dict[str, str] = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
}

_PILLOW_FORMAT_TO_MIME: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_DISPLAY_CHARS_RE = re.compile(r"[^A-Za-z0-9._ -]+")


class EvidenceValidationError(ValueError):
    """Raised when uploaded evidence fails security, signature, size, or filename checks."""


@dataclass(frozen=True)
class ValidatedEvidencePayload:
    """Validated, EXIF-stripped evidence payload ready for private Storage upload."""

    sanitized_bytes: bytes
    original_filename: str
    declared_mime_type: str
    verified_mime_type: str
    canonical_extension: str
    storage_object_key: str
    file_size_bytes: int
    sha256: str
    exif_stripped: bool


def sanitize_display_filename(raw_filename: str | None) -> tuple[str, str]:
    """Validate uploaded filename against path traversal and return safe display name + ext."""
    if not raw_filename or not raw_filename.strip():
        raise EvidenceValidationError("Uploaded file must include a valid filename.")

    trimmed = raw_filename.strip()
    if _CONTROL_CHARS_RE.search(trimmed):
        raise EvidenceValidationError("Filename contains invalid control characters.")

    if "/" in trimmed or "\\" in trimmed or ".." in trimmed:
        raise EvidenceValidationError("Filename contains invalid path characters.")

    if trimmed.startswith("."):
        raise EvidenceValidationError("Hidden filenames are not permitted.")

    # Extra guard across both POSIX and Windows parsers
    posix_name = PurePosixPath(trimmed).name
    win_name = PureWindowsPath(trimmed).name
    if posix_name != trimmed or win_name != trimmed:
        raise EvidenceValidationError("Filename contains invalid path separators.")

    if "." not in trimmed:
        raise EvidenceValidationError("Filename must include a supported extension.")

    stem, ext_raw = trimmed.rsplit(".", 1)
    ext = ext_raw.lower().strip()
    if ext not in _EXT_TO_MIME:
        raise EvidenceValidationError(
            "Unsupported file extension. Allowed formats: JPEG, PNG, WebP, and PDF."
        )

    safe_stem = _SAFE_DISPLAY_CHARS_RE.sub("_", stem).strip(" ._") or "evidence"
    safe_display = f"{safe_stem[:140]}.{ext}"
    return safe_display, ext


def detect_mime_by_signature(raw_bytes: bytes) -> str:
    """Inspect leading binary magic bytes to determine real container type."""
    if len(raw_bytes) < 8:
        raise EvidenceValidationError("Uploaded file is empty or truncated.")

    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"

    head_probe = raw_bytes[:1024].lstrip(b"\xef\xbb\xbf\x00\t\n\r ")
    if head_probe.startswith(b"%PDF-1.") or head_probe.startswith(b"%PDF-2."):
        return "application/pdf"

    raise EvidenceValidationError(
        "Unrecognized or unsupported file content signature. Allowed types: JPEG, PNG, WebP, PDF."
    )


def strip_image_metadata_and_validate(raw_bytes: bytes, verified_mime: str) -> bytes:
    """Decode image with Pillow, apply EXIF orientation, and strip EXIF/GPS/XMP metadata."""
    target_format = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}[verified_mime]
    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            if probe.format != target_format:
                raise EvidenceValidationError(
                    "Image header does not match decoded pixel container."
                )
            probe.verify()

        with Image.open(io.BytesIO(raw_bytes)) as src:
            oriented = ImageOps.exif_transpose(src)
            if target_format == "JPEG" and oriented.mode not in {"RGB", "L"}:
                oriented = oriented.convert("RGB")
            elif target_format in {"PNG", "WEBP"} and oriented.mode not in {
                "RGB",
                "RGBA",
                "L",
                "LA",
            }:
                oriented = oriented.convert("RGBA" if "A" in oriented.getbands() else "RGB")

            # Construct a fresh pixel-only image so EXIF, GPS, XMP, and text chunks are dropped.
            clean_image = Image.new(oriented.mode, oriented.size)
            clean_image.putdata(list(oriented.get_flattened_data()))

            out = io.BytesIO()
            if target_format == "JPEG":
                clean_image.save(out, format="JPEG", quality=90, optimize=True)
            elif target_format == "PNG":
                clean_image.save(out, format="PNG", optimize=True)
            else:
                clean_image.save(out, format="WEBP", quality=90, method=4)
            sanitized = out.getvalue()

        with Image.open(io.BytesIO(sanitized)) as check_clean:
            if len(check_clean.getexif()) != 0:
                raise EvidenceValidationError("Failed to strip image EXIF metadata safely.")
        return sanitized
    except EvidenceValidationError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise EvidenceValidationError("Uploaded image file is corrupted or unreadable.") from exc


def validate_pdf_structure(raw_bytes: bytes) -> None:
    """Validate basic PDF header and EOF structure without falsifying antivirus scanning."""
    head = raw_bytes[:1024].lstrip(b"\xef\xbb\xbf\x00\t\n\r ")
    if not (head.startswith(b"%PDF-1.") or head.startswith(b"%PDF-2.")):
        raise EvidenceValidationError("Invalid PDF file header.")
    if b"%%EOF" not in raw_bytes[-4096:] and b"%%EOF" not in raw_bytes:
        raise EvidenceValidationError("Uploaded PDF document appears truncated or malformed.")


def validate_evidence_payload(
    *,
    raw_bytes: bytes,
    raw_filename: str | None,
    declared_mime_type: str | None,
    user_id: uuid.UUID,
    grievance_id: uuid.UUID,
    allowed_mime_types: list[str],
    max_file_size_mb: int,
) -> ValidatedEvidencePayload:
    """Perform full server-side content, signature, EXIF strip, size, and path validation."""
    max_bytes = max_file_size_mb * 1024 * 1024
    if not raw_bytes:
        raise EvidenceValidationError("Uploaded file is empty.")
    if len(raw_bytes) > max_bytes:
        raise EvidenceValidationError(
            f"File exceeds the maximum allowed size of {max_file_size_mb} MB."
        )

    safe_display_filename, ext = sanitize_display_filename(raw_filename)
    expected_ext_mime = _EXT_TO_MIME[ext]

    declared_clean = (declared_mime_type or expected_ext_mime).split(";", 1)[0].strip().lower()
    if declared_clean == "image/jpg":
        declared_clean = "image/jpeg"

    normalized_allowed = {m.strip().lower() for m in allowed_mime_types}
    if expected_ext_mime not in normalized_allowed:
        raise EvidenceValidationError("File type is not allowed for citizen evidence.")

    if declared_clean and declared_clean not in {"", "application/octet-stream"}:
        if declared_clean != expected_ext_mime:
            raise EvidenceValidationError(
                "Declared Content-Type does not match the uploaded file extension."
            )

    verified_mime = detect_mime_by_signature(raw_bytes)
    if verified_mime not in normalized_allowed:
        raise EvidenceValidationError("Detected file format is not permitted.")

    if verified_mime != expected_ext_mime:
        raise EvidenceValidationError(
            "File content signature does not match the filename extension."
        )

    if verified_mime.startswith("image/"):
        sanitized_bytes = strip_image_metadata_and_validate(raw_bytes, verified_mime)
        exif_stripped = True
    else:
        validate_pdf_structure(raw_bytes)
        sanitized_bytes = raw_bytes
        exif_stripped = False

    if len(sanitized_bytes) > max_bytes or len(sanitized_bytes) == 0:
        raise EvidenceValidationError(
            f"Sanitized file exceeds the maximum allowed size of {max_file_size_mb} MB."
        )

    canonical_ext = _MIME_TO_CANONICAL_EXT[verified_mime]
    sha256_hex = hashlib.sha256(sanitized_bytes).hexdigest()
    object_key = f"{user_id}/{grievance_id}/{uuid.uuid4()}.{canonical_ext}"

    return ValidatedEvidencePayload(
        sanitized_bytes=sanitized_bytes,
        original_filename=safe_display_filename,
        declared_mime_type=declared_clean or expected_ext_mime,
        verified_mime_type=verified_mime,
        canonical_extension=canonical_ext,
        storage_object_key=object_key,
        file_size_bytes=len(sanitized_bytes),
        sha256=sha256_hex,
        exif_stripped=exif_stripped,
    )
