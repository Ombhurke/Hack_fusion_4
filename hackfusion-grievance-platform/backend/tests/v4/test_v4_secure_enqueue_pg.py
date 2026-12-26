"""Real PostgreSQL integration tests for `app.enqueue_v4_workflow_step` under RLS."""

from __future__ import annotations

from uuid import UUID, uuid4

import psycopg
import pytest

from app.core.config import get_settings
from app.core.database import open_backend_service_transaction, open_rls_transaction


def _load_sample_grievance() -> tuple[UUID, UUID, str, str]:
    settings = get_settings()
    if not settings.database_url:
        pytest.skip("DATABASE_URL not configured")
    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT g.id, g.citizen_user_id, g.tracking_ref, d.source_department_id
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.v4_workflow_threads t ON t.grievance_id = g.id
            WHERE t.id IS NULL
            ORDER BY g.created_at DESC
            LIMIT 1
            """
        ).fetchone()
    if row is None:
        pytest.skip("No grievance without an existing v4_workflow_threads row available")
    return UUID(str(row[0])), UUID(str(row[1])), str(row[2]), str(row[3])


def test_authenticated_owner_enqueues_once_and_rolls_back_atomically() -> None:
    """Owner enqueues under `authenticated` RLS, retries are idempotent, rollback leaves 0 rows."""
    settings = get_settings()
    gid, owner_id, _ref, dept_code = _load_sample_grievance()
    idem_key = f"v4:pgtest:{gid}:{uuid4().hex[:8]}"

    with open_rls_transaction(owner_id, settings=settings, role="authenticated") as conn:
        conn.execute("SAVEPOINT sp_owner_enqueue")
        try:
            # First call succeeds and creates thread + job atomically.
            first = conn.execute(
                """
                SELECT thread_id, workflow_job_id, workflow_epoch, department_code,
                       pinned_graph_revision, published_revision_id, was_enqueued
                FROM app.enqueue_v4_workflow_step(%s::uuid, %s)
                """,
                (str(gid), idem_key),
            ).fetchone()
            assert first is not None
            thread_id, job_id, epoch, out_dept, graph_rev, _pub_rev_id, was_enqueued = first
            assert thread_id is not None
            assert job_id is not None
            assert epoch >= 1
            assert out_dept == dept_code
            assert graph_rev == "v4-a03-investigation-v1"
            assert was_enqueued is True

            # Repeat with same key -> idempotent, zero duplicates.
            second = conn.execute(
                """
                SELECT thread_id, workflow_job_id, was_enqueued
                FROM app.enqueue_v4_workflow_step(%s::uuid, %s)
                """,
                (str(gid), idem_key),
            ).fetchone()
            assert second == (thread_id, job_id, False)

            # Repeat with different key while PENDING -> still returns existing job.
            third = conn.execute(
                """
                SELECT thread_id, workflow_job_id, was_enqueued
                FROM app.enqueue_v4_workflow_step(%s::uuid, %s)
                """,
                (str(gid), f"{idem_key}:retry2"),
            ).fetchone()
            assert third == (thread_id, job_id, False)
        finally:
            conn.execute("ROLLBACK TO SAVEPOINT sp_owner_enqueue")

    # Confirm rollback left zero committed thread/job rows.
    with open_backend_service_transaction(settings) as conn:
        t_cnt = conn.execute(
            "SELECT count(*) FROM app.v4_workflow_threads WHERE grievance_id = %s::uuid",
            (str(gid),),
        ).fetchone()[0]
        j_cnt = conn.execute(
            "SELECT count(*) FROM app.workflow_jobs WHERE idempotency_key LIKE %s",
            (f"{idem_key}%",),
        ).fetchone()[0]
        assert t_cnt == 0
        assert j_cnt == 0


def test_authenticated_non_owner_and_spoofed_worker_context_denied() -> None:
    """Unrelated citizen is denied even if spoofing `app.execution_context='backend_worker'`."""
    settings = get_settings()
    gid, owner_id, _ref, _dept_code = _load_sample_grievance()
    other_user = UUID("00000000-0000-4000-8000-000000000099")
    assert other_user != owner_id

    with open_rls_transaction(other_user, settings=settings, role="authenticated") as conn:
        conn.execute("SAVEPOINT sp_non_owner")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "SELECT * FROM app.enqueue_v4_workflow_step(%s::uuid, %s)",
                (str(gid), f"v4:deny:{uuid4().hex[:8]}"),
            )
        conn.execute("ROLLBACK TO SAVEPOINT sp_non_owner")

        # Attempt to spoof backend_worker GUC while remaining authenticated role.
        conn.execute("SAVEPOINT sp_spoof")
        conn.execute("SELECT set_config('app.execution_context', 'backend_worker', true)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "SELECT * FROM app.enqueue_v4_workflow_step(%s::uuid, %s)",
                (str(gid), f"v4:spoof:{uuid4().hex[:8]}"),
            )
        conn.execute("ROLLBACK TO SAVEPOINT sp_spoof")


def test_authenticated_cannot_write_v4_tables_directly_or_pass_bad_inputs() -> None:
    """Direct table writes stay revoked; invalid idempotency key and missing case fail cleanly."""
    settings = get_settings()
    gid, owner_id, _ref, _dept_code = _load_sample_grievance()

    with open_rls_transaction(owner_id, settings=settings, role="authenticated") as conn:
        conn.execute("SAVEPOINT sp_direct_thread")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                INSERT INTO app.v4_workflow_threads (case_id, pinned_graph_revision)
                VALUES (%s, 'v4-a03-investigation-v1')
                """,
                (f"bad-{uuid4().hex[:8]}",),
            )
        conn.execute("ROLLBACK TO SAVEPOINT sp_direct_thread")

        conn.execute("SAVEPOINT sp_direct_job")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                """
                INSERT INTO app.workflow_jobs (job_type, idempotency_key)
                VALUES ('v4_durable_workflow_step', %s)
                """,
                (f"bad-{uuid4().hex[:8]}",),
            )
        conn.execute("ROLLBACK TO SAVEPOINT sp_direct_job")

        conn.execute("SAVEPOINT sp_blank_key")
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute(
                "SELECT * FROM app.enqueue_v4_workflow_step(%s::uuid, '   ')",
                (str(gid),),
            )
        conn.execute("ROLLBACK TO SAVEPOINT sp_blank_key")

        conn.execute("SAVEPOINT sp_missing_case")
        with pytest.raises(psycopg.errors.NoDataFound):
            conn.execute(
                "SELECT * FROM app.enqueue_v4_workflow_step(%s::uuid, %s)",
                (str(uuid4()), f"v4:missing:{uuid4().hex[:8]}"),
            )
        conn.execute("ROLLBACK TO SAVEPOINT sp_missing_case")


def test_worker_reconcile_rpc_idempotent_under_service_role() -> None:
    """Trusted `loksuno_service_worker` can reconcile a missing V4 step idempotently."""
    settings = get_settings()
    gid, _owner_id, _ref, dept_code = _load_sample_grievance()
    idem_key = f"v4:reconcile-test:{gid}:{uuid4().hex[:8]}"

    with open_backend_service_transaction(settings) as conn:
        conn.execute("SAVEPOINT sp_worker_reconcile")
        try:
            r1 = conn.execute(
                """
                SELECT thread_id, workflow_job_id, department_code, was_enqueued
                FROM app.enqueue_v4_workflow_step(%s::uuid, %s)
                """,
                (str(gid), idem_key),
            ).fetchone()
            assert r1 is not None and r1[2] == dept_code and r1[3] is True

            r2 = conn.execute(
                """
                SELECT thread_id, workflow_job_id, department_code, was_enqueued
                FROM app.enqueue_v4_workflow_step(%s::uuid, %s)
                """,
                (str(gid), idem_key),
            ).fetchone()
            assert r2 == (r1[0], r1[1], dept_code, False)
        finally:
            conn.execute("ROLLBACK TO SAVEPOINT sp_worker_reconcile")
