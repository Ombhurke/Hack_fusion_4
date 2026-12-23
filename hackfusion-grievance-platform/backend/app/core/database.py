"""Transaction-local PostgreSQL RLS context helpers for FastAPI runtime access."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager

import psycopg

from app.core.config import Settings, get_settings

_CONNECT_TIMEOUT_SECONDS = 15
_TRANSIENT_SETUP_RETRIES = 2


@contextmanager
def _open_prepared_transaction(
    database_url: str,
    setup_fn: Callable[[psycopg.Connection], None],
) -> Iterator[psycopg.Connection]:
    """Open a DB transaction with a single retry on transient setup-time disconnects.

    Retries strictly on ``psycopg.OperationalError`` raised while connecting or running
    the transaction-local role/claim preamble. Never retries after yielding to callers,
    so application queries and mutations are never double-executed.
    """
    stack: ExitStack | None = None
    conn: psycopg.Connection | None = None
    for attempt in range(_TRANSIENT_SETUP_RETRIES):
        attempt_stack = ExitStack()
        try:
            attempt_conn = attempt_stack.enter_context(
                psycopg.connect(database_url, connect_timeout=_CONNECT_TIMEOUT_SECONDS)
            )
            attempt_stack.enter_context(attempt_conn.transaction())
            setup_fn(attempt_conn)
            stack = attempt_stack
            conn = attempt_conn
            break
        except psycopg.OperationalError:
            attempt_stack.close()
            if attempt == _TRANSIENT_SETUP_RETRIES - 1:
                raise
            time.sleep(0.15)
        except BaseException:
            attempt_stack.close()
            raise
    assert stack is not None and conn is not None
    with stack:
        yield conn


@contextmanager
def open_rls_transaction(
    user_id: uuid.UUID,
    settings: Settings | None = None,
    role: str = "authenticated",
) -> Iterator[psycopg.Connection]:
    """Open a restricted runtime DB transaction with transaction-local identity context.

    Uses DATABASE_URL (which must connect as a non-superuser, NOBYPASSRLS role such as
    hackfusion_app), switches via `SET LOCAL ROLE`, and applies `set_config(..., true)` so
    pooled connections never retain a previous request's identity context.
    """
    if role not in {"anon", "authenticated"}:
        raise ValueError(f"Unsupported PostgreSQL RLS runtime role: {role}")

    cfg = settings or get_settings()
    if not cfg.database_url:
        raise RuntimeError("DATABASE_URL is not configured for runtime database access.")

    def _setup(conn: psycopg.Connection) -> None:
        conn.execute(f"SET LOCAL ROLE {role}")
        conn.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (str(user_id),))
        conn.execute(
            "SELECT set_config('request.jwt.claim.role', %s, true)",
            (role,),
        )

    with _open_prepared_transaction(cfg.database_url, _setup) as conn:
        yield conn


@contextmanager
def open_backend_service_transaction(
    settings: Settings | None = None,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> Iterator[psycopg.Connection]:
    """Open a server-only transaction for trusted backend tasks (webhooks & workers).

    Activates transaction-local `app.execution_context = 'backend_worker'` and switches to
    `loksuno_service_worker` (NOSUPERUSER, NOBYPASSRLS) when provisioned so restricted
    NOINHERIT application roles never run with ambient or bypassed privileges.
    """
    cfg = settings or get_settings()
    if not cfg.database_url:
        raise RuntimeError("DATABASE_URL is not configured for runtime database access.")

    def _setup(conn: psycopg.Connection) -> None:
        conn.execute(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
                    EXECUTE 'SET LOCAL ROLE loksuno_service_worker';
                END IF;
            END
            $$;
            """
        )
        conn.execute("SELECT set_config('app.execution_context', 'backend_worker', true)")
        if actor_user_id is not None:
            conn.execute(
                "SELECT set_config('request.jwt.claim.sub', %s, true)",
                (str(actor_user_id),),
            )

    with _open_prepared_transaction(cfg.database_url, _setup) as conn:
        yield conn
