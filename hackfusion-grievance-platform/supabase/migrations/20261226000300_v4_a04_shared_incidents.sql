-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- LokSuno v4 Ticket A04: Shared Incident Coordination (Phase 2 / CP06 / G08, G14).
--
-- Depends on:
--   20261226000100_v4_a02_durable_workflow_runtime.sql
--   20261226000200_v4_a03_investigation_and_ownership.sql
--
-- Preserves individual grievance SLAs, proofs, deadlines, and Developer B tables.

-- =============================================================================
-- 1. Shared incident aggregates & projections
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_incidents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_key text NOT NULL UNIQUE,
    scope_revision integer NOT NULL DEFAULT 1 CHECK (scope_revision >= 1),
    lead_department_code text NOT NULL,
    lead_owner_id text NOT NULL,
    authority_ref text NULL,
    asset_id text NULL,
    segment_key text NULL,
    service_topology_key text NULL,
    category_id text NOT NULL,
    jurisdiction_code text NULL,
    projection_state text NOT NULL DEFAULT 'INVESTIGATION' CHECK (
        projection_state IN (
            'INVESTIGATION',
            'ACTIVE_WORK',
            'RESTORATION_REPORTED',
            'VERIFYING',
            'PARTIAL',
            'VERIFIED',
            'FAILED',
            'UNCERTAIN',
            'RECURRENCE'
        )
    ),
    review_required boolean NOT NULL DEFAULT false,
    merge_rationale text NOT NULL DEFAULT '',
    affected_scope jsonb NOT NULL DEFAULT '{}'::jsonb,
    suppress_small_group_public boolean NOT NULL DEFAULT false,
    is_sensitive_cohort boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_incidents_scope
    ON app.v4_incidents (lead_department_code, category_id, jurisdiction_code, updated_at DESC);

ALTER TABLE app.v4_incidents ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_incidents FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_incidents FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_incidents TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_incidents TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_incidents_service_worker_all ON app.v4_incidents;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_incidents_service_worker_all ON app.v4_incidents FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_incidents_staff_select ON app.v4_incidents;
CREATE POLICY v4_incidents_staff_select ON app.v4_incidents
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
-- 2. Independent case links (separate case refs, audiences, proof access, deadlines)
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_incident_case_links (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id uuid NOT NULL REFERENCES app.v4_incidents(id) ON DELETE CASCADE,
    scope_revision integer NOT NULL CHECK (scope_revision >= 1),
    case_id text NOT NULL,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    tracking_ref text NOT NULL,
    department_code text NOT NULL,
    audience_scope text NOT NULL CHECK (
        audience_scope IN (
            'citizen_owner',
            'department_staff',
            'supervisor_metadata_only',
            'restricted'
        )
    ),
    proof_access_scope text NOT NULL,
    case_due_at timestamptz NOT NULL,
    link_status text NOT NULL DEFAULT 'LINKED' CHECK (
        link_status IN ('PROPOSED_REVIEW', 'LINKED', 'UNLINKED', 'SPLIT', 'DISPUTED')
    ),
    link_reason text NOT NULL DEFAULT '',
    match_signals jsonb NOT NULL DEFAULT '[]'::jsonb,
    independent_case_status text NOT NULL DEFAULT 'OPEN',
    dissent_recorded boolean NOT NULL DEFAULT false,
    failure_segment text NULL,
    is_sensitive boolean NOT NULL DEFAULT false,
    identity_hiding boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (incident_id, case_id)
);

CREATE INDEX IF NOT EXISTS idx_v4_incident_case_links_case
    ON app.v4_incident_case_links (case_id, link_status);

ALTER TABLE app.v4_incident_case_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_incident_case_links FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_incident_case_links FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_incident_case_links TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_incident_case_links TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_incident_links_service_worker_all ON app.v4_incident_case_links;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_incident_links_service_worker_all ON app.v4_incident_case_links FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_incident_links_staff_or_owner_select ON app.v4_incident_case_links;
CREATE POLICY v4_incident_links_staff_or_owner_select ON app.v4_incident_case_links
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
        OR (
            grievance_id IS NOT NULL
            AND EXISTS (
                SELECT 1 FROM app.grievances g
                WHERE g.id = app.v4_incident_case_links.grievance_id
            )
        )
    );

-- =============================================================================
-- 3. Separate departmental tasks & supervisor-approved cross-department metadata
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_incident_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id uuid NOT NULL REFERENCES app.v4_incidents(id) ON DELETE CASCADE,
    task_key text NOT NULL UNIQUE,
    department_code text NOT NULL,
    owning_officer_id text NOT NULL,
    work_code text NOT NULL,
    task_status text NOT NULL DEFAULT 'PLANNED' CHECK (
        task_status IN (
            'PLANNED',
            'ACTIVE',
            'RESTORATION_REPORTED',
            'VERIFYING',
            'PARTIAL',
            'VERIFIED',
            'FAILED',
            'UNCERTAIN',
            'CANCELLED'
        )
    ),
    affected_segment text NULL,
    shared_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    supervisor_approved_metadata boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_incident_tasks_incident_dept
    ON app.v4_incident_tasks (incident_id, department_code, task_status);

ALTER TABLE app.v4_incident_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_incident_tasks FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_incident_tasks FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_incident_tasks TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_incident_tasks TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_incident_tasks_service_worker_all ON app.v4_incident_tasks;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_incident_tasks_service_worker_all ON app.v4_incident_tasks FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_incident_tasks_staff_select ON app.v4_incident_tasks;
CREATE POLICY v4_incident_tasks_staff_select ON app.v4_incident_tasks
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );
