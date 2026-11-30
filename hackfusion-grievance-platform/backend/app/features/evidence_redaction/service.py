"""Service logic for P5 Evidence Redaction Workflow and Audit."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from PIL import Image, ImageDraw, ImageFilter, ImageOps, UnidentifiedImageError
from psycopg import Connection

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.evidence_redaction.schemas import (
    AttachmentRedactionHistoryResponse,
    BoundingBox,
    EvidenceRedactionRequest,
    EvidenceRedactionResponse,
    RedactionEventRecord,
)


def apply_redaction_to_image(
    raw_bytes: bytes,
    boxes: list[BoundingBox],
    style: str,
) -> tuple[bytes, str, int]:
    """Apply visual masking or blur over specified regions and return clean bytes."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            probe.verify()

        with Image.open(io.BytesIO(raw_bytes)) as src:
            oriented = ImageOps.exif_transpose(src)
            mode = "RGBA" if "A" in oriented.getbands() else "RGB"
            img = oriented.convert(mode)
            draw = ImageDraw.Draw(img)
            img_w, img_h = img.size

            boxes_applied = 0
            for b in boxes:
                x0 = max(0, min(b.x, img_w - 1))
                y0 = max(0, min(b.y, img_h - 1))
                x1 = max(0, min(b.x + b.width, img_w))
                y1 = max(0, min(b.y + b.height, img_h))

                if x1 <= x0 or y1 <= y0:
                    continue

                if style == "SOLID_BLACK":
                    fill_color = (0, 0, 0, 255) if mode == "RGBA" else (0, 0, 0)
                    draw.rectangle([x0, y0, x1, y1], fill=fill_color)
                elif style == "BLUR":
                    region = img.crop((x0, y0, x1, y1))
                    blurred = region.filter(ImageFilter.GaussianBlur(radius=16))
                    img.paste(blurred, (x0, y0))
                else:  # PIXELATE
                    region = img.crop((x0, y0, x1, y1))
                    rw, rh = x1 - x0, y1 - y0
                    small = region.resize(
                        (max(1, rw // 10), max(1, rh // 10)),
                        resample=Image.Resampling.NEAREST,
                    )
                    pixelated = small.resize((rw, rh), resample=Image.Resampling.NEAREST)
                    img.paste(pixelated, (x0, y0))

                boxes_applied += 1

            # Build a fresh, clean metadata-free container
            clean = Image.new(mode, img.size)
            clean.putdata(list(img.get_flattened_data()))

            buf = io.BytesIO()
            clean.save(buf, format="WEBP", quality=90, method=4)
            redacted_bytes = buf.getvalue()
            sha = hashlib.sha256(redacted_bytes).hexdigest()

            return redacted_bytes, sha, boxes_applied

    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Malformed image binary could not be processed: {exc}",
        ) from exc


def persist_redaction_event(
    conn: Connection[Any],
    redaction_id: uuid.UUID,
    attachment_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str,
    style: str,
    boxes: list[BoundingBox],
    sha256: str,
) -> str:
    """Save redaction event to app.evidence_redaction_events if table exists."""
    with conn.cursor() as cur:
        try:
            cur.execute("SAVEPOINT p5_redact_sp;")
            boxes_data = [b.model_dump() for b in boxes]
            obj_key = f"redacted/{attachment_id}/{redaction_id}.webp"
            cur.execute(
                """
                INSERT INTO app.evidence_redaction_events (
                    id, attachment_id, redacted_by_user_id, reason,
                    redaction_style, bounding_boxes, redacted_storage_object_key,
                    redacted_sha256
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    redaction_id,
                    attachment_id,
                    user_id,
                    reason,
                    style,
                    json.dumps(boxes_data),
                    obj_key,
                    sha256,
                ),
            )
            cur.execute("RELEASE SAVEPOINT p5_redact_sp;")
            return "persisted"
        except Exception:
            cur.execute("ROLLBACK TO SAVEPOINT p5_redact_sp;")
            return "migration_pending"


def process_redaction(
    user_id: uuid.UUID,
    payload: EvidenceRedactionRequest,
    settings: Settings,
) -> EvidenceRedactionResponse:
    """Execute visual redaction and persist audit record."""
    try:
        raw_bytes = base64.b64decode(payload.image_base64)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid base64 payload.",
        ) from exc

    redacted_bytes, sha256, applied = apply_redaction_to_image(
        raw_bytes, payload.bounding_boxes, payload.redaction_style
    )

    redaction_id = uuid.uuid4()
    with open_rls_transaction(user_id, settings=settings) as conn:
        storage_mode = persist_redaction_event(
            conn=conn,
            redaction_id=redaction_id,
            attachment_id=payload.attachment_id,
            user_id=user_id,
            reason=payload.reason,
            style=payload.redaction_style,
            boxes=payload.bounding_boxes,
            sha256=sha256,
        )

    return EvidenceRedactionResponse(
        redaction_id=redaction_id,
        attachment_id=payload.attachment_id,
        redacted_image_base64=base64.b64encode(redacted_bytes).decode("ascii"),
        boxes_applied=applied,
        redacted_sha256=sha256,
        storage_mode=storage_mode,  # type: ignore[arg-type]
    )


def get_attachment_redactions(
    user_id: uuid.UUID,
    attachment_id: uuid.UUID,
    settings: Settings,
) -> AttachmentRedactionHistoryResponse:
    """Fetch redaction history for an attachment with fallback."""
    with open_rls_transaction(user_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT p5_query_sp;")
                cur.execute(
                    """
                    SELECT id, attachment_id, redacted_by_user_id, reason,
                           redaction_style, jsonb_array_length(bounding_boxes),
                           created_at
                    FROM app.evidence_redaction_events
                    WHERE attachment_id = %s
                    ORDER BY created_at DESC
                    """,
                    (attachment_id,),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT p5_query_sp;")
                events = [
                    RedactionEventRecord(
                        id=r[0],
                        attachment_id=r[1],
                        redacted_by_user_id=r[2],
                        reason=r[3],
                        redaction_style=r[4],
                        boxes_count=r[5] or 0,
                        created_at=r[6] or datetime.now(UTC),
                    )
                    for r in rows
                ]
                return AttachmentRedactionHistoryResponse(
                    attachment_id=attachment_id,
                    events=events,
                    storage_mode="persisted",
                )
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT p5_query_sp;")
                return AttachmentRedactionHistoryResponse(
                    attachment_id=attachment_id,
                    events=[],
                    storage_mode="migration_pending",
                )
