"""Phase 1A migration security contract tests + isolated localhost-only PostgreSQL RLS tests.

SAFETY GUARANTEE:
- Live integration tests execute ONLY when `ISOLATED_TEST_DATABASE_URL` is set AND its host is
  strictly `127.0.0.1` or `localhost`. Any remote/hosted URL is immediately refused.
- Static SQL invariant tests always run without touching any database.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MIG_1A = (
    REPO_ROOT / "supabase/migrations/20261229000200_production_comms_rls_and_outbox_hardening.sql"
)
MIG_1B = REPO_ROOT / "supabase/migrations/20261229000300_force_rls_live_tables_hardening.sql"


def _isolated_localhost_dsn() -> str | None:
    dsn = (os.getenv("ISOLATED_TEST_DATABASE_URL") or "").strip()
    if not dsn:
        return None
    parsed = urlparse(dsn)
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise RuntimeError(
            f"Refusing non-local ISOLATED_TEST_DATABASE_URL host={parsed.hostname!r}. "
            "Phase 1A tests must NEVER run against hosted Supabase."
        )
    return dsn


# ---------------------------------------------------------------------------
# Always-run deterministic SQL & governance contract tests
# ---------------------------------------------------------------------------
def test_phase1a_sql_security_invariants() -> None:
    assert MIG_1A.is_file()
    sql = MIG_1A.read_text(encoding="utf-8")
    upper = sql.upper()

    # Zero duplicate tables and zero artificial data inserts
    assert "CREATE TABLE" not in upper
    assert "INSERT INTO APP.STAFF_ASSIGNMENTS" not in upper
    assert "INSERT INTO APP.USER_PROFILES" not in upper

    # Mailbox secret tables locked down with REVOKE + ENABLE + FORCE RLS
    assert "app.department_mailbox_secrets" in sql
    assert "app.department_mailbox_oauth_states" in sql
    assert "REVOKE ALL ON TABLE %s FROM PUBLIC, anon, authenticated" in sql
    assert "ALTER TABLE %s ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE %s FORCE ROW LEVEL SECURITY" in sql

    # outbox_events stays strictly backend-worker-only (no anon/authenticated grants)
    assert "REVOKE ALL ON TABLE app.outbox_events FROM PUBLIC, anon, authenticated" in sql
    assert (
        "GRANT SELECT, INSERT, UPDATE ON TABLE app.outbox_events TO loksuno_service_worker" in sql
    )
    assert "GRANT SELECT ON TABLE app.outbox_events TO authenticated" not in sql
    assert "outbox_events_worker_access" in sql

    # consent_records worker SELECT access
    assert "GRANT SELECT ON TABLE app.consent_records TO loksuno_service_worker" in sql
    assert "consent_records_worker_select" in sql

    # Minimal contact resolver RPC hardened against untrusted callers
    assert "CREATE OR REPLACE FUNCTION app.resolve_notification_contact(p_user_id uuid)" in sql
    assert "SECURITY DEFINER" in sql
    assert "SET search_path = ''" in sql
    assert "current_setting('app.execution_context', true) IS DISTINCT FROM 'backend_worker'" in sql
    assert "u.email IS NOT NULL AND lower(ns.email) = lower(u.email::text)" in sql
    assert (
        "GRANT EXECUTE ON FUNCTION app.resolve_notification_contact(uuid) TO loksuno_service_worker"
        in sql
    )

    # Approved Option A role taxonomy restored without creating fake users
    assert "staff_assignments_role_check" in sql
    assert "CHECK (role IN ('officer', 'supervisor', 'admin'))" in sql

    # Bulk 28-table FORCE RLS remains isolated inside Phase 1B (NOT mixed into 1A)
    assert "app.work_orders" not in sql
    assert "app.work_orders" in MIG_1B.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Isolated PostgreSQL execution & RLS tests (require local Docker/Postgres)
# ---------------------------------------------------------------------------
@pytest.fixture
def isolated_conn() -> Any:
    dsn = _isolated_localhost_dsn()
    if not dsn:
        pytest.skip(
            "ISOLATED_TEST_DATABASE_URL not set (Docker Desktop engine is stopped). "
            "Start local Supabase/Postgres and pass a 127.0.0.1 DSN to execute Phase 1A RLS tests."
        )
    with psycopg.connect(dsn, autocommit=False) as conn:
        yield conn
        conn.rollback()


def test_phase1a_applies_and_enforces_rls_in_isolated_clone(isolated_conn: Any) -> None:
    sql_1a = MIG_1A.read_text(encoding="utf-8")
    with isolated_conn.cursor() as cur:
        cur.execute(sql_1a)
        # Re-apply once to prove idempotency
        cur.execute(sql_1a)

        # Verify mailbox secrets & oauth states have BOTH relrowsecurity and relforcerowsecurity
        cur.execute(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app'
              AND c.relname IN (
                  'department_mailbox_secrets',
                  'department_mailbox_oauth_states',
                  'outbox_events'
              )
            ORDER BY c.relname
            """
        )
        rows = cur.fetchall()
        assert rows
        for name, rls, force in rows:
            assert rls is True, f"RLS disabled on {name}"
            assert force is True, f"FORCE RLS missing on {name}"

        # Verify Option A CHECK permits 'supervisor'
        cur.execute(
            """
            SELECT pg_get_constraintdef(con.oid)
            FROM pg_constraint con
            JOIN pg_class c ON c.oid = con.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app'
              AND c.relname = 'staff_assignments'
              AND con.conname = 'staff_assignments_role_check'
            """
        )
        chk = cur.fetchone()
        assert chk is not None and "supervisor" in str(chk[0])

        # Verify RPC refuses calls without backend_worker context (use savepoint so TX stays open)
        cur.execute("SELECT set_config('app.execution_context', '', true)")
        cur.execute("SAVEPOINT sp_rpc_deny")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            cur.execute(
                "SELECT * FROM app.resolve_notification_contact("
                "'00000000-0000-0000-0000-000000000000')"
            )
        cur.execute("ROLLBACK TO SAVEPOINT sp_rpc_deny")

        # Verify privileges: anon & authenticated have NO access to outbox_events or RPC
        assert not cur.execute(
            "SELECT has_table_privilege('anon', 'app.outbox_events', 'SELECT')"
        ).fetchone()[0]
        assert not cur.execute(
            "SELECT has_table_privilege('authenticated', 'app.outbox_events', 'SELECT')"
        ).fetchone()[0]
        assert not cur.execute(
            "SELECT has_function_privilege("
            "'authenticated', 'app.resolve_notification_contact(uuid)', 'EXECUTE')"
        ).fetchone()[0]
        assert cur.execute(
            "SELECT has_table_privilege("
            "'loksuno_service_worker', 'app.outbox_events', 'SELECT,INSERT,UPDATE')"
        ).fetchone()[0]
        assert cur.execute(
            "SELECT has_table_privilege('loksuno_service_worker', 'app.consent_records', 'SELECT')"
        ).fetchone()[0]
        assert cur.execute(
            "SELECT has_function_privilege("
            "'loksuno_service_worker', 'app.resolve_notification_contact(uuid)', 'EXECUTE')"
        ).fetchone()[0]
