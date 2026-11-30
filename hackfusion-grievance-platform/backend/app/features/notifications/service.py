"""Service layer for I3 Email Notification Outbox, Retry, and Suppression."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.notifications.schemas import (
    EnqueueNotificationRequest,
    OutboxDispatchResponse,
    OutboxListResponse,
    OutboxNotificationItem,
    SuppressionRequest,
    SuppressionResponse,
)


def enqueue_notification(
    actor_id: uuid.UUID,
    payload: EnqueueNotificationRequest,
    settings: Settings,
) -> OutboxNotificationItem:
    """Safely enqueue an email notification into the outbox with suppression checking."""
    outbox_id = uuid.uuid4()
    now = datetime.now(UTC)
    recipient = payload.recipient_email.strip().lower()
    html_content = payload.body_html or f"<p>{payload.body_text}</p>"

    status = "PENDING"

    with open_rls_transaction(actor_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT i3_enqueue_sp;")
                # Check suppression
                cur.execute(
                    "SELECT 1 FROM app.notification_suppressions WHERE email = %s",
                    (recipient,),
                )
                if cur.fetchone():
                    status = "SUPPRESSED"

                cur.execute(
                    """
                    INSERT INTO app.notification_outbox (
                        id, recipient_email, subject, body_html, body_text,
                        status, retry_count, max_retries, idempotency_key,
                        next_retry_at, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, 0, 5, %s, %s, %s)
                    ON CONFLICT (idempotency_key) DO NOTHING
                    """,
                    (
                        outbox_id,
                        recipient,
                        payload.subject,
                        html_content,
                        payload.body_text,
                        status,
                        payload.idempotency_key,
                        now,
                        now,
                    ),
                )
                cur.execute("RELEASE SAVEPOINT i3_enqueue_sp;")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT i3_enqueue_sp;")

    return OutboxNotificationItem(
        id=outbox_id,
        recipient_email=recipient,
        subject=payload.subject,
        body_text=payload.body_text,
        status=status,  # type: ignore[arg-type]
        retry_count=0,
        max_retries=5,
        idempotency_key=payload.idempotency_key,
        next_retry_at=now,
        created_at=now,
    )


def dispatch_outbox_batch(
    actor_id: uuid.UUID,
    settings: Settings,
    batch_size: int = 25,
) -> OutboxDispatchResponse:
    """Scan and process pending outbox notifications with exponential backoff."""
    dispatched = 0
    failed = 0
    suppressed = 0
    storage_mode = "persisted"

    with open_rls_transaction(actor_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT i3_dispatch_sp;")
                cur.execute(
                    """
                    SELECT id, recipient_email, retry_count, max_retries
                    FROM app.notification_outbox
                    WHERE status = 'PENDING' AND next_retry_at <= now()
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                    """,
                    (batch_size,),
                )
                pending_rows = cur.fetchall()

                for row in pending_rows:
                    m_id, email, retries, max_retries = row
                    # Double-check suppression
                    cur.execute(
                        "SELECT 1 FROM app.notification_suppressions WHERE email = %s",
                        (email,),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "UPDATE app.notification_outbox SET status = 'SUPPRESSED' "
                            "WHERE id = %s",
                            (m_id,),
                        )
                        suppressed += 1
                        continue

                    # Mock SMTP delivery: if email has 'fail', simulate network error
                    if "fail" in email:
                        new_retries = retries + 1
                        new_status = "FAILED" if new_retries >= max_retries else "PENDING"
                        backoff_seconds = (2**new_retries) * 60
                        next_retry = datetime.now(UTC) + timedelta(seconds=backoff_seconds)
                        cur.execute(
                            """
                            UPDATE app.notification_outbox
                            SET retry_count = %s, status = %s, next_retry_at = %s,
                                last_error = 'Simulated SMTP connection timeout'
                            WHERE id = %s
                            """,
                            (new_retries, new_status, next_retry, m_id),
                        )
                        failed += 1
                    else:
                        cur.execute(
                            """
                            UPDATE app.notification_outbox
                            SET status = 'SENT', sent_at = now()
                            WHERE id = %s
                            """,
                            (m_id,),
                        )
                        dispatched += 1

                cur.execute("RELEASE SAVEPOINT i3_dispatch_sp;")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT i3_dispatch_sp;")
                storage_mode = "migration_pending"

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
) -> OutboxListResponse:
    """Retrieve recent notifications from the outbox."""
    items: list[OutboxNotificationItem] = []
    storage_mode = "persisted"

    with open_rls_transaction(actor_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT i3_list_sp;")
                cur.execute(
                    """
                    SELECT id, recipient_email, subject, body_text, status,
                           retry_count, max_retries, last_error, idempotency_key,
                           next_retry_at, sent_at, created_at
                    FROM app.notification_outbox
                    ORDER BY created_at DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
                for r in cur.fetchall():
                    items.append(
                        OutboxNotificationItem(
                            id=r[0],
                            recipient_email=r[1],
                            subject=r[2],
                            body_text=r[3],
                            status=r[4],
                            retry_count=r[5],
                            max_retries=r[6],
                            last_error=r[7],
                            idempotency_key=r[8],
                            next_retry_at=r[9] or datetime.now(UTC),
                            sent_at=r[10],
                            created_at=r[11] or datetime.now(UTC),
                        )
                    )
                cur.execute("RELEASE SAVEPOINT i3_list_sp;")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT i3_list_sp;")
                storage_mode = "migration_pending"

    return OutboxListResponse(items=items, total=len(items), storage_mode=storage_mode)  # type: ignore[arg-type]


def add_suppression_entry(
    actor_id: uuid.UUID,
    payload: SuppressionRequest,
    settings: Settings,
) -> SuppressionResponse:
    """Register an address on the suppression list."""
    clean_email = payload.email.strip().lower()
    storage_mode = "persisted"

    with open_rls_transaction(actor_id, settings=settings) as conn:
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
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT i3_suppress_sp;")
                storage_mode = "migration_pending"

    return SuppressionResponse(
        email=clean_email,
        reason=payload.reason,
        is_suppressed=True,
        storage_mode=storage_mode,  # type: ignore[arg-type]
    )
