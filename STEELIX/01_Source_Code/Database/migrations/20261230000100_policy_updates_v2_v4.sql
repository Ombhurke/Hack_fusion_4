-- Additive migration for HackFusion 4.0 Policy Updates (V2, V3, V4)
-- Adds policy snapshot history, structured intake field definitions (fields.csv),
-- taluka-level category overrides (local_rules.csv), evidence modes, escalation windows,
-- and cleans up the Mahur LGD taluka alias linkage without touching existing admin/citizen rows.

-- 1. Extend app.category_master with V2-V4 policy metadata (safe defaults preserve V1 rows)
ALTER TABLE app.category_master
    ADD COLUMN IF NOT EXISTS required_fields text[] NOT NULL DEFAULT '{}'::text[],
    ADD COLUMN IF NOT EXISTS evidence_mode text NULL,
    ADD COLUMN IF NOT EXISTS escalation_supervisor_hours integer NOT NULL DEFAULT 24,
    ADD COLUMN IF NOT EXISTS escalation_senior_hours integer NOT NULL DEFAULT 12,
    ADD COLUMN IF NOT EXISTS policy_version text NOT NULL DEFAULT 'V1';

ALTER TABLE app.category_master
    DROP CONSTRAINT IF EXISTS chk_category_evidence_mode;
ALTER TABLE app.category_master
    ADD CONSTRAINT chk_category_evidence_mode
    CHECK (evidence_mode IS NULL OR evidence_mode IN ('before_after', 'officer_note'));

ALTER TABLE app.category_master
    DROP CONSTRAINT IF EXISTS chk_category_escalation_hours_positive;
ALTER TABLE app.category_master
    ADD CONSTRAINT chk_category_escalation_hours_positive
    CHECK (escalation_supervisor_hours > 0 AND escalation_senior_hours > 0);

-- 2. Extend app.grievances with V2-V4 policy snapshot state & citizen answers
ALTER TABLE app.grievances
    ADD COLUMN IF NOT EXISTS policy_answers jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS policy_version text NOT NULL DEFAULT 'V1',
    ADD COLUMN IF NOT EXISTS requires_human_review boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS evidence_mode text NULL,
    ADD COLUMN IF NOT EXISTS escalation_supervisor_hours integer NOT NULL DEFAULT 24,
    ADD COLUMN IF NOT EXISTS escalation_senior_hours integer NOT NULL DEFAULT 12;

ALTER TABLE app.grievances
    DROP CONSTRAINT IF EXISTS chk_grievances_evidence_mode;
ALTER TABLE app.grievances
    ADD CONSTRAINT chk_grievances_evidence_mode
    CHECK (evidence_mode IS NULL OR evidence_mode IN ('before_after', 'officer_note'));

ALTER TABLE app.grievances
    DROP CONSTRAINT IF EXISTS chk_grievances_escalation_hours_positive;
ALTER TABLE app.grievances
    ADD CONSTRAINT chk_grievances_escalation_hours_positive
    CHECK (escalation_supervisor_hours > 0 AND escalation_senior_hours > 0);

-- 3. Policy version log (tracks V1 -> V2 -> V3 -> V4 activations idempotently)
CREATE TABLE IF NOT EXISTS app.policy_snapshots (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version_tag text NOT NULL UNIQUE CHECK (length(TRIM(BOTH FROM version_tag)) >= 2),
    is_active boolean NOT NULL DEFAULT false,
    source_dir text NOT NULL,
    manifest_sha256 text NOT NULL,
    department_count integer NOT NULL CHECK (department_count > 0),
    category_count integer NOT NULL CHECK (category_count > 0),
    field_count integer NOT NULL DEFAULT 0 CHECK (field_count >= 0),
    local_rule_count integer NOT NULL DEFAULT 0 CHECK (local_rule_count >= 0),
    validation_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    re_evaluation_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    activated_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_policy_snapshots_single_active
    ON app.policy_snapshots (is_active)
    WHERE is_active = true;

-- 4. Structured intake fields (from V2/V3/V4 fields.csv)
CREATE TABLE IF NOT EXISTS app.policy_intake_fields (
    field_id text PRIMARY KEY CHECK (length(TRIM(BOTH FROM field_id)) >= 1),
    prompt text NOT NULL CHECK (length(TRIM(BOTH FROM prompt)) >= 1),
    field_type text NOT NULL CHECK (field_type IN ('text', 'integer', 'boolean', 'enum')),
    constraint_spec text NOT NULL DEFAULT '',
    policy_version text NOT NULL DEFAULT 'V2',
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- 5. Local taluka rules (at most 1 row per (category_id, taluka_name))
CREATE TABLE IF NOT EXISTS app.policy_local_rules (
    category_id text NOT NULL REFERENCES app.category_master(category_id) ON DELETE CASCADE,
    taluka_name text NOT NULL CHECK (length(TRIM(BOTH FROM taluka_name)) >= 1),
    jurisdiction_id uuid NULL REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    source_department_id text NOT NULL,
    sla_days integer NOT NULL CHECK (sla_days > 0),
    require_review boolean NOT NULL DEFAULT false,
    policy_version text NOT NULL DEFAULT 'V2',
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (category_id, taluka_name)
);

CREATE INDEX IF NOT EXISTS idx_policy_local_rules_jurisdiction
    ON app.policy_local_rules (jurisdiction_id, category_id);

-- 6. Grants & RLS (least-privilege)
REVOKE ALL ON TABLE app.policy_snapshots, app.policy_intake_fields, app.policy_local_rules FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.policy_snapshots, app.policy_intake_fields, app.policy_local_rules TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.policy_snapshots, app.policy_intake_fields, app.policy_local_rules TO loksuno_service_worker';
    END IF;
END
$$;

ALTER TABLE app.policy_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.policy_snapshots FORCE ROW LEVEL SECURITY;
ALTER TABLE app.policy_intake_fields ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.policy_intake_fields FORCE ROW LEVEL SECURITY;
ALTER TABLE app.policy_local_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.policy_local_rules FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS policy_snapshots_auth_read ON app.policy_snapshots;
CREATE POLICY policy_snapshots_auth_read ON app.policy_snapshots
    FOR SELECT TO authenticated USING (app.current_actor_id() IS NOT NULL);

DROP POLICY IF EXISTS policy_intake_fields_auth_read ON app.policy_intake_fields;
CREATE POLICY policy_intake_fields_auth_read ON app.policy_intake_fields
    FOR SELECT TO authenticated USING (app.current_actor_id() IS NOT NULL);

DROP POLICY IF EXISTS policy_local_rules_auth_read ON app.policy_local_rules;
CREATE POLICY policy_local_rules_auth_read ON app.policy_local_rules
    FOR SELECT TO authenticated USING (app.current_actor_id() IS NOT NULL);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        DROP POLICY IF EXISTS policy_snapshots_worker_all ON app.policy_snapshots;
        EXECUTE 'CREATE POLICY policy_snapshots_worker_all ON app.policy_snapshots FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        DROP POLICY IF EXISTS policy_intake_fields_worker_all ON app.policy_intake_fields;
        EXECUTE 'CREATE POLICY policy_intake_fields_worker_all ON app.policy_intake_fields FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        DROP POLICY IF EXISTS policy_local_rules_worker_all ON app.policy_local_rules;
        EXECUTE 'CREATE POLICY policy_local_rules_worker_all ON app.policy_local_rules FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

-- 7. Clean up Mahur / Mahoor LGD 4095 link if duplicate SUBDIST-MH-4095 exists with zero references
DO $$
DECLARE
    v_nanded_dist_id uuid;
    v_subdist_dup_id uuid;
BEGIN
    SELECT id INTO v_nanded_dist_id
    FROM app.jurisdictions
    WHERE jurisdiction_level = 'DISTRICT' AND lgd_code = '485'
    LIMIT 1;

    SELECT id INTO v_subdist_dup_id
    FROM app.jurisdictions
    WHERE jurisdiction_code = 'SUBDIST-MH-4095'
    LIMIT 1;

    IF v_subdist_dup_id IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM app.department_jurisdictions WHERE jurisdiction_id = v_subdist_dup_id)
           AND NOT EXISTS (SELECT 1 FROM app.grievances WHERE jurisdiction_id = v_subdist_dup_id)
           AND NOT EXISTS (SELECT 1 FROM app.staff_assignments WHERE jurisdiction_id = v_subdist_dup_id)
           AND NOT EXISTS (SELECT 1 FROM app.historical_grievances WHERE jurisdiction_id = v_subdist_dup_id) THEN
            DELETE FROM app.jurisdictions WHERE id = v_subdist_dup_id;
        END IF;
    END IF;

    IF v_nanded_dist_id IS NOT NULL THEN
        UPDATE app.jurisdictions
        SET parent_jurisdiction_id = COALESCE(parent_jurisdiction_id, v_nanded_dist_id),
            lgd_code = COALESCE(lgd_code, '4095'),
            aliases = CASE
                WHEN 'Mahoor' = ANY(aliases) THEN aliases
                ELSE array_append(aliases, 'Mahoor')
            END,
            updated_at = now()
        WHERE jurisdiction_code = 'TALUKA-MAHUR';
    END IF;
END
$$;
