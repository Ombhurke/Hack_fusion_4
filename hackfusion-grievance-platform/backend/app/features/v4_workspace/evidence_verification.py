"""Unified human evidence verification workflow for internal proof uploads and Gmail attachments.

Invariants:
- `FINALIZED` in `app.v4_proof_evidence` means stored & sanitized — NOT verified relevant.
- `VALIDATED` in `app.department_email_intake_attachments` means format-checked — NOT verified relevant.
- Models, file metadata, and client-supplied flags NEVER self-certify `verification_status='verified'`.
- Only scoped staff (`officer`, `supervisor`, `admin`) recording an explicit rationale & provenance
  in `app.v4_evidence_verifications` can verify or reject an evidence item.
- Verifications bind to exact `(case_id, epoch, attempt_number, package_version, cycle_id, content_sha256)`
  and invalidate automatically on new package version or case reopen.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.department_ai.email_attachment_ingest import classify_attachment_evidence_kind
from app.features.v4_workspace.reply_lifecycle import (
    EvidenceAdequacyStatus,
    EvidenceFormatStatus,
    EvidenceRelevanceStatus,
    EvidenceVerificationStatus,
    resolve_case_evidence_policy,
)

logger = logging.getLogger("loksuno.v4.evidence_verification")

EvidenceSourceKind = Literal["v4_proof_evidence", "inbound_email_attachment"]
EvidenceDecisionKind = Literal["verified", "rejected"]
EvidenceRelevanceChoice = Literal["relevant", "irrelevant"]


class EnsureProofPackageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    noPhotoNote: str | None = Field(default=None, max_length=500)


class EnsureProofPackageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    packageId: str
    version: int
    caseId: str
    attemptNumber: int
    cycleId: str | None = None
    requiresPhoto: bool
    created: bool = False


class EvidenceVerificationItemView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sourceKind: EvidenceSourceKind
    sourceRefId: str
    packageId: str | None = None
    packageVersion: int | None = None
    attemptNumber: int = 1
    cycleId: str | None = None
    filename: str
    mimeType: str
    sizeBytes: int = 0
    contentSha256: str = ""
    contentSha256Prefix: str = ""
    sourceRole: str
    sourceReceiptLabel: str
    receivedAtIso: str
    uploadState: str
    flaggedReuse: bool = False
    quarantineReason: str | None = None
    formatStatus: EvidenceFormatStatus
    relevanceStatus: EvidenceRelevanceStatus
    adequacyStatus: EvidenceAdequacyStatus
    verificationStatus: EvidenceVerificationStatus
    reviewRevision: int = 0
    reviewerRole: str | None = None
    reviewedAtIso: str | None = None
    reviewRationale: str | None = None
    countsTowardClosure: bool = False
    canSignLink: bool = False
    canReview: bool = False
    reviewDisabledReason: str | None = None


class ReviewEvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sourceKind: EvidenceSourceKind
    sourceRefId: str = Field(min_length=4, max_length=128)
    decision: EvidenceDecisionKind
    relevanceStatus: EvidenceRelevanceChoice
    rationale: str = Field(min_length=5, max_length=800)
    expectedEpoch: int = Field(ge=1)
    expectedPackageVersion: int | None = Field(default=None, ge=1)
    expectedReviewRevision: int = Field(default=0, ge=0)
    expectedContentSha256: str | None = Field(default=None, max_length=128)


class ReviewEvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verificationId: str
    caseId: str
    sourceKind: EvidenceSourceKind
    sourceRefId: str
    decision: EvidenceDecisionKind
    relevanceStatus: EvidenceRelevanceChoice
    adequacyStatus: EvidenceAdequacyStatus
    reviewRevision: int
    epoch: int
    packageVersion: int | None = None
    contentSha256Prefix: str
    reviewerRole: str
    createdAtIso: str
    countsTowardClosure: bool


def _format_from_mime(
    mime_type: str,
    filename: str,
    *,
    is_valid: bool,
) -> EvidenceFormatStatus:
    if not is_valid:
        return "rejected_or_failed"
    kind = classify_attachment_evidence_kind(mime_type or "", filename or "")
    if kind == "photo":
        return "validated_photo"
    if kind == "document":
        return "validated_document"
    return "rejected_or_failed"


def _compute_adequacy_for_item(
    *,
    fmt: EvidenceFormatStatus,
    relevance: EvidenceRelevanceStatus,
    photo_required: bool,
    is_sensitive: bool,
) -> EvidenceAdequacyStatus:
    if fmt in {"none", "rejected_or_failed"}:
        return "none"
    if relevance == "irrelevant":
        return "insufficient"
    if relevance != "relevant":
        return "insufficient"
    if photo_required or is_sensitive:
        return (
            "adequate_for_rubric"
            if fmt in {"validated_photo", "validated_photo_and_document"}
            else "insufficient"
        )
    return (
        "adequate_for_rubric"
        if fmt in {"validated_photo", "validated_document", "validated_photo_and_document"}
        else "insufficient"
    )


def invalidate_case_evidence_verifications(
    conn: Any,
    *,
    case_id: str,
    reason: str,
    below_package_version: int | None = None,
    below_epoch: int | None = None,
) -> int:
    """Invalidate current verifications when a new package version is created or a case reopens."""
    if below_package_version is not None:
        res = conn.execute(
            """
            UPDATE app.v4_evidence_verifications
            SET is_current = false,
                invalidated_reason = %s,
                invalidated_at = now()
            WHERE case_id = %s::uuid
              AND is_current = true
              AND source_kind = 'v4_proof_evidence'
              AND package_version IS NOT NULL
              AND package_version < %s
            """,
            (reason[:200], case_id, below_package_version),
        )
        return int(getattr(res, "rowcount", 0) or 0)
    if below_epoch is not None:
        res = conn.execute(
            """
            UPDATE app.v4_evidence_verifications
            SET is_current = false,
                invalidated_reason = %s,
                invalidated_at = now()
            WHERE case_id = %s::uuid
              AND is_current = true
              AND epoch < %s
            """,
            (reason[:200], case_id, below_epoch),
        )
        return int(getattr(res, "rowcount", 0) or 0)
    res = conn.execute(
        """
        UPDATE app.v4_evidence_verifications
        SET is_current = false,
            invalidated_reason = %s,
            invalidated_at = now()
        WHERE case_id = %s::uuid AND is_current = true
        """,
        (reason[:200], case_id),
    )
    return int(getattr(res, "rowcount", 0) or 0)


def ensure_case_proof_package(
    conn: Any,
    *,
    case_id: str,
    tracking_ref: str,
    cur_cycle_id: str | None,
    photo_required: bool,
    no_photo_note: str | None = None,
) -> EnsureProofPackageResponse:
    """Idempotently return the current package for `(case_id, cur_cycle_id)` or create one."""
    wo_row = conn.execute(
        """
        SELECT task_id, incident_id
        FROM app.v4_work_order_tasks
        WHERE case_id = %s
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (case_id,),
    ).fetchone()
    task_id = str(wo_row[0]) if wo_row else None
    inc_id = str(wo_row[1]) if (wo_row and wo_row[1]) else None

    existing = conn.execute(
        """
        SELECT package_id, version, attempt_number, cycle_id, requires_photo
        FROM app.v4_proof_packages
        WHERE case_id = %s::uuid
          AND (%s::text IS NULL OR cycle_id IS NULL OR cycle_id = %s)
        ORDER BY version DESC, created_at DESC
        LIMIT 1
        """,
        (case_id, cur_cycle_id, cur_cycle_id),
    ).fetchone()
    if existing is not None:
        return EnsureProofPackageResponse(
            packageId=str(existing[0]),
            version=int(existing[1]),
            caseId=case_id,
            attemptNumber=int(existing[2]),
            cycleId=str(existing[3]) if existing[3] else cur_cycle_id,
            requiresPhoto=bool(existing[4]),
            created=False,
        )

    max_row = conn.execute(
        """
        SELECT COALESCE(MAX(version), 0), COALESCE(MAX(attempt_number), 0)
        FROM app.v4_proof_packages
        WHERE case_id = %s::uuid
        """,
        (case_id,),
    ).fetchone()
    next_ver = int(max_row[0] or 0) + 1
    next_att = int(max_row[1] or 0) + 1
    pkg_id = f"pkg-{tracking_ref}-v{next_ver}"

    conn.execute(
        """
        INSERT INTO app.v4_proof_packages (
            package_id, version, case_id, incident_id, task_id,
            attempt_number, cycle_id, requires_photo, no_photo_intake_note
        ) VALUES (%s, %s, %s::uuid, %s, %s, %s, %s, %s, %s)
        """,
        (
            pkg_id,
            next_ver,
            case_id,
            inc_id,
            task_id,
            next_att,
            cur_cycle_id,
            photo_required,
            sanitize_safe_summary(no_photo_note, max_len=480) if no_photo_note else None,
        ),
    )
    if next_ver > 1:
        invalidate_case_evidence_verifications(
            conn,
            case_id=case_id,
            reason=f"superseded_by_package_v{next_ver}",
            below_package_version=next_ver,
        )
    return EnsureProofPackageResponse(
        packageId=pkg_id,
        version=next_ver,
        caseId=case_id,
        attemptNumber=next_att,
        cycleId=cur_cycle_id,
        requiresPhoto=photo_required,
        created=True,
    )


def _load_current_verifications_map(
    conn: Any,
    *,
    case_id: str,
) -> dict[tuple[str, str], dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT source_kind, source_ref_id, epoch, package_version, cycle_id,
               content_sha256, format_status, relevance_status, adequacy_status,
               decision, rationale, reviewer_role, review_revision, created_at
        FROM app.v4_evidence_verifications
        WHERE case_id = %s::uuid AND is_current = true
        """,
        (case_id,),
    ).fetchall()
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        out[(str(r[0]), str(r[1]))] = {
            "epoch": int(r[2]),
            "package_version": int(r[3]) if r[3] is not None else None,
            "cycle_id": str(r[4]) if r[4] else None,
            "content_sha256": str(r[5]),
            "format_status": str(r[6]),
            "relevance_status": str(r[7]),
            "adequacy_status": str(r[8]),
            "decision": str(r[9]),
            "rationale": str(r[10]),
            "reviewer_role": str(r[11]),
            "review_revision": int(r[12]),
            "created_at": r[13],
        }
    return out


def _is_verification_valid_for_current_state(
    ver: dict[str, Any] | None,
    *,
    source_kind: str,
    cur_epoch: int,
    cur_cycle_id: str | None,
    latest_package_version: int | None,
    item_package_version: int | None,
    content_sha256: str,
    flagged_reuse: bool,
    is_valid_format: bool,
    photo_required: bool,
    is_sensitive: bool,
) -> bool:
    if ver is None or ver["decision"] != "verified":
        return False
    if flagged_reuse or not is_valid_format:
        return False
    if ver["epoch"] != cur_epoch:
        return False
    if ver["content_sha256"] != content_sha256:
        return False
    if ver["relevance_status"] != "relevant":
        return False
    if ver["adequacy_status"] != "adequate_for_rubric":
        return False
    if source_kind == "v4_proof_evidence":
        if latest_package_version is not None and item_package_version != latest_package_version:
            return False
        if ver["package_version"] is not None and ver["package_version"] != latest_package_version:
            return False
    if cur_cycle_id is not None and ver["cycle_id"] is not None and ver["cycle_id"] != cur_cycle_id:
        return False
    if photo_required or is_sensitive:
        return ver["format_status"] in {"validated_photo", "validated_photo_and_document"}
    return ver["format_status"] in {
        "validated_photo",
        "validated_document",
        "validated_photo_and_document",
    }


def load_unified_case_evidence_items(
    conn: Any,
    *,
    case_id: str,
    cur_epoch: int,
    cur_cycle_id: str | None,
    latest_package_version: int | None,
    photo_required: bool,
    is_sensitive: bool,
) -> list[EvidenceVerificationItemView]:
    """Load ALL case evidence items (v4_proof_evidence + correlated Gmail attachments)."""
    ver_map = _load_current_verifications_map(conn, case_id=case_id)
    items: list[EvidenceVerificationItemView] = []

    proof_rows = conn.execute(
        """
        SELECT evidence_id, package_id, package_version, attempt_number, cycle_id,
               source_role, original_filename, verified_mime_type, file_size_bytes,
               COALESCE(sanitized_content_sha256, original_content_sha256, ''),
               upload_state, quarantine_reason, received_at, flagged_reuse, reuse_reason
        FROM app.v4_proof_evidence
        WHERE case_id = %s::uuid
        ORDER BY package_version DESC, received_at DESC
        LIMIT 50
        """,
        (case_id,),
    ).fetchall()
    for r in proof_rows:
        ev_id = str(r[0])
        pkg_id = str(r[1])
        pkg_ver = int(r[2])
        att_no = int(r[3])
        cyc_id = str(r[4]) if r[4] else None
        src_role = str(r[5])
        fname = str(r[6])
        mime = str(r[7] or "")
        size_b = int(r[8] or 0)
        sha = str(r[9] or "")
        up_state = str(r[10])
        q_reason = str(r[11]) if r[11] else (str(r[14]) if r[14] else None)
        recv_at = r[12]
        reused = bool(r[13])
        is_valid_fmt = up_state == "FINALIZED"
        fmt = _format_from_mime(mime, fname, is_valid=is_valid_fmt)
        ver = ver_map.get(("v4_proof_evidence", ev_id))
        stale_ver = bool(
            ver is not None
            and (
                ver["epoch"] != cur_epoch
                or (latest_package_version is not None and pkg_ver != latest_package_version)
                or ver["content_sha256"] != sha
            )
        )
        rel: EvidenceRelevanceStatus = (
            ver["relevance_status"] if (ver and not stale_ver) else "unverified"
        )  # type: ignore[assignment]
        adeq: EvidenceAdequacyStatus = (
            ver["adequacy_status"]
            if (ver and not stale_ver)
            else _compute_adequacy_for_item(
                fmt=fmt,
                relevance=rel,
                photo_required=photo_required,
                is_sensitive=is_sensitive,
            )
        )  # type: ignore[assignment]
        ver_status: EvidenceVerificationStatus = (
            "rejected"
            if (up_state == "QUARANTINED" or fmt == "rejected_or_failed")
            else (
                ver["decision"]
                if (ver and not stale_ver)
                else "pending_officer_verification"
            )
        )  # type: ignore[assignment]
        counts = _is_verification_valid_for_current_state(
            ver,
            source_kind="v4_proof_evidence",
            cur_epoch=cur_epoch,
            cur_cycle_id=cur_cycle_id,
            latest_package_version=latest_package_version,
            item_package_version=pkg_ver,
            content_sha256=sha,
            flagged_reuse=reused,
            is_valid_format=is_valid_fmt,
            photo_required=photo_required,
            is_sensitive=is_sensitive,
        )
        can_review = is_valid_fmt and not reused and (
            latest_package_version is None or pkg_ver == latest_package_version
        )
        disabled_reason = (
            "Quarantined item cannot be verified."
            if up_state == "QUARANTINED"
            else (
                "Reused file flagged across cases."
                if reused
                else (
                    f"Superseded package version (v{pkg_ver} < v{latest_package_version})."
                    if (latest_package_version is not None and pkg_ver != latest_package_version)
                    else None
                )
            )
        )
        items.append(
            EvidenceVerificationItemView(
                sourceKind="v4_proof_evidence",
                sourceRefId=ev_id,
                packageId=pkg_id,
                packageVersion=pkg_ver,
                attemptNumber=att_no,
                cycleId=cyc_id,
                filename=fname,
                mimeType=mime,
                sizeBytes=size_b,
                contentSha256=sha,
                contentSha256Prefix=sha[:12],
                sourceRole=src_role,
                sourceReceiptLabel=f"{pkg_id} v{pkg_ver}",
                receivedAtIso=recv_at.isoformat(),
                uploadState=up_state,
                flaggedReuse=reused,
                quarantineReason=q_reason,
                formatStatus=fmt,
                relevanceStatus=rel,
                adequacyStatus=adeq,
                verificationStatus=ver_status,
                reviewRevision=ver["review_revision"] if ver else 0,
                reviewerRole=ver["reviewer_role"] if ver else None,
                reviewedAtIso=(ver["created_at"].isoformat() if (ver and ver["created_at"]) else None),
                reviewRationale=ver["rationale"] if ver else None,
                countsTowardClosure=counts,
                canSignLink=is_valid_fmt,
                canReview=can_review,
                reviewDisabledReason=disabled_reason,
            )
        )

    email_att_rows = conn.execute(
        """
        SELECT a.id::text, a.filename, COALESCE(a.verified_mime_type, a.declared_mime_type, ''),
               a.size_bytes, COALESCE(a.sha256, ''), a.validation_status,
               a.rejection_reason, a.created_at,
               c.id::text, COALESCE(c.sender_email, ''), c.provider_message_id,
               COALESCE(a.storage_object_key, ''), COALESCE(a.storage_bucket, '')
        FROM app.department_email_intake_attachments a
        JOIN app.department_email_intake_items i ON i.id = a.intake_item_id
        JOIN app.field_work_communications c ON c.provider_message_id = i.provider_message_id
        WHERE c.grievance_id = %s::uuid
          AND c.direction = 'inbound'
          AND c.quarantine_reason IS NULL
        ORDER BY a.created_at DESC
        LIMIT 50
        """,
        (case_id,),
    ).fetchall()
    for r in email_att_rows:
        att_id = str(r[0])
        fname = str(r[1])
        mime = str(r[2] or "")
        size_b = int(r[3] or 0)
        sha = str(r[4] or "")
        val_status = str(r[5])
        rej_reason = str(r[6]) if r[6] else None
        recv_at = r[7]
        comm_id = str(r[8])
        sender = str(r[9])
        p_msg_id = str(r[10] or "")
        obj_key = str(r[11] or "")
        is_valid_fmt = val_status == "VALIDATED"
        has_preview = is_valid_fmt and bool(obj_key)
        fmt = _format_from_mime(mime, fname, is_valid=is_valid_fmt)
        ver = ver_map.get(("inbound_email_attachment", att_id))
        stale_ver = bool(
            ver is not None and (ver["epoch"] != cur_epoch or ver["content_sha256"] != sha)
        )
        rel = (
            ver["relevance_status"] if (ver and not stale_ver) else "unverified"
        )  # type: ignore[assignment]
        adeq = (
            ver["adequacy_status"]
            if (ver and not stale_ver)
            else _compute_adequacy_for_item(
                fmt=fmt,
                relevance=rel,
                photo_required=photo_required,
                is_sensitive=is_sensitive,
            )
        )  # type: ignore[assignment]
        ver_status = (
            "rejected"
            if not is_valid_fmt
            else (
                ver["decision"]
                if (ver and not stale_ver)
                else "pending_officer_verification"
            )
        )  # type: ignore[assignment]
        counts = _is_verification_valid_for_current_state(
            ver,
            source_kind="inbound_email_attachment",
            cur_epoch=cur_epoch,
            cur_cycle_id=cur_cycle_id,
            latest_package_version=latest_package_version,
            item_package_version=None,
            content_sha256=sha,
            flagged_reuse=False,
            is_valid_format=is_valid_fmt,
            photo_required=photo_required,
            is_sensitive=is_sensitive,
        )
        items.append(
            EvidenceVerificationItemView(
                sourceKind="inbound_email_attachment",
                sourceRefId=att_id,
                packageId=None,
                packageVersion=None,
                attemptNumber=1,
                cycleId=cur_cycle_id,
                filename=fname,
                mimeType=mime,
                sizeBytes=size_b,
                contentSha256=sha,
                contentSha256Prefix=sha[:12],
                sourceRole="contractor_email",
                sourceReceiptLabel=(
                    f"Gmail reply {p_msg_id[:10]}" if p_msg_id else f"Email {sender or comm_id[:8]}"
                ),
                receivedAtIso=recv_at.isoformat(),
                uploadState=val_status,
                flaggedReuse=False,
                quarantineReason=rej_reason,
                formatStatus=fmt,
                relevanceStatus=rel,
                adequacyStatus=adeq,
                verificationStatus=ver_status,
                reviewRevision=ver["review_revision"] if ver else 0,
                reviewerRole=ver["reviewer_role"] if ver else None,
                reviewedAtIso=(ver["created_at"].isoformat() if (ver and ver["created_at"]) else None),
                reviewRationale=ver["rationale"] if ver else None,
                countsTowardClosure=counts,
                canSignLink=has_preview,
                canReview=has_preview,
                reviewDisabledReason=(
                    None
                    if has_preview
                    else (
                        "Attachment has no stored preview object; cannot verify without inspection."
                        if is_valid_fmt
                        else f"Attachment status is {val_status}; cannot be verified."
                    )
                ),
            )
        )
    return items


def count_verified_relevant_evidence(
    conn: Any,
    *,
    case_id: str,
    cur_epoch: int,
    cur_cycle_id: str | None,
    latest_package_version: int | None,
    photo_required: bool,
    is_sensitive: bool,
) -> tuple[int, int]:
    """Return `(verified_proof_evidence_count, verified_inbound_attachment_count)`.

    SINGLE AUTHORITATIVE SOURCE OF TRUTH:
    - Raw `FINALIZED` proof rows WITHOUT an explicit current `verified` review return `0`.
    - Format-`VALIDATED` Gmail attachments WITHOUT an explicit current `verified` review return `0`.
    - Irrelevant valid PDFs/photos, reused files, stale epochs/versions, and doc-only on
      physical/sensitive categories ALL return `0`.
    """
    items = load_unified_case_evidence_items(
        conn,
        case_id=case_id,
        cur_epoch=cur_epoch,
        cur_cycle_id=cur_cycle_id,
        latest_package_version=latest_package_version,
        photo_required=photo_required,
        is_sensitive=is_sensitive,
    )
    proof_ok = sum(
        1 for i in items if i.sourceKind == "v4_proof_evidence" and i.countsTowardClosure
    )
    inbound_ok = sum(
        1 for i in items if i.sourceKind == "inbound_email_attachment" and i.countsTowardClosure
    )
    return proof_ok, inbound_ok


def review_case_evidence_item(
    conn: Any,
    *,
    case_id: str,
    actor_user_id: uuid.UUID,
    actor_role: Literal["officer", "supervisor", "admin"],
    cur_epoch: int,
    cur_cycle_id: str | None,
    latest_package_version: int | None,
    case_version: int,
    department_code: str,
    category_id: str | None,
    subcategory: str | None,
    case_title: str,
    policy_note: str | None,
    is_sensitive: bool,
    req: ReviewEvidenceRequest,
) -> ReviewEvidenceResponse:
    """Persist an authenticated, revision-fenced human evidence review decision."""
    if req.expectedEpoch != cur_epoch:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stale epoch: expected e{req.expectedEpoch}, current is e{cur_epoch}. Refresh and retry.",
        )

    pol = resolve_case_evidence_policy(
        department_code=department_code,
        category_id=category_id,
        subcategory=subcategory,
        case_title=case_title,
        policy_note=policy_note,
    )
    safe_rationale = sanitize_safe_summary(req.rationale, max_len=780)
    if len(safe_rationale) < 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Review rationale must be at least 5 characters.",
        )

    pkg_id: str | None = None
    pkg_ver: int | None = None
    att_no = 1
    src_receipt: str | None = None
    sha = ""
    fmt: EvidenceFormatStatus = "rejected_or_failed"

    if req.sourceKind == "v4_proof_evidence":
        row = conn.execute(
            """
            SELECT case_id::text, package_id, package_version, attempt_number,
                   original_filename, verified_mime_type,
                   COALESCE(sanitized_content_sha256, original_content_sha256, ''),
                   upload_state, flagged_reuse
            FROM app.v4_proof_evidence
            WHERE evidence_id = %s
            FOR UPDATE
            """,
            (req.sourceRefId,),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Proof evidence item not found.",
            )
        if str(row[0]) != case_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Proof evidence item does not belong to this case.",
            )
        pkg_id = str(row[1])
        pkg_ver = int(row[2])
        att_no = int(row[3])
        fname = str(row[4])
        mime = str(row[5] or "")
        sha = str(row[6] or "")
        up_state = str(row[7])
        reused = bool(row[8])
        src_receipt = f"{pkg_id}:v{pkg_ver}"
        if req.expectedPackageVersion is not None and req.expectedPackageVersion != pkg_ver:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Stale package version: expected v{req.expectedPackageVersion}, item is v{pkg_ver}.",
            )
        if latest_package_version is not None and pkg_ver != latest_package_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot review superseded package version v{pkg_ver} (current is v{latest_package_version}).",
            )
        fmt = _format_from_mime(mime, fname, is_valid=(up_state == "FINALIZED"))
        if req.decision == "verified" and (up_state != "FINALIZED" or reused or fmt == "rejected_or_failed"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Quarantined, reused, or invalid-format files cannot be marked verified."
                ),
            )
    else:
        row = conn.execute(
            """
            SELECT c.grievance_id::text, c.id::text, c.provider_message_id,
                   a.filename, COALESCE(a.verified_mime_type, a.declared_mime_type, ''),
                   COALESCE(a.sha256, ''), a.validation_status,
                   COALESCE(a.storage_object_key, '')
            FROM app.department_email_intake_attachments a
            JOIN app.department_email_intake_items i ON i.id = a.intake_item_id
            JOIN app.field_work_communications c ON c.provider_message_id = i.provider_message_id
            WHERE a.id::text = %s
              AND c.direction = 'inbound'
              AND c.quarantine_reason IS NULL
            LIMIT 1
            """,
            (req.sourceRefId,),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Correlated inbound email attachment not found.",
            )
        if str(row[0]) != case_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Inbound attachment does not belong to this case.",
            )
        comm_id = str(row[1])
        src_receipt = str(row[2] or comm_id)
        fname = str(row[3])
        mime = str(row[4] or "")
        sha = str(row[5] or "")
        val_status = str(row[6])
        obj_key = str(row[7] or "")
        fmt = _format_from_mime(mime, fname, is_valid=(val_status == "VALIDATED"))
        if req.decision == "verified" and (val_status != "VALIDATED" or fmt == "rejected_or_failed"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Attachment with status '{val_status}' cannot be marked verified.",
            )
        if req.decision == "verified" and not obj_key:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Attachment has no stored preview object; cannot verify without inspection.",
            )

    if req.expectedContentSha256 and req.expectedContentSha256 != sha:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence content hash mismatch. Refresh before reviewing.",
        )

    if req.decision == "verified" and req.relevanceStatus != "relevant":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only relevant evidence may be marked verified. Mark irrelevant files as rejected.",
        )

    adeq = _compute_adequacy_for_item(
        fmt=fmt,
        relevance=req.relevanceStatus,
        photo_required=bool(pol.photo_required),
        is_sensitive=is_sensitive,
    )

    # Concurrency fence on current review revision
    cur_rev_row = conn.execute(
        """
        SELECT verification_id, review_revision
        FROM app.v4_evidence_verifications
        WHERE case_id = %s::uuid
          AND source_kind = %s
          AND source_ref_id = %s
          AND is_current = true
        FOR UPDATE
        """,
        (case_id, req.sourceKind, req.sourceRefId),
    ).fetchone()
    current_rev = int(cur_rev_row[1]) if cur_rev_row else 0
    if req.expectedReviewRevision != current_rev:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Review conflict: expected revision {req.expectedReviewRevision}, "
                f"current is {current_rev}. Refresh and review again."
            ),
        )
    next_rev = current_rev + 1
    if cur_rev_row is not None:
        conn.execute(
            """
            UPDATE app.v4_evidence_verifications
            SET is_current = false,
                invalidated_reason = 'superseded_by_new_review',
                invalidated_at = now()
            WHERE verification_id = %s
            """,
            (str(cur_rev_row[0]),),
        )

    ver_id = f"evv-{uuid.uuid4().hex[:16]}"
    now = datetime.now(UTC)
    conn.execute(
        """
        INSERT INTO app.v4_evidence_verifications (
            verification_id, case_id, epoch, attempt_number,
            package_id, package_version, cycle_id,
            source_kind, source_ref_id, source_receipt_id, content_sha256,
            rubric_version, format_status, relevance_status, adequacy_status,
            decision, rationale, reviewer_user_id, reviewer_role,
            expected_case_version, review_revision, is_current, created_at
        ) VALUES (
            %s, %s::uuid, %s, %s,
            %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, true, %s
        )
        """,
        (
            ver_id,
            case_id,
            cur_epoch,
            att_no,
            pkg_id,
            pkg_ver,
            cur_cycle_id,
            req.sourceKind,
            req.sourceRefId,
            src_receipt,
            sha,
            pol.rubric_version,
            fmt,
            req.relevanceStatus,
            adeq,
            req.decision,
            safe_rationale,
            actor_user_id,
            actor_role,
            case_version,
            next_rev,
            now,
        ),
    )

    # Record audit entry on work order if present
    wo_row = conn.execute(
        "SELECT id::text FROM app.v4_work_order_tasks WHERE case_id = %s ORDER BY updated_at DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if wo_row is not None:
        conn.execute(
            """
            INSERT INTO app.v4_work_order_events (
                work_order_task_pk, event_kind, actor_id, note, event_payload
            ) VALUES (%s::uuid, %s, %s, %s, %s::jsonb)
            """,
            (
                str(wo_row[0]),
                f"evidence.{req.decision}",
                str(actor_user_id),
                safe_rationale,
                json.dumps(
                    {
                        "verification_id": ver_id,
                        "source_kind": req.sourceKind,
                        "source_ref_id": req.sourceRefId,
                        "relevance_status": req.relevanceStatus,
                        "adequacy_status": adeq,
                        "rubric_version": pol.rubric_version,
                        "review_revision": next_rev,
                    }
                ),
            ),
        )

    counts = (
        req.decision == "verified"
        and req.relevanceStatus == "relevant"
        and adeq == "adequate_for_rubric"
    )
    return ReviewEvidenceResponse(
        verificationId=ver_id,
        caseId=case_id,
        sourceKind=req.sourceKind,
        sourceRefId=req.sourceRefId,
        decision=req.decision,
        relevanceStatus=req.relevanceStatus,
        adequacyStatus=adeq,
        reviewRevision=next_rev,
        epoch=cur_epoch,
        packageVersion=pkg_ver,
        contentSha256Prefix=sha[:12],
        reviewerRole=actor_role,
        createdAtIso=now.isoformat(),
        countsTowardClosure=counts,
    )
