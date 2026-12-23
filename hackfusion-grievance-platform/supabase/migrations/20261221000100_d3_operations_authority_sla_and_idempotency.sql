-- D3 Additive Migration: Authority expiry/availability, single-owner guard,
-- idempotent operational receipts, field delegations, and policy decision logs.
-- UNAPPLIED LOCAL MIGRATION — D1 coordinates combined migration ordering & isolated rehearsal.
-- Never alter hosted data or apply without explicit user authorization.
--
-- Depends on:
--   20261127000400_app_users_and_staff.sql (app.staff_assignments)
--   20261127000500_app_grievances_and_privacy.sql (app.grievances, app.grievance_assignments)
--   20261201000500_sla_replay_open311_o10_v10_i1.sql (app.sla_escalations)
--   20261213000100_phase5_access_hierarchy_and_governance_fixes.sql

-- =============================================================================
-- 1. Optional role expiry & availability status on app.staff_assignments
-- =============================================================================
ALTER TABLE app.staff_assignments
    ADD COLUMN IF NOT EXISTS expires_at timestamptz NULL;

ALTER TABLE app.staff_assignments
    ADD COLUMN IF NOT EXISTS availability_status text NOT NULL DEFAULT 'AVAILABLE';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_staff_availability_status'
          AND conrelid = 'app.staff_assignments'::regclass
    ) THEN
        ALTER TABLE app.staff_assignments
            ADD CONSTRAINT chk_staff_availability_status
            CHECK (availability_status IN ('AVAILABLE', 'UNAVAILABLE', 'ON_LEAVE'));
    END IF;
END
$$;

-- =============================================================================
-- 2. Single accountable active assignment per grievance
--    Pre-check before hosted apply:
--      SELECT grievance_id, COUNT(*) FROM app.grievance_assignments
--      WHERE effective_to IS NULL GROUP BY grievance_id HAVING COUNT(*) > 1;
-- =============================================================================
CREATE UNIQUE INDEX IF NOT EXISTS uq_grievance_single_active_assignment
    ON app.grievance_assignments (grievance_id)
    WHERE effective_to IS NULL;

-- =============================================================================
-- 3. Durable B4 / operational action idempotency receipts
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.operational_action_receipts (
    operation_id text PRIMARY KEY,
    trace_id text NULL,
    action_type text NOT NULL,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    actor_user_id uuid NOT NULL REFERENCES app.user_profiles(id),
    expected_version integer NULL,
    action_digest text NULL,
    outcome text NOT NULL CHECK (
        outcome IN (
            'ELIGIBLE',
            'DENIED',
            'REQUIRES_SUPERVISOR_REVIEW',
            'OUT_OF_SCOPE',
            'UNCERTAIN_NEEDS_REVIEW'
        )
    ),
    response_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_op_receipts_grievance
    ON app.operational_action_receipts (grievance_id, created_at DESC);

ALTER TABLE app.operational_action_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.operational_action_receipts FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.operational_action_receipts FROM PUBLIC;
GRANT SELECT, INSERT ON TABLE app.operational_action_receipts TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.operational_action_receipts TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS op_receipts_service_worker_all ON app.operational_action_receipts;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY op_receipts_service_worker_all ON app.operational_action_receipts FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS op_receipts_staff_select ON app.operational_action_receipts;
CREATE POLICY op_receipts_staff_select ON app.operational_action_receipts
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = app.operational_action_receipts.grievance_id
        )
    );

DROP POLICY IF EXISTS op_receipts_staff_insert ON app.operational_action_receipts;
CREATE POLICY op_receipts_staff_insert ON app.operational_action_receipts
    FOR INSERT TO authenticated
    WITH CHECK (
        actor_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'supervisor', 'admin')
        )
    );

-- =============================================================================
-- 4. Field delegation records with SLA deadline snapshot preservation
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.field_delegations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    delegated_by_user_id uuid NOT NULL REFERENCES app.user_profiles(id),
    target_officer_id uuid NOT NULL REFERENCES app.user_profiles(id),
    delegation_scope text NOT NULL CHECK (
        delegation_scope IN (
            'FIELD_INSPECTION',
            'ONSITE_VERIFICATION',
            'FOLLOW_UP',
            'CITIZEN_COORDINATION'
        )
    ),
    status text NOT NULL CHECK (
        status IN ('DELEGATED', 'SAFE_QUEUE_FALLBACK', 'COMPLETED', 'CANCELLED')
    ),
    fallback_queue text NULL,
    reason text NOT NULL,
    sla_due_at_snapshot timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_field_delegations_grievance
    ON app.field_delegations (grievance_id, created_at DESC);

ALTER TABLE app.field_delegations ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.field_delegations FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.field_delegations FROM PUBLIC;
GRANT SELECT, INSERT ON TABLE app.field_delegations TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.field_delegations TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS field_delegations_service_worker_all ON app.field_delegations;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY field_delegations_service_worker_all ON app.field_delegations FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS field_delegations_staff_select ON app.field_delegations;
CREATE POLICY field_delegations_staff_select ON app.field_delegations
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = app.field_delegations.grievance_id
        )
    );

DROP POLICY IF EXISTS field_delegations_supervisor_insert ON app.field_delegations;
CREATE POLICY field_delegations_supervisor_insert ON app.field_delegations
    FOR INSERT TO authenticated
    WITH CHECK (
        delegated_by_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('supervisor', 'admin')
        )
    );

-- =============================================================================
-- 5. Auditable B3 operational policy decisions
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.operational_policy_decisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    actor_user_id uuid NULL REFERENCES app.user_profiles(id),
    trace_id text NULL,
    outcome text NOT NULL CHECK (
        outcome IN (
            'ELIGIBLE',
            'DENIED',
            'REQUIRES_SUPERVISOR_REVIEW',
            'OUT_OF_SCOPE',
            'UNCERTAIN_NEEDS_REVIEW'
        )
    ),
    rule_code text NOT NULL,
    allowed_action text NULL,
    queue_name text NOT NULL,
    policy_version text NOT NULL,
    confidence double precision NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_policy_decisions_grievance
    ON app.operational_policy_decisions (grievance_id, created_at DESC);

ALTER TABLE app.operational_policy_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.operational_policy_decisions FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.operational_policy_decisions FROM PUBLIC;
GRANT SELECT, INSERT ON TABLE app.operational_policy_decisions TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.operational_policy_decisions TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS policy_decisions_service_worker_all ON app.operational_policy_decisions;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY policy_decisions_service_worker_all ON app.operational_policy_decisions FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS policy_decisions_staff_select ON app.operational_policy_decisions;
CREATE POLICY policy_decisions_staff_select ON app.operational_policy_decisions
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = app.operational_policy_decisions.grievance_id
        )
    );

DROP POLICY IF EXISTS policy_decisions_staff_insert ON app.operational_policy_decisions;
CREATE POLICY policy_decisions_staff_insert ON app.operational_policy_decisions
    FOR INSERT TO authenticated
    WITH CHECK (
        actor_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'supervisor', 'admin')
        )
    );
