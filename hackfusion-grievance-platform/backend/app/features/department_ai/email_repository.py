"""PostgreSQL repository and protocol for Phase 5 Department Gmail & Email Integration."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from fastapi import HTTPException, status

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.action_policy_and_execution import compute_action_digest
from app.features.department_ai.email_schemas import (
    EmailIntakeItemView,
    IntakeAttachmentView,
    MailboxConnectionView,
    MailboxStatus,
    OutboundEmailView,
    OutboundSendStatus,
)
from app.features.department_ai.gmail_client import (
    GmailOAuthTokens,
    hash_opaque_token,
    seal_token_bundle,
    unseal_token_bundle,
)


class EmailRepository(Protocol):
    """Repository abstraction supporting RLS-enforced staff reads and server-only token/webhook ops."""

    def list_mailboxes_for_admin(self, actor_user_id: UUID) -> list[MailboxConnectionView]: ...

    def get_mailbox_for_department(
        self, actor_user_id: UUID, department_id: UUID
    ) -> MailboxConnectionView | None: ...

    def get_mailbox_by_id_for_staff(
        self, actor_user_id: UUID, mailbox_connection_id: UUID
    ) -> MailboxConnectionView: ...

    def upsert_pending_oauth_mailbox(
        self,
        actor_user_id: UUID,
        *,
        department_id: UUID,
        department_agent_id: UUID | None,
        state_hash: str,
        expires_at: datetime,
    ) -> MailboxConnectionView: ...

    def consume_oauth_state(self, *, state_hash: str) -> tuple[UUID, UUID, UUID]: ...

    def finalize_oauth_connection(
        self,
        *,
        mailbox_connection_id: UUID,
        department_id: UUID,
        actor_user_id: UUID,
        email_address: str,
        oauth_scopes: list[str],
        sealed_token_bundle: str,
        history_id: str | None,
        watch_expiration: datetime | None,
        watch_resource_id: str | None,
    ) -> MailboxConnectionView: ...

    def update_mailbox_watch_and_cursor(
        self,
        *,
        mailbox_connection_id: UUID,
        history_id: str | None = None,
        watch_expiration: datetime | None = None,
        watch_resource_id: str | None = None,
        status_override: MailboxStatus | None = None,
        last_sync_error: str | None = None,
        clear_error: bool = False,
    ) -> MailboxConnectionView: ...

    def revoke_mailbox_connection(
        self, actor_user_id: UUID, mailbox_connection_id: UUID, *, reason: str
    ) -> MailboxConnectionView: ...

    def load_tokens_system(
        self, mailbox_connection_id: UUID
    ) -> tuple[MailboxConnectionView, GmailOAuthTokens]: ...

    def save_tokens_system(self, mailbox_connection_id: UUID, tokens: GmailOAuthTokens) -> None: ...

    def find_connected_mailbox_by_email_system(
        self, email_address: str
    ) -> MailboxConnectionView | None: ...

    def list_intake_items(
        self,
        actor_user_id: UUID,
        *,
        department_id: UUID | None = None,
        grievance_id: UUID | None = None,
        limit: int = 50,
    ) -> list[EmailIntakeItemView]: ...

    def get_intake_item(self, actor_user_id: UUID, intake_item_id: UUID) -> EmailIntakeItemView: ...

    def get_intake_item_system(self, intake_item_id: UUID) -> EmailIntakeItemView: ...

    def upsert_staged_intake_system(
        self,
        *,
        mailbox_connection_id: UUID,
        department_id: UUID,
        provider_message_id: str,
        provider_thread_id: str | None,
        rfc822_message_id: str | None,
        in_reply_to: str | None,
        sender_email: str,
        sender_name: str | None,
        reply_to_email: str | None,
        subject: str,
        raw_body_sanitized: str,
        is_auto_reply: bool,
        auto_reply_reason: str | None,
        is_spoof_suspect: bool,
        auth_results_summary: str | None,
        received_at: datetime | None,
        attachments: list[dict[str, Any]],
    ) -> tuple[EmailIntakeItemView, bool]: ...

    def update_intake_triage_result_system(
        self,
        *,
        intake_item_id: UUID,
        safe_summary: str | None,
        privacy_risk: str,
        is_complaint: bool | None,
        processing_status: str,
        identity_status: str,
        classification_preview: dict[str, Any] | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> EmailIntakeItemView: ...

    def issue_claim_token(
        self,
        actor_user_id: UUID,
        *,
        intake_item_id: UUID,
        claim_token_hash: str,
        expires_at: datetime,
    ) -> EmailIntakeItemView: ...

    def claim_intake_by_token(
        self,
        actor_user_id: UUID,
        *,
        claim_token_hash: str,
    ) -> EmailIntakeItemView: ...

    def convert_intake_to_grievance(
        self,
        actor_user_id: UUID,
        *,
        intake_item_id: UUID,
        citizen_user_id: UUID,
        category_code: str | None,
        jurisdiction_id: UUID | None,
        priority: str | None,
        use_system_actor: bool = False,
    ) -> tuple[EmailIntakeItemView, UUID, str]: ...

    def link_intake_workflow_records(
        self,
        *,
        intake_item_id: UUID,
        triage_run_id: UUID | None,
        work_item_id: UUID | None,
    ) -> EmailIntakeItemView: ...

    def resolve_grievance_context(
        self, actor_user_id: UUID, grievance_id: UUID
    ) -> dict[str, Any]: ...

    def create_outbound_email_draft(
        self,
        actor_user_id: UUID,
        *,
        mailbox_connection_id: UUID,
        department_id: UUID,
        grievance_id: UUID | None,
        intake_item_id: UUID | None,
        recipient_email: str,
        subject: str,
        body_text: str,
        in_reply_to: str | None,
        references_header: str | None,
        provider_thread_id: str | None,
        rfc822_message_id: str,
        idempotency_key: str,
        propose_for_approval: bool,
        rationale: str,
    ) -> OutboundEmailView: ...

    def list_outbound_emails(
        self,
        actor_user_id: UUID,
        *,
        department_id: UUID | None = None,
        grievance_id: UUID | None = None,
        limit: int = 50,
    ) -> list[OutboundEmailView]: ...

    def get_outbound_email(self, actor_user_id: UUID, outbound_id: UUID) -> OutboundEmailView: ...

    def get_outbound_by_approval(
        self, actor_user_id: UUID, approval_id: UUID
    ) -> OutboundEmailView | None: ...

    def transition_outbound_status(
        self,
        outbound_id: UUID,
        *,
        expected_statuses: tuple[str, ...],
        new_status: OutboundSendStatus,
        provider_message_id: str | None = None,
        provider_thread_id: str | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
        mark_sent: bool = False,
        mark_approval_status: str | None = None,
    ) -> OutboundEmailView: ...


class PostgresEmailRepository:
    """PostgreSQL implementation enforcing strict RLS on staff/citizen paths and system-only token isolation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    _MAILBOX_SELECT = """
        SELECT m.id, m.department_id, d.source_department_id, d.department_name, m.department_agent_id,
               m.connector_binding_id, m.provider, m.email_address, m.oauth_scopes,
               m.secret_ref, m.status, m.history_id, m.watch_expiration,
               m.watch_resource_id, m.last_sync_at, m.last_sync_error,
               m.connected_at, m.revoked_at, m.updated_at
        FROM app.department_mailbox_connections m
        JOIN app.departments d ON d.id = m.department_id
    """

    def _row_to_mailbox(self, row: tuple[Any, ...]) -> MailboxConnectionView:
        return MailboxConnectionView(
            id=row[0],
            department_id=row[1],
            department_code=row[2],
            department_name=row[3],
            department_agent_id=row[4],
            connector_binding_id=row[5],
            provider="gmail_oauth",
            email_address=row[7],
            oauth_scopes=list(row[8] or []),
            secret_ref=str(row[9]),
            status=row[10],
            history_id=row[11],
            watch_expiration=row[12],
            watch_resource_id=row[13],
            last_sync_at=row[14],
            last_sync_error=row[15],
            connected_at=row[16],
            revoked_at=row[17],
            updated_at=row[18],
            oauth_configured=bool(
                (self._settings.gmail_oauth_client_id or "").strip()
                and (self._settings.gmail_oauth_client_secret or "").strip()
            ),
        )

    def _require_platform_admin(self, conn: Any, actor_user_id: UUID) -> None:
        row = conn.execute("SELECT app.is_platform_admin(%s)", (str(actor_user_id),)).fetchone()
        if not row or not bool(row[0]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Platform admin privilege required for mailbox OAuth management.",
            )

    def _require_department_staff(
        self, conn: Any, actor_user_id: UUID, department_id: UUID | None = None
    ) -> None:
        admin_row = conn.execute(
            "SELECT app.is_platform_admin(%s)", (str(actor_user_id),)
        ).fetchone()
        if admin_row and bool(admin_row[0]):
            return
        if department_id is not None:
            row = conn.execute(
                """
                SELECT 1 FROM app.staff_assignments sa
                WHERE sa.user_id = %s AND sa.is_active = true
                  AND sa.role IN ('officer', 'supervisor', 'admin')
                  AND sa.department_id = %s
                LIMIT 1
                """,
                (str(actor_user_id), str(department_id)),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT 1 FROM app.staff_assignments sa
                WHERE sa.user_id = %s AND sa.is_active = true
                  AND sa.role IN ('officer', 'supervisor', 'admin')
                LIMIT 1
                """,
                (str(actor_user_id),),
            ).fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authorized department staff assignment is required.",
            )

    def list_mailboxes_for_admin(self, actor_user_id: UUID) -> list[MailboxConnectionView]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_platform_admin(conn, actor_user_id)
            rows = conn.execute(self._MAILBOX_SELECT + " ORDER BY d.department_name ASC").fetchall()
            return [self._row_to_mailbox(r) for r in rows]

    def get_mailbox_for_department(
        self, actor_user_id: UUID, department_id: UUID
    ) -> MailboxConnectionView | None:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id, department_id)
            row = conn.execute(
                self._MAILBOX_SELECT + " WHERE m.department_id = %s LIMIT 1",
                (str(department_id),),
            ).fetchone()
            return self._row_to_mailbox(row) if row else None

    def get_mailbox_by_id_for_staff(
        self, actor_user_id: UUID, mailbox_connection_id: UUID
    ) -> MailboxConnectionView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id)
            row = conn.execute(
                self._MAILBOX_SELECT + " WHERE m.id = %s LIMIT 1",
                (str(mailbox_connection_id),),
            ).fetchone()
            if not row:
                raise HTTPException(
                    status_code=404, detail="Department mailbox not found or inaccessible."
                )
            return self._row_to_mailbox(row)

    def upsert_pending_oauth_mailbox(
        self,
        actor_user_id: UUID,
        *,
        department_id: UUID,
        department_agent_id: UUID | None,
        state_hash: str,
        expires_at: datetime,
    ) -> MailboxConnectionView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_platform_admin(conn, actor_user_id)
            dept_exists = conn.execute(
                "SELECT 1 FROM app.departments WHERE id = %s",
                (str(department_id),),
            ).fetchone()
            if not dept_exists:
                raise HTTPException(status_code=404, detail="Department not found.")
            resolved_agent_id = department_agent_id
            if resolved_agent_id is None:
                ag_row = conn.execute(
                    "SELECT id FROM app.department_agents WHERE department_id = %s LIMIT 1",
                    (str(department_id),),
                ).fetchone()
                resolved_agent_id = ag_row[0] if ag_row else None

        secret_ref = f"vault:gmail-oauth/{department_id}"
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                INSERT INTO app.department_mailbox_connections (
                    department_id, department_agent_id, secret_ref, status, connected_by_user_id
                )
                VALUES (%s, %s, %s, 'pending_oauth', %s)
                ON CONFLICT (department_id) DO UPDATE
                SET department_agent_id = COALESCE(EXCLUDED.department_agent_id, app.department_mailbox_connections.department_agent_id),
                    connected_by_user_id = EXCLUDED.connected_by_user_id,
                    status = CASE
                        WHEN app.department_mailbox_connections.status IN ('revoked', 'disconnected', 'error')
                        THEN 'pending_oauth'
                        ELSE app.department_mailbox_connections.status
                    END,
                    updated_at = now()
                RETURNING id
                """,
                (
                    str(department_id),
                    str(resolved_agent_id) if resolved_agent_id else None,
                    secret_ref,
                    str(actor_user_id),
                ),
            ).fetchone()
            assert row is not None
            conn_id = row[0]
            conn.execute(
                """
                INSERT INTO app.department_mailbox_oauth_states (
                    state_hash, mailbox_connection_id, department_id, initiated_by_user_id, expires_at
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (state_hash, str(conn_id), str(department_id), str(actor_user_id), expires_at),
            )
            mb_row = conn.execute(
                self._MAILBOX_SELECT + " WHERE m.id = %s",
                (str(conn_id),),
            ).fetchone()
            assert mb_row is not None
            return self._row_to_mailbox(mb_row)

    def consume_oauth_state(self, *, state_hash: str) -> tuple[UUID, UUID, UUID]:
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT mailbox_connection_id, department_id, initiated_by_user_id, expires_at, consumed_at
                FROM app.department_mailbox_oauth_states
                WHERE state_hash = %s
                FOR UPDATE
                """,
                (state_hash,),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=400, detail="Invalid OAuth state parameter.")
            if row[4] is not None:
                raise HTTPException(
                    status_code=400, detail="OAuth state has already been consumed."
                )
            if row[3] < datetime.now(UTC):
                raise HTTPException(status_code=400, detail="OAuth state has expired.")
            conn.execute(
                "UPDATE app.department_mailbox_oauth_states SET consumed_at = now() WHERE state_hash = %s",
                (state_hash,),
            )
            return row[0], row[1], row[2]

    def finalize_oauth_connection(
        self,
        *,
        mailbox_connection_id: UUID,
        department_id: UUID,
        actor_user_id: UUID,
        email_address: str,
        oauth_scopes: list[str],
        sealed_token_bundle: str,
        history_id: str | None,
        watch_expiration: datetime | None,
        watch_resource_id: str | None,
    ) -> MailboxConnectionView:
        secret_ref = f"vault:gmail-oauth/{department_id}"
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO app.department_mailbox_secrets (mailbox_connection_id, sealed_token_bundle, key_version)
                VALUES (%s, %s, 'v1')
                ON CONFLICT (mailbox_connection_id) DO UPDATE
                SET sealed_token_bundle = EXCLUDED.sealed_token_bundle,
                    updated_at = now()
                """,
                (str(mailbox_connection_id), sealed_token_bundle),
            )
            binding_id: UUID | None = None
            ag_row = conn.execute(
                "SELECT id FROM app.department_agents WHERE department_id = %s LIMIT 1",
                (str(department_id),),
            ).fetchone()
            if ag_row:
                agent_id = ag_row[0]
                b_row = conn.execute(
                    """
                    INSERT INTO app.agent_connector_bindings (
                        department_agent_id, connector_key, connector_type, display_name,
                        endpoint_ref, secret_ref, scopes, is_enabled, verification_status,
                        last_health_check_at, last_health_detail
                    )
                    VALUES (%s, 'gmail-mailbox', 'gmail', %s, %s, %s, %s, true, 'verified', now(), %s)
                    ON CONFLICT (department_agent_id, connector_key) DO UPDATE
                    SET display_name = EXCLUDED.display_name,
                        endpoint_ref = EXCLUDED.endpoint_ref,
                        secret_ref = EXCLUDED.secret_ref,
                        scopes = EXCLUDED.scopes,
                        is_enabled = true,
                        verification_status = 'verified',
                        last_health_check_at = now(),
                        last_health_detail = EXCLUDED.last_health_detail,
                        updated_at = now()
                    RETURNING id
                    """,
                    (
                        str(agent_id),
                        f"Department Gmail ({email_address})",
                        f"gmail://{email_address}",
                        secret_ref,
                        oauth_scopes,
                        f"OAuth connected for {email_address}",
                    ),
                ).fetchone()
                binding_id = b_row[0] if b_row else None

            conn.execute(
                """
                UPDATE app.department_mailbox_connections
                SET connector_binding_id = COALESCE(%s, connector_binding_id),
                    email_address = %s,
                    oauth_scopes = %s,
                    secret_ref = %s,
                    status = 'connected',
                    history_id = COALESCE(%s, history_id),
                    watch_expiration = COALESCE(%s, watch_expiration),
                    watch_resource_id = COALESCE(%s, watch_resource_id),
                    last_sync_error = NULL,
                    connected_by_user_id = %s,
                    connected_at = now(),
                    revoked_at = NULL,
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    str(binding_id) if binding_id else None,
                    email_address.strip().lower(),
                    oauth_scopes,
                    secret_ref,
                    history_id,
                    watch_expiration,
                    watch_resource_id,
                    str(actor_user_id),
                    str(mailbox_connection_id),
                ),
            )
            mb_row = conn.execute(
                self._MAILBOX_SELECT + " WHERE m.id = %s",
                (str(mailbox_connection_id),),
            ).fetchone()
            assert mb_row is not None
            return self._row_to_mailbox(mb_row)

    def update_mailbox_watch_and_cursor(
        self,
        *,
        mailbox_connection_id: UUID,
        history_id: str | None = None,
        watch_expiration: datetime | None = None,
        watch_resource_id: str | None = None,
        status_override: MailboxStatus | None = None,
        last_sync_error: str | None = None,
        clear_error: bool = False,
    ) -> MailboxConnectionView:
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                UPDATE app.department_mailbox_connections
                SET history_id = COALESCE(%s, history_id),
                    watch_expiration = COALESCE(%s, watch_expiration),
                    watch_resource_id = COALESCE(%s, watch_resource_id),
                    status = COALESCE(%s, status),
                    last_sync_at = now(),
                    last_sync_error = CASE WHEN %s THEN NULL ELSE COALESCE(%s, last_sync_error) END,
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    history_id,
                    watch_expiration,
                    watch_resource_id,
                    status_override,
                    clear_error,
                    redact_secrets(last_sync_error or "")[:400] if last_sync_error else None,
                    str(mailbox_connection_id),
                ),
            )
            row = conn.execute(
                self._MAILBOX_SELECT + " WHERE m.id = %s",
                (str(mailbox_connection_id),),
            ).fetchone()
            assert row is not None
            return self._row_to_mailbox(row)

    def revoke_mailbox_connection(
        self, actor_user_id: UUID, mailbox_connection_id: UUID, *, reason: str
    ) -> MailboxConnectionView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_platform_admin(conn, actor_user_id)
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                "DELETE FROM app.department_mailbox_secrets WHERE mailbox_connection_id = %s",
                (str(mailbox_connection_id),),
            )
            row = conn.execute(
                """
                UPDATE app.department_mailbox_connections
                SET status = 'revoked',
                    revoked_at = now(),
                    watch_expiration = NULL,
                    last_sync_error = %s,
                    updated_at = now()
                WHERE id = %s
                RETURNING connector_binding_id
                """,
                (redact_secrets(reason)[:300], str(mailbox_connection_id)),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Department mailbox not found.")
            if row[0] is not None:
                conn.execute(
                    """
                    UPDATE app.agent_connector_bindings
                    SET is_enabled = false, verification_status = 'failed',
                        last_health_check_at = now(), last_health_detail = %s
                    WHERE id = %s
                    """,
                    (redact_secrets(reason)[:300], str(row[0])),
                )
            mb_row = conn.execute(
                self._MAILBOX_SELECT + " WHERE m.id = %s",
                (str(mailbox_connection_id),),
            ).fetchone()
            assert mb_row is not None
            return self._row_to_mailbox(mb_row)

    def load_tokens_system(
        self, mailbox_connection_id: UUID
    ) -> tuple[MailboxConnectionView, GmailOAuthTokens]:
        with open_backend_service_transaction(self._settings) as conn:
            mb_row = conn.execute(
                self._MAILBOX_SELECT + " WHERE m.id = %s",
                (str(mailbox_connection_id),),
            ).fetchone()
            if not mb_row:
                raise HTTPException(status_code=404, detail="Department mailbox not found.")
            mb = self._row_to_mailbox(mb_row)
            if mb.status in {"revoked", "disconnected"}:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Mailbox OAuth authorization has been revoked or disconnected.",
                )
            sec_row = conn.execute(
                "SELECT sealed_token_bundle FROM app.department_mailbox_secrets WHERE mailbox_connection_id = %s",
                (str(mailbox_connection_id),),
            ).fetchone()
            if not sec_row:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="No stored OAuth credentials found for this mailbox.",
                )
            return mb, unseal_token_bundle(str(sec_row[0]), self._settings)

    def save_tokens_system(self, mailbox_connection_id: UUID, tokens: GmailOAuthTokens) -> None:
        sealed = seal_token_bundle(tokens, self._settings)
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO app.department_mailbox_secrets (mailbox_connection_id, sealed_token_bundle, key_version)
                VALUES (%s, %s, 'v1')
                ON CONFLICT (mailbox_connection_id) DO UPDATE
                SET sealed_token_bundle = EXCLUDED.sealed_token_bundle,
                    updated_at = now()
                """,
                (str(mailbox_connection_id), sealed),
            )

    def find_connected_mailbox_by_email_system(
        self, email_address: str
    ) -> MailboxConnectionView | None:
        clean = email_address.strip().lower()
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                self._MAILBOX_SELECT + " WHERE lower(m.email_address) = %s LIMIT 1",
                (clean,),
            ).fetchone()
            return self._row_to_mailbox(row) if row else None

    _INTAKE_SELECT = """
        SELECT i.id, i.mailbox_connection_id, i.department_id, d.source_department_id, d.department_name,
               i.provider_message_id, i.provider_thread_id, i.rfc822_message_id, i.in_reply_to,
               i.sender_email, i.sender_name, i.reply_to_email, i.subject, i.raw_body_sanitized,
               i.safe_summary, i.privacy_risk, i.is_complaint, i.is_auto_reply, i.auto_reply_reason,
               i.is_spoof_suspect, i.auth_results_summary, i.processing_status, i.identity_status,
               i.claim_expires_at, i.claimed_by_user_id, i.claimed_at, i.grievance_id,
               g.tracking_ref, i.triage_run_id, i.work_item_id, i.classification_preview,
               i.error_code, i.error_detail, i.received_at, i.created_at
        FROM app.department_email_intake_items i
        JOIN app.departments d ON d.id = i.department_id
        LEFT JOIN app.grievances g ON g.id = i.grievance_id
    """

    def _load_attachments(
        self, conn: Any, intake_ids: list[UUID]
    ) -> dict[UUID, list[IntakeAttachmentView]]:
        if not intake_ids:
            return {}
        rows = conn.execute(
            """
            SELECT id, intake_item_id, provider_attachment_id, filename, declared_mime_type,
                   verified_mime_type, size_bytes, sha256, exif_stripped, storage_object_key,
                   validation_status, rejection_reason, created_at
            FROM app.department_email_intake_attachments
            WHERE intake_item_id = ANY(%s::uuid[])
            ORDER BY created_at ASC
            """,
            ([str(x) for x in intake_ids],),
        ).fetchall()
        grouped: dict[UUID, list[IntakeAttachmentView]] = {}
        for r in rows:
            item = IntakeAttachmentView(
                id=r[0],
                intake_item_id=r[1],
                provider_attachment_id=r[2],
                filename=r[3],
                declared_mime_type=r[4],
                verified_mime_type=r[5],
                size_bytes=int(r[6] or 0),
                sha256=r[7],
                exif_stripped=bool(r[8]),
                storage_object_key=r[9],
                validation_status=r[10],
                rejection_reason=r[11],
                created_at=r[12],
            )
            grouped.setdefault(item.intake_item_id, []).append(item)
        return grouped

    def _row_to_intake(
        self, row: tuple[Any, ...], attachments_map: dict[UUID, list[IntakeAttachmentView]]
    ) -> EmailIntakeItemView:
        item_id = row[0]
        return EmailIntakeItemView(
            id=item_id,
            mailbox_connection_id=row[1],
            department_id=row[2],
            department_code=row[3],
            department_name=row[4],
            provider_message_id=row[5],
            provider_thread_id=row[6],
            rfc822_message_id=row[7],
            in_reply_to=row[8],
            sender_email=row[9],
            sender_name=row[10],
            reply_to_email=row[11],
            subject=row[12],
            raw_body_sanitized=row[13],
            safe_summary=row[14],
            privacy_risk=row[15],
            is_complaint=row[16],
            is_auto_reply=bool(row[17]),
            auto_reply_reason=row[18],
            is_spoof_suspect=bool(row[19]),
            auth_results_summary=row[20],
            processing_status=row[21],
            identity_status=row[22],
            claim_expires_at=row[23],
            claimed_by_user_id=row[24],
            claimed_at=row[25],
            grievance_id=row[26],
            grievance_tracking_ref=row[27],
            triage_run_id=row[28],
            work_item_id=row[29],
            classification_preview=row[30],
            error_code=row[31],
            error_detail=row[32],
            received_at=row[33],
            created_at=row[34],
            attachments=attachments_map.get(item_id, []),
        )

    def list_intake_items(
        self,
        actor_user_id: UUID,
        *,
        department_id: UUID | None = None,
        grievance_id: UUID | None = None,
        limit: int = 50,
    ) -> list[EmailIntakeItemView]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id, department_id)
            clauses: list[str] = []
            params: list[Any] = []
            if department_id is not None:
                clauses.append("i.department_id = %s")
                params.append(str(department_id))
            if grievance_id is not None:
                clauses.append("i.grievance_id = %s")
                params.append(str(grievance_id))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = conn.execute(
                self._INTAKE_SELECT + f" {where} ORDER BY i.created_at DESC LIMIT %s",
                tuple(params),
            ).fetchall()
            att_map = self._load_attachments(conn, [r[0] for r in rows])
            return [self._row_to_intake(r, att_map) for r in rows]

    def get_intake_item(self, actor_user_id: UUID, intake_item_id: UUID) -> EmailIntakeItemView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id)
            row = conn.execute(
                self._INTAKE_SELECT + " WHERE i.id = %s LIMIT 1",
                (str(intake_item_id),),
            ).fetchone()
            if not row:
                raise HTTPException(
                    status_code=404, detail="Email intake item not found or inaccessible."
                )
            att_map = self._load_attachments(conn, [row[0]])
            return self._row_to_intake(row, att_map)

    def get_intake_item_system(self, intake_item_id: UUID) -> EmailIntakeItemView:
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                self._INTAKE_SELECT + " WHERE i.id = %s LIMIT 1",
                (str(intake_item_id),),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Email intake item not found.")
            att_map = self._load_attachments(conn, [row[0]])
            return self._row_to_intake(row, att_map)

    def upsert_staged_intake_system(
        self,
        *,
        mailbox_connection_id: UUID,
        department_id: UUID,
        provider_message_id: str,
        provider_thread_id: str | None,
        rfc822_message_id: str | None,
        in_reply_to: str | None,
        sender_email: str,
        sender_name: str | None,
        reply_to_email: str | None,
        subject: str,
        raw_body_sanitized: str,
        is_auto_reply: bool,
        auto_reply_reason: str | None,
        is_spoof_suspect: bool,
        auth_results_summary: str | None,
        received_at: datetime | None,
        attachments: list[dict[str, Any]],
    ) -> tuple[EmailIntakeItemView, bool]:
        initial_status = "IGNORED_AUTO_REPLY" if is_auto_reply else "STAGED"
        initial_identity = "OFFICER_REVIEW_REQUIRED" if is_spoof_suspect else "UNCLAIMED"
        with open_backend_service_transaction(self._settings) as conn:
            existing = conn.execute(
                "SELECT id FROM app.department_email_intake_items WHERE mailbox_connection_id = %s AND provider_message_id = %s",
                (str(mailbox_connection_id), provider_message_id),
            ).fetchone()
            if existing:
                row = conn.execute(
                    self._INTAKE_SELECT + " WHERE i.id = %s",
                    (str(existing[0]),),
                ).fetchone()
                assert row is not None
                return self._row_to_intake(row, self._load_attachments(conn, [row[0]])), False

            inserted = conn.execute(
                """
                INSERT INTO app.department_email_intake_items (
                    mailbox_connection_id, department_id, provider_message_id, provider_thread_id,
                    rfc822_message_id, in_reply_to, sender_email, sender_name, reply_to_email,
                    subject, raw_body_sanitized, is_auto_reply, auto_reply_reason,
                    is_spoof_suspect, auth_results_summary, processing_status, identity_status,
                    received_at
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                RETURNING id
                """,
                (
                    str(mailbox_connection_id),
                    str(department_id),
                    provider_message_id,
                    provider_thread_id,
                    rfc822_message_id,
                    in_reply_to,
                    sender_email,
                    sender_name,
                    reply_to_email,
                    subject,
                    raw_body_sanitized,
                    is_auto_reply,
                    auto_reply_reason,
                    is_spoof_suspect,
                    auth_results_summary,
                    initial_status,
                    initial_identity,
                    received_at,
                ),
            ).fetchone()
            assert inserted is not None
            item_id = inserted[0]
            for att in attachments:
                conn.execute(
                    """
                    INSERT INTO app.department_email_intake_attachments (
                        intake_item_id, provider_attachment_id, filename, declared_mime_type,
                        verified_mime_type, size_bytes, sha256, exif_stripped, storage_object_key,
                        validation_status, rejection_reason
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(item_id),
                        att.get("provider_attachment_id"),
                        att["filename"],
                        att.get("declared_mime_type"),
                        att.get("verified_mime_type"),
                        int(att.get("size_bytes") or 0),
                        att.get("sha256"),
                        bool(att.get("exif_stripped", False)),
                        att.get("storage_object_key"),
                        att["validation_status"],
                        att.get("rejection_reason"),
                    ),
                )
            row = conn.execute(
                self._INTAKE_SELECT + " WHERE i.id = %s",
                (str(item_id),),
            ).fetchone()
            assert row is not None
            return self._row_to_intake(row, self._load_attachments(conn, [item_id])), True

    def update_intake_triage_result_system(
        self,
        *,
        intake_item_id: UUID,
        safe_summary: str | None,
        privacy_risk: str,
        is_complaint: bool | None,
        processing_status: str,
        identity_status: str,
        classification_preview: dict[str, Any] | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> EmailIntakeItemView:
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                UPDATE app.department_email_intake_items
                SET safe_summary = COALESCE(%s, safe_summary),
                    privacy_risk = %s,
                    is_complaint = COALESCE(%s, is_complaint),
                    processing_status = %s,
                    identity_status = %s,
                    classification_preview = COALESCE(%s::jsonb, classification_preview),
                    error_code = %s,
                    error_detail = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    safe_summary,
                    privacy_risk,
                    is_complaint,
                    processing_status,
                    identity_status,
                    json.dumps(classification_preview)
                    if classification_preview is not None
                    else None,
                    error_code,
                    redact_secrets(error_detail or "")[:400] if error_detail else None,
                    str(intake_item_id),
                ),
            )
            row = conn.execute(
                self._INTAKE_SELECT + " WHERE i.id = %s", (str(intake_item_id),)
            ).fetchone()
            assert row is not None
            return self._row_to_intake(row, self._load_attachments(conn, [intake_item_id]))

    def issue_claim_token(
        self,
        actor_user_id: UUID,
        *,
        intake_item_id: UUID,
        claim_token_hash: str,
        expires_at: datetime,
    ) -> EmailIntakeItemView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            item_row = conn.execute(
                "SELECT department_id, is_spoof_suspect, identity_status FROM app.department_email_intake_items WHERE id = %s",
                (str(intake_item_id),),
            ).fetchone()
            if not item_row:
                raise HTTPException(
                    status_code=404, detail="Email intake item not found or inaccessible."
                )
            self._require_department_staff(conn, actor_user_id, item_row[0])
            if bool(item_row[1]):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot issue self-claim token for spoof-suspect sender; officer verification required.",
                )
            if item_row[2] == "VERIFIED_OWNER":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail="Intake item already claimed."
                )

        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                UPDATE app.department_email_intake_items
                SET claim_token_hash = %s,
                    claim_expires_at = %s,
                    identity_status = 'CLAIM_TOKEN_ISSUED',
                    processing_status = CASE
                        WHEN processing_status IN ('TRIAGED', 'STAGED') THEN 'AWAITING_CLAIM'
                        ELSE processing_status
                    END,
                    updated_at = now()
                WHERE id = %s
                """,
                (claim_token_hash, expires_at, str(intake_item_id)),
            )
            row = conn.execute(
                self._INTAKE_SELECT + " WHERE i.id = %s", (str(intake_item_id),)
            ).fetchone()
            assert row is not None
            return self._row_to_intake(row, self._load_attachments(conn, [intake_item_id]))

    def claim_intake_by_token(
        self, actor_user_id: UUID, *, claim_token_hash: str
    ) -> EmailIntakeItemView:
        try:
            with open_rls_transaction(actor_user_id, self._settings) as conn:
                res = conn.execute(
                    "SELECT app.verify_email_intake_claim_token(%s)",
                    (claim_token_hash,),
                ).fetchone()
                assert res is not None
                intake_id = res[0]
                row = conn.execute(
                    self._INTAKE_SELECT + " WHERE i.id = %s", (str(intake_id),)
                ).fetchone()
                assert row is not None
                return self._row_to_intake(row, self._load_attachments(conn, [intake_id]))
        except Exception as exc:
            msg = str(exc)
            if "Invalid or unknown" in msg:
                raise HTTPException(
                    status_code=404, detail="Invalid or unknown claim token."
                ) from exc
            if "expired" in msg or "already been claimed" in msg:
                raise HTTPException(status_code=409, detail=msg) from exc
            raise

    def convert_intake_to_grievance(
        self,
        actor_user_id: UUID,
        *,
        intake_item_id: UUID,
        citizen_user_id: UUID,
        category_code: str | None,
        jurisdiction_id: UUID | None,
        priority: str | None,
        use_system_actor: bool = False,
    ) -> tuple[EmailIntakeItemView, UUID, str]:
        if not use_system_actor:
            with open_rls_transaction(actor_user_id, self._settings) as conn:
                item_meta = conn.execute(
                    "SELECT department_id FROM app.department_email_intake_items WHERE id = %s",
                    (str(intake_item_id),),
                ).fetchone()
                if not item_meta:
                    raise HTTPException(
                        status_code=404, detail="Email intake item not found or inaccessible."
                    )
                self._require_department_staff(conn, actor_user_id, item_meta[0])

        with open_backend_service_transaction(self._settings) as conn:
            item = conn.execute(
                """
                SELECT id, department_id, subject, safe_summary, raw_body_sanitized,
                       grievance_id, classification_preview
                FROM app.department_email_intake_items
                WHERE id = %s
                FOR UPDATE
                """,
                (str(intake_item_id),),
            ).fetchone()
            if not item:
                raise HTTPException(status_code=404, detail="Email intake item not found.")
            if item[5] is not None:
                g_existing = conn.execute(
                    "SELECT id, tracking_ref FROM app.grievances WHERE id = %s",
                    (str(item[5]),),
                ).fetchone()
                if g_existing:
                    row = conn.execute(
                        self._INTAKE_SELECT + " WHERE i.id = %s", (str(intake_item_id),)
                    ).fetchone()
                    assert row is not None
                    return (
                        self._row_to_intake(row, self._load_attachments(conn, [intake_item_id])),
                        g_existing[0],
                        g_existing[1],
                    )

            citizen_exists = conn.execute(
                "SELECT id FROM app.user_profiles WHERE id = %s",
                (str(citizen_user_id),),
            ).fetchone()
            if not citizen_exists:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Target citizen profile does not exist; fake citizen accounts are prohibited.",
                )

            preview = dict(item[6] or {})
            chosen_cat = (category_code or preview.get("recommended_category_id") or "").strip()
            cat_row = None
            if chosen_cat:
                cat_row = conn.execute(
                    """
                    SELECT category_id, responsible_department_id, sensitive, identity_hiding,
                           default_priority, auto_resolution_allowed
                    FROM app.category_master
                    WHERE category_id = %s
                    LIMIT 1
                    """,
                    (chosen_cat,),
                ).fetchone()
            if cat_row is None:
                cat_row = conn.execute(
                    """
                    SELECT category_id, responsible_department_id, sensitive, identity_hiding,
                           default_priority, auto_resolution_allowed
                    FROM app.category_master
                    WHERE responsible_department_id = %s
                    ORDER BY category_id ASC
                    LIMIT 1
                    """,
                    (str(item[1]),),
                ).fetchone()
            if cat_row is None:
                cat_row = conn.execute(
                    """
                    SELECT category_id, responsible_department_id, sensitive, identity_hiding,
                           default_priority, auto_resolution_allowed
                    FROM app.category_master
                    ORDER BY category_id ASC
                    LIMIT 1
                    """
                ).fetchone()
            if cat_row is None:
                raise HTTPException(status_code=500, detail="Category master catalogue is empty.")

            cat_id, resp_dept_id, is_sensitive, identity_hiding, def_prio, auto_res = cat_row
            eff_prio = priority or preview.get("recommended_priority") or def_prio

            j_row = None
            if jurisdiction_id is not None:
                j_row = conn.execute(
                    "SELECT id, name FROM app.jurisdictions WHERE id = %s",
                    (str(jurisdiction_id),),
                ).fetchone()
            if j_row is None:
                j_row = conn.execute(
                    """
                    SELECT j.id, j.name
                    FROM app.department_jurisdictions dj
                    JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
                    WHERE dj.department_id = %s
                    ORDER BY j.name ASC
                    LIMIT 1
                    """,
                    (str(resp_dept_id),),
                ).fetchone()
            eff_juris_id = j_row[0] if j_row else None
            taluka_name = j_row[1] if j_row else "District HQ"

            now_utc = datetime.now(UTC)
            tracking_ref = f"LS-{now_utc.year}-{secrets.token_hex(4).upper()}"
            summary_text = str(item[3] or item[4] or item[2] or "Email complaint").strip()[:240]
            if bool(is_sensitive):
                summary_text = f"Protected email grievance routed to {cat_id}."

            g_ins = conn.execute(
                """
                INSERT INTO app.grievances (
                    tracking_ref, citizen_user_id, category_id, department_id, jurisdiction_id,
                    status, priority, is_sensitive, identity_hiding, auto_resolution_allowed,
                    title, public_summary, broad_taluka, broad_locality, preferred_language
                )
                VALUES (
                    %s, %s, %s, %s, %s, 'SUBMITTED', %s, %s, %s, %s, %s, %s, %s, 'Email Intake', 'en'
                )
                RETURNING id, tracking_ref
                """,
                (
                    tracking_ref,
                    str(citizen_user_id),
                    cat_id,
                    str(resp_dept_id),
                    str(eff_juris_id) if eff_juris_id else None,
                    eff_prio,
                    bool(is_sensitive),
                    bool(identity_hiding),
                    bool(auto_res),
                    (item[2] or "Email Grievance")[:200],
                    summary_text,
                    taluka_name[:100],
                ),
            ).fetchone()
            assert g_ins is not None
            new_g_id, new_ref = g_ins[0], g_ins[1]

            conn.execute(
                """
                UPDATE app.department_email_intake_items
                SET grievance_id = %s,
                    claimed_by_user_id = COALESCE(claimed_by_user_id, %s),
                    claimed_at = COALESCE(claimed_at, now()),
                    identity_status = 'VERIFIED_OWNER',
                    processing_status = 'CONVERTED_TO_GRIEVANCE',
                    updated_at = now()
                WHERE id = %s
                """,
                (str(new_g_id), str(citizen_user_id), str(intake_item_id)),
            )
            row = conn.execute(
                self._INTAKE_SELECT + " WHERE i.id = %s", (str(intake_item_id),)
            ).fetchone()
            assert row is not None
            return (
                self._row_to_intake(row, self._load_attachments(conn, [intake_item_id])),
                new_g_id,
                new_ref,
            )

    def link_intake_workflow_records(
        self,
        *,
        intake_item_id: UUID,
        triage_run_id: UUID | None,
        work_item_id: UUID | None,
    ) -> EmailIntakeItemView:
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                UPDATE app.department_email_intake_items
                SET triage_run_id = COALESCE(%s, triage_run_id),
                    work_item_id = COALESCE(%s, work_item_id),
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    str(triage_run_id) if triage_run_id else None,
                    str(work_item_id) if work_item_id else None,
                    str(intake_item_id),
                ),
            )
            row = conn.execute(
                self._INTAKE_SELECT + " WHERE i.id = %s", (str(intake_item_id),)
            ).fetchone()
            assert row is not None
            return self._row_to_intake(row, self._load_attachments(conn, [intake_item_id]))

    def resolve_grievance_context(self, actor_user_id: UUID, grievance_id: UUID) -> dict[str, Any]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            row = conn.execute(
                """
                SELECT g.id, g.department_id, g.jurisdiction_id, g.version, g.tracking_ref,
                       u.email
                FROM app.grievances g
                LEFT JOIN app.user_profiles u ON u.id = g.citizen_user_id
                WHERE g.id = %s
                """,
                (str(grievance_id),),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Grievance not found or inaccessible.")
            self._require_department_staff(conn, actor_user_id, row[1])
            return {
                "grievance_id": row[0],
                "department_id": row[1],
                "jurisdiction_id": row[2],
                "version": int(row[3]),
                "tracking_ref": row[4],
                "citizen_email": row[5],
            }

    _OUTBOUND_SELECT = """
        SELECT o.id, o.mailbox_connection_id, o.department_id, o.grievance_id, g.tracking_ref,
               o.intake_item_id, o.approval_id, o.recipient_email, o.subject, o.body_text,
               o.in_reply_to, o.provider_thread_id, o.rfc822_message_id, o.provider_message_id,
               o.idempotency_key, o.send_status, o.error_code, o.error_detail, o.sent_at, o.created_at
        FROM app.department_email_outbound o
        LEFT JOIN app.grievances g ON g.id = o.grievance_id
    """

    def _row_to_outbound(self, row: tuple[Any, ...]) -> OutboundEmailView:
        return OutboundEmailView(
            id=row[0],
            mailbox_connection_id=row[1],
            department_id=row[2],
            grievance_id=row[3],
            tracking_ref=row[4],
            intake_item_id=row[5],
            approval_id=row[6],
            recipient_email=row[7],
            subject=row[8],
            body_text=row[9],
            in_reply_to=row[10],
            provider_thread_id=row[11],
            rfc822_message_id=row[12],
            provider_message_id=row[13],
            idempotency_key=row[14],
            send_status=row[15],
            error_code=row[16],
            error_detail=row[17],
            sent_at=row[18],
            created_at=row[19],
        )

    def create_outbound_email_draft(
        self,
        actor_user_id: UUID,
        *,
        mailbox_connection_id: UUID,
        department_id: UUID,
        grievance_id: UUID | None,
        intake_item_id: UUID | None,
        recipient_email: str,
        subject: str,
        body_text: str,
        in_reply_to: str | None,
        references_header: str | None,
        provider_thread_id: str | None,
        rfc822_message_id: str,
        idempotency_key: str,
        propose_for_approval: bool,
        rationale: str,
    ) -> OutboundEmailView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id, department_id)
            approval_id: UUID | None = None
            send_status: OutboundSendStatus = "DRAFT"

            if propose_for_approval and grievance_id is not None:
                g_row = conn.execute(
                    "SELECT department_id, jurisdiction_id, version FROM app.grievances WHERE id = %s",
                    (str(grievance_id),),
                ).fetchone()
                if not g_row:
                    raise HTTPException(status_code=404, detail="Linked grievance not found.")
                payload_obj = {
                    "recipient_email": recipient_email,
                    "subject": subject,
                    "body_text": body_text[:4000],
                    "rfc822_message_id": rfc822_message_id,
                    "mailbox_connection_id": str(mailbox_connection_id),
                }
                digest = compute_action_digest(
                    action_type="SEND_DEPARTMENT_EMAIL",
                    target_id=str(grievance_id),
                    action_payload=payload_obj,
                    department_id=g_row[0],
                )
                expires_at = datetime.now(UTC) + timedelta(minutes=180)
                ap_row = conn.execute(
                    """
                    INSERT INTO app.ai_action_approvals (
                        grievance_id, department_id, jurisdiction_id, requested_by_user_id,
                        tool_name, action_type, target_table, target_id,
                        action_payload, action_digest, expected_case_version, scope_snapshot,
                        rationale, status, expires_at, execution_idempotency_key
                    )
                    VALUES (
                        %s, %s, %s, %s, 'email_send', 'SEND_DEPARTMENT_EMAIL', 'app.grievances', %s,
                        %s::jsonb, %s, %s, %s::jsonb, %s, 'PENDING', %s, %s
                    )
                    RETURNING id
                    """,
                    (
                        str(grievance_id),
                        str(g_row[0]),
                        str(g_row[1]) if g_row[1] else None,
                        str(actor_user_id),
                        str(grievance_id),
                        json.dumps(payload_obj),
                        digest,
                        int(g_row[2]),
                        json.dumps({"channel": "gmail_oauth", "department_id": str(g_row[0])}),
                        redact_secrets(rationale)[:1000],
                        expires_at,
                        f"email-approval-{uuid4()}",
                    ),
                ).fetchone()
                approval_id = ap_row[0] if ap_row else None
                send_status = "PENDING_APPROVAL"
            elif propose_for_approval:
                send_status = "PENDING_APPROVAL"

        with open_backend_service_transaction(self._settings) as conn:
            ins = conn.execute(
                """
                INSERT INTO app.department_email_outbound (
                    mailbox_connection_id, department_id, grievance_id, intake_item_id,
                    approval_id, recipient_email, subject, body_text, in_reply_to,
                    references_header, provider_thread_id, rfc822_message_id,
                    idempotency_key, send_status, created_by_user_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    str(mailbox_connection_id),
                    str(department_id),
                    str(grievance_id) if grievance_id else None,
                    str(intake_item_id) if intake_item_id else None,
                    str(approval_id) if approval_id else None,
                    recipient_email,
                    subject,
                    body_text,
                    in_reply_to,
                    references_header,
                    provider_thread_id,
                    rfc822_message_id,
                    idempotency_key,
                    send_status,
                    str(actor_user_id),
                ),
            ).fetchone()
            assert ins is not None
            row = conn.execute(
                self._OUTBOUND_SELECT + " WHERE o.id = %s", (str(ins[0]),)
            ).fetchone()
            assert row is not None
            return self._row_to_outbound(row)

    def list_outbound_emails(
        self,
        actor_user_id: UUID,
        *,
        department_id: UUID | None = None,
        grievance_id: UUID | None = None,
        limit: int = 50,
    ) -> list[OutboundEmailView]:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id, department_id)
            clauses: list[str] = []
            params: list[Any] = []
            if department_id is not None:
                clauses.append("o.department_id = %s")
                params.append(str(department_id))
            if grievance_id is not None:
                clauses.append("o.grievance_id = %s")
                params.append(str(grievance_id))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = conn.execute(
                self._OUTBOUND_SELECT + f" {where} ORDER BY o.created_at DESC LIMIT %s",
                tuple(params),
            ).fetchall()
            return [self._row_to_outbound(r) for r in rows]

    def get_outbound_email(self, actor_user_id: UUID, outbound_id: UUID) -> OutboundEmailView:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id)
            row = conn.execute(
                self._OUTBOUND_SELECT + " WHERE o.id = %s LIMIT 1",
                (str(outbound_id),),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Outbound email record not found.")
            return self._row_to_outbound(row)

    def get_outbound_by_approval(
        self, actor_user_id: UUID, approval_id: UUID
    ) -> OutboundEmailView | None:
        with open_rls_transaction(actor_user_id, self._settings) as conn:
            self._require_department_staff(conn, actor_user_id)
            row = conn.execute(
                self._OUTBOUND_SELECT + " WHERE o.approval_id = %s LIMIT 1",
                (str(approval_id),),
            ).fetchone()
            return self._row_to_outbound(row) if row else None

    def transition_outbound_status(
        self,
        outbound_id: UUID,
        *,
        expected_statuses: tuple[str, ...],
        new_status: OutboundSendStatus,
        provider_message_id: str | None = None,
        provider_thread_id: str | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
        mark_sent: bool = False,
        mark_approval_status: str | None = None,
    ) -> OutboundEmailView:
        with open_backend_service_transaction(self._settings) as conn:
            cur = conn.execute(
                "SELECT send_status, approval_id, grievance_id, created_by_user_id, body_text FROM app.department_email_outbound WHERE id = %s FOR UPDATE",
                (str(outbound_id),),
            ).fetchone()
            if not cur:
                raise HTTPException(status_code=404, detail="Outbound email record not found.")
            if cur[0] not in expected_statuses:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Outbound email is in state '{cur[0]}' and cannot transition to '{new_status}'.",
                )
            conn.execute(
                """
                UPDATE app.department_email_outbound
                SET send_status = %s,
                    provider_message_id = COALESCE(%s, provider_message_id),
                    provider_thread_id = COALESCE(%s, provider_thread_id),
                    error_code = %s,
                    error_detail = %s,
                    sent_at = CASE WHEN %s THEN COALESCE(sent_at, now()) ELSE sent_at END,
                    updated_at = now()
                WHERE id = %s
                """,
                (
                    new_status,
                    provider_message_id,
                    provider_thread_id,
                    error_code,
                    redact_secrets(error_detail or "")[:400] if error_detail else None,
                    mark_sent,
                    str(outbound_id),
                ),
            )
            if cur[1] is not None and mark_approval_status is not None:
                conn.execute(
                    """
                    UPDATE app.ai_action_approvals
                    SET status = %s,
                        executed_at = CASE WHEN %s = 'EXECUTED' THEN now() ELSE executed_at END,
                        execution_result = %s::jsonb
                    WHERE id = %s
                    """,
                    (
                        mark_approval_status,
                        mark_approval_status,
                        json.dumps(
                            {
                                "action_type": "SEND_DEPARTMENT_EMAIL",
                                "send_status": new_status,
                                "provider_message_id": provider_message_id,
                            }
                        ),
                        str(cur[1]),
                    ),
                )
            row = conn.execute(
                self._OUTBOUND_SELECT + " WHERE o.id = %s", (str(outbound_id),)
            ).fetchone()
            assert row is not None
            return self._row_to_outbound(row)


def make_claim_token_pair(*, ttl_hours: int) -> tuple[str, str, datetime]:
    """Generate a single-use cryptographic claim token and its SHA-256 hash."""
    raw = f"lsclaim_{secrets.token_urlsafe(24)}"
    return raw, hash_opaque_token(raw), datetime.now(UTC) + timedelta(hours=ttl_hours)
