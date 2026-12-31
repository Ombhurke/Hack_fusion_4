-- Migration: 20261226000900_v4_a10_trace_export_and_telemetry
-- Additive A10 tables: sanitized external trace export receipts & measured telemetry samples.

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_sanitized_trace_exports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    action_id TEXT NOT NULL,
    trace_id TEXT NOT NULL UNIQUE,
    case_id TEXT NOT NULL,
    incident_id TEXT,
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    workflow_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    is_synthetic BOOLEAN NOT NULL DEFAULT FALSE,
    approved_for_external_export BOOLEAN NOT NULL DEFAULT FALSE,
    exporter_backend TEXT NOT NULL,
    external_trace_id TEXT,
    contest_proof_status TEXT NOT NULL CHECK (
        contest_proof_status IN (
            'PENDING_CONTEST_PROOF',
            'VERIFIED',
            'BLOCKED_NON_SYNTHETIC'
        )
    ),
    queued_for_retry BOOLEAN NOT NULL DEFAULT FALSE,
    retry_attempts INTEGER NOT NULL DEFAULT 0 CHECK (retry_attempts >= 0),
    sanitized_payload_json JSONB,
    error_detail TEXT,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_trace_exports_case_epoch
    ON app.v4_sanitized_trace_exports (case_id, epoch DESC);

CREATE TABLE IF NOT EXISTS app.v4_telemetry_samples (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    prompt_tokens INTEGER NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens INTEGER NOT NULL DEFAULT 0 CHECK (completion_tokens >= 0),
    cost_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    queue_age_seconds NUMERIC(12, 3) NOT NULL DEFAULT 0,
    succeeded BOOLEAN NOT NULL DEFAULT TRUE,
    is_retry BOOLEAN NOT NULL DEFAULT FALSE,
    disputed_outcome BOOLEAN NOT NULL DEFAULT FALSE,
    localized_failure BOOLEAN NOT NULL DEFAULT FALSE,
    lease_healthy BOOLEAN NOT NULL DEFAULT TRUE,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_telemetry_case
    ON app.v4_telemetry_samples (case_id, recorded_at DESC);

ALTER TABLE app.v4_sanitized_trace_exports ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_sanitized_trace_exports FORCE ROW LEVEL SECURITY;

ALTER TABLE app.v4_telemetry_samples ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_telemetry_samples FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_sanitized_trace_exports FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.v4_telemetry_samples FROM PUBLIC, anon;

GRANT SELECT ON TABLE app.v4_sanitized_trace_exports TO authenticated;
GRANT ALL ON TABLE app.v4_sanitized_trace_exports TO service_role;

GRANT SELECT ON TABLE app.v4_telemetry_samples TO authenticated;
GRANT ALL ON TABLE app.v4_telemetry_samples TO service_role;

DROP POLICY IF EXISTS v4_trace_exports_service_all ON app.v4_sanitized_trace_exports;
CREATE POLICY v4_trace_exports_service_all
    ON app.v4_sanitized_trace_exports
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_sanitized_trace_exports TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_telemetry_samples TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS v4_trace_exports_worker_all ON app.v4_sanitized_trace_exports';
        EXECUTE 'CREATE POLICY v4_trace_exports_worker_all ON app.v4_sanitized_trace_exports FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'DROP POLICY IF EXISTS v4_telemetry_samples_worker_all ON app.v4_telemetry_samples';
        EXECUTE 'CREATE POLICY v4_telemetry_samples_worker_all ON app.v4_telemetry_samples FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_trace_exports_admin_select ON app.v4_sanitized_trace_exports;
CREATE POLICY v4_trace_exports_admin_select
    ON app.v4_sanitized_trace_exports
    FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('supervisor', 'admin')
        )
    );

DROP POLICY IF EXISTS v4_telemetry_samples_service_all ON app.v4_telemetry_samples;
CREATE POLICY v4_telemetry_samples_service_all
    ON app.v4_telemetry_samples
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS v4_telemetry_samples_admin_select ON app.v4_telemetry_samples;
CREATE POLICY v4_telemetry_samples_admin_select
    ON app.v4_telemetry_samples
    FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('supervisor', 'admin')
        )
    );

COMMIT;
