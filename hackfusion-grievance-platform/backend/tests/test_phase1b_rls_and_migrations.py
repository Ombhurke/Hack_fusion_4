"""Phase 1B migration invariants + 6-point isolated localhost-only PostgreSQL RLS matrix.

SAFETY GUARANTEE:
- Live integration tests execute ONLY when `ISOLATED_TEST_DATABASE_URL` is set AND its host is
  strictly `127.0.0.1` or `localhost`. Any remote/hosted URL is immediately refused.
- All schema fixtures for the 10 live-only baseline tables run strictly inside a transaction
  that ends in `ROLLBACK` — zero changes persist to local Postgres and `supabase/migrations/`
  is never modified.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MIG_1A = (
    REPO_ROOT
    / "supabase/migrations/20261229000200_production_comms_rls_and_outbox_hardening.sql"
)
MIG_1B = REPO_ROOT / "supabase/migrations/20261229000300_force_rls_live_tables_hardening.sql"

PHASE_1B_TABLES = [
    "citizen_contact_verifications",
    "contractor_assignments",
    "contractor_communication_logs",
    "contractor_completion_evidence",
    "execution_trace_shares",
    "field_contact_document_versions",
    "field_contact_documents",
    "field_contacts",
    "field_visit_schedule_history",
    "field_visit_schedules",
    "field_work_communications",
    "field_work_tasks",
    "grievance_disputes",
    "grievance_messages",
    "grievance_priority_decisions",
    "grievance_resolution_feedback",
    "public_policy_knowledge_versions",
    "public_policy_notifications",
    "public_policy_review_items",
    "public_policy_sources",
    "public_policy_subscribers",
    "public_rate_limit_windows",
    "public_rate_limits",
    "public_safety_assets",
    "public_security_events",
    "report_export_jobs",
    "work_order_history",
    "work_orders",
]

# Minimal rollback-only DDL mirroring supabase/baselines/20261229_live_only_catalog_baseline.txt
# for the 10 live-only tables missing from repo migrations, so Phase 1B verifies all 28/28 tables.
_LIVE_ONLY_BASELINE_DDL = """
ALTER TABLE app.field_contacts
    ADD COLUMN IF NOT EXISTS whatsapp_phone text,
    ADD COLUMN IF NOT EXISTS whatsapp_phone_valid boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS whatsapp_opt_in_status text NOT NULL DEFAULT 'unknown',
    ADD COLUMN IF NOT EXISTS availability_status text NOT NULL DEFAULT 'AVAILABLE';

CREATE TABLE IF NOT EXISTS app.citizen_contact_verifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    channel text NOT NULL CHECK (channel IN ('email', 'phone')),
    target_value_normalized text NOT NULL,
    status text NOT NULL DEFAULT 'PENDING',
    created_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.citizen_contact_verifications FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.citizen_contact_verifications TO loksuno_service_worker;
ALTER TABLE app.citizen_contact_verifications ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS citizen_contact_verif_self_select ON app.citizen_contact_verifications;
CREATE POLICY citizen_contact_verif_self_select ON app.citizen_contact_verifications
    FOR SELECT TO authenticated USING (user_id = app.current_actor_id());
DROP POLICY IF EXISTS citizen_contact_verif_worker_all ON app.citizen_contact_verifications;
CREATE POLICY citizen_contact_verif_worker_all ON app.citizen_contact_verifications
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.field_visit_schedules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    scheduled_date date NOT NULL,
    time_window_start time NOT NULL,
    time_window_end time NOT NULL CHECK (time_window_end > time_window_start),
    assigned_officer_id uuid REFERENCES auth.users(id) ON DELETE SET NULL,
    contractor_contact_id uuid REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    schedule_status text NOT NULL DEFAULT 'SCHEDULED',
    created_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    updated_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.field_visit_schedules FROM PUBLIC, anon;
GRANT SELECT, INSERT, UPDATE ON TABLE app.field_visit_schedules TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.field_visit_schedules TO loksuno_service_worker;
ALTER TABLE app.field_visit_schedules ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS field_visit_schedules_dept_access ON app.field_visit_schedules;
CREATE POLICY field_visit_schedules_dept_access ON app.field_visit_schedules
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.department_id = field_visit_schedules.department_id
              AND sa.is_active = true
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.department_id = field_visit_schedules.department_id
              AND sa.is_active = true
        )
    );
DROP POLICY IF EXISTS field_visit_schedules_worker_access ON app.field_visit_schedules;
CREATE POLICY field_visit_schedules_worker_access ON app.field_visit_schedules
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.field_visit_schedule_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    schedule_id uuid NOT NULL REFERENCES app.field_visit_schedules(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    action text NOT NULL,
    new_date date NOT NULL,
    new_window_start time NOT NULL,
    new_window_end time NOT NULL,
    changed_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    actor_role text NOT NULL CHECK (actor_role IN ('officer', 'admin')),
    created_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.field_visit_schedule_history FROM PUBLIC, anon;
GRANT SELECT, INSERT ON TABLE app.field_visit_schedule_history TO authenticated;
GRANT SELECT, INSERT ON TABLE app.field_visit_schedule_history TO loksuno_service_worker;
ALTER TABLE app.field_visit_schedule_history ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS field_visit_schedule_history_dept_select ON app.field_visit_schedule_history;
CREATE POLICY field_visit_schedule_history_dept_select ON app.field_visit_schedule_history
    FOR SELECT TO authenticated
    USING (EXISTS (SELECT 1 FROM app.field_visit_schedules s WHERE s.id = schedule_id));
DROP POLICY IF EXISTS field_visit_schedule_history_worker_all ON app.field_visit_schedule_history;
CREATE POLICY field_visit_schedule_history_worker_all ON app.field_visit_schedule_history
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.contractor_assignments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    contractor_contact_id uuid NOT NULL REFERENCES app.field_contacts(id) ON DELETE RESTRICT,
    field_visit_schedule_id uuid REFERENCES app.field_visit_schedules(id) ON DELETE SET NULL,
    assigned_by_officer_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    assignment_status text NOT NULL DEFAULT 'PENDING_CONFIRMATION'
        CHECK (assignment_status IN (
            'PENDING_CONFIRMATION','ACCEPTED','REJECTED','EXPIRED',
            'IN_PROGRESS','COMPLETED','REASSIGNED','CANCELLED'
        )),
    work_instructions text NOT NULL CHECK (char_length(btrim(work_instructions)) >= 5),
    visit_date date NOT NULL,
    visit_window_start time NOT NULL,
    visit_window_end time NOT NULL CHECK (visit_window_end > visit_window_start),
    resolution_deadline timestamptz NOT NULL,
    confirmation_deadline timestamptz NOT NULL,
    confirmation_token_hash text NOT NULL,
    confirmation_decision_note text,
    confirmed_at timestamptz,
    started_at timestamptz,
    completed_at timestamptz,
    reassigned_from_id uuid REFERENCES app.contractor_assignments(id) ON DELETE SET NULL,
    phone_fallback_attempts integer NOT NULL DEFAULT 0,
    phone_fallback_max_attempts integer NOT NULL DEFAULT 2,
    phone_fallback_next_at timestamptz,
    phone_fallback_last_status text,
    idempotency_key text UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.contractor_assignments FROM PUBLIC, anon;
GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_assignments TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_assignments TO loksuno_service_worker;
ALTER TABLE app.contractor_assignments ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS contractor_assignments_staff_access ON app.contractor_assignments;
CREATE POLICY contractor_assignments_staff_access ON app.contractor_assignments
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.department_id = contractor_assignments.department_id
              AND sa.is_active = true
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.department_id = contractor_assignments.department_id
              AND sa.is_active = true
        )
    );
DROP POLICY IF EXISTS contractor_assignments_worker_access ON app.contractor_assignments;
CREATE POLICY contractor_assignments_worker_access ON app.contractor_assignments
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.contractor_communication_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id uuid REFERENCES app.contractor_assignments(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    audience text NOT NULL CHECK (audience IN ('CONTRACTOR', 'CITIZEN', 'OFFICER')),
    channel text NOT NULL CHECK (channel IN ('EMAIL', 'WHATSAPP', 'PHONE_CALL', 'IN_APP')),
    event_stage text NOT NULL,
    recipient_masked text NOT NULL,
    subject text,
    body_preview text NOT NULL,
    delivery_status text NOT NULL CHECK (delivery_status IN (
        'QUEUED','SENT','DELIVERED','FAILED',
        'PROVIDER_NOT_CONFIGURED','SKIPPED_SANDBOX_POLICY','RECEIVED'
    )),
    provider_name text,
    provider_message_sid text,
    error_code text,
    error_detail text,
    retry_count integer NOT NULL DEFAULT 0,
    idempotency_key text NOT NULL UNIQUE,
    attempted_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.contractor_communication_logs FROM PUBLIC, anon;
GRANT SELECT, INSERT ON TABLE app.contractor_communication_logs TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_communication_logs TO loksuno_service_worker;
ALTER TABLE app.contractor_communication_logs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS contractor_comm_logs_staff_access ON app.contractor_communication_logs;
CREATE POLICY contractor_comm_logs_staff_access ON app.contractor_communication_logs
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id
            WHERE g.id = contractor_communication_logs.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
        )
    );
DROP POLICY IF EXISTS contractor_comm_logs_worker_access ON app.contractor_communication_logs;
CREATE POLICY contractor_comm_logs_worker_access ON app.contractor_communication_logs
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.contractor_completion_evidence (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id uuid NOT NULL REFERENCES app.contractor_assignments(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    storage_bucket text NOT NULL,
    storage_object_key text NOT NULL,
    original_filename text NOT NULL,
    verified_mime_type text NOT NULL,
    file_size_bytes integer NOT NULL,
    sha256 text NOT NULL,
    verification_status text NOT NULL DEFAULT 'PENDING_REVIEW',
    submitted_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.contractor_completion_evidence FROM PUBLIC, anon;
GRANT SELECT, INSERT ON TABLE app.contractor_completion_evidence TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_completion_evidence TO loksuno_service_worker;
ALTER TABLE app.contractor_completion_evidence ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS contractor_completion_ev_worker_access ON app.contractor_completion_evidence;
CREATE POLICY contractor_completion_ev_worker_access ON app.contractor_completion_evidence
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.work_orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_number text NOT NULL UNIQUE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    jurisdiction_id uuid REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    contractor_contact_id uuid REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    contractor_assignment_id uuid REFERENCES app.contractor_assignments(id) ON DELETE SET NULL,
    created_by_officer_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'DRAFT',
    priority text NOT NULL DEFAULT 'MEDIUM',
    title text NOT NULL CHECK (char_length(btrim(title)) >= 3),
    issue_description text NOT NULL,
    work_instructions text NOT NULL CHECK (char_length(btrim(work_instructions)) >= 5),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.work_orders FROM PUBLIC, anon;
GRANT SELECT, INSERT, UPDATE ON TABLE app.work_orders TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.work_orders TO loksuno_service_worker;
ALTER TABLE app.work_orders ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS work_orders_staff_access ON app.work_orders;
CREATE POLICY work_orders_staff_access ON app.work_orders
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.department_id = work_orders.department_id
              AND sa.is_active = true
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.department_id = work_orders.department_id
              AND sa.is_active = true
        )
    );
DROP POLICY IF EXISTS work_orders_worker_access ON app.work_orders;
CREATE POLICY work_orders_worker_access ON app.work_orders
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.work_order_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_id uuid NOT NULL REFERENCES app.work_orders(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    event_type text NOT NULL,
    actor_user_id uuid REFERENCES auth.users(id) ON DELETE SET NULL,
    actor_role text NOT NULL DEFAULT 'officer',
    created_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.work_order_history FROM PUBLIC, anon;
GRANT SELECT, INSERT ON TABLE app.work_order_history TO authenticated;
GRANT SELECT, INSERT ON TABLE app.work_order_history TO loksuno_service_worker;
ALTER TABLE app.work_order_history ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS work_order_history_worker_access ON app.work_order_history;
CREATE POLICY work_order_history_worker_access ON app.work_order_history
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.grievance_priority_decisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    recommended_priority text NOT NULL,
    decided_priority text NOT NULL,
    decision_kind text NOT NULL,
    explanation text NOT NULL CHECK (char_length(btrim(explanation)) >= 5),
    decided_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    actor_role text NOT NULL CHECK (actor_role IN ('officer', 'admin')),
    created_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.grievance_priority_decisions FROM PUBLIC, anon;
GRANT SELECT, INSERT ON TABLE app.grievance_priority_decisions TO authenticated;
ALTER TABLE app.grievance_priority_decisions ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS app.public_safety_assets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    asset_name text NOT NULL,
    asset_type text NOT NULL CHECK (asset_type IN (
        'hospital','school','anganwadi','emergency_service','water_plant','transit_hub'
    )),
    jurisdiction_id uuid REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    verified_source text NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE app.public_safety_assets FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.public_safety_assets TO authenticated;
ALTER TABLE app.public_safety_assets ENABLE ROW LEVEL SECURITY;
"""  # noqa: E501


def _isolated_localhost_dsn() -> str | None:
    dsn = (os.getenv("ISOLATED_TEST_DATABASE_URL") or "").strip()
    if not dsn:
        return None
    parsed = urlparse(dsn)
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise RuntimeError(
            f"Refusing non-local ISOLATED_TEST_DATABASE_URL host={parsed.hostname!r}. "
            "Phase 1B tests must NEVER run against hosted Supabase."
        )
    return dsn


# ---------------------------------------------------------------------------
# Always-run deterministic SQL invariants
# ---------------------------------------------------------------------------
def test_phase1b_sql_security_invariants() -> None:
    assert MIG_1B.is_file()
    sql = MIG_1B.read_text(encoding="utf-8")
    upper = sql.upper()
    assert "CREATE TABLE" not in upper
    assert "DROP TABLE" not in upper
    assert "ALTER TABLE %s ENABLE ROW LEVEL SECURITY" in sql
    assert "ALTER TABLE %s FORCE ROW LEVEL SECURITY" in sql
    for tbl in PHASE_1B_TABLES:
        assert f"'app.{tbl}'" in sql, f"Missing table app.{tbl} in Phase 1B migration"
    assert "department_mailbox_secrets" not in sql


# ---------------------------------------------------------------------------
# Isolated localhost PostgreSQL 17 6-point RLS matrix
# ---------------------------------------------------------------------------
@pytest.fixture
def isolated_conn() -> Any:
    dsn = _isolated_localhost_dsn()
    if not dsn:
        pytest.skip(
            "ISOLATED_TEST_DATABASE_URL not set. Start local Supabase on 127.0.0.1:54322 "
            "to execute Phase 1B RLS matrix."
        )
    with psycopg.connect(dsn, autocommit=False, connect_timeout=5) as conn:
        yield conn
        conn.rollback()


def _seed_auth_user(cur: psycopg.Cursor[Any], uid: uuid.UUID, email: str) -> None:
    cur.execute(
        """
        INSERT INTO auth.users (
            id, instance_id, aud, role, email, email_confirmed_at,
            raw_app_meta_data, raw_user_meta_data, created_at, updated_at
        )
        VALUES (
            %s, '00000000-0000-0000-0000-000000000000',
            'authenticated', 'authenticated', %s, now(),
            '{}'::jsonb, '{}'::jsonb, now(), now()
        )
        ON CONFLICT (id) DO NOTHING
        """,
        (uid, email),
    )


def test_phase1b_6_point_rls_matrix_in_isolated_clone(isolated_conn: Any) -> None:
    sql_1a = MIG_1A.read_text(encoding="utf-8")
    sql_1b = MIG_1B.read_text(encoding="utf-8")

    with isolated_conn.cursor() as cur:
        cur.execute(_LIVE_ONLY_BASELINE_DDL)
        cur.execute(sql_1a)
        cur.execute(sql_1b)
        cur.execute(sql_1b)  # idempotency proof

        # Verify all 28/28 tables exist with ENABLE + FORCE ROW LEVEL SECURITY
        rows = cur.execute(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app' AND c.relname = ANY(%s)
            ORDER BY c.relname
            """,
            (PHASE_1B_TABLES,),
        ).fetchall()
        assert len(rows) == 28, f"Expected 28 tables, got {len(rows)}"
        for name, rls, force in rows:
            assert rls is True, f"RLS disabled on {name}"
            assert force is True, f"FORCE RLS missing on {name}"

        # Matrix 1: anon has NO table privileges on any of the 28 tables
        for tbl in PHASE_1B_TABLES:
            has_any = cur.execute(
                "SELECT has_table_privilege('anon', %s, 'SELECT,INSERT,UPDATE,DELETE')",
                (f"app.{tbl}",),
            ).fetchone()[0]
            assert has_any is False, f"anon unexpectedly has privilege on app.{tbl}"

        cit_a = uuid.uuid4()
        cit_b = uuid.uuid4()
        off_x = uuid.uuid4()
        off_y = uuid.uuid4()
        _seed_auth_user(cur, cit_a, f"cit-a-{cit_a.hex[:8]}@example.test")
        _seed_auth_user(cur, cit_b, f"cit-b-{cit_b.hex[:8]}@example.test")
        _seed_auth_user(cur, off_x, f"off-x-{off_x.hex[:8]}@example.test")
        _seed_auth_user(cur, off_y, f"off-y-{off_y.hex[:8]}@example.test")

        dept_x = uuid.uuid4()
        dept_y = uuid.uuid4()
        src_dx = f"TX{dept_x.hex[:6]}"
        src_dy = f"TY{dept_y.hex[:6]}"
        jur_id = uuid.uuid4()
        cat_x = f"CX{dept_x.hex[:6]}"
        cat_y = f"CY{dept_y.hex[:6]}"

        cur.execute(
            """
            INSERT INTO app.departments (
                id, source_department_id, department_name,
                service_scope, jurisdiction_type, is_real_contact
            )
            VALUES
                (%s, %s, 'Dept X Test', 'civic', 'DISTRICT', false),
                (%s, %s, 'Dept Y Test', 'civic', 'DISTRICT', false)
            """,
            (dept_x, src_dx, dept_y, src_dy),
        )
        cur.execute(
            """
            INSERT INTO app.jurisdictions (id, jurisdiction_code, name, jurisdiction_level)
            VALUES (%s, %s, 'Test Taluka', 'TALUKA')
            """,
            (jur_id, f"TJ{jur_id.hex[:6]}"),
        )
        cur.execute(
            """
            INSERT INTO app.category_master (
                category_id, category_name, subcategory, responsible_department_id,
                source_department_id, default_assignee_label, sla_days,
                sensitive, identity_hiding, default_priority,
                auto_resolution_allowed, policy_note
            )
            VALUES
                (%s, 'Cat X', 'Sub X', %s, %s, 'Officer', 2, false, false, 'MEDIUM', false, 'note'),
                (%s, 'Cat Y', 'Sub Y', %s, %s, 'Officer', 2, false, false, 'MEDIUM', false, 'note')
            """,
            (cat_x, dept_x, src_dx, cat_y, dept_y, src_dy),
        )
        cur.execute(
            """
            INSERT INTO app.staff_assignments (
                user_id, department_id, jurisdiction_id, role, is_active
            )
            VALUES
                (%s, %s, %s, 'officer', true),
                (%s, %s, %s, 'officer', true)
            """,
            (off_x, dept_x, jur_id, off_y, dept_y, jur_id),
        )

        grv_a = uuid.uuid4()
        grv_b = uuid.uuid4()
        cur.execute(
            """
            INSERT INTO app.grievances (
                id, tracking_ref, citizen_user_id, category_id, department_id,
                jurisdiction_id, status, priority, is_sensitive, identity_hiding,
                auto_resolution_allowed, title, public_summary, preferred_language
            )
            VALUES
                (
                    %s, %s, %s, %s, %s, %s, 'RESOLVED', 'MEDIUM',
                    false, false, false, 'Test A', 'Summary A', 'en'
                ),
                (
                    %s, %s, %s, %s, %s, %s, 'SUBMITTED', 'MEDIUM',
                    false, false, false, 'Test B', 'Summary B', 'en'
                )
            """,
            (
                grv_a, f"LS-1B-{grv_a.hex[:6]}", cit_a, cat_x, dept_x, jur_id,
                grv_b, f"LS-1B-{grv_b.hex[:6]}", cit_b, cat_y, dept_y, jur_id,
            ),
        )

        doc_x, doc_y = uuid.uuid4(), uuid.uuid4()
        ver_x, ver_y = uuid.uuid4(), uuid.uuid4()
        fc_x, fc_y = uuid.uuid4(), uuid.uuid4()
        for doc_id, ver_id, fc_id, d_id, o_id, email in (
            (doc_x, ver_x, fc_x, dept_x, off_x, "cx@example.test"),
            (doc_y, ver_y, fc_y, dept_y, off_y, "cy@example.test"),
        ):
            cur.execute(
                """
                INSERT INTO app.field_contact_documents (
                    id, department_id, display_name, created_by
                )
                VALUES (%s, %s, 'Dept Dir', %s)
                """,
                (doc_id, d_id, o_id),
            )
            cur.execute(
                """
                INSERT INTO app.field_contact_document_versions (
                    id, document_id, department_id, version_number, status,
                    original_filename, mime_type, file_size_bytes,
                    sha256_checksum, uploaded_by
                )
                VALUES (%s, %s, %s, 1, 'active', 'c.csv', 'text/csv', 10, repeat('a', 64), %s)
                """,
                (ver_id, doc_id, d_id, o_id),
            )
            cur.execute(
                """
                INSERT INTO app.field_contacts (
                    id, document_id, document_version_id, department_id, row_number,
                    full_name, email, email_valid, whatsapp_phone,
                    whatsapp_phone_valid, whatsapp_opt_in_status,
                    is_active, availability_status
                )
                VALUES (
                    %s, %s, %s, %s, 1, 'Contractor', %s, true,
                    '+919876543210', true, 'opted_in', true, 'AVAILABLE'
                )
                """,
                (fc_id, doc_id, ver_id, d_id, email),
            )

        wo_x, wo_y = uuid.uuid4(), uuid.uuid4()
        ca_x, ca_y = uuid.uuid4(), uuid.uuid4()
        sch_x, sch_y = uuid.uuid4(), uuid.uuid4()
        cur.execute(
            """
            INSERT INTO app.work_orders (
                id, work_order_number, grievance_id, department_id,
                created_by_officer_id, title, issue_description, work_instructions
            )
            VALUES
                (%s, %s, %s, %s, %s, 'WO X', 'Desc X', 'Inspect X'),
                (%s, %s, %s, %s, %s, 'WO Y', 'Desc Y', 'Inspect Y')
            """,
            (
                wo_x, f"WOX-{wo_x.hex[:6]}", grv_a, dept_x, off_x,
                wo_y, f"WOY-{wo_y.hex[:6]}", grv_b, dept_y, off_y,
            ),
        )
        cur.execute(
            """
            INSERT INTO app.contractor_assignments (
                id, grievance_id, department_id, contractor_contact_id,
                assigned_by_officer_id, work_instructions, visit_date,
                visit_window_start, visit_window_end, resolution_deadline,
                confirmation_deadline, confirmation_token_hash
            )
            VALUES
                (
                    %s, %s, %s, %s, %s, 'Fix valve X', current_date, '09:00', '12:00',
                    now() + interval '2 days', now() + interval '4 hours', 'hash-x'
                ),
                (
                    %s, %s, %s, %s, %s, 'Fix valve Y', current_date, '09:00', '12:00',
                    now() + interval '2 days', now() + interval '4 hours', 'hash-y'
                )
            """,
            (ca_x, grv_a, dept_x, fc_x, off_x, ca_y, grv_b, dept_y, fc_y, off_y),
        )
        cur.execute(
            """
            INSERT INTO app.field_visit_schedules (
                id, grievance_id, department_id, scheduled_date,
                time_window_start, time_window_end,
                created_by_user_id, updated_by_user_id
            )
            VALUES
                (%s, %s, %s, current_date, '09:00', '12:00', %s, %s),
                (%s, %s, %s, current_date, '09:00', '12:00', %s, %s)
            """,
            (sch_x, grv_a, dept_x, off_x, off_x, sch_y, grv_b, dept_y, off_y, off_y),
        )

        disp_a = uuid.uuid4()
        msg_a = uuid.uuid4()
        cur.execute(
            """
            INSERT INTO app.grievance_disputes (
                id, grievance_id, citizen_user_id,
                grievance_status_at_dispute, dispute_reason, review_status
            )
            VALUES (%s, %s, %s, 'RESOLVED', 'Issue persists after claimed fix.', 'PENDING')
            """,
            (disp_a, grv_a, cit_a),
        )
        cur.execute(
            """
            INSERT INTO app.grievance_messages (
                id, grievance_id, sender_user_id, sender_type, message_kind, message_body
            )
            VALUES (%s, %s, %s, 'CITIZEN', 'REPLY', 'Checking progress on my grievance.')
            """,
            (msg_a, grv_a, cit_a),
        )
        cur.execute(
            """
            INSERT INTO app.citizen_contact_verifications (
                user_id, channel, target_value_normalized
            )
            VALUES
                (%s, 'email', 'cit-a@example.test'),
                (%s, 'email', 'cit-b@example.test')
            """,
            (cit_a, cit_b),
        )

        # Matrix 6: Verify immutability/eligibility triggers exist & fire under FORCE RLS
        trig_rows = cur.execute(
            """
            SELECT c.relname, t.tgname
            FROM pg_trigger t
            JOIN pg_class c ON c.oid = t.tgrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app' AND NOT t.tgisinternal
              AND t.tgname IN (
                  'trg_c9_dispute_immutable',
                  'trg_grievance_message_immutable',
                  'trg_validate_c9_feedback_eligibility'
              )
            ORDER BY t.tgname
            """
        ).fetchall()
        assert {r[1] for r in trig_rows} == {
            "trg_c9_dispute_immutable",
            "trg_grievance_message_immutable",
            "trg_validate_c9_feedback_eligibility",
        }
        cur.execute("SAVEPOINT sp_immut_msg")
        with pytest.raises(psycopg.DatabaseError):
            cur.execute(
                "UPDATE app.grievance_messages SET message_body = 'tampered' WHERE id = %s",
                (msg_a,),
            )
        cur.execute("ROLLBACK TO SAVEPOINT sp_immut_msg")

        cur.execute("SAVEPOINT sp_immut_disp")
        with pytest.raises(psycopg.DatabaseError):
            cur.execute(
                "UPDATE app.grievance_disputes SET dispute_reason = 'tampered' WHERE id = %s",
                (disp_a,),
            )
        cur.execute("ROLLBACK TO SAVEPOINT sp_immut_disp")

        cur.execute("SAVEPOINT sp_fb_elig")
        with pytest.raises(psycopg.DatabaseError):
            cur.execute(
                """
                INSERT INTO app.grievance_resolution_feedback (
                    grievance_id, citizen_user_id, rating, satisfied, comment
                )
                VALUES (%s, %s, 5, true, 'Invalid on submitted status')
                """,
                (grv_b, cit_b),
            )
        cur.execute("ROLLBACK TO SAVEPOINT sp_fb_elig")

        # Confirm authenticated has no DELETE grant on disputes or feedback
        assert not cur.execute(
            "SELECT has_table_privilege('authenticated', 'app.grievance_disputes', 'DELETE')"
        ).fetchone()[0]
        assert not cur.execute(
            "SELECT has_table_privilege("
            "'authenticated', 'app.grievance_resolution_feedback', 'DELETE')"
        ).fetchone()[0]

        # Matrix 2: Citizen A vs Citizen B isolation
        assert not cur.execute(
            "SELECT has_table_privilege("
            "'authenticated', 'app.citizen_contact_verifications', 'SELECT')"
        ).fetchone()[0]

        cur.execute("SAVEPOINT sp_cit_b")
        cur.execute("SET LOCAL ROLE authenticated")
        cur.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (str(cit_b),))
        assert (
            cur.execute(
                "SELECT count(*) FROM app.grievance_disputes WHERE id = %s", (disp_a,)
            ).fetchone()[0]
            == 0
        )
        assert (
            cur.execute(
                "SELECT count(*) FROM app.grievance_messages WHERE id = %s", (msg_a,)
            ).fetchone()[0]
            == 0
        )
        assert (
            cur.execute(
                "SELECT count(*) FROM app.grievance_resolution_feedback WHERE grievance_id = %s",
                (grv_a,),
            ).fetchone()[0]
            == 0
        )
        cur.execute("ROLLBACK TO SAVEPOINT sp_cit_b")

        cur.execute("SAVEPOINT sp_cit_a")
        cur.execute("SET LOCAL ROLE authenticated")
        cur.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (str(cit_a),))
        assert (
            cur.execute(
                "SELECT count(*) FROM app.grievance_disputes WHERE id = %s", (disp_a,)
            ).fetchone()[0]
            == 1
        )
        assert (
            cur.execute(
                "SELECT count(*) FROM app.grievance_messages WHERE id = %s", (msg_a,)
            ).fetchone()[0]
            == 1
        )
        cur.execute("ROLLBACK TO SAVEPOINT sp_cit_a")

        # Matrix 3: Officer Dept X vs Dept Y isolation
        cur.execute("SAVEPOINT sp_off_x")
        cur.execute("SET LOCAL ROLE authenticated")
        cur.execute("SELECT set_config('request.jwt.claim.sub', %s, true)", (str(off_x),))
        assert [
            r[0]
            for r in cur.execute(
                "SELECT id FROM app.work_orders WHERE id IN (%s, %s)", (wo_x, wo_y)
            ).fetchall()
        ] == [wo_x]
        assert [
            r[0]
            for r in cur.execute(
                "SELECT id FROM app.contractor_assignments WHERE id IN (%s, %s)", (ca_x, ca_y)
            ).fetchall()
        ] == [ca_x]
        assert [
            r[0]
            for r in cur.execute(
                "SELECT id FROM app.field_contacts WHERE id IN (%s, %s)", (fc_x, fc_y)
            ).fetchall()
        ] == [fc_x]
        assert [
            r[0]
            for r in cur.execute(
                "SELECT id FROM app.field_visit_schedules WHERE id IN (%s, %s)", (sch_x, sch_y)
            ).fetchall()
        ] == [sch_x]
        cur.execute("ROLLBACK TO SAVEPOINT sp_off_x")

        # Matrix 4 & 5: loksuno_service_worker WITH vs WITHOUT app.execution_context
        cur.execute("GRANT loksuno_service_worker TO CURRENT_USER")
        cur.execute("SAVEPOINT sp_worker_no_ctx")
        cur.execute("SET LOCAL ROLE loksuno_service_worker")
        cur.execute("SELECT set_config('app.execution_context', '', true)")
        assert (
            cur.execute(
                "SELECT count(*) FROM app.contractor_assignments WHERE id = %s", (ca_x,)
            ).fetchone()[0]
            == 0
        )
        assert (
            cur.execute(
                "SELECT count(*) FROM app.work_orders WHERE id = %s", (wo_x,)
            ).fetchone()[0]
            == 0
        )
        assert (
            cur.execute("SELECT count(*) FROM app.citizen_contact_verifications").fetchone()[0] == 0
        )
        cur.execute("ROLLBACK TO SAVEPOINT sp_worker_no_ctx")

        cur.execute("SAVEPOINT sp_worker_with_ctx")
        cur.execute("SET LOCAL ROLE loksuno_service_worker")
        cur.execute("SELECT set_config('app.execution_context', 'backend_worker', true)")
        assert (
            cur.execute(
                "SELECT count(*) FROM app.contractor_assignments WHERE id IN (%s, %s)",
                (ca_x, ca_y),
            ).fetchone()[0]
            == 2
        )
        assert (
            cur.execute(
                "SELECT count(*) FROM app.work_orders WHERE id IN (%s, %s)", (wo_x, wo_y)
            ).fetchone()[0]
            == 2
        )
        assert (
            cur.execute(
                "SELECT count(*) FROM app.citizen_contact_verifications WHERE user_id IN (%s, %s)",
                (cit_a, cit_b),
            ).fetchone()[0]
            == 2
        )
        cur.execute("ROLLBACK TO SAVEPOINT sp_worker_with_ctx")
