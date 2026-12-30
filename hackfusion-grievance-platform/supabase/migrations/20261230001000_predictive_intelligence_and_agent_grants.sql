-- Additive, idempotent migration: Predictive Intelligence model registry, prediction snapshots,
-- and read-only predictive.* tool grants for officer-portal department AI employees.
-- Hard rules:
--   * Zero raw PII or raw complaint text stored in telemetry/snapshots.
--   * ENABLE ROW LEVEL SECURITY + FORCE ROW LEVEL SECURITY on all new tables.
--   * Least-privilege grants; citizen roles have NO access to officer predictive tables.
--   * Preserves all existing deterministic policy invariants and human-review requirements.

-- 1. Model registry (provenance, SHA-256 checksum, release gate)
CREATE TABLE IF NOT EXISTS app.predictive_model_registry (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    model_name text NOT NULL,
    model_version text NOT NULL,
    source_kind text NOT NULL CHECK (source_kind IN ('SYNTHETIC_DEMO', 'LIVE_OPERATIONAL')),
    label_version text NOT NULL,
    feature_schema_version text NOT NULL DEFAULT '1',
    artifact_sha256 text NULL,
    dataset_sha256 text NULL,
    is_calibrated boolean NOT NULL DEFAULT false,
    enabled_in_demo boolean NOT NULL DEFAULT false,
    enabled_for_production boolean NOT NULL DEFAULT false,
    metrics_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    baselines_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    limitations_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    trained_at timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (model_name, model_version)
);

ALTER TABLE app.predictive_model_registry ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.predictive_model_registry FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.predictive_model_registry FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.predictive_model_registry TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.predictive_model_registry TO loksuno_service_worker;

DROP POLICY IF EXISTS predictive_model_registry_staff_read ON app.predictive_model_registry;
CREATE POLICY predictive_model_registry_staff_read
    ON app.predictive_model_registry
    FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role IN ('officer', 'admin')
        )
    );

-- 2. Prediction snapshots (idempotent per grievance + version + policy_version + model_version)
--    Stores provenance, score/band, reason codes, evidence refs only (NO raw complaint text/PII).
CREATE TABLE IF NOT EXISTS app.prediction_snapshots (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    idempotency_key text NOT NULL UNIQUE,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    subject_ref text NOT NULL,
    department_id uuid NULL REFERENCES app.departments(id) ON DELETE SET NULL,
    prediction_type text NOT NULL,
    source_kind text NOT NULL CHECK (source_kind IN ('SYNTHETIC_DEMO', 'LIVE_OPERATIONAL')),
    model_name text NOT NULL,
    model_version text NOT NULL,
    policy_version text NULL,
    score double precision NULL CHECK (score IS NULL OR (score >= 0.0 AND score <= 1.0)),
    risk_band text NOT NULL,
    sample_size integer NOT NULL DEFAULT 0 CHECK (sample_size >= 0),
    is_calibrated boolean NOT NULL DEFAULT false,
    explanation_factors jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
    missing_inputs jsonb NOT NULL DEFAULT '[]'::jsonb,
    human_review_required boolean NOT NULL DEFAULT true,
    policy_gate_reasons jsonb NOT NULL DEFAULT '[]'::jsonb,
    input_fingerprint text NOT NULL,
    as_of timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_prediction_snapshots_grievance
    ON app.prediction_snapshots (grievance_id, created_at DESC)
    WHERE grievance_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_prediction_snapshots_department
    ON app.prediction_snapshots (department_id, as_of DESC)
    WHERE department_id IS NOT NULL;

ALTER TABLE app.prediction_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.prediction_snapshots FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.prediction_snapshots FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.prediction_snapshots TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.prediction_snapshots TO loksuno_service_worker;

DROP POLICY IF EXISTS prediction_snapshots_staff_read ON app.prediction_snapshots;
CREATE POLICY prediction_snapshots_staff_read
    ON app.prediction_snapshots
    FOR SELECT
    TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role IN ('officer', 'admin')
              AND (sa.department_id IS NULL OR sa.department_id = prediction_snapshots.department_id)
        )
    );

-- 3. Grant the 5 read-only predictive.* tools to all existing department AI agents idempotently.
DO $$
DECLARE
    v_tools text[] := ARRAY[
        'predictive.case_risk',
        'predictive.hotspots',
        'predictive.department_demand',
        'predictive.preventive_recommendations',
        'predictive.model_health'
    ];
    v_tool text;
BEGIN
    FOREACH v_tool IN ARRAY v_tools LOOP
        INSERT INTO app.agent_tool_grants (
            department_agent_id,
            tool_name,
            permission_mode,
            scope_patterns,
            constraints
        )
        SELECT
            a.id,
            v_tool,
            'allow',
            ARRAY[]::text[],
            '{}'::jsonb
        FROM app.department_agents a
        WHERE NOT EXISTS (
            SELECT 1 FROM app.agent_tool_grants g
            WHERE g.department_agent_id = a.id
              AND g.tool_name = v_tool
        );
    END LOOP;
END $$;

-- 4. Rollback notes (manual, non-destructive):
--    DELETE FROM app.agent_tool_grants WHERE tool_name LIKE 'predictive.%';
--    DROP TABLE IF EXISTS app.prediction_snapshots;
--    DROP TABLE IF EXISTS app.predictive_model_registry;
