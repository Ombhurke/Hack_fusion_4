-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- LokSuno v4 Ticket A08: Canonical Decision Engine (Phase 4 / M6, CP14-15 / G02, G03, G06, X23, X30).
--
-- Depends on:
--   20261226000600_v4_a07_dispatch_and_replies.sql
--
-- Enforces authoritative R00-R10/R99 transitions, digital read-back verification, and replay idempotency.

-- =============================================================================
-- 1. Versioned C5 decision preview packets
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_decision_packets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    packet_id text NOT NULL,
    version integer NOT NULL CHECK (version >= 1),
    case_id text NOT NULL,
    epoch integer NOT NULL CHECK (epoch >= 1),
    controlling_rule_id text NOT NULL CHECK (
        controlling_rule_id IN ('R00','R01','R02','R03','R04','R05','R06','R07','R08','R09','R10','R99')
    ),
    digest text NOT NULL,
    requires_independent_review boolean NOT NULL DEFAULT false,
    all_blockers jsonb NOT NULL DEFAULT '[]'::jsonb,
    required_facts jsonb NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (packet_id, version)
);

-- =============================================================================
-- 2. Canonical idempotent decision commits (with C6 resolution_identity_id)
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_decision_commits (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    idempotency_key text NOT NULL UNIQUE,
    resolution_identity_id text NOT NULL UNIQUE,
    case_id text NOT NULL,
    epoch integer NOT NULL CHECK (epoch >= 1),
    packet_id text NOT NULL,
    packet_version integer NOT NULL CHECK (packet_version >= 1),
    packet_digest text NOT NULL,
    controlling_rule_id text NOT NULL CHECK (
        controlling_rule_id IN ('R00','R01','R02','R03','R04','R05','R06','R07','R08','R09','R10','R99')
    ),
    resulting_status text NOT NULL CHECK (
        resulting_status IN ('RESOLVED', 'HELD', 'NEEDS_REVIEW', 'ESCALATED', 'REJECTED_STALE')
    ),
    actor_kind text NOT NULL CHECK (actor_kind IN ('AI_SYSTEM', 'OFFICER', 'SUPERVISOR', 'ADMIN')),
    actor_id text NOT NULL,
    digital_readback_verified boolean NOT NULL DEFAULT false,
    digital_effect_receipt jsonb NULL,
    r07_exception_evidence_version integer NULL,
    retained_timeout_receipt text NULL,
    c7_notice_intents jsonb NOT NULL DEFAULT '[]'::jsonb,
    committed_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_decision_commits_case_epoch
    ON app.v4_decision_commits (case_id, epoch DESC, committed_at DESC);

-- =============================================================================
-- 3. Digital correction execution & independent read-back verification log
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_digital_corrections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    commit_id uuid NOT NULL REFERENCES app.v4_decision_commits(id) ON DELETE CASCADE,
    case_id text NOT NULL,
    target_record_id text NOT NULL,
    field_name text NOT NULL,
    before_value text NULL,
    after_value text NOT NULL,
    readback_value text NOT NULL,
    readback_matched boolean NOT NULL,
    actor_kind text NOT NULL CHECK (actor_kind = 'AI_SYSTEM'),
    executed_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE app.v4_decision_packets ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_decision_packets FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_decision_packets FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_decision_packets TO authenticated;

ALTER TABLE app.v4_decision_commits ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_decision_commits FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_decision_commits FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_decision_commits TO authenticated;

ALTER TABLE app.v4_digital_corrections ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_digital_corrections FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_digital_corrections FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_digital_corrections TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_decision_packets TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_decision_commits TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_digital_corrections TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_decision_packets_service_worker_all ON app.v4_decision_packets;
DROP POLICY IF EXISTS v4_decision_commits_service_worker_all ON app.v4_decision_commits;
DROP POLICY IF EXISTS v4_digital_corrections_service_worker_all ON app.v4_digital_corrections;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_decision_packets_service_worker_all ON app.v4_decision_packets FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'CREATE POLICY v4_decision_commits_service_worker_all ON app.v4_decision_commits FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'CREATE POLICY v4_digital_corrections_service_worker_all ON app.v4_digital_corrections FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_decision_packets_staff_select ON app.v4_decision_packets;
CREATE POLICY v4_decision_packets_staff_select ON app.v4_decision_packets
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE g.id::text = app.v4_decision_packets.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_decision_commits_staff_select ON app.v4_decision_commits;
CREATE POLICY v4_decision_commits_staff_select ON app.v4_decision_commits
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE g.id::text = app.v4_decision_commits.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_digital_corrections_staff_select ON app.v4_digital_corrections;
CREATE POLICY v4_digital_corrections_staff_select ON app.v4_digital_corrections
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE g.id::text = app.v4_digital_corrections.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );
