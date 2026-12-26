-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- LokSuno v4 Ticket A03: Investigation and Ownership (CP01-CP05 / G01, G03, G14).
--
-- Depends on:
--   20261226000100_v4_a02_durable_workflow_runtime.sql
--
-- Preserves category_master, intake idempotency, public_info policies, and Developer B tables.

-- =============================================================================
-- 1. Durable A03 investigation runs keyed idempotently per case, epoch, and key
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_investigation_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id text NOT NULL,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    epoch integer NOT NULL DEFAULT 1 CHECK (epoch >= 1),
    idempotency_key text NOT NULL UNIQUE,
    intake_routing text NOT NULL CHECK (
        intake_routing IN (
            'IMMEDIATE_HUMAN_QUEUE',
            'NEEDS_CLARIFICATION',
            'INVESTIGATED_READY'
        )
    ),
    department_code text NOT NULL,
    jurisdiction_code text NULL,
    asset_or_zone text NOT NULL,
    risk_level text NOT NULL CHECK (risk_level IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')),
    is_urgent boolean NOT NULL DEFAULT false,
    is_sensitive boolean NOT NULL DEFAULT false,
    identity_hiding boolean NOT NULL DEFAULT false,
    civic_impact_candidate jsonb NOT NULL DEFAULT '{}'::jsonb,
    geo_resolution jsonb NOT NULL DEFAULT '{}'::jsonb,
    contradictions jsonb NOT NULL DEFAULT '[]'::jsonb,
    unknowns jsonb NOT NULL DEFAULT '[]'::jsonb,
    delay_risk jsonb NOT NULL DEFAULT '{}'::jsonb,
    c2_packet jsonb NOT NULL DEFAULT '{}'::jsonb,
    sanitized_external_queries jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_investigation_runs_case_epoch
    ON app.v4_investigation_runs (case_id, epoch DESC, created_at DESC);

ALTER TABLE app.v4_investigation_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_investigation_runs FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_investigation_runs FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_investigation_runs TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_investigation_runs TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_investigation_runs_service_worker_all ON app.v4_investigation_runs;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_investigation_runs_service_worker_all ON app.v4_investigation_runs FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_investigation_runs_staff_select ON app.v4_investigation_runs;
CREATE POLICY v4_investigation_runs_staff_select ON app.v4_investigation_runs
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
                WHERE g.id = app.v4_investigation_runs.grievance_id
            )
        )
    );

-- =============================================================================
-- 2. Bounded fan-out branch telemetry & partial failure/conflict receipts
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_investigation_read_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    investigation_run_id uuid NOT NULL REFERENCES app.v4_investigation_runs(id) ON DELETE CASCADE,
    branch_name text NOT NULL CHECK (
        branch_name IN (
            'evidence',
            'historical_outcomes',
            'sops',
            'local_advisories',
            'related_incidents',
            'ownership'
        )
    ),
    read_status text NOT NULL CHECK (
        read_status IN (
            'SUCCEEDED',
            'UNAVAILABLE',
            'TIMED_OUT',
            'STALE',
            'CONFLICT',
            'REDACTED_SKIPPED',
            'MISSING_INPUT'
        )
    ),
    facts jsonb NOT NULL DEFAULT '{}'::jsonb,
    source_references jsonb NOT NULL DEFAULT '[]'::jsonb,
    conflicts jsonb NOT NULL DEFAULT '[]'::jsonb,
    missing_proof jsonb NOT NULL DEFAULT '[]'::jsonb,
    latency_ms numeric(10, 3) NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    cost_units numeric(10, 4) NOT NULL DEFAULT 0 CHECK (cost_units >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_v4_investigation_branch_per_run
    ON app.v4_investigation_read_results (investigation_run_id, branch_name);

ALTER TABLE app.v4_investigation_read_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_investigation_read_results FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_investigation_read_results FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_investigation_read_results TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_investigation_read_results TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_inv_reads_service_worker_all ON app.v4_investigation_read_results;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_inv_reads_service_worker_all ON app.v4_investigation_read_results FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_inv_reads_staff_select ON app.v4_investigation_read_results;
CREATE POLICY v4_inv_reads_staff_select ON app.v4_investigation_read_results
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );
