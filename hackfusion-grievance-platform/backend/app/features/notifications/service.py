"""Service layer for I3 Email Notification Outbox, Retry, and Suppression."""

from __future__ import annotations

import html
import re
import smtplib
import uuid
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any, Literal, Protocol

import psycopg
from fastapi import HTTPException, status
from psycopg import errors

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.governance_auth import (
    require_governance_admin,
    require_staff_or_platform_admin,
)
from app.features.notifications.schemas import (
    EnqueueNotificationRequest,
    OutboxDispatchResponse,
    OutboxListResponse,
    OutboxNotificationItem,
    SuppressionListResponse,
    SuppressionRecord,
    SuppressionRequest,
    SuppressionResponse,
)

_STAFF_OUTBOX_AUTH_DETAIL = (
    "Active departmental staff or platform administrator authorization "
    "is required for outbox access."
)
_SUPPRESSION_WRITE_AUTH_DETAIL = (
    "Active platform administrator authorization is required to suppress recipients."
)


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")
_LONG_ID_RE = re.compile(r"(?<!\d)\d{12,16}(?!\d)")

OperationalNotificationType = Literal[
    "ASSIGNMENT_CREATED",
    "CASE_REASSIGNED",
    "FIELD_TASK_DELEGATED",
    "SAFE_QUEUE_FALLBACK",
    "SLA_WARNING",
    "SLA_ESCALATION",
    "DISPUTE_SUBMITTED",
    "DISPUTE_DECIDED",
]


def sanitize_operational_message(text: str, *, max_len: int = 280) -> str:
    """Strip secrets, emails, phone numbers, and long IDs from operational notifications."""
    cleaned = redact_secrets(text or "")
    cleaned = _EMAIL_RE.sub("[redacted-email]", cleaned)
    cleaned = _PHONE_RE.sub("[redacted-phone]", cleaned)
    cleaned = _LONG_ID_RE.sub("[redacted-id]", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned[:max_len]


def emit_operational_notification_in_tx(
    conn: psycopg.Connection[Any],
    *,
    recipient_user_id: uuid.UUID,
    grievance_id: uuid.UUID | None,
    notification_type: OperationalNotificationType,
    template_key: str,
    safe_message: str,
    idempotency_key: str,
) -> tuple[uuid.UUID | None, bool, Literal["persisted", "migration_pending"]]:
    """Persist an idempotent, PII-scrubbed operational notification inside an active TX.

    Returns `(notification_id, already_existed, storage_mode)`.
    """
    scrubbed = sanitize_operational_message(safe_message)
    clean_key = idempotency_key.strip()[:160]
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_op_notif_sp")
            cur.execute(
                """
                INSERT INTO app.notifications (
                    recipient_user_id,
                    grievance_id,
                    notification_type,
                    template_key,
                    safe_message,
                    idempotency_key
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """,
                (
                    recipient_user_id,
                    grievance_id,
                    notification_type,
                    template_key[:80],
                    scrubbed,
                    clean_key,
                ),
            )
            inserted = cur.fetchone()
            if inserted is not None:
                cur.execute("RELEASE SAVEPOINT d3_op_notif_sp")
                return inserted[0], False, "persisted"

            cur.execute(
                """
                SELECT id
                FROM app.notifications
                WHERE idempotency_key = %s
                LIMIT 1
                """,
                (clean_key,),
            )
            existing = cur.fetchone()
            cur.execute("RELEASE SAVEPOINT d3_op_notif_sp")
            return (existing[0] if existing else None), True, "persisted"
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_op_notif_sp")
        return None, False, "migration_pending"


class NotificationTransportError(RuntimeError):
    """Raised when an outbound email transport fails to deliver a notification."""


class NotificationTransport(Protocol):
    """Pluggable outbound email delivery transport for notification outbox workers."""

    def send_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        body_text: str,
        body_html: str,
        idempotency_key: str,
    ) -> None: ...


class SmtpNotificationTransport:
    """Real SMTP delivery transport configured via server settings (fail-closed if unconfigured)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def send_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        body_text: str,
        body_html: str,
        idempotency_key: str,
    ) -> None:
        host = (self._settings.smtp_host or "").strip()
        if not host:
            raise NotificationTransportError(
                "SMTP_UNCONFIGURED: Server SMTP transport is not configured."
            )
        from app.features.operations_intelligence.controls import channel_paused

        if channel_paused(self._settings, "EMAIL"):
            raise NotificationTransportError("CHANNEL_PAUSED: Email sending is paused.")
        from_addr = (self._settings.smtp_from_email or "").strip() or (
            self._settings.smtp_username or ""
        ).strip()
        if not from_addr:
            if (self._settings.app_env or "").strip().lower() == "production":
                raise NotificationTransportError(
                    "SMTP_FROM_UNCONFIGURED: SMTP_FROM_EMAIL must be configured in production."
                )
            from_addr = "no-reply@loksuno.local"
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = recipient_email
        msg["X-Idempotency-Key"] = idempotency_key
        msg.set_content(body_text)
        msg.add_alternative(body_html, subtype="html")

        try:
            with smtplib.SMTP(
                host,
                int(self._settings.smtp_port),
                timeout=float(self._settings.smtp_timeout_seconds),
            ) as smtp:
                if self._settings.smtp_use_tls:
                    smtp.starttls()
                if self._settings.smtp_username and self._settings.smtp_password:
                    smtp.login(self._settings.smtp_username, self._settings.smtp_password)
                smtp.send_message(msg)
        except Exception as exc:
            raise NotificationTransportError(
                f"SMTP delivery error ({type(exc).__name__}): {redact_secrets(str(exc))[:200]}"
            ) from exc


class N8nNotificationTransport:
    """Optional n8n webhook transport selected when COMMUNICATION_ORCHESTRATOR_MODE=n8n.

    Keeps SmtpNotificationTransport intact for instant rollback to `python` mode.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def send_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        body_text: str,
        body_html: str,
        idempotency_key: str,
    ) -> None:
        from app.features.communications.n8n_client import N8nDispatchError, N8nWebhookClient
        from app.features.communications.schemas import (
            CommunicationEventPayload,
            GrievanceSummaryInfo,
            RecipientInfo,
        )

        client = N8nWebhookClient(self._settings)
        payload = CommunicationEventPayload(
            event_id=f"outbox:{idempotency_key}"[:160],
            event_type="citizen.email.outbox",
            recipient_type="citizen",
            correlation_id=f"corr:{idempotency_key}"[:160],
            recipient=RecipientInfo(
                id=f"email:{recipient_email.strip().lower()}"[:128],
                name="Citizen",
                email=recipient_email.strip().lower(),
                whatsapp_opt_in=False,
            ),
            grievance=GrievanceSummaryInfo(
                id="outbox-email",
                description=sanitize_operational_message(subject, max_len=240),
            ),
            subject_override=subject[:240],
            body_text_override=body_text[:8000],
            body_html_override=body_html[:16000],
            metadata={"source": "notification_outbox", "idempotency_key": idempotency_key},
        )
        try:
            client.dispatch_event(payload)
        except N8nDispatchError as exc:
            raise NotificationTransportError(f"{exc.code}: {exc.detail}") from exc


def _row_to_outbox_item(row: tuple[object, ...]) -> OutboxNotificationItem:
    return OutboxNotificationItem(
        id=row[0],  # type: ignore[arg-type]
        recipient_email=str(row[1]),
        subject=str(row[2]),
        body_text=str(row[3]),
        status=str(row[4]),  # type: ignore[arg-type]
        retry_count=int(row[5]),  # type: ignore[call-overload]
        max_retries=int(row[6]),  # type: ignore[call-overload]
        last_error=str(row[7]) if row[7] is not None else None,
        idempotency_key=str(row[8]),
        next_retry_at=row[9] or datetime.now(UTC),  # type: ignore[arg-type]
        sent_at=row[10],  # type: ignore[arg-type]
        created_at=row[11] or datetime.now(UTC),  # type: ignore[arg-type]
    )


def enqueue_notification(
    actor_id: uuid.UUID,
    payload: EnqueueNotificationRequest,
    settings: Settings,
) -> OutboxNotificationItem:
    """Persist an email notification into the outbox atomically without masking auth/DB errors."""
    outbox_id = uuid.uuid4()
    now = datetime.now(UTC)
    recipient = payload.recipient_email.strip().lower()
    html_content = payload.body_html or f"<p>{html.escape(payload.body_text)}</p>"
    initial_status = "PENDING"

    with open_rls_transaction(actor_id, settings=settings) as conn:
        is_admin, active_dept_ids = require_staff_or_platform_admin(
            conn, actor_id, detail=_STAFF_OUTBOX_AUTH_DETAIL
        )
        if not is_admin and payload.department_id is not None:
            if payload.department_id not in active_dept_ids:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cannot enqueue notifications for an unassigned department.",
                )

        with conn.cursor() as cur:
            try:
                cur.execute(
                    "SELECT 1 FROM app.notification_suppressions WHERE email = %s",
                    (recipient,),
                )
                if cur.fetchone():
                    initial_status = "SUPPRESSED"

                cur.execute(
                    """
                    INSERT INTO app.notification_outbox (
                        id, recipient_email, subject, body_html, body_text,
                        status, retry_count, max_retries, idempotency_key,
                        next_retry_at, created_at, department_id, grievance_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, 0, 5, %s, %s, %s, %s, %s)
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING id, recipient_email, subject, body_text, status,
                              retry_count, max_retries, last_error, idempotency_key,
                              next_retry_at, sent_at, created_at
                    """,
                    (
                        outbox_id,
                        recipient,
                        payload.subject,
                        html_content,
                        payload.body_text,
                        initial_status,
                        payload.idempotency_key,
                        now,
                        now,
                        payload.department_id,
                        payload.grievance_id,
                    ),
                )
                inserted_row = cur.fetchone()
                if inserted_row is not None:
                    return _row_to_outbox_item(inserted_row)

                cur.execute(
                    """
                    SELECT id, recipient_email, subject, body_text, status,
                           retry_count, max_retries, last_error, idempotency_key,
                           next_retry_at, sent_at, created_at
                    FROM app.notification_outbox
                    WHERE idempotency_key = %s
                    LIMIT 1
                    """,
                    (payload.idempotency_key,),
                )
                existing_row = cur.fetchone()
                if existing_row is not None:
                    return _row_to_outbox_item(existing_row)
            except errors.InsufficientPrivilege as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_STAFF_OUTBOX_AUTH_DETAIL,
                ) from exc
            except (errors.ForeignKeyViolation, errors.CheckViolation) as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=str(exc).split("\n")[0],
                ) from exc

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Notification outbox persistence failed without returning a stored row.",
    )


def dispatch_outbox_batch(
    actor_id: uuid.UUID,
    settings: Settings,
    batch_size: int = 25,
    *,
    transport: NotificationTransport | None = None,
) -> OutboxDispatchResponse:
    """Claim pending outbox notifications with SKIP LOCKED and send via configured transport."""
    if transport is not None:
        active_transport = transport
    elif settings.communication_orchestrator_mode == "n8n":
        active_transport = N8nNotificationTransport(settings)
    else:
        active_transport = SmtpNotificationTransport(settings)
    dispatched = 0
    failed = 0
    suppressed = 0
    storage_mode = "persisted"

    claimed_to_send: list[tuple[Any, Any, Any, Any, Any, Any, Any, Any]] = []
    from app.features.operations_intelligence.controls import channel_paused

    # Checked before claiming, so a pause does not use up the retries of waiting messages.
    paused = transport is None and channel_paused(settings, "EMAIL")
    with open_rls_transaction(actor_id, settings=settings) as conn:
        is_admin, active_dept_ids = require_staff_or_platform_admin(
            conn, actor_id, detail=_STAFF_OUTBOX_AUTH_DETAIL
        )
        if paused:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email sending is paused. Waiting messages are kept.",
            )
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT i3_dispatch_sp;")
                if not is_admin and not active_dept_ids:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=_STAFF_OUTBOX_AUTH_DETAIL,
                    )
                if is_admin:
                    cur.execute(
                        """
                        SELECT id, recipient_email, subject, body_html, body_text,
                               retry_count, max_retries, idempotency_key
                        FROM app.notification_outbox
                        WHERE status = 'PENDING' AND next_retry_at <= now()
                        ORDER BY next_retry_at ASC, created_at ASC
                        LIMIT %s
                        FOR UPDATE SKIP LOCKED
                        """,
                        (batch_size,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT id, recipient_email, subject, body_html, body_text,
                               retry_count, max_retries, idempotency_key
                        FROM app.notification_outbox
                        WHERE status = 'PENDING' AND next_retry_at <= now()
                          AND department_id = ANY(%s)
                        ORDER BY next_retry_at ASC, created_at ASC
                        LIMIT %s
                        FOR UPDATE SKIP LOCKED
                        """,
                        (list(active_dept_ids), batch_size),
                    )
                pending_rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT i3_dispatch_sp;")
            except psycopg.errors.UndefinedTable:
                cur.execute("ROLLBACK TO SAVEPOINT i3_dispatch_sp;")
                return OutboxDispatchResponse(
                    dispatched_count=0,
                    failed_count=0,
                    suppressed_count=0,
                    storage_mode="migration_pending",
                )
            except errors.InsufficientPrivilege as exc:
                cur.execute("ROLLBACK TO SAVEPOINT i3_dispatch_sp;")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_STAFF_OUTBOX_AUTH_DETAIL,
                ) from exc

            lease_until = datetime.now(UTC) + timedelta(minutes=5)
            for row in pending_rows:
                m_id, email, subject, body_html, body_text, retries, max_retries, idem_key = row
                cur.execute(
                    "SELECT 1 FROM app.notification_suppressions WHERE email = %s",
                    (email,),
                )
                if cur.fetchone():
                    cur.execute(
                        "UPDATE app.notification_outbox SET status = 'SUPPRESSED' WHERE id = %s",
                        (m_id,),
                    )
                    suppressed += 1
                    continue

                # Push next_retry_at forward to lease row before releasing DB lock during SMTP I/O.
                cur.execute(
                    """
                    UPDATE app.notification_outbox
                    SET next_retry_at = %s
                    WHERE id = %s AND status = 'PENDING'
                    """,
                    (lease_until, m_id),
                )
                claimed_to_send.append(row)

    # F10-06: Perform external SMTP/transport I/O outside any DB row lock / transaction.
    outcomes: list[tuple[str, Any, int, str | None, datetime | None, str | None]] = []
    for row in claimed_to_send:
        m_id, email, subject, body_html, body_text, retries, max_retries, idem_key = row
        try:
            active_transport.send_email(
                recipient_email=str(email),
                subject=str(subject),
                body_text=str(body_text),
                body_html=str(body_html or f"<p>{body_text}</p>"),
                idempotency_key=str(idem_key),
            )
            outcomes.append(("SENT", m_id, int(retries), None, None, None))
            dispatched += 1
        except Exception as exc:
            new_retries = int(retries) + 1
            new_status = "FAILED" if new_retries >= int(max_retries) else "PENDING"
            backoff_seconds = min(3600, (2**new_retries) * 60)
            next_retry = datetime.now(UTC) + timedelta(seconds=backoff_seconds)
            err_text = redact_secrets(str(exc))[:300]
            outcomes.append((new_status, m_id, new_retries, err_text, next_retry, err_text))
            failed += 1

    if outcomes:
        with open_rls_transaction(actor_id, settings=settings) as conn:
            with conn.cursor() as cur:
                for new_status, m_id, new_retries, _, next_retry, err_text in outcomes:
                    if new_status == "SENT":
                        cur.execute(
                            """
                            UPDATE app.notification_outbox
                            SET status = 'SENT', sent_at = now(), last_error = NULL
                            WHERE id = %s
                            """,
                            (m_id,),
                        )
                    else:
                        cur.execute(
                            """
                            UPDATE app.notification_outbox
                            SET retry_count = %s, status = %s, next_retry_at = %s,
                                last_error = %s
                            WHERE id = %s
                            """,
                            (new_retries, new_status, next_retry, err_text, m_id),
                        )

    return OutboxDispatchResponse(
        dispatched_count=dispatched,
        failed_count=failed,
        suppressed_count=suppressed,
        storage_mode=storage_mode,  # type: ignore[arg-type]
    )


def list_outbox_items(
    actor_id: uuid.UUID,
    settings: Settings,
    limit: int = 50,
    *,
    offset: int = 0,
    status_filter: str | None = None,
) -> OutboxListResponse:
    """Retrieve recent notifications from the outbox with accurate SQL total."""
    items: list[OutboxNotificationItem] = []
    total_count = 0
    storage_mode = "persisted"
    clean_limit = max(1, min(200, int(limit)))
    clean_offset = max(0, int(offset))
    clean_status = status_filter.strip().upper() if status_filter else None
    if clean_status and clean_status not in {"PENDING", "SENT", "FAILED", "SUPPRESSED"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid outbox status filter.",
        )

    with open_rls_transaction(actor_id, settings=settings) as conn:
        is_admin, active_dept_ids = require_staff_or_platform_admin(
            conn, actor_id, detail=_STAFF_OUTBOX_AUTH_DETAIL
        )
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT i3_list_outbox_sp;")
                if not is_admin and not active_dept_ids:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=_STAFF_OUTBOX_AUTH_DETAIL,
                    )
                clauses: list[str] = []
                params: list[Any] = []
                if not is_admin:
                    clauses.append("department_id = ANY(%s)")
                    params.append(list(active_dept_ids))
                if clean_status:
                    clauses.append("status = %s")
                    params.append(clean_status)
                where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                cur.execute(
                    f"""
                    SELECT id, recipient_email, subject, body_text, status,
                           retry_count, max_retries, last_error, idempotency_key,
                           next_retry_at, sent_at, created_at,
                           COUNT(*) OVER() AS total_count
                    FROM app.notification_outbox
                    {where_sql}
                    ORDER BY created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    (*params, clean_limit, clean_offset),
                )
                rows = cur.fetchall()
                for r in rows:
                    items.append(_row_to_outbox_item(r))
                    if len(r) > 12 and r[12] is not None:
                        total_count = int(r[12])
                if not rows and clean_offset > 0:
                    cur.execute(
                        f"SELECT COUNT(*) FROM app.notification_outbox {where_sql}",
                        tuple(params),
                    )
                    cnt_row = cur.fetchone()
                    total_count = int(cnt_row[0]) if cnt_row and cnt_row[0] is not None else 0
                elif not total_count and items:
                    total_count = len(items)
                cur.execute("RELEASE SAVEPOINT i3_list_outbox_sp;")
            except psycopg.errors.UndefinedTable:
                cur.execute("ROLLBACK TO SAVEPOINT i3_list_outbox_sp;")
                storage_mode = "migration_pending"
            except errors.InsufficientPrivilege as exc:
                cur.execute("ROLLBACK TO SAVEPOINT i3_list_outbox_sp;")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_STAFF_OUTBOX_AUTH_DETAIL,
                ) from exc

    return OutboxListResponse(items=items, total=total_count, storage_mode=storage_mode)  # type: ignore[arg-type]


def add_suppression_entry(
    actor_id: uuid.UUID,
    payload: SuppressionRequest,
    settings: Settings,
) -> SuppressionResponse:
    """Register an address on the suppression list (platform or department admin only)."""
    clean_email = payload.email.strip().lower()
    storage_mode = "persisted"

    with open_rls_transaction(actor_id, settings=settings) as conn:
        require_governance_admin(
            conn, actor_id, detail=_SUPPRESSION_WRITE_AUTH_DETAIL
        )
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT i3_suppress_sp;")
                cur.execute(
                    """
                    INSERT INTO app.notification_suppressions (email, reason)
                    VALUES (%s, %s)
                    ON CONFLICT (email) DO UPDATE SET reason = EXCLUDED.reason
                    """,
                    (clean_email, payload.reason),
                )
                cur.execute("RELEASE SAVEPOINT i3_suppress_sp;")
            except psycopg.errors.UndefinedTable as exc:
                cur.execute("ROLLBACK TO SAVEPOINT i3_suppress_sp;")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=(
                        "Notification suppressions table is not provisioned on this database. "
                        "Apply pending notification migrations before modifying suppressions."
                    ),
                ) from exc
            except errors.InsufficientPrivilege as exc:
                cur.execute("ROLLBACK TO SAVEPOINT i3_suppress_sp;")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_SUPPRESSION_WRITE_AUTH_DETAIL,
                ) from exc
            except errors.CheckViolation as exc:
                cur.execute("ROLLBACK TO SAVEPOINT i3_suppress_sp;")
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=str(exc).split("\n")[0],
                ) from exc

    return SuppressionResponse(
        email=clean_email,
        reason=payload.reason,
        is_suppressed=True,
        storage_mode=storage_mode,  # type: ignore[arg-type]
    )


def list_suppression_entries(
    actor_id: uuid.UUID,
    settings: Settings,
    limit: int = 100,
) -> SuppressionListResponse:
    """List persisted email suppression entries for authorized staff/administrators."""
    items: list[SuppressionRecord] = []
    storage_mode = "persisted"

    with open_rls_transaction(actor_id, settings=settings) as conn:
        require_staff_or_platform_admin(conn, actor_id, detail=_STAFF_OUTBOX_AUTH_DETAIL)
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT i3_list_supp_sp;")
                cur.execute(
                    """
                    SELECT email, reason, created_at
                    FROM app.notification_suppressions
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
                for r in cur.fetchall():
                    items.append(
                        SuppressionRecord(
                            email=str(r[0]),
                            reason=str(r[1]),
                            created_at=r[2] or datetime.now(UTC),
                        )
                    )
                cur.execute("RELEASE SAVEPOINT i3_list_supp_sp;")
            except psycopg.errors.UndefinedTable:
                cur.execute("ROLLBACK TO SAVEPOINT i3_list_supp_sp;")
                storage_mode = "migration_pending"
            except errors.InsufficientPrivilege as exc:
                cur.execute("ROLLBACK TO SAVEPOINT i3_list_supp_sp;")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=_STAFF_OUTBOX_AUTH_DETAIL,
                ) from exc

    return SuppressionListResponse(
        items=items,
        total=len(items),
        storage_mode=storage_mode,  # type: ignore[arg-type]
    )
