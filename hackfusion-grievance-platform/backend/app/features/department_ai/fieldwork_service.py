"""PostgreSQL-backed service for Phases 2-5: Field Work Tasks, Versioned Contact Directory,
Fieldwork Outbound Drafting (honest Gmail or MANUAL_COPY), and Inbound Reply Correlation.

Security & Honesty Invariants:
- Runs authenticated calls under `SET LOCAL ROLE authenticated` so PostgreSQL RLS enforces
  exact department isolation across all 5 tables.
- Contact matching strictly queries `is_active = true AND email_valid = true` in the exact
  department — NEVER falls back to citizen email or inactive/superseded versions.
- Outbound sends NEVER claim `SENT` without provider confirmation; when Gmail credentials/key
  are not configured, transitions explicitly to `MANUAL_COPY`.
- Inbound replies from uncorrelated or mismatched senders are persisted in `QUARANTINED`
  state and never trigger AI continuation.
- A field reply claiming completion sets `READY_FOR_VERIFICATION` — never auto-closes/resolves.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import psycopg
from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.department_ai.continuation_service import enqueue_continuation_job
from app.features.department_ai.fieldwork_contacts import (
    build_contact_candidates,
    compute_directory_diff,
    interpret_field_reply,
    is_auto_reply_or_loop,
    is_valid_email,
    neutralize_csv_cell,
    parse_contact_document,
)
from app.features.department_ai.gmail_client import generate_rfc822_message_id

logger = logging.getLogger("loksuno.fieldwork")

TaskWorkflowState = Literal[
    "WAITING_HUMAN_ACTION",
    "WAITING_APPROVAL",
    "WAITING_FIELD_RESPONSE",
    "READY_FOR_VERIFICATION",
    "COMPLETED",
    "BLOCKED",
    "CANCELLED",
]

UI_STATE_LABELS: dict[str, str] = {
    "WAITING_HUMAN_ACTION": "Your action required",
    "WAITING_APPROVAL": "Awaiting approval",
    "WAITING_FIELD_RESPONSE": "Waiting for field team",
    "READY_FOR_VERIFICATION": "Ready for verification",
    "COMPLETED": "AI work complete",
    "BLOCKED": "Blocked/failed",
    "CANCELLED": "Blocked/failed",
}


class MailboxReadinessView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gmail_oauth_configured: bool
    secret_master_key_configured: bool
    pubsub_configured: bool
    smtp_configured: bool
    automated_send_ready: bool
    fallback_mode: Literal["gmail_oauth", "manual_copy"]
    note: str


class FieldContactRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    document_id: str
    document_version_id: str
    department_id: str
    sheet_name: str
    row_number: int
    full_name: str | None = None
    email: str | None = None
    email_valid: bool
    designation: str | None = None
    field_team: str | None = None
    responsibilities: str | None = None
    jurisdiction_label: str | None = None
    zone_or_ward: str | None = None
    extra_attributes: dict[str, str] = Field(default_factory=dict)
    validation_issues: list[str] = Field(default_factory=list)
    is_active: bool


class FieldContactDocumentVersionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: str
    document_id: str
    document_name: str
    department_id: str
    version_number: int
    status: str
    original_filename: str
    file_size_bytes: int
    sha256_checksum: str
    row_count: int
    valid_contact_count: int
    invalid_row_count: int
    duplicate_count: int
    conflict_count: int
    sheets_summary: list[dict[str, Any]] = Field(default_factory=list)
    mapping: dict[str, Any] = Field(default_factory=dict)
    diff_summary: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    approved_at: datetime | None = None


class ContactDirectoryPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: FieldContactDocumentVersionSummary
    preview_rows: list[FieldContactRecord] = Field(default_factory=list)
    diff_summary: dict[str, Any] = Field(default_factory=dict)


class ActivateVersionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str
    version_id: str
    version_number: int
    active_contacts: int
    superseded_versions: int
    flagged_tasks: int


class ContactMatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["matched", "ambiguous", "not_found"]
    query: str
    candidates: list[FieldContactRecord] = Field(default_factory=list)
    note: str


class CreateFieldWorkTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: UUID
    department_id: UUID
    work_item_id: UUID | None = None
    employee_run_id: UUID | None = None
    owner_user_id: UUID | None = None
    owner_role: Literal["officer", "supervisor", "field_team", "contractor"] = "officer"
    priority: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "MEDIUM"
    action_required: str = Field(min_length=3, max_length=600)
    reason: str = Field(default="", max_length=800)
    required_evidence: str = Field(default="", max_length=500)
    due_hours: int | None = Field(default=48, ge=1, le=720)
    reminder_hours: int | None = Field(default=24, ge=1, le=168)
    max_reminders: int = Field(default=2, ge=0, le=5)
    contact_id: UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=160)


class FieldWorkTaskActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["complete", "add_evidence", "request_changes", "reassign", "cancel"]
    note: str = Field(default="", max_length=1000)
    evidence_refs: list[str] = Field(default_factory=list, max_length=20)
    new_owner_user_id: UUID | None = None
    new_owner_role: Literal["officer", "supervisor", "field_team", "contractor"] | None = None
    new_contact_id: UUID | None = None


class DraftFieldworkEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_id: UUID
    subject: str = Field(min_length=3, max_length=220)
    body_text: str = Field(min_length=10, max_length=8000)
    require_approval: bool = True


class IngestFieldReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID
    sender_email: str = Field(min_length=3, max_length=254)
    subject: str = Field(default="", max_length=300)
    body_text: str = Field(default="", max_length=12000)
    provider_thread_id: str | None = Field(default=None, max_length=200)
    provider_message_id: str | None = Field(default=None, max_length=200)
    rfc822_message_id: str | None = Field(default=None, max_length=240)
    in_reply_to: str | None = Field(default=None, max_length=240)
    references_header: str | None = Field(default=None, max_length=600)
    auto_submitted_header: str | None = Field(default=None, max_length=80)
    precedence_header: str | None = Field(default=None, max_length=80)
    attachment_refs: list[str] = Field(default_factory=list, max_length=20)
    idempotency_key: str | None = Field(default=None, max_length=200)


class FieldWorkCommunicationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    field_work_task_id: str | None = None
    grievance_id: str | None = None
    department_id: str
    direction: str
    delivery_status: str
    contact_document_version_id: str | None = None
    contact_sheet: str | None = None
    contact_row_number: int | None = None
    recipient_email: str | None = None
    sender_email: str | None = None
    subject: str
    body_text: str
    rfc822_message_id: str | None = None
    in_reply_to: str | None = None
    provider_thread_id: str | None = None
    interpretation: str | None = None
    interpretation_summary: str | None = None
    quarantine_reason: str | None = None
    attachments: list[str] = Field(default_factory=list)
    sent_at: datetime | None = None
    created_at: datetime


class FieldWorkTaskRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    grievance_id: str
    department_id: str
    jurisdiction_id: str | None = None
    work_item_id: str | None = None
    employee_run_id: str | None = None
    owner_user_id: str | None = None
    owner_role: str
    workflow_state: str
    ui_state_label: str
    priority: str
    action_required: str
    reason: str
    required_evidence: str
    due_at: datetime | None = None
    reminder_next_at: datetime | None = None
    reminders_sent: int
    max_reminders: int
    contact_id: str | None = None
    contact_document_version_id: str | None = None
    contact_email_snapshot: str | None = None
    contact_provenance: dict[str, Any] = Field(default_factory=dict)
    needs_recipient_review: bool
    provider_thread_id: str | None = None
    continuation_job_id: str | None = None
    completion_result: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    completed_at: datetime | None = None
    cancel_reason: str | None = None
    communications: list[FieldWorkCommunicationRecord] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FieldworkService:
    """Service coordinating contact directories, human tasks, and field email lifecycle."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _connect(self) -> psycopg.Connection[Any]:
        dsn = self._settings.database_url or self._settings.supabase_migration_database_url
        if not dsn:
            raise HTTPException(status_code=503, detail="Database connection unavailable.")
        return psycopg.connect(dsn, connect_timeout=8)

    @staticmethod
    def _apply_actor(conn: psycopg.Connection[Any], actor_user_id: UUID) -> None:
        conn.execute("SET LOCAL ROLE authenticated")
        conn.execute(
            "SELECT set_config('request.jwt.claim.sub', %s, true), "
            "set_config('request.jwt.claim.role', 'authenticated', true)",
            (str(actor_user_id),),
        )

    @staticmethod
    def _assert_dept_access(
        conn: psycopg.Connection[Any], actor_user_id: UUID, department_id: UUID
    ) -> bool:
        row = conn.execute(
            """
            SELECT app.is_platform_admin(%s) OR EXISTS (
                SELECT 1 FROM app.staff_assignments sa
                WHERE sa.user_id = %s
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.department_id = %s
            )
            """,
            (str(actor_user_id), str(actor_user_id), str(department_id)),
        ).fetchone()
        if not row or not row[0]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized for this department.",
            )
        return True

    def get_mailbox_readiness(self) -> MailboxReadinessView:
        s = self._settings
        oauth_ok = bool(s.gmail_oauth_client_id and s.gmail_oauth_client_secret)
        key_ok = bool(getattr(s, "department_secret_master_key", None))
        pubsub_ok = bool(getattr(s, "gmail_pubsub_topic", None))
        smtp_ok = bool(getattr(s, "smtp_host", None) and getattr(s, "smtp_username", None))
        auto_ok = oauth_ok and key_ok
        note = (
            "Automated Gmail sending is configured."
            if auto_ok
            else (
                "Automated sending is unavailable (missing encryption master key / SMTP config). "
                "Drafts use MANUAL_COPY mode and are never marked SENT automatically."
            )
        )
        return MailboxReadinessView(
            gmail_oauth_configured=oauth_ok,
            secret_master_key_configured=key_ok,
            pubsub_configured=pubsub_ok,
            smtp_configured=smtp_ok,
            automated_send_ready=auto_ok,
            fallback_mode="gmail_oauth" if auto_ok else "manual_copy",
            note=note,
        )

    # ------------------------------------------------------------------
    # Phase 3: Document-Driven Versioned Field Contact Directory
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_contact(r: tuple[Any, ...]) -> FieldContactRecord:
        return FieldContactRecord(
            id=str(r[0]),
            document_id=str(r[1]),
            document_version_id=str(r[2]),
            department_id=str(r[3]),
            sheet_name=str(r[4]),
            row_number=int(r[5]),
            full_name=r[6],
            email=r[7],
            email_valid=bool(r[8]),
            designation=r[9],
            field_team=r[10],
            responsibilities=r[11],
            jurisdiction_label=r[12],
            zone_or_ward=r[13],
            extra_attributes=r[14] if isinstance(r[14], dict) else {},
            validation_issues=r[15] if isinstance(r[15], list) else [],
            is_active=bool(r[16]),
        )

    def upload_and_preview_contact_document(
        self,
        actor: AuthenticatedCitizen,
        *,
        department_id: UUID,
        display_name: str,
        filename: str,
        content: bytes,
        document_id: UUID | None = None,
        mapping_override: dict[str, dict[str, str]] | None = None,
    ) -> ContactDirectoryPreviewResponse:
        try:
            mime_type, sha256, sheets = parse_contact_document(filename, content)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not sheets:
            raise HTTPException(status_code=422, detail="No readable sheets or rows found.")

        candidates, stats = build_contact_candidates(sheets, mapping_override=mapping_override)
        if not candidates:
            raise HTTPException(status_code=422, detail="Document contained zero contact rows.")

        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            self._assert_dept_access(conn, actor.user_id, department_id)

            if document_id is not None:
                doc_row = conn.execute(
                    "SELECT id, display_name, department_id FROM app.field_contact_documents "
                    "WHERE id = %s FOR UPDATE",
                    (str(document_id),),
                ).fetchone()
                if doc_row is None:
                    raise HTTPException(status_code=404, detail="Contact document not found.")
                if str(doc_row[2]) != str(department_id):
                    raise HTTPException(
                        status_code=403, detail="Document belongs to another department."
                    )
                resolved_doc_id = str(doc_row[0])
                resolved_name = str(doc_row[1])
            else:
                safe_name = sanitize_safe_summary(display_name.strip(), max_len=160)
                if len(safe_name) < 2:
                    raise HTTPException(
                        status_code=422, detail="Document display name is too short."
                    )
                doc_row = conn.execute(
                    """
                    INSERT INTO app.field_contact_documents (
                        department_id, scope_kind, display_name, created_by
                    ) VALUES (%s, 'department_shared', %s, %s)
                    RETURNING id, display_name
                    """,
                    (str(department_id), safe_name, str(actor.user_id)),
                ).fetchone()
                assert doc_row is not None
                resolved_doc_id = str(doc_row[0])
                resolved_name = str(doc_row[1])

            prev_rows = conn.execute(
                """
                SELECT email, full_name, designation, field_team, jurisdiction_label, zone_or_ward
                FROM app.field_contacts
                WHERE department_id = %s AND is_active = true
                """,
                (str(department_id),),
            ).fetchall()
            prev_dicts = [
                {
                    "email": pr[0],
                    "full_name": pr[1],
                    "designation": pr[2],
                    "field_team": pr[3],
                    "jurisdiction_label": pr[4],
                    "zone_or_ward": pr[5],
                }
                for pr in prev_rows
            ]
            diff = compute_directory_diff(prev_dicts, candidates)

            next_ver_row = conn.execute(
                "SELECT COALESCE(MAX(version_number), 0) + 1 FROM app.field_contact_document_versions "
                "WHERE document_id = %s",
                (resolved_doc_id,),
            ).fetchone()
            next_ver = int(next_ver_row[0]) if next_ver_row else 1

            ver_row = conn.execute(
                """
                INSERT INTO app.field_contact_document_versions (
                    document_id, department_id, version_number, status,
                    original_filename, mime_type, file_size_bytes, sha256_checksum,
                    sheets_summary_json, mapping_json, diff_summary_json,
                    row_count, valid_contact_count, invalid_row_count,
                    duplicate_count, conflict_count, uploaded_by
                ) VALUES (%s,%s,%s,'preview',%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s,%s)
                RETURNING id, created_at
                """,
                (
                    resolved_doc_id,
                    str(department_id),
                    next_ver,
                    filename[:260],
                    mime_type,
                    len(content),
                    sha256,
                    json.dumps(stats["sheets"], default=str),
                    json.dumps(stats["mapping"], default=str),
                    json.dumps(diff, default=str),
                    stats["row_count"],
                    stats["valid_contact_count"],
                    stats["invalid_row_count"],
                    stats["duplicate_count"],
                    stats["conflict_count"],
                    str(actor.user_id),
                ),
            ).fetchone()
            assert ver_row is not None
            ver_id, created_at = str(ver_row[0]), ver_row[1]

            inserted_preview: list[FieldContactRecord] = []
            for idx, c in enumerate(candidates):
                c_row = conn.execute(
                    """
                    INSERT INTO app.field_contacts (
                        document_id, document_version_id, department_id,
                        sheet_name, row_number, full_name, email, email_valid,
                        designation, field_team, responsibilities,
                        jurisdiction_label, zone_or_ward,
                        extra_attributes, validation_issues, is_active
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,false)
                    RETURNING id
                    """,
                    (
                        resolved_doc_id,
                        ver_id,
                        str(department_id),
                        c.sheet_name,
                        c.row_number,
                        c.full_name,
                        c.email,
                        c.email_valid,
                        c.designation,
                        c.field_team,
                        c.responsibilities,
                        c.jurisdiction_label,
                        c.zone_or_ward,
                        json.dumps(c.extra_attributes, default=str),
                        json.dumps(c.validation_issues, default=str),
                    ),
                ).fetchone()
                if idx < 100 and c_row is not None:
                    inserted_preview.append(
                        FieldContactRecord(
                            id=str(c_row[0]),
                            document_id=resolved_doc_id,
                            document_version_id=ver_id,
                            department_id=str(department_id),
                            sheet_name=c.sheet_name,
                            row_number=c.row_number,
                            full_name=c.full_name,
                            email=c.email,
                            email_valid=c.email_valid,
                            designation=c.designation,
                            field_team=c.field_team,
                            responsibilities=c.responsibilities,
                            jurisdiction_label=c.jurisdiction_label,
                            zone_or_ward=c.zone_or_ward,
                            extra_attributes=c.extra_attributes,
                            validation_issues=c.validation_issues,
                            is_active=False,
                        )
                    )
            conn.commit()

        return ContactDirectoryPreviewResponse(
            version=FieldContactDocumentVersionSummary(
                version_id=ver_id,
                document_id=resolved_doc_id,
                document_name=resolved_name,
                department_id=str(department_id),
                version_number=next_ver,
                status="preview",
                original_filename=filename[:260],
                file_size_bytes=len(content),
                sha256_checksum=sha256,
                row_count=stats["row_count"],
                valid_contact_count=stats["valid_contact_count"],
                invalid_row_count=stats["invalid_row_count"],
                duplicate_count=stats["duplicate_count"],
                conflict_count=stats["conflict_count"],
                sheets_summary=stats["sheets"],
                mapping=stats["mapping"],
                diff_summary=diff,
                created_at=created_at,
                approved_at=None,
            ),
            preview_rows=inserted_preview,
            diff_summary=diff,
        )

    def activate_contact_version(
        self, actor: AuthenticatedCitizen, version_id: UUID
    ) -> ActivateVersionResponse:
        try:
            with self._connect() as conn:
                self._apply_actor(conn, actor.user_id)
                row = conn.execute(
                    "SELECT * FROM app.activate_field_contact_document_version(%s::uuid)",
                    (str(version_id),),
                ).fetchone()
                conn.commit()
        except psycopg.errors.InsufficientPrivilege as exc:
            raise HTTPException(status_code=403, detail=str(exc).splitlines()[0]) from exc
        except psycopg.errors.NoDataFound as exc:
            raise HTTPException(status_code=404, detail=str(exc).splitlines()[0]) from exc
        except psycopg.errors.InvalidParameterValue as exc:
            raise HTTPException(status_code=422, detail=str(exc).splitlines()[0]) from exc
        if row is None:
            raise HTTPException(status_code=404, detail="Contact document version not found.")
        return ActivateVersionResponse(
            document_id=str(row[0]),
            version_id=str(row[1]),
            version_number=int(row[2]),
            active_contacts=int(row[3]),
            superseded_versions=int(row[4]),
            flagged_tasks=int(row[5]),
        )

    def list_contact_versions(
        self, actor: AuthenticatedCitizen, department_id: UUID
    ) -> list[FieldContactDocumentVersionSummary]:
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            self._assert_dept_access(conn, actor.user_id, department_id)
            rows = conn.execute(
                """
                SELECT v.id, v.document_id, d.display_name, v.department_id, v.version_number,
                       v.status, v.original_filename, v.file_size_bytes, v.sha256_checksum,
                       v.row_count, v.valid_contact_count, v.invalid_row_count,
                       v.duplicate_count, v.conflict_count, v.sheets_summary_json,
                       v.mapping_json, v.diff_summary_json, v.created_at, v.approved_at
                FROM app.field_contact_document_versions v
                JOIN app.field_contact_documents d ON d.id = v.document_id
                WHERE v.department_id = %s
                ORDER BY v.created_at DESC
                LIMIT 50
                """,
                (str(department_id),),
            ).fetchall()
        return [
            FieldContactDocumentVersionSummary(
                version_id=str(r[0]),
                document_id=str(r[1]),
                document_name=str(r[2]),
                department_id=str(r[3]),
                version_number=int(r[4]),
                status=str(r[5]),
                original_filename=str(r[6]),
                file_size_bytes=int(r[7]),
                sha256_checksum=str(r[8]),
                row_count=int(r[9]),
                valid_contact_count=int(r[10]),
                invalid_row_count=int(r[11]),
                duplicate_count=int(r[12]),
                conflict_count=int(r[13]),
                sheets_summary=r[14] if isinstance(r[14], list) else [],
                mapping=r[15] if isinstance(r[15], dict) else {},
                diff_summary=r[16] if isinstance(r[16], dict) else {},
                created_at=r[17],
                approved_at=r[18],
            )
            for r in rows
        ]

    def list_active_contacts(
        self, actor: AuthenticatedCitizen, department_id: UUID
    ) -> list[FieldContactRecord]:
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            self._assert_dept_access(conn, actor.user_id, department_id)
            rows = conn.execute(
                """
                SELECT id, document_id, document_version_id, department_id, sheet_name, row_number,
                       full_name, email, email_valid, designation, field_team, responsibilities,
                       jurisdiction_label, zone_or_ward, extra_attributes, validation_issues, is_active
                FROM app.field_contacts
                WHERE department_id = %s AND is_active = true AND email_valid = true
                ORDER BY field_team NULLS LAST, full_name NULLS LAST, row_number ASC
                LIMIT 250
                """,
                (str(department_id),),
            ).fetchall()
        return [self._row_to_contact(r) for r in rows]

    def match_field_contacts(
        self,
        actor: AuthenticatedCitizen,
        *,
        department_id: UUID,
        query: str,
    ) -> ContactMatchResponse:
        """Strictly matches active directory contacts; NEVER falls back to citizen email."""
        q = (query or "").strip()
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            self._assert_dept_access(conn, actor.user_id, department_id)
            if not q:
                rows = conn.execute(
                    """
                    SELECT id, document_id, document_version_id, department_id, sheet_name, row_number,
                           full_name, email, email_valid, designation, field_team, responsibilities,
                           jurisdiction_label, zone_or_ward, extra_attributes, validation_issues, is_active
                    FROM app.field_contacts
                    WHERE department_id = %s AND is_active = true AND email_valid = true
                    ORDER BY row_number ASC LIMIT 25
                    """,
                    (str(department_id),),
                ).fetchall()
            else:
                like = f"%{q}%"
                rows = conn.execute(
                    """
                    SELECT id, document_id, document_version_id, department_id, sheet_name, row_number,
                           full_name, email, email_valid, designation, field_team, responsibilities,
                           jurisdiction_label, zone_or_ward, extra_attributes, validation_issues, is_active
                    FROM app.field_contacts
                    WHERE department_id = %s
                      AND is_active = true
                      AND email_valid = true
                      AND (
                          COALESCE(full_name,'') ILIKE %s
                          OR COALESCE(email,'') ILIKE %s
                          OR COALESCE(designation,'') ILIKE %s
                          OR COALESCE(field_team,'') ILIKE %s
                          OR COALESCE(responsibilities,'') ILIKE %s
                          OR COALESCE(jurisdiction_label,'') ILIKE %s
                          OR COALESCE(zone_or_ward,'') ILIKE %s
                      )
                    ORDER BY row_number ASC LIMIT 25
                    """,
                    (str(department_id), like, like, like, like, like, like, like),
                ).fetchall()
        cands = [self._row_to_contact(r) for r in rows]
        if len(cands) == 1:
            return ContactMatchResponse(
                status="matched",
                query=q,
                candidates=cands,
                note="Exact active directory match found.",
            )
        if len(cands) > 1:
            return ContactMatchResponse(
                status="ambiguous",
                query=q,
                candidates=cands,
                note="Multiple active directory contacts matched; officer selection required.",
            )
        return ContactMatchResponse(
            status="not_found",
            query=q,
            candidates=[],
            note="No matching active directory contact found (citizen email fallback is disabled).",
        )

    # ------------------------------------------------------------------
    # Phase 2: Durable Human-in-the-Loop Field Work Tasks
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_comm(r: tuple[Any, ...]) -> FieldWorkCommunicationRecord:
        return FieldWorkCommunicationRecord(
            id=str(r[0]),
            field_work_task_id=str(r[1]) if r[1] else None,
            grievance_id=str(r[2]) if r[2] else None,
            department_id=str(r[3]),
            direction=str(r[4]),
            delivery_status=str(r[5]),
            contact_document_version_id=str(r[6]) if r[6] else None,
            contact_sheet=r[7],
            contact_row_number=int(r[8]) if r[8] is not None else None,
            recipient_email=r[9],
            sender_email=r[10],
            subject=str(r[11] or ""),
            body_text=str(r[12] or ""),
            rfc822_message_id=r[13],
            in_reply_to=r[14],
            provider_thread_id=r[15],
            interpretation=r[16],
            interpretation_summary=r[17],
            quarantine_reason=r[18],
            attachments=r[19] if isinstance(r[19], list) else [],
            sent_at=r[20],
            created_at=r[21],
        )

    @classmethod
    def _row_to_task(
        cls,
        r: tuple[Any, ...],
        comms: list[FieldWorkCommunicationRecord] | None = None,
    ) -> FieldWorkTaskRecord:
        wf_state = str(r[8])
        return FieldWorkTaskRecord(
            id=str(r[0]),
            grievance_id=str(r[1]),
            department_id=str(r[2]),
            jurisdiction_id=str(r[3]) if r[3] else None,
            work_item_id=str(r[4]) if r[4] else None,
            employee_run_id=str(r[5]) if r[5] else None,
            owner_user_id=str(r[6]) if r[6] else None,
            owner_role=str(r[7]),
            workflow_state=wf_state,
            ui_state_label=UI_STATE_LABELS.get(wf_state, wf_state),
            priority=str(r[9]),
            action_required=str(r[10]),
            reason=str(r[11] or ""),
            required_evidence=str(r[12] or ""),
            due_at=r[13],
            reminder_next_at=r[14],
            reminders_sent=int(r[15] or 0),
            max_reminders=int(r[16] or 0),
            contact_id=str(r[17]) if r[17] else None,
            contact_document_version_id=str(r[18]) if r[18] else None,
            contact_email_snapshot=r[19],
            contact_provenance=r[20] if isinstance(r[20], dict) else {},
            needs_recipient_review=bool(r[21]),
            provider_thread_id=r[22],
            continuation_job_id=str(r[23]) if r[23] else None,
            completion_result=r[24],
            evidence_refs=r[25] if isinstance(r[25], list) else [],
            completed_at=r[26],
            cancel_reason=r[27],
            communications=comms or [],
            created_at=r[28],
            updated_at=r[29],
        )

    _TASK_SELECT_COLS = """
        id, grievance_id, department_id, jurisdiction_id, work_item_id, employee_run_id,
        owner_user_id, owner_role, workflow_state, priority, action_required, reason,
        required_evidence, due_at, reminder_next_at, reminders_sent, max_reminders,
        contact_id, contact_document_version_id, contact_email_snapshot,
        contact_provenance_json, needs_recipient_review, provider_thread_id,
        continuation_job_id, completion_result, evidence_refs_json, completed_at,
        cancel_reason, created_at, updated_at
    """

    _COMM_SELECT_COLS = """
        id, field_work_task_id, grievance_id, department_id, direction, delivery_status,
        contact_document_version_id, contact_sheet, contact_row_number,
        recipient_email, sender_email, subject, body_text, rfc822_message_id,
        in_reply_to, provider_thread_id, interpretation, interpretation_summary,
        quarantine_reason, attachments_json, sent_at, created_at
    """

    def create_task(
        self, actor: AuthenticatedCitizen, payload: CreateFieldWorkTaskRequest
    ) -> FieldWorkTaskRecord:
        now = datetime.now(UTC)
        due_at = now + timedelta(hours=payload.due_hours) if payload.due_hours else None
        reminder_at = (
            now + timedelta(hours=payload.reminder_hours) if payload.reminder_hours else None
        )
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            self._assert_dept_access(conn, actor.user_id, payload.department_id)

            g_row = conn.execute(
                "SELECT department_id, jurisdiction_id FROM app.grievances WHERE id = %s",
                (str(payload.grievance_id),),
            ).fetchone()
            if g_row is None:
                raise HTTPException(status_code=404, detail="Grievance not found.")
            if str(g_row[0]) != str(payload.department_id):
                raise HTTPException(
                    status_code=403, detail="Grievance belongs to a different department."
                )

            c_ver_id: str | None = None
            c_email: str | None = None
            c_prov: dict[str, Any] = {}
            if payload.contact_id is not None:
                c_row = conn.execute(
                    """
                    SELECT id, document_version_id, sheet_name, row_number, email, full_name,
                           designation, field_team, is_active, email_valid
                    FROM app.field_contacts
                    WHERE id = %s AND department_id = %s
                    """,
                    (str(payload.contact_id), str(payload.department_id)),
                ).fetchone()
                if c_row is None or not c_row[8] or not c_row[9]:
                    raise HTTPException(
                        status_code=422,
                        detail="Selected contact is not an active, valid-email directory entry.",
                    )
                c_ver_id = str(c_row[1])
                c_email = str(c_row[4]).strip().lower()
                c_prov = {
                    "document_version_id": c_ver_id,
                    "sheet_name": c_row[2],
                    "row_number": int(c_row[3]),
                    "full_name": c_row[5],
                    "designation": c_row[6],
                    "field_team": c_row[7],
                }

            idem = payload.idempotency_key or f"fwt-{uuid.uuid4()}"
            row = conn.execute(
                f"""
                INSERT INTO app.field_work_tasks (
                    grievance_id, department_id, jurisdiction_id, work_item_id, employee_run_id,
                    owner_user_id, owner_role, workflow_state, priority, action_required,
                    reason, required_evidence, due_at, reminder_next_at, max_reminders,
                    contact_id, contact_document_version_id, contact_email_snapshot,
                    contact_provenance_json, idempotency_key, created_by
                ) VALUES (
                    %s,%s,%s,%s,%s,%s,%s,'WAITING_HUMAN_ACTION',%s,%s,%s,%s,%s,%s,%s,
                    %s,%s,%s,%s::jsonb,%s,%s
                )
                ON CONFLICT (idempotency_key) DO UPDATE
                    SET updated_at = app.field_work_tasks.updated_at
                RETURNING {self._TASK_SELECT_COLS}
                """,
                (
                    str(payload.grievance_id),
                    str(payload.department_id),
                    str(g_row[1]) if g_row[1] else None,
                    str(payload.work_item_id) if payload.work_item_id else None,
                    str(payload.employee_run_id) if payload.employee_run_id else None,
                    str(payload.owner_user_id) if payload.owner_user_id else None,
                    payload.owner_role,
                    payload.priority,
                    sanitize_safe_summary(payload.action_required, max_len=600),
                    sanitize_safe_summary(payload.reason, max_len=800),
                    sanitize_safe_summary(payload.required_evidence, max_len=500),
                    due_at,
                    reminder_at,
                    payload.max_reminders,
                    str(payload.contact_id) if payload.contact_id else None,
                    c_ver_id,
                    c_email,
                    json.dumps(c_prov, default=str),
                    idem,
                    str(actor.user_id),
                ),
            ).fetchone()
            conn.commit()
        assert row is not None
        return self._row_to_task(row, [])

    def list_tasks(
        self,
        actor: AuthenticatedCitizen,
        *,
        grievance_id: UUID | None = None,
        department_id: UUID | None = None,
    ) -> list[FieldWorkTaskRecord]:
        clauses: list[str] = ["1=1"]
        params: list[Any] = []
        if grievance_id is not None:
            clauses.append("grievance_id = %s")
            params.append(str(grievance_id))
        if department_id is not None:
            clauses.append("department_id = %s")
            params.append(str(department_id))
        where_sql = " AND ".join(clauses)
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            t_rows = conn.execute(
                f"SELECT {self._TASK_SELECT_COLS} FROM app.field_work_tasks "
                f"WHERE {where_sql} ORDER BY created_at DESC LIMIT 100",
                params,
            ).fetchall()
            if not t_rows:
                return []
            t_ids = [str(tr[0]) for tr in t_rows]
            c_rows = conn.execute(
                f"SELECT {self._COMM_SELECT_COLS} FROM app.field_work_communications "
                "WHERE field_work_task_id = ANY(%s::uuid[]) ORDER BY created_at ASC",
                (t_ids,),
            ).fetchall()
        comms_by_task: dict[str, list[FieldWorkCommunicationRecord]] = {}
        for cr in c_rows:
            rec = self._row_to_comm(cr)
            if rec.field_work_task_id:
                comms_by_task.setdefault(rec.field_work_task_id, []).append(rec)
        return [self._row_to_task(tr, comms_by_task.get(str(tr[0]), [])) for tr in t_rows]

    def apply_task_action(
        self,
        actor: AuthenticatedCitizen,
        task_id: UUID,
        payload: FieldWorkTaskActionRequest,
    ) -> FieldWorkTaskRecord:
        enqueue_grievance_id: str | None = None
        enqueue_event_id: str | None = None
        enqueue_work_item_id: str | None = None

        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            cur_row = conn.execute(
                f"SELECT {self._TASK_SELECT_COLS} FROM app.field_work_tasks WHERE id = %s FOR UPDATE",
                (str(task_id),),
            ).fetchone()
            if cur_row is None:
                raise HTTPException(status_code=404, detail="Field work task not found.")
            dept_id = UUID(str(cur_row[2]))
            self._assert_dept_access(conn, actor.user_id, dept_id)
            cur_state = str(cur_row[8])
            if cur_state in {"COMPLETED", "CANCELLED"} and payload.action != "add_evidence":
                raise HTTPException(
                    status_code=409, detail=f"Task is already terminal ({cur_state})."
                )

            existing_ev = list(cur_row[25]) if isinstance(cur_row[25], list) else []
            merged_ev = existing_ev + [
                sanitize_safe_summary(ref, max_len=240)
                for ref in payload.evidence_refs
                if ref and ref.strip()
            ]
            safe_note = sanitize_safe_summary(payload.note, max_len=800)

            if payload.action == "complete":
                updated = conn.execute(
                    f"""
                    UPDATE app.field_work_tasks
                    SET workflow_state = 'COMPLETED',
                        completion_result = %s,
                        evidence_refs_json = %s::jsonb,
                        reminder_next_at = NULL,
                        completed_by = %s,
                        completed_at = now(),
                        updated_at = now()
                    WHERE id = %s
                    RETURNING {self._TASK_SELECT_COLS}
                    """,
                    (
                        safe_note or "Officer marked field work complete.",
                        json.dumps(merged_ev),
                        str(actor.user_id),
                        str(task_id),
                    ),
                ).fetchone()
                enqueue_grievance_id = str(cur_row[1])
                enqueue_event_id = f"field_task_completed:{task_id}"
                enqueue_work_item_id = str(cur_row[4]) if cur_row[4] else None

            elif payload.action == "add_evidence":
                next_state = (
                    "READY_FOR_VERIFICATION"
                    if cur_state in {"WAITING_FIELD_RESPONSE", "WAITING_HUMAN_ACTION"}
                    else cur_state
                )
                updated = conn.execute(
                    f"""
                    UPDATE app.field_work_tasks
                    SET workflow_state = %s,
                        evidence_refs_json = %s::jsonb,
                        completion_result = COALESCE(NULLIF(%s, ''), completion_result),
                        updated_at = now()
                    WHERE id = %s
                    RETURNING {self._TASK_SELECT_COLS}
                    """,
                    (next_state, json.dumps(merged_ev), safe_note, str(task_id)),
                ).fetchone()

            elif payload.action == "request_changes":
                updated = conn.execute(
                    f"""
                    UPDATE app.field_work_tasks
                    SET workflow_state = 'WAITING_HUMAN_ACTION',
                        completion_result = %s,
                        updated_at = now()
                    WHERE id = %s
                    RETURNING {self._TASK_SELECT_COLS}
                    """,
                    (safe_note or "Changes requested by officer.", str(task_id)),
                ).fetchone()

            elif payload.action == "reassign":
                new_contact_ver: str | None = str(cur_row[18]) if cur_row[18] else None
                new_email_snap: str | None = cur_row[19]
                new_prov: dict[str, Any] = cur_row[20] if isinstance(cur_row[20], dict) else {}
                new_cid: str | None = str(cur_row[17]) if cur_row[17] else None
                clear_review = False
                if payload.new_contact_id is not None:
                    c_row = conn.execute(
                        """
                        SELECT id, document_version_id, sheet_name, row_number, email, full_name,
                               designation, field_team, is_active, email_valid
                        FROM app.field_contacts
                        WHERE id = %s AND department_id = %s
                        """,
                        (str(payload.new_contact_id), str(dept_id)),
                    ).fetchone()
                    if c_row is None or not c_row[8] or not c_row[9]:
                        raise HTTPException(
                            status_code=422,
                            detail="Reassignment contact must be active with a valid email.",
                        )
                    new_cid = str(c_row[0])
                    new_contact_ver = str(c_row[1])
                    new_email_snap = str(c_row[4]).strip().lower()
                    new_prov = {
                        "document_version_id": new_contact_ver,
                        "sheet_name": c_row[2],
                        "row_number": int(c_row[3]),
                        "full_name": c_row[5],
                        "designation": c_row[6],
                        "field_team": c_row[7],
                    }
                    clear_review = True
                updated = conn.execute(
                    f"""
                    UPDATE app.field_work_tasks
                    SET owner_user_id = COALESCE(%s, owner_user_id),
                        owner_role = COALESCE(%s, owner_role),
                        contact_id = %s,
                        contact_document_version_id = %s,
                        contact_email_snapshot = %s,
                        contact_provenance_json = %s::jsonb,
                        needs_recipient_review = CASE WHEN %s THEN false ELSE needs_recipient_review END,
                        updated_at = now()
                    WHERE id = %s
                    RETURNING {self._TASK_SELECT_COLS}
                    """,
                    (
                        str(payload.new_owner_user_id) if payload.new_owner_user_id else None,
                        payload.new_owner_role,
                        new_cid,
                        new_contact_ver,
                        new_email_snap,
                        json.dumps(new_prov, default=str),
                        clear_review,
                        str(task_id),
                    ),
                ).fetchone()

            else:  # cancel
                updated = conn.execute(
                    f"""
                    UPDATE app.field_work_tasks
                    SET workflow_state = 'CANCELLED',
                        cancel_reason = %s,
                        reminder_next_at = NULL,
                        updated_at = now()
                    WHERE id = %s
                    RETURNING {self._TASK_SELECT_COLS}
                    """,
                    (safe_note or "Cancelled by officer.", str(task_id)),
                ).fetchone()

            conn.commit()

        assert updated is not None
        cont_job_id: str | None = None
        if enqueue_grievance_id and enqueue_event_id:
            try:
                job = enqueue_continuation_job(
                    event_id=enqueue_event_id,
                    grievance_id=enqueue_grievance_id,
                    trigger="field_investigation_completed",
                    work_item_id=enqueue_work_item_id,
                    settings=self._settings,
                    actor_user_id=actor.user_id,
                )
                if job is not None:
                    cont_job_id = job.id
                    with self._connect() as conn:
                        self._apply_actor(conn, actor.user_id)
                        conn.execute(
                            "UPDATE app.field_work_tasks SET continuation_job_id = %s "
                            "WHERE id = %s AND continuation_job_id IS NULL",
                            (job.id, str(task_id)),
                        )
                        conn.commit()
            except Exception as exc:
                logger.warning(
                    "Continuation enqueue deferred after task %s (%s)", task_id, type(exc).__name__
                )

        task_rec = self._row_to_task(updated, [])
        if cont_job_id and not task_rec.continuation_job_id:
            task_rec = task_rec.model_copy(update={"continuation_job_id": cont_job_id})
        return task_rec

    # ------------------------------------------------------------------
    # Phases 4-5: Outbound Fieldwork Email & Inbound Reply Correlation
    # ------------------------------------------------------------------

    def draft_fieldwork_email(
        self,
        actor: AuthenticatedCitizen,
        task_id: UUID,
        payload: DraftFieldworkEmailRequest,
    ) -> FieldWorkCommunicationRecord:
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            t_row = conn.execute(
                "SELECT id, grievance_id, department_id FROM app.field_work_tasks WHERE id = %s FOR UPDATE",
                (str(task_id),),
            ).fetchone()
            if t_row is None:
                raise HTTPException(status_code=404, detail="Field work task not found.")
            dept_id = UUID(str(t_row[2]))
            self._assert_dept_access(conn, actor.user_id, dept_id)

            c_row = conn.execute(
                """
                SELECT id, document_version_id, sheet_name, row_number, email, is_active, email_valid
                FROM app.field_contacts
                WHERE id = %s AND department_id = %s
                """,
                (str(payload.contact_id), str(dept_id)),
            ).fetchone()
            if c_row is None or not c_row[5] or not c_row[6] or not is_valid_email(c_row[4]):
                raise HTTPException(
                    status_code=422,
                    detail="Fieldwork emails require an active directory contact with a valid email.",
                )
            recipient = str(c_row[4]).strip().lower()
            rfc822_id = generate_rfc822_message_id()
            init_status = "PENDING_APPROVAL" if payload.require_approval else "DRAFT"
            comm_row = conn.execute(
                f"""
                INSERT INTO app.field_work_communications (
                    field_work_task_id, grievance_id, department_id, direction, delivery_status,
                    contact_document_version_id, contact_sheet, contact_row_number,
                    recipient_email, subject, body_text, rfc822_message_id,
                    idempotency_key, created_by
                ) VALUES (%s,%s,%s,'outbound',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING {self._COMM_SELECT_COLS}
                """,
                (
                    str(task_id),
                    str(t_row[1]),
                    str(dept_id),
                    init_status,
                    str(c_row[1]),
                    str(c_row[2]),
                    int(c_row[3]),
                    recipient,
                    neutralize_csv_cell(payload.subject.strip()),
                    payload.body_text.strip(),
                    rfc822_id,
                    f"fw-out-{uuid.uuid4()}",
                    str(actor.user_id),
                ),
            ).fetchone()
            conn.execute(
                """
                UPDATE app.field_work_tasks
                SET contact_id = %s,
                    contact_document_version_id = %s,
                    contact_email_snapshot = %s,
                    needs_recipient_review = false,
                    workflow_state = CASE WHEN %s THEN 'WAITING_APPROVAL' ELSE workflow_state END,
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    str(payload.contact_id),
                    str(c_row[1]),
                    recipient,
                    payload.require_approval,
                    str(task_id),
                ),
            )
            conn.commit()
        assert comm_row is not None
        return self._row_to_comm(comm_row)

    def dispatch_fieldwork_email(
        self,
        actor: AuthenticatedCitizen,
        comm_id: UUID,
        *,
        outbound_email_id: UUID | None = None,
        outbound_service: Any | None = None,
    ) -> FieldWorkCommunicationRecord:
        """Honest send gate: delegates to approved outbound send or stays MANUAL_COPY."""
        readiness = self.get_mailbox_readiness()
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            row = conn.execute(
                f"SELECT {self._COMM_SELECT_COLS} FROM app.field_work_communications "
                "WHERE id = %s FOR UPDATE",
                (str(comm_id),),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Fieldwork communication not found.")
            dept_id = UUID(str(row[3]))
            self._assert_dept_access(conn, actor.user_id, dept_id)
            if str(row[4]) != "outbound":
                raise HTTPException(
                    status_code=422, detail="Only outbound drafts can be dispatched."
                )
            if str(row[5]) == "SENT":
                return self._row_to_comm(row)

            # Never silently send via unconfigured Gmail/SMTP — return honest MANUAL_COPY state.
            if not readiness.automated_send_ready:
                updated = conn.execute(
                    f"""
                    UPDATE app.field_work_communications
                    SET delivery_status = 'MANUAL_COPY',
                        interpretation_summary = %s,
                        updated_at = now()
                    WHERE id = %s
                    RETURNING {self._COMM_SELECT_COLS}
                    """,
                    (
                        "Automated mailbox sending is not configured; copy and send manually. "
                        "Status is MANUAL_COPY (not SENT).",
                        str(comm_id),
                    ),
                ).fetchone()
                if row[1] is not None:
                    conn.execute(
                        "UPDATE app.field_work_tasks SET workflow_state = 'WAITING_FIELD_RESPONSE', "
                        "updated_at = now() WHERE id = %s",
                        (str(row[1]),),
                    )
                conn.commit()
                assert updated is not None
                return self._row_to_comm(updated)

            # Automated path requires an active connected department mailbox.
            mb = conn.execute(
                "SELECT id FROM app.department_mailbox_connections "
                "WHERE department_id = %s AND status = 'connected' LIMIT 1",
                (str(dept_id),),
            ).fetchone()
            if mb is None:
                updated = conn.execute(
                    f"""
                    UPDATE app.field_work_communications
                    SET delivery_status = 'MANUAL_COPY',
                        interpretation_summary = %s,
                        updated_at = now()
                    WHERE id = %s
                    RETURNING {self._COMM_SELECT_COLS}
                    """,
                    (
                        "No connected department Gmail mailbox; use MANUAL_COPY fallback.",
                        str(comm_id),
                    ),
                ).fetchone()
                conn.commit()
                assert updated is not None
                return self._row_to_comm(updated)

            if outbound_email_id is None:
                raise HTTPException(
                    status_code=501,
                    detail="Bind an approved outbound_email_id to send via execute_approved_email_send.",
                )

            email_svc = outbound_service
            if email_svc is None:
                from app.features.department_ai.email_service import build_department_email_service

                email_svc = build_department_email_service(self._settings)

            conn.execute(
                "UPDATE app.field_work_communications SET outbound_email_id = %s, "
                "updated_at = now() WHERE id = %s",
                (str(outbound_email_id), str(comm_id)),
            )
            conn.commit()

        from app.features.department_ai.v4_dispatch_adapter import execute_bound_outbound_send

        outbound_view = execute_bound_outbound_send(email_svc, actor, outbound_email_id)
        mapped_status = (
            "SENT"
            if outbound_view.send_status in {"SENT", "RECONCILED_ALREADY_SENT"}
            else outbound_view.send_status
        )
        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            updated = conn.execute(
                f"""
                UPDATE app.field_work_communications
                SET delivery_status = %s,
                    provider_message_id = %s,
                    provider_thread_id = %s,
                    sent_at = CASE WHEN %s = 'SENT' THEN COALESCE(sent_at, now()) ELSE sent_at END,
                    updated_at = now()
                WHERE id = %s
                RETURNING {self._COMM_SELECT_COLS}
                """,
                (
                    mapped_status,
                    outbound_view.provider_message_id,
                    outbound_view.provider_thread_id,
                    mapped_status,
                    str(comm_id),
                ),
            ).fetchone()
            conn.commit()
        assert updated is not None
        return self._row_to_comm(updated)

    def ingest_inbound_reply(
        self, actor: AuthenticatedCitizen, payload: IngestFieldReplyRequest
    ) -> FieldWorkCommunicationRecord:
        """Correlate an inbound field reply with anti-loop and spoof quarantine protections."""
        idem = (
            payload.idempotency_key
            or payload.provider_message_id
            or payload.rfc822_message_id
            or f"fw-in-{uuid.uuid4()}"
        )
        sender = payload.sender_email.strip().lower()
        task_to_continue: tuple[str, str, str | None] | None = None

        with self._connect() as conn:
            self._apply_actor(conn, actor.user_id)
            self._assert_dept_access(conn, actor.user_id, payload.department_id)

            dup = conn.execute(
                f"SELECT {self._COMM_SELECT_COLS} FROM app.field_work_communications "
                "WHERE idempotency_key = %s",
                (idem,),
            ).fetchone()
            if dup is not None:
                return self._row_to_comm(dup)

            if is_auto_reply_or_loop(
                sender_email=sender,
                subject=payload.subject,
                body_text=payload.body_text,
                auto_submitted_header=payload.auto_submitted_header,
                precedence_header=payload.precedence_header,
            ):
                auto_row = conn.execute(
                    f"""
                    INSERT INTO app.field_work_communications (
                        department_id, direction, delivery_status, sender_email,
                        subject, body_text, rfc822_message_id, in_reply_to, references_header,
                        provider_thread_id, provider_message_id, interpretation,
                        interpretation_summary, attachments_json, idempotency_key, created_by
                    ) VALUES (%s,'quarantined','QUARANTINED',%s,%s,%s,%s,%s,%s,%s,%s,'auto_reply_ignored',%s,%s::jsonb,%s,%s)
                    RETURNING {self._COMM_SELECT_COLS}
                    """,
                    (
                        str(payload.department_id),
                        sender,
                        payload.subject[:300],
                        payload.body_text[:12000],
                        payload.rfc822_message_id,
                        payload.in_reply_to,
                        payload.references_header,
                        payload.provider_thread_id,
                        payload.provider_message_id,
                        "Auto-reply / bulk / bounce message ignored to prevent reply loops.",
                        json.dumps(payload.attachment_refs),
                        idem,
                        str(actor.user_id),
                    ),
                ).fetchone()
                conn.commit()
                assert auto_row is not None
                return self._row_to_comm(auto_row)

            # Strictly match an existing outbound communication in the same department.
            match_out = conn.execute(
                """
                SELECT c.field_work_task_id, c.grievance_id, c.recipient_email, t.work_item_id
                FROM app.field_work_communications c
                JOIN app.field_work_tasks t ON t.id = c.field_work_task_id
                WHERE c.department_id = %s
                  AND c.direction = 'outbound'
                  AND (
                      (%s::text IS NOT NULL AND c.provider_thread_id = %s)
                      OR (%s::text IS NOT NULL AND c.rfc822_message_id = %s)
                      OR (%s::text IS NOT NULL AND c.rfc822_message_id IS NOT NULL AND %s LIKE '%%' || c.rfc822_message_id || '%%')
                  )
                ORDER BY c.created_at DESC
                LIMIT 1
                """,
                (
                    str(payload.department_id),
                    payload.provider_thread_id,
                    payload.provider_thread_id,
                    payload.in_reply_to,
                    payload.in_reply_to,
                    payload.references_header,
                    payload.references_header,
                ),
            ).fetchone()

            if match_out is None:
                q_row = conn.execute(
                    f"""
                    INSERT INTO app.field_work_communications (
                        department_id, direction, delivery_status, sender_email,
                        subject, body_text, rfc822_message_id, in_reply_to, references_header,
                        provider_thread_id, provider_message_id, interpretation,
                        interpretation_summary, quarantine_reason, attachments_json,
                        idempotency_key, created_by
                    ) VALUES (%s,'quarantined','QUARANTINED',%s,%s,%s,%s,%s,%s,%s,%s,'spoofed_or_ambiguous',%s,%s,%s::jsonb,%s,%s)
                    RETURNING {self._COMM_SELECT_COLS}
                    """,
                    (
                        str(payload.department_id),
                        sender,
                        payload.subject[:300],
                        payload.body_text[:12000],
                        payload.rfc822_message_id,
                        payload.in_reply_to,
                        payload.references_header,
                        payload.provider_thread_id,
                        payload.provider_message_id,
                        "Inbound message did not correlate to any outbound fieldwork thread.",
                        "uncorrelated_thread",
                        json.dumps(payload.attachment_refs),
                        idem,
                        str(actor.user_id),
                    ),
                ).fetchone()
                conn.commit()
                assert q_row is not None
                return self._row_to_comm(q_row)

            expected_sender = str(match_out[2] or "").strip().lower()
            if expected_sender and sender != expected_sender:
                q_row = conn.execute(
                    f"""
                    INSERT INTO app.field_work_communications (
                        field_work_task_id, grievance_id, department_id, direction, delivery_status,
                        sender_email, subject, body_text, rfc822_message_id, in_reply_to,
                        references_header, provider_thread_id, provider_message_id,
                        interpretation, interpretation_summary, quarantine_reason,
                        attachments_json, idempotency_key, created_by
                    ) VALUES (%s,%s,%s,'quarantined','QUARANTINED',%s,%s,%s,%s,%s,%s,%s,%s,'spoofed_or_ambiguous',%s,%s,%s::jsonb,%s,%s)
                    RETURNING {self._COMM_SELECT_COLS}
                    """,
                    (
                        str(match_out[0]),
                        str(match_out[1]),
                        str(payload.department_id),
                        sender,
                        payload.subject[:300],
                        payload.body_text[:12000],
                        payload.rfc822_message_id,
                        payload.in_reply_to,
                        payload.references_header,
                        payload.provider_thread_id,
                        payload.provider_message_id,
                        "Sender email did not match the authorized field contact recipient.",
                        "sender_mismatch",
                        json.dumps(payload.attachment_refs),
                        idem,
                        str(actor.user_id),
                    ),
                ).fetchone()
                conn.commit()
                assert q_row is not None
                return self._row_to_comm(q_row)

            interp, interp_summary = interpret_field_reply(
                subject=payload.subject,
                body_text=payload.body_text,
                attachment_count=len(payload.attachment_refs),
            )
            in_row = conn.execute(
                f"""
                INSERT INTO app.field_work_communications (
                    field_work_task_id, grievance_id, department_id, direction, delivery_status,
                    sender_email, subject, body_text, rfc822_message_id, in_reply_to,
                    references_header, provider_thread_id, provider_message_id,
                    interpretation, interpretation_summary, attachments_json,
                    idempotency_key, created_by
                ) VALUES (%s,%s,%s,'inbound','RECEIVED',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)
                RETURNING {self._COMM_SELECT_COLS}
                """,
                (
                    str(match_out[0]),
                    str(match_out[1]),
                    str(payload.department_id),
                    sender,
                    payload.subject[:300],
                    payload.body_text[:12000],
                    payload.rfc822_message_id,
                    payload.in_reply_to,
                    payload.references_header,
                    payload.provider_thread_id,
                    payload.provider_message_id,
                    interp,
                    interp_summary,
                    json.dumps(payload.attachment_refs),
                    idem,
                    str(actor.user_id),
                ),
            ).fetchone()
            assert in_row is not None

            # NEVER auto-close or auto-resolve the grievance; human verification stays authoritative.
            next_task_state = (
                "READY_FOR_VERIFICATION"
                if interp == "claimed_completion"
                else "WAITING_HUMAN_ACTION"
                if interp in {"clarification_requested", "unsuccessful_repair", "missing_evidence"}
                else "WAITING_FIELD_RESPONSE"
            )
            conn.execute(
                """
                UPDATE app.field_work_tasks
                SET workflow_state = %s,
                    reminder_next_at = CASE WHEN %s IN ('READY_FOR_VERIFICATION','WAITING_HUMAN_ACTION')
                                            THEN NULL ELSE reminder_next_at END,
                    updated_at = now()
                WHERE id = %s AND workflow_state NOT IN ('COMPLETED', 'CANCELLED')
                """,
                (next_task_state, next_task_state, str(match_out[0])),
            )
            conn.commit()

            if (
                interp
                in {
                    "claimed_completion",
                    "clarification_requested",
                    "unsuccessful_repair",
                    "missing_evidence",
                }
                or payload.attachment_refs
            ):
                task_to_continue = (
                    str(in_row[0]),
                    str(match_out[1]),
                    str(match_out[3]) if match_out[3] else None,
                )

        if task_to_continue is not None:
            comm_id_s, gr_id_s, wi_id_s = task_to_continue
            try:
                enqueue_continuation_job(
                    event_id=f"field_reply:{comm_id_s}",
                    grievance_id=gr_id_s,
                    trigger="department_response",
                    work_item_id=wi_id_s,
                    settings=self._settings,
                    actor_user_id=actor.user_id,
                )
            except Exception as exc:
                logger.warning("Field reply continuation deferred (%s)", type(exc).__name__)

        return self._row_to_comm(in_row)


def build_fieldwork_service(settings: Settings | None = None) -> FieldworkService:
    return FieldworkService(settings=settings)
