-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- LokSuno v4 Ticket A02: Durable Workflow Execution Runtime Infrastructure.
--
-- Depends on:
--   20261127000700_app_ai_workflow_audit_notifications.sql (app.workflow_jobs, app.outbox_events)
--   20261224000500_bounded_concurrency_and_fair_scheduling.sql
--   20261225000200_frontend_qa_fixes.sql
--
-- Preserves all existing tables, leases, heartbeats, RLS, and reconciliation paths.

-- =============================================================================
-- 1. Extend app.workflow_jobs with durable thread, epoch, graph revision, wake, and cancel fields
-- =============================================================================
ALTER TABLE app.workflow_jobs
    ADD COLUMN IF NOT EXISTS workflow_thread_id uuid NULL,
    ADD COLUMN IF NOT EXISTS workflow_epoch integer NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS pinned_graph_revision text NULL,
    ADD COLUMN IF NOT EXISTS checkpoint_cursor text NULL,
    ADD COLUMN IF NOT EXISTS incident_id uuid NULL,
    ADD COLUMN IF NOT EXISTS wake_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS cancelled_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS cancelled_by text NULL,
    ADD COLUMN IF NOT EXISTS cancel_reason text NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_workflow_jobs_epoch_positive'
          AND conrelid = 'app.workflow_jobs'::regclass
    ) THEN
        ALTER TABLE app.workflow_jobs
            ADD CONSTRAINT chk_workflow_jobs_epoch_positive
            CHECK (workflow_epoch >= 1);
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_workflow_jobs_v4_wake_schedule
    ON app.workflow_jobs (status, wake_at, next_retry_at, created_at)
    WHERE status IN ('PENDING', 'FAILED');

CREATE INDEX IF NOT EXISTS idx_workflow_jobs_v4_thread_epoch
    ON app.workflow_jobs (workflow_thread_id, workflow_epoch)
    WHERE workflow_thread_id IS NOT NULL;

-- =============================================================================
-- 2. Consistent canonical lock ordering helper:
--    case_id -> incident_id -> task_id -> outbox_key
-- =============================================================================
CREATE OR REPLACE FUNCTION app.v4_acquire_ordered_locks(
    p_case_id text,
    p_incident_id text DEFAULT NULL,
    p_task_id text DEFAULT NULL,
    p_outbox_key text DEFAULT NULL
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $$
BEGIN
    IF p_case_id IS NOT NULL AND btrim(p_case_id) <> '' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('v4:case:' || p_case_id, 0));
    END IF;
    IF p_incident_id IS NOT NULL AND btrim(p_incident_id) <> '' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('v4:incident:' || p_incident_id, 0));
    END IF;
    IF p_task_id IS NOT NULL AND btrim(p_task_id) <> '' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('v4:task:' || p_task_id, 0));
    END IF;
    IF p_outbox_key IS NOT NULL AND btrim(p_outbox_key) <> '' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('v4:outbox:' || p_outbox_key, 0));
    END IF;
END;
$$;

REVOKE ALL ON FUNCTION app.v4_acquire_ordered_locks(text, text, text, text) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT EXECUTE ON FUNCTION app.v4_acquire_ordered_locks(text, text, text, text) TO loksuno_service_worker';
    END IF;
END
$$;

-- =============================================================================
-- 3. Durable workflow threads (one canonical writer per case)
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_workflow_threads (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id text NOT NULL UNIQUE,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    incident_id text NULL,
    department_code text NOT NULL DEFAULT 'UNASSIGNED',
    epoch integer NOT NULL DEFAULT 1 CHECK (epoch >= 1),
    revision integer NOT NULL DEFAULT 0 CHECK (revision >= 0),
    pinned_graph_revision text NOT NULL,
    authority_version integer NOT NULL DEFAULT 1 CHECK (authority_version >= 1),
    checkpoint_cursor text NULL,
    checkpoint_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    active_lease_owner text NULL,
    active_lease_epoch integer NOT NULL DEFAULT 0 CHECK (active_lease_epoch >= 0),
    lease_until timestamptz NULL,
    status text NOT NULL DEFAULT 'READY' CHECK (
        status IN (
            'READY',
            'RUNNING',
            'WAITING',
            'COMPLETED',
            'FAILED',
            'DEAD_LETTER',
            'CANCELLED'
        )
    ),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_threads_status_updated
    ON app.v4_workflow_threads (status, updated_at DESC);

ALTER TABLE app.v4_workflow_threads ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_workflow_threads FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_workflow_threads FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_workflow_threads TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_workflow_threads TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_threads_service_worker_all ON app.v4_workflow_threads;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_threads_service_worker_all ON app.v4_workflow_threads FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_threads_staff_select ON app.v4_workflow_threads;
CREATE POLICY v4_threads_staff_select ON app.v4_workflow_threads
    FOR SELECT TO authenticated
    USING (
        (
            grievance_id IS NOT NULL
            AND EXISTS (
                SELECT 1 FROM app.grievances g
                WHERE g.id = app.v4_workflow_threads.grievance_id
                  AND (
                      g.citizen_user_id = app.current_actor_id()
                      OR EXISTS (
                          SELECT 1 FROM app.staff_assignments sa
                          WHERE sa.user_id = app.current_actor_id()
                            AND sa.is_active = true
                            AND (sa.expires_at IS NULL OR sa.expires_at > now())
                            AND (
                                sa.role = 'admin'
                                OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
                                OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
                            )
                      )
                  )
            )
        )
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = 'admin'
        )
    );

-- =============================================================================
-- 4. Unique inbound event inbox (deduplication & pre-wait reply buffering)
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_event_inbox (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id text NOT NULL UNIQUE,
    idempotency_key text NOT NULL UNIQUE,
    kind text NOT NULL,
    case_id text NOT NULL,
    epoch integer NOT NULL CHECK (epoch >= 1),
    revision integer NOT NULL CHECK (revision >= 0),
    incident_id text NULL,
    task_id text NULL,
    cycle_id text NULL,
    correlation_id text NOT NULL,
    policy_version text NOT NULL,
    department_code text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    processing_status text NOT NULL DEFAULT 'BUFFERED' CHECK (
        processing_status IN ('BUFFERED', 'CONSUMED', 'IGNORED_DUPLICATE')
    ),
    consumed_at timestamptz NULL
);

CREATE INDEX IF NOT EXISTS idx_v4_event_inbox_case_status
    ON app.v4_event_inbox (case_id, kind, processing_status, received_at ASC);

ALTER TABLE app.v4_event_inbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_event_inbox FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_event_inbox FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_event_inbox TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_event_inbox TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_event_inbox_service_worker_all ON app.v4_event_inbox;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_event_inbox_service_worker_all ON app.v4_event_inbox FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_event_inbox_staff_select ON app.v4_event_inbox;
CREATE POLICY v4_event_inbox_staff_select ON app.v4_event_inbox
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
-- 5. Persisted waits & scheduled timer wakes (released lease while waiting)
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_workflow_waits (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    thread_id uuid NOT NULL REFERENCES app.v4_workflow_threads(id) ON DELETE CASCADE,
    case_id text NOT NULL,
    incident_id text NULL,
    cycle_id text NULL,
    wait_kind text NOT NULL CHECK (wait_kind IN ('EVENT', 'TIMER', 'EVENT_OR_TIMER')),
    resume_event_kind text NULL,
    pinned_epoch integer NOT NULL CHECK (pinned_epoch >= 1),
    pinned_graph_revision text NOT NULL,
    wake_at timestamptz NULL,
    status text NOT NULL DEFAULT 'WAITING' CHECK (
        status IN ('WAITING', 'WOKEN_BY_EVENT', 'WOKEN_BY_TIMER', 'CANCELLED')
    ),
    woke_by_event_id text NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    woken_at timestamptz NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_v4_active_wait_per_thread_cycle
    ON app.v4_workflow_waits (thread_id, wait_kind, COALESCE(cycle_id, ''))
    WHERE status = 'WAITING';

CREATE INDEX IF NOT EXISTS idx_v4_waits_due_timers
    ON app.v4_workflow_waits (wake_at ASC)
    WHERE status = 'WAITING' AND wake_at IS NOT NULL;

ALTER TABLE app.v4_workflow_waits ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_workflow_waits FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_workflow_waits FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_workflow_waits TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_workflow_waits TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_waits_service_worker_all ON app.v4_workflow_waits;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_waits_service_worker_all ON app.v4_workflow_waits FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_waits_staff_select ON app.v4_workflow_waits;
CREATE POLICY v4_waits_staff_select ON app.v4_workflow_waits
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
-- 6. Transactionally stored action intents, uncertain receipts & checkpoint reconciliation
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_action_intents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    thread_id uuid NULL REFERENCES app.v4_workflow_threads(id) ON DELETE SET NULL,
    case_id text NOT NULL,
    incident_id text NULL,
    task_id text NULL,
    stable_action_key text NOT NULL UNIQUE,
    action_kind text NOT NULL,
    epoch integer NOT NULL CHECK (epoch >= 1),
    checkpoint_cursor text NULL,
    intent_status text NOT NULL DEFAULT 'INTENT_RECORDED' CHECK (
        intent_status IN (
            'INTENT_RECORDED',
            'DISPATCHED_UNCERTAIN',
            'COMMITTED',
            'FAILED_RETRYABLE',
            'DEAD_LETTER',
            'CANCELLED'
        )
    ),
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    provider_receipt jsonb NULL,
    checkpoint_reconciled_at timestamptz NULL,
    outbox_event_id uuid NULL REFERENCES app.outbox_events(id) ON DELETE SET NULL,
    last_error_code text NULL,
    last_error_detail text NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    committed_at timestamptz NULL
);

CREATE INDEX IF NOT EXISTS idx_v4_action_intents_case_status
    ON app.v4_action_intents (case_id, intent_status, updated_at DESC);

ALTER TABLE app.v4_action_intents ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_action_intents FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_action_intents FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_action_intents TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_action_intents TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_action_intents_service_worker_all ON app.v4_action_intents;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_action_intents_service_worker_all ON app.v4_action_intents FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_action_intents_staff_select ON app.v4_action_intents;
CREATE POLICY v4_action_intents_staff_select ON app.v4_action_intents
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );
