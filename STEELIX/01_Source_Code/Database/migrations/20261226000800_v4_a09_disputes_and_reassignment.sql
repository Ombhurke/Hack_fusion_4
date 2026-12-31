-- Migration: 20261226000800_v4_a09_disputes_and_reassignment
-- Additive A09 tables: idempotent dispute/reopen receipts & accountable reassignment decisions.

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_reopen_receipts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dispute_or_recurrence_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('citizen_dispute', 'recurrence_candidate')),
    case_id TEXT NOT NULL,
    prior_resolution_id TEXT NOT NULL,
    prior_epoch INTEGER NOT NULL CHECK (prior_epoch >= 1),
    new_epoch INTEGER NOT NULL CHECK (new_epoch >= 1),
    policy_profile TEXT NOT NULL CHECK (policy_profile IN ('municipality', 'contest')),
    outcome TEXT NOT NULL CHECK (
        outcome IN (
            'REOPENED_NEW_EPOCH',
            'ROUTED_TO_SUPERVISOR_REVIEW',
            'REJECTED_STALE_OR_DUPLICATE',
            'ESCALATED_UNSTAFFED_QUEUE'
        )
    ),
    selected_owner_id TEXT,
    prior_owner_excluded BOOLEAN NOT NULL DEFAULT FALSE,
    escalated_supervisor_queue TEXT,
    cancelled_work_order_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    cancelled_timer_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    cancelled_approval_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    continuation_event_id TEXT,
    c6_payload_json JSONB NOT NULL,
    c7_notices_json JSONB NOT NULL DEFAULT '[]'::JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_reopen_receipts_case_epoch
    ON app.v4_reopen_receipts (case_id, new_epoch DESC);

CREATE TABLE IF NOT EXISTS app.v4_reassignment_decisions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    reopen_receipt_id UUID REFERENCES app.v4_reopen_receipts(id) ON DELETE CASCADE,
    case_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    area_id TEXT NOT NULL,
    prior_owner_id TEXT,
    selected_owner_id TEXT,
    prior_owner_excluded BOOLEAN NOT NULL DEFAULT FALSE,
    escalated_supervisor_queue TEXT,
    outcome_code TEXT NOT NULL CHECK (
        outcome_code IN (
            'REASSIGNED_ALTERNATIVE_OFFICER',
            'RETAINED_SINGLE_ELIGIBLE_PRIOR_OFFICER',
            'ESCALATED_UNSTAFFED_QUEUE'
        )
    ),
    excluded_candidates_json JSONB NOT NULL DEFAULT '{}'::JSONB,
    rationale TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_reassignment_decisions_case
    ON app.v4_reassignment_decisions (case_id, created_at DESC);

ALTER TABLE app.v4_reopen_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_reopen_receipts FORCE ROW LEVEL SECURITY;

ALTER TABLE app.v4_reassignment_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_reassignment_decisions FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_reopen_receipts FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.v4_reassignment_decisions FROM PUBLIC, anon;

GRANT SELECT ON TABLE app.v4_reopen_receipts TO authenticated;
GRANT ALL ON TABLE app.v4_reopen_receipts TO service_role;

GRANT SELECT ON TABLE app.v4_reassignment_decisions TO authenticated;
GRANT ALL ON TABLE app.v4_reassignment_decisions TO service_role;

DROP POLICY IF EXISTS v4_reopen_receipts_service_all ON app.v4_reopen_receipts;
CREATE POLICY v4_reopen_receipts_service_all
    ON app.v4_reopen_receipts
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_reopen_receipts TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_reassignment_decisions TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS v4_reopen_receipts_worker_all ON app.v4_reopen_receipts';
        EXECUTE 'CREATE POLICY v4_reopen_receipts_worker_all ON app.v4_reopen_receipts FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'DROP POLICY IF EXISTS v4_reassignment_decisions_worker_all ON app.v4_reassignment_decisions';
        EXECUTE 'CREATE POLICY v4_reassignment_decisions_worker_all ON app.v4_reassignment_decisions FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_reopen_receipts_staff_select ON app.v4_reopen_receipts;
CREATE POLICY v4_reopen_receipts_staff_select
    ON app.v4_reopen_receipts
    FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE g.id::text = app.v4_reopen_receipts.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_reassignment_decisions_service_all ON app.v4_reassignment_decisions;
CREATE POLICY v4_reassignment_decisions_service_all
    ON app.v4_reassignment_decisions
    FOR ALL
    TO service_role
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS v4_reassignment_decisions_staff_select ON app.v4_reassignment_decisions;
CREATE POLICY v4_reassignment_decisions_staff_select
    ON app.v4_reassignment_decisions
    FOR SELECT
    TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE g.id::text = app.v4_reassignment_decisions.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

COMMIT;
