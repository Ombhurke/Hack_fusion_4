-- D1 Batch C Additive Migration: Durable Agent Memory, Feedback & Proactive Scan Cursor
-- NOTE: Prepare locally only. DO NOT apply to hosted Supabase without explicit authorization.

CREATE TABLE IF NOT EXISTS app.agent_memory_records (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    source_department_code text NOT NULL,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    case_version integer NULL CHECK (case_version IS NULL OR case_version >= 1),
    category text NOT NULL CHECK (
        category IN (
            'working_memory',
            'historical_reference',
            'department_knowledge',
            'approved_feedback',
            'pending_followup',
            'tool_outcome'
        )
    ),
    trust_tier text NOT NULL CHECK (
        trust_tier IN (
            'authoritative_policy',
            'approved_instruction',
            'verified_fact',
            'historical_example',
            'ai_interpretation',
            'unverified_feedback'
        )
    ),
    content text NOT NULL CHECK (length(content) <= 4000),
    source_ref text NOT NULL,
    is_sensitive boolean NOT NULL DEFAULT false,
    is_approved boolean NOT NULL DEFAULT false,
    approved_by_user_id uuid NULL REFERENCES app.user_profiles(id),
    approved_at timestamptz NULL,
    revoked_at timestamptz NULL,
    expires_at timestamptz NULL,
    retention_tag text NOT NULL DEFAULT 'standard',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT chk_agent_memory_unverified_not_approved CHECK (
        NOT (trust_tier = 'unverified_feedback' AND is_approved = true)
    )
);

CREATE TABLE IF NOT EXISTS app.agent_feedback_records (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    source_department_code text NOT NULL,
    recommendation_id text NOT NULL,
    execution_id text NULL,
    kind text NOT NULL CHECK (
        kind IN (
            'helpful',
            'unhelpful',
            'incorrect_classification',
            'incorrect_recommendation',
            'missing_information',
            'unsupported_claim',
            'incorrect_source'
        )
    ),
    comment text NOT NULL CHECK (length(comment) <= 1000),
    suggested_correction text NULL CHECK (
        suggested_correction IS NULL OR length(suggested_correction) <= 1000
    ),
    rejection_reason text NULL CHECK (
        rejection_reason IS NULL OR length(rejection_reason) <= 500
    ),
    source_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
    submitted_by_user_id uuid NOT NULL REFERENCES app.user_profiles(id),
    review_status text NOT NULL DEFAULT 'pending_review' CHECK (
        review_status IN ('pending_review', 'promoted', 'dismissed')
    ),
    promoted_memory_id uuid NULL REFERENCES app.agent_memory_records(id) ON DELETE SET NULL,
    reviewed_by_user_id uuid NULL REFERENCES app.user_profiles(id),
    reviewed_at timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.proactive_scan_state (
    scanner_key text PRIMARY KEY,
    cursor_updated_at timestamptz NULL,
    cursor_grievance_id uuid NULL,
    last_scanned_at timestamptz NOT NULL DEFAULT now(),
    last_scanned_count integer NOT NULL DEFAULT 0,
    last_dispatched_count integer NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_agent_memory_dept_trust
    ON app.agent_memory_records (department_id, trust_tier, created_at DESC)
    WHERE revoked_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_agent_memory_grievance
    ON app.agent_memory_records (grievance_id, created_at DESC)
    WHERE grievance_id IS NOT NULL AND revoked_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_agent_feedback_dept_status
    ON app.agent_feedback_records (department_id, review_status, created_at DESC);

-- Fail-closed grants & strict staff-only RLS (citizens NEVER access internal AI memory/feedback).
REVOKE ALL ON TABLE app.agent_memory_records FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.agent_feedback_records FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.proactive_scan_state FROM PUBLIC, anon;

GRANT SELECT ON TABLE app.agent_memory_records TO authenticated;
GRANT SELECT, INSERT ON TABLE app.agent_feedback_records TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.agent_memory_records TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.agent_feedback_records TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.proactive_scan_state TO loksuno_service_worker';
    END IF;
END
$$;

ALTER TABLE app.agent_memory_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.agent_memory_records FORCE ROW LEVEL SECURITY;
ALTER TABLE app.agent_feedback_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.agent_feedback_records FORCE ROW LEVEL SECURITY;
ALTER TABLE app.proactive_scan_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.proactive_scan_state FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS agent_memory_service_worker_all ON app.agent_memory_records;
DROP POLICY IF EXISTS agent_feedback_service_worker_all ON app.agent_feedback_records;
DROP POLICY IF EXISTS proactive_scan_service_worker_all ON app.proactive_scan_state;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY agent_memory_service_worker_all ON app.agent_memory_records FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'CREATE POLICY agent_feedback_service_worker_all ON app.agent_feedback_records FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'CREATE POLICY proactive_scan_service_worker_all ON app.proactive_scan_state FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS agent_memory_staff_select ON app.agent_memory_records;
CREATE POLICY agent_memory_staff_select ON app.agent_memory_records
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.department_id = app.agent_memory_records.department_id
              AND (app.agent_memory_records.is_sensitive = false OR sa.role IN ('supervisor', 'admin'))
        )
    );

DROP POLICY IF EXISTS agent_feedback_staff_select ON app.agent_feedback_records;
CREATE POLICY agent_feedback_staff_select ON app.agent_feedback_records
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.department_id = app.agent_feedback_records.department_id
        )
    );

DROP POLICY IF EXISTS agent_feedback_staff_insert ON app.agent_feedback_records;
CREATE POLICY agent_feedback_staff_insert ON app.agent_feedback_records
    FOR INSERT TO authenticated
    WITH CHECK (
        submitted_by_user_id = app.current_actor_id()
        AND (
            app.is_platform_admin(app.current_actor_id())
            OR EXISTS (
                SELECT 1
                FROM app.staff_assignments sa
                WHERE sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND sa.department_id = app.agent_feedback_records.department_id
            )
        )
    );
