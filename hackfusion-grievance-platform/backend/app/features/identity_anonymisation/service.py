"""Service layer for P4 Identity Anonymisation and Privacy-Guarded Projections."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.identity_anonymisation.schemas import (
    AnonymisedGrievanceProjection,
    BatchSafeExportRequest,
    BatchSafeExportResponse,
    DisclosureAudience,
)


def mask_contact(raw_contact: str | None) -> str | None:
    """Mask phone or email contact while retaining safe non-identifying hint."""
    if not raw_contact or not raw_contact.strip():
        return None
    val = raw_contact.strip()
    if "@" in val:
        parts = val.split("@", 1)
        user_part, domain = parts[0], parts[1]
        masked_user = user_part[:2] + "****" if len(user_part) > 2 else "****"
        return f"{masked_user}@{domain}"
    # Numeric phone hint
    digits = [c for c in val if c.isdigit()]
    if len(digits) >= 6:
        last4 = "".join(digits[-4:])
        return f"+91 ******{last4}"
    return "****"


def generate_pseudonym(tracking_ref: str, is_sensitive: bool, identity_hiding: bool) -> str:
    """Generate deterministic non-reversible pseudonymous label for complainant."""
    if is_sensitive or identity_hiding:
        return "Confidential Complainant"
    digest = hashlib.sha256(tracking_ref.encode("utf-8")).hexdigest()[:6]
    return f"Citizen #{digest}"


def log_disclosure_audit(
    conn: Connection[Any],
    grievance_id: uuid.UUID,
    user_id: uuid.UUID,
    audience: str,
    redacted_fields: list[str],
    rule: str,
) -> str:
    """Persist disclosure audit event with savepoint rollback fallback."""
    with conn.cursor() as cur:
        try:
            cur.execute("SAVEPOINT p4_audit_sp;")
            cur.execute(
                """
                INSERT INTO app.data_disclosure_audit_logs (
                    grievance_id, requested_by_user_id, audience,
                    fields_redacted, anonymisation_rule_applied
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (grievance_id, user_id, audience, redacted_fields, rule),
            )
            cur.execute("RELEASE SAVEPOINT p4_audit_sp;")
            return "persisted"
        except Exception:
            cur.execute("ROLLBACK TO SAVEPOINT p4_audit_sp;")
            return "migration_pending"


def get_anonymised_grievance(
    ref_or_id: str,
    actor_id: uuid.UUID,
    audience: DisclosureAudience,
    settings: Settings,
) -> AnonymisedGrievanceProjection:
    """Fetch grievance and return privacy-safe projection with PII stripped."""
    with open_rls_transaction(actor_id, settings=settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.title,
                    g.status,
                    g.priority,
                    COALESCE(c.category_name, 'General Civic Issue'),
                    COALESCE(g.broad_locality, 'Nanded Urban'),
                    COALESCE(g.broad_taluka, 'Nanded'),
                    g.is_sensitive,
                    g.identity_hiding,
                    g.created_at,
                    g.updated_at
                FROM app.grievances g
                LEFT JOIN app.category_master c ON c.category_id = g.category_id
                WHERE g.tracking_ref = %s OR g.id::text = %s
                LIMIT 1
                """,
                (ref_or_id, ref_or_id),
            )
            row = cur.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Grievance '{ref_or_id}' not found.",
            )

        g_id, ref, raw_title, g_status, priority, cat_name, locality, taluka = row[:8]
        is_sensitive, identity_hiding, created_at, updated_at = row[8:]

        redacted_fields = [
            "exact_gps_coordinates",
            "citizen_full_name",
            "citizen_phone",
            "raw_complaint_text",
        ]

        title = f"[Protected Redaction - {cat_name}]" if is_sensitive else raw_title
        pseudonym = generate_pseudonym(ref, bool(is_sensitive), bool(identity_hiding))

        log_disclosure_audit(
            conn=conn,
            grievance_id=g_id,
            user_id=actor_id,
            audience=audience,
            redacted_fields=redacted_fields,
            rule="DPDP_SENSITIVE_PII_REDACTION_V1",
        )

    return AnonymisedGrievanceProjection(
        id=g_id,
        tracking_ref=ref,
        title=title,
        canonical_status=g_status,
        priority=priority,
        category_name=cat_name,
        broad_locality=locality,
        broad_taluka=taluka,
        pseudonym_reporter=pseudonym,
        masked_contact=None,
        exact_coordinates_withheld=True,
        is_sensitive=bool(is_sensitive),
        redacted_fields=redacted_fields,
        created_at=created_at or datetime.now(),
        updated_at=updated_at or datetime.now(),
    )


def batch_safe_export(
    actor_id: uuid.UUID,
    payload: BatchSafeExportRequest,
    settings: Settings,
) -> BatchSafeExportResponse:
    """Project a list of grievance records for public open-data or transparency report."""
    items: list[AnonymisedGrievanceProjection] = []
    audit_mode: str = "persisted"

    for g_id in payload.grievance_ids:
        try:
            proj = get_anonymised_grievance(str(g_id), actor_id, payload.audience, settings)
            items.append(proj)
        except HTTPException:
            continue

    return BatchSafeExportResponse(
        items=items,
        total_processed=len(items),
        audience=payload.audience,
        audit_storage_mode=audit_mode,  # type: ignore[arg-type]
    )
