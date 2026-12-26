-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- LokSuno v4 Ticket A05: Contractor Eligibility & Directory Governance (Phase 3 / CP07-08 / G04).
--
-- Depends on:
--   20261226000300_v4_a04_shared_incidents.sql
--
-- Separates providers, duty contacts, contracts/coverage, import review batches, and eligibility receipts.

-- =============================================================================
-- 1. Staged & approved directory import batches (one department scope per batch)
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_directory_import_batches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    batch_sha256 text NOT NULL UNIQUE,
    department_scope text NOT NULL,
    environment_scope text NOT NULL CHECK (environment_scope IN ('demo', 'staging', 'production')),
    directory_version text NOT NULL,
    batch_status text NOT NULL DEFAULT 'STAGED' CHECK (
        batch_status IN ('STAGED', 'REVIEWED', 'PUBLISHED', 'ROLLED_BACK', 'REJECTED')
    ),
    row_count integer NOT NULL DEFAULT 0 CHECK (row_count >= 0),
    valid_count integer NOT NULL DEFAULT 0 CHECK (valid_count >= 0),
    error_count integer NOT NULL DEFAULT 0 CHECK (error_count >= 0),
    diff_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    validation_errors jsonb NOT NULL DEFAULT '[]'::jsonb,
    shared_email_warnings jsonb NOT NULL DEFAULT '[]'::jsonb,
    uploaded_by_user_id text NOT NULL,
    first_reviewer_id text NULL,
    second_reviewer_id text NULL,
    review_reason text NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz NULL
);

CREATE INDEX IF NOT EXISTS idx_v4_dir_batches_dept_env
    ON app.v4_directory_import_batches (environment_scope, department_scope, created_at DESC);

ALTER TABLE app.v4_directory_import_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_directory_import_batches FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_directory_import_batches FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_directory_import_batches TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_directory_import_batches TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_dir_batches_service_worker_all ON app.v4_directory_import_batches;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_dir_batches_service_worker_all ON app.v4_directory_import_batches FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_dir_batches_staff_select ON app.v4_directory_import_batches;
CREATE POLICY v4_dir_batches_staff_select ON app.v4_directory_import_batches
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('supervisor', 'admin')
        )
    );

-- =============================================================================
-- 2. Provider & verified contact registry (separate from contract & coverage)
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_contractor_providers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    environment_scope text NOT NULL CHECK (environment_scope IN ('demo', 'staging', 'production')),
    municipality_code text NOT NULL,
    department_id text NOT NULL,
    contractor_id text NOT NULL,
    full_name text NOT NULL,
    email text NOT NULL,
    designation text NOT NULL,
    field_team text NOT NULL,
    equipment text NOT NULL,
    contact_version text NOT NULL,
    contact_revoked boolean NOT NULL DEFAULT false,
    approval_status text NOT NULL DEFAULT 'APPROVED' CHECK (
        approval_status IN ('STAGED', 'APPROVED', 'REVOKED')
    ),
    source_ref text NOT NULL,
    directory_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (environment_scope, municipality_code, department_id, contractor_id, contact_version, directory_version)
);

ALTER TABLE app.v4_contractor_providers ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_contractor_providers FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_contractor_providers FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_contractor_providers TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_contractor_providers TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_providers_service_worker_all ON app.v4_contractor_providers;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_providers_service_worker_all ON app.v4_contractor_providers FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_providers_staff_select ON app.v4_contractor_providers;
CREATE POLICY v4_providers_staff_select ON app.v4_contractor_providers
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
-- 3. Contract coverage, dates, capacity & ordering authority tuples
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_contractor_contracts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_pk uuid NOT NULL REFERENCES app.v4_contractor_providers(id) ON DELETE CASCADE,
    environment_scope text NOT NULL CHECK (environment_scope IN ('demo', 'staging', 'production')),
    municipality_code text NOT NULL,
    department_id text NOT NULL,
    contractor_id text NOT NULL,
    contract_id text NOT NULL,
    work_code text NOT NULL,
    zone_or_ward text NOT NULL,
    owner_id text NOT NULL,
    authority_ref text NOT NULL,
    valid_from date NOT NULL,
    valid_to date NOT NULL,
    contract_status text NOT NULL CHECK (contract_status IN ('ACTIVE', 'SUSPENDED', 'INACTIVE')),
    availability text NOT NULL CHECK (availability IN ('AVAILABLE', 'UNAVAILABLE', 'UNKNOWN')),
    max_jobs integer NULL CHECK (max_jobs IS NULL OR max_jobs >= 0),
    active_jobs integer NULL CHECK (active_jobs IS NULL OR active_jobs >= 0),
    workload_as_of date NOT NULL,
    directory_version text NOT NULL,
    source_ref text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (valid_from <= valid_to),
    UNIQUE (
        environment_scope,
        municipality_code,
        department_id,
        contractor_id,
        contract_id,
        work_code,
        zone_or_ward,
        directory_version
    )
);

CREATE INDEX IF NOT EXISTS idx_v4_contracts_lookup
    ON app.v4_contractor_contracts (
        environment_scope, municipality_code, department_id, work_code, zone_or_ward, directory_version
    );

ALTER TABLE app.v4_contractor_contracts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_contractor_contracts FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_contractor_contracts FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_contractor_contracts TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_contractor_contracts TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_contracts_service_worker_all ON app.v4_contractor_contracts;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_contracts_service_worker_all ON app.v4_contractor_contracts FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_contracts_staff_select ON app.v4_contractor_contracts;
CREATE POLICY v4_contracts_staff_select ON app.v4_contractor_contracts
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
-- 4. Audited eligibility snapshots & dispatch revalidation decisions
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_eligibility_decisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id text NOT NULL,
    epoch integer NOT NULL DEFAULT 1 CHECK (epoch >= 1),
    snapshot_hash text NOT NULL,
    directory_version text NOT NULL,
    municipality_code text NOT NULL,
    department_id text NOT NULL,
    zone_or_ward text NOT NULL,
    work_code text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('ELIGIBLE', 'REJECTED', 'NO_MATCH_MANUAL_TASK')),
    selected_contractor_id text NULL,
    selected_contact_version text NULL,
    eligible_contractor_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    exclusions jsonb NOT NULL DEFAULT '[]'::jsonb,
    manual_routing_task jsonb NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE app.v4_eligibility_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_eligibility_decisions FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_eligibility_decisions FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_eligibility_decisions TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_eligibility_decisions TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_elig_decisions_service_worker_all ON app.v4_eligibility_decisions;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_elig_decisions_service_worker_all ON app.v4_eligibility_decisions FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_elig_decisions_staff_select ON app.v4_eligibility_decisions;
CREATE POLICY v4_elig_decisions_staff_select ON app.v4_eligibility_decisions
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );
