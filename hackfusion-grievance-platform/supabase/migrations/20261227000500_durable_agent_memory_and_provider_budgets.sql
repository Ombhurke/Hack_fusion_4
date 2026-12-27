-- Additive Migration: Durable AI Employee Memory Lifecycle, Receipts,
-- Cross-Process Provider Budgets & Queue Scalability Indexes.
-- Safe, idempotent, zero destructive drops.
--
-- Rollback guide (manual if ever needed):
--   DROP TABLE IF EXISTS app.agent_memory_receipts;
--   DROP TABLE IF EXISTS app.provider_budget_windows;
--   DROP TABLE IF EXISTS app.provider_rate_policies;
--   DROP INDEX IF EXISTS app.uq_agent_memory_active_dedup;
--   DROP INDEX IF EXISTS app.idx_agent_memory_dept_status_created;
--   DROP INDEX IF EXISTS app.idx_agent_memory_conflict_group;
--   DROP INDEX IF EXISTS app.idx_workflow_jobs_dept_pending_age;
--   DROP INDEX IF EXISTS app.idx_workflow_jobs_provider_pending;
--   DROP INDEX IF EXISTS app.idx_workflow_jobs_completed_latency;
--   DROP INDEX IF EXISTS app.idx_grievances_dept_open_priority;
--   (Added nullable/defaulted columns on app.agent_memory_records are backwards-compatible.)

-- ---------------------------------------------------------------------------
-- 1. Extend app.agent_memory_records with lifecycle, provenance, dedup & epoch
-- ---------------------------------------------------------------------------
ALTER TABLE app.agent_memory_records
    ADD COLUMN IF NOT EXISTS memory_type text NOT NULL DEFAULT 'learned_fact',
    ADD COLUMN IF NOT EXISTS review_status text NOT NULL DEFAULT 'approved',
    ADD COLUMN IF NOT EXISTS review_reason text NULL,
    ADD COLUMN IF NOT EXISTS reviewed_by_user_id uuid NULL REFERENCES app.user_profiles(id),
    ADD COLUMN IF NOT EXISTS reviewed_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS pinned_epoch integer NULL,
    ADD COLUMN IF NOT EXISTS employee_revision_id uuid NULL REFERENCES app.department_agent_revisions(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS dedup_key text NULL,
    ADD COLUMN IF NOT EXISTS superseded_by_id uuid NULL REFERENCES app.agent_memory_records(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS contradicts_memory_id uuid NULL REFERENCES app.agent_memory_records(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS conflict_group_id text NULL,
    ADD COLUMN IF NOT EXISTS proposal_source text NOT NULL DEFAULT 'human_review',
    ADD COLUMN IF NOT EXISTS retrieval_count integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS last_retrieved_at timestamptz NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_agent_memory_type'
          AND conrelid = 'app.agent_memory_records'::regclass
    ) THEN
        ALTER TABLE app.agent_memory_records
            ADD CONSTRAINT chk_agent_memory_type CHECK (
                memory_type IN (
                    'case_context',
                    'learned_fact',
                    'approved_instruction',
                    'historical_outcome',
                    'pending_followup',
                    'tool_outcome',
                    'conflict_review'
                )
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_agent_memory_review_status'
          AND conrelid = 'app.agent_memory_records'::regclass
    ) THEN
        ALTER TABLE app.agent_memory_records
            ADD CONSTRAINT chk_agent_memory_review_status CHECK (
                review_status IN (
                    'pending_review',
                    'approved',
                    'rejected',
                    'revoked',
                    'superseded'
                )
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_agent_memory_proposal_source'
          AND conrelid = 'app.agent_memory_records'::regclass
    ) THEN
        ALTER TABLE app.agent_memory_records
            ADD CONSTRAINT chk_agent_memory_proposal_source CHECK (
                proposal_source IN (
                    'system_verified',
                    'ai_proposal',
                    'approved_feedback',
                    'human_review',
                    'tool_receipt',
                    'historical_case'
                )
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_agent_memory_pinned_epoch'
          AND conrelid = 'app.agent_memory_records'::regclass
    ) THEN
        ALTER TABLE app.agent_memory_records
            ADD CONSTRAINT chk_agent_memory_pinned_epoch CHECK (
                pinned_epoch IS NULL OR pinned_epoch >= 1
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_agent_memory_instruction_reviewed'
          AND conrelid = 'app.agent_memory_records'::regclass
    ) THEN
        ALTER TABLE app.agent_memory_records
            ADD CONSTRAINT chk_agent_memory_instruction_reviewed CHECK (
                NOT (
                    trust_tier = 'approved_instruction'
                    AND is_approved = true
                    AND approved_by_user_id IS NULL
                )
            );
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_agent_memory_ai_proposal_untrusted'
          AND conrelid = 'app.agent_memory_records'::regclass
    ) THEN
        ALTER TABLE app.agent_memory_records
            ADD CONSTRAINT chk_agent_memory_ai_proposal_untrusted CHECK (
                NOT (
                    proposal_source = 'ai_proposal'
                    AND review_status = 'pending_review'
                    AND is_approved = true
                )
            );
    END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_memory_active_dedup
    ON app.agent_memory_records (department_id, dedup_key)
    WHERE dedup_key IS NOT NULL
      AND revoked_at IS NULL
      AND review_status IN ('pending_review', 'approved');

CREATE INDEX IF NOT EXISTS idx_agent_memory_dept_status_created
    ON app.agent_memory_records (department_id, review_status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_agent_memory_conflict_group
    ON app.agent_memory_records (department_id, conflict_group_id)
    WHERE conflict_group_id IS NOT NULL AND revoked_at IS NULL;

-- ---------------------------------------------------------------------------
-- 2. Append-only memory retrieval & write receipts (Execution & Memory Explorer)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS app.agent_memory_receipts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    source_department_code text NOT NULL,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE SET NULL,
    memory_id uuid NULL REFERENCES app.agent_memory_records(id) ON DELETE SET NULL,
    run_id uuid NULL,
    pinned_epoch integer NULL CHECK (pinned_epoch IS NULL OR pinned_epoch >= 1),
    action text NOT NULL CHECK (
        action IN (
            'recalled',
            'proposed',
            'saved_verified',
            'approved',
            'rejected',
            'revoked',
            'superseded',
            'conflict_flagged',
            'deduped',
            'outage'
        )
    ),
    actor_kind text NOT NULL CHECK (
        actor_kind IN ('ai_employee', 'officer', 'supervisor', 'admin', 'system_worker')
    ),
    actor_user_id uuid NULL REFERENCES app.user_profiles(id),
    safe_summary text NOT NULL CHECK (length(safe_summary) <= 600),
    source_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
    status text NOT NULL DEFAULT 'succeeded' CHECK (
        status IN ('succeeded', 'degraded', 'blocked', 'failed')
    ),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_agent_memory_receipts_dept_created
    ON app.agent_memory_receipts (department_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_agent_memory_receipts_grievance
    ON app.agent_memory_receipts (grievance_id, created_at DESC)
    WHERE grievance_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_agent_memory_receipts_run
    ON app.agent_memory_receipts (run_id, created_at DESC)
    WHERE run_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_agent_memory_receipts_memory
    ON app.agent_memory_receipts (memory_id, created_at DESC)
    WHERE memory_id IS NOT NULL;

REVOKE ALL ON TABLE app.agent_memory_receipts FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.agent_memory_receipts TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.agent_memory_receipts TO loksuno_service_worker';
    END IF;
END
$$;

ALTER TABLE app.agent_memory_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.agent_memory_receipts FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS agent_memory_receipts_service_worker_all ON app.agent_memory_receipts;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY agent_memory_receipts_service_worker_all ON app.agent_memory_receipts FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS agent_memory_receipts_staff_select ON app.agent_memory_receipts;
CREATE POLICY agent_memory_receipts_staff_select ON app.agent_memory_receipts
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.department_id = app.agent_memory_receipts.department_id
        )
    );

-- ---------------------------------------------------------------------------
-- 3. Shared cross-process provider concurrency & rate-budget tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS app.provider_rate_policies (
    provider_name text PRIMARY KEY,
    max_concurrency integer NOT NULL DEFAULT 4 CHECK (max_concurrency >= 1 AND max_concurrency <= 100),
    rpm_limit integer NOT NULL DEFAULT 30 CHECK (rpm_limit >= 1 AND rpm_limit <= 10000),
    tpm_limit integer NOT NULL DEFAULT 200000 CHECK (tpm_limit >= 1000 AND tpm_limit <= 100000000),
    daily_request_limit integer NOT NULL DEFAULT 2000 CHECK (daily_request_limit >= 1 AND daily_request_limit <= 1000000),
    updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO app.provider_rate_policies (
    provider_name, max_concurrency, rpm_limit, tpm_limit, daily_request_limit
)
VALUES
    ('gemini', 4, 30, 200000, 2000),
    ('openai', 4, 30, 200000, 2000),
    ('anthropic', 4, 30, 200000, 2000),
    ('local_vllm', 4, 60, 500000, 10000)
ON CONFLICT (provider_name) DO NOTHING;

CREATE TABLE IF NOT EXISTS app.provider_budget_windows (
    provider_name text NOT NULL,
    window_kind text NOT NULL CHECK (window_kind IN ('minute', 'day')),
    window_start timestamptz NOT NULL,
    requests_used integer NOT NULL DEFAULT 0 CHECK (requests_used >= 0),
    tokens_used bigint NOT NULL DEFAULT 0 CHECK (tokens_used >= 0),
    throttled_count integer NOT NULL DEFAULT 0 CHECK (throttled_count >= 0),
    timeout_count integer NOT NULL DEFAULT 0 CHECK (timeout_count >= 0),
    budget_blocked_count integer NOT NULL DEFAULT 0 CHECK (budget_blocked_count >= 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider_name, window_kind, window_start)
);

CREATE INDEX IF NOT EXISTS idx_provider_budget_windows_recent
    ON app.provider_budget_windows (window_kind, window_start DESC);

REVOKE ALL ON TABLE app.provider_rate_policies FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.provider_budget_windows FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.provider_rate_policies TO authenticated;
GRANT SELECT ON TABLE app.provider_budget_windows TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.provider_rate_policies TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.provider_budget_windows TO loksuno_service_worker';
    END IF;
END
$$;

ALTER TABLE app.provider_rate_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.provider_rate_policies FORCE ROW LEVEL SECURITY;
ALTER TABLE app.provider_budget_windows ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.provider_budget_windows FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS provider_rate_policies_worker_all ON app.provider_rate_policies;
DROP POLICY IF EXISTS provider_budget_windows_worker_all ON app.provider_budget_windows;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY provider_rate_policies_worker_all ON app.provider_rate_policies FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'CREATE POLICY provider_budget_windows_worker_all ON app.provider_budget_windows FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS provider_rate_policies_admin_select ON app.provider_rate_policies;
CREATE POLICY provider_rate_policies_admin_select ON app.provider_rate_policies
    FOR SELECT TO authenticated
    USING (app.is_platform_admin(app.current_actor_id()));

DROP POLICY IF EXISTS provider_budget_windows_admin_select ON app.provider_budget_windows;
CREATE POLICY provider_budget_windows_admin_select ON app.provider_budget_windows
    FOR SELECT TO authenticated
    USING (app.is_platform_admin(app.current_actor_id()));

-- ---------------------------------------------------------------------------
-- 4. Queue & grievance scalability indexes (no table rewrites on small DBs)
-- ---------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_workflow_jobs_dept_pending_age
    ON app.workflow_jobs (department_id, status, next_retry_at, created_at)
    WHERE status IN ('PENDING', 'FAILED', 'LEASED');

CREATE INDEX IF NOT EXISTS idx_workflow_jobs_provider_pending
    ON app.workflow_jobs (provider_name, status, next_retry_at)
    WHERE status IN ('PENDING', 'FAILED', 'LEASED');

CREATE INDEX IF NOT EXISTS idx_workflow_jobs_completed_latency
    ON app.workflow_jobs (updated_at DESC)
    WHERE status = 'COMPLETED';

CREATE INDEX IF NOT EXISTS idx_grievances_dept_open_priority
    ON app.grievances (department_id, is_sensitive, priority, sla_due_at)
    WHERE status NOT IN ('CLOSED', 'REJECTED');
