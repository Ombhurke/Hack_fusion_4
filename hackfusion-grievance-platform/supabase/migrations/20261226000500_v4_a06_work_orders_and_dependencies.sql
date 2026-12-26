-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- LokSuno v4 Ticket A06: Work Orders and Dependencies (Phase 3 / CP07-11 / G04, G14, X26).
--
-- Depends on:
--   20261226000400_v4_a05_contractor_eligibility.sql
--
-- Extends task records with dependency DAGs, revision pinning, separate milestones, and dedup.

-- =============================================================================
-- 1. Additive task metadata extensions on app.field_work_tasks
-- =============================================================================
ALTER TABLE app.field_work_tasks
    ADD COLUMN IF NOT EXISTS attempt_reference text NULL,
    ADD COLUMN IF NOT EXISTS asset_id text NULL,
    ADD COLUMN IF NOT EXISTS rubric_id text NULL,
    ADD COLUMN IF NOT EXISTS responsible_party_id text NULL,
    ADD COLUMN IF NOT EXISTS dependency_task_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS task_revision integer NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS prerequisite_revisions jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS receipt_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS accepted_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS promised_completion_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS actual_completed_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS message_version text NULL;

-- =============================================================================
-- 2. Durable DAG task plans & individual work-order nodes
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_task_plans (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_key text NOT NULL UNIQUE,
    case_id text NOT NULL,
    incident_id text NULL,
    epoch integer NOT NULL DEFAULT 1 CHECK (epoch >= 1),
    plan_revision integer NOT NULL DEFAULT 1 CHECK (plan_revision >= 1),
    lead_owner_id text NOT NULL,
    c2_packet_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_task_plans_case_incident
    ON app.v4_task_plans (case_id, incident_id, plan_revision DESC);

ALTER TABLE app.v4_task_plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_task_plans FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_task_plans FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_task_plans TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_task_plans TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_task_plans_service_worker_all ON app.v4_task_plans;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_task_plans_service_worker_all ON app.v4_task_plans FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_task_plans_staff_select ON app.v4_task_plans;
CREATE POLICY v4_task_plans_staff_select ON app.v4_task_plans
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

CREATE TABLE IF NOT EXISTS app.v4_work_order_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id uuid NOT NULL REFERENCES app.v4_task_plans(id) ON DELETE CASCADE,
    task_id text NOT NULL,
    case_id text NOT NULL,
    incident_id text NULL,
    attempt_reference text NOT NULL,
    work_code text NOT NULL,
    title text NOT NULL,
    owning_officer_id text NOT NULL,
    responsible_party_id text NULL,
    rubric_id text NOT NULL,
    asset_id text NULL,
    due_at timestamptz NOT NULL,
    task_revision integer NOT NULL DEFAULT 1 CHECK (task_revision >= 1),
    depends_on_task_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    prerequisite_revisions jsonb NOT NULL DEFAULT '{}'::jsonb,
    mandatory boolean NOT NULL DEFAULT true,
    status text NOT NULL DEFAULT 'PLANNED' CHECK (
        status IN (
            'PLANNED',
            'READY',
            'BLOCKED',
            'APPROVED_FOR_DISPATCH',
            'DISPATCHED',
            'ACKNOWLEDGED',
            'IN_PROGRESS',
            'DELAYED',
            'COMPLETED_MANUAL',
            'COMPLETED',
            'FAILED',
            'REWORK_REQUIRED',
            'CANCELLED'
        )
    ),
    officer_reviewed boolean NOT NULL DEFAULT false,
    reviewed_message_version text NULL,
    dispatch_dedup_key text NULL UNIQUE,
    receipt_at timestamptz NULL,
    accepted_at timestamptz NULL,
    promised_completion_at timestamptz NULL,
    actual_completed_at timestamptz NULL,
    blocker_reasons jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (plan_id, task_id)
);

CREATE INDEX IF NOT EXISTS idx_v4_work_order_tasks_incident
    ON app.v4_work_order_tasks (incident_id, status, due_at);

ALTER TABLE app.v4_work_order_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_work_order_tasks FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_work_order_tasks FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_work_order_tasks TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_work_order_tasks TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_wo_tasks_service_worker_all ON app.v4_work_order_tasks;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_wo_tasks_service_worker_all ON app.v4_work_order_tasks FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_wo_tasks_staff_select ON app.v4_work_order_tasks;
CREATE POLICY v4_wo_tasks_staff_select ON app.v4_work_order_tasks
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

-- =============================================================================
-- 3. Work-order event history & authorized prerequisite exceptions
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_work_order_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_task_pk uuid NOT NULL REFERENCES app.v4_work_order_tasks(id) ON DELETE CASCADE,
    event_kind text NOT NULL,
    actor_id text NOT NULL,
    note text NOT NULL DEFAULT '',
    event_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.v4_work_order_exceptions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id uuid NOT NULL REFERENCES app.v4_task_plans(id) ON DELETE CASCADE,
    task_id text NOT NULL,
    predecessor_task_id text NOT NULL,
    predecessor_revision integer NOT NULL CHECK (predecessor_revision >= 1),
    authority_ref text NOT NULL,
    granted_by text NOT NULL,
    reason text NOT NULL,
    granted_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (plan_id, task_id, predecessor_task_id, predecessor_revision)
);

ALTER TABLE app.v4_work_order_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_work_order_events FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_work_order_events FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_work_order_events TO authenticated;

ALTER TABLE app.v4_work_order_exceptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_work_order_exceptions FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_work_order_exceptions FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_work_order_exceptions TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_work_order_events TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_work_order_exceptions TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_wo_events_service_worker_all ON app.v4_work_order_events;
DROP POLICY IF EXISTS v4_wo_exceptions_service_worker_all ON app.v4_work_order_exceptions;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_wo_events_service_worker_all ON app.v4_work_order_events FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'CREATE POLICY v4_wo_exceptions_service_worker_all ON app.v4_work_order_exceptions FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_wo_events_staff_select ON app.v4_work_order_events;
CREATE POLICY v4_wo_events_staff_select ON app.v4_work_order_events
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_wo_exceptions_staff_select ON app.v4_work_order_exceptions;
CREATE POLICY v4_wo_exceptions_staff_select ON app.v4_work_order_exceptions
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );
