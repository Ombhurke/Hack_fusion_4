-- DRAFT SQL (B07 — Independent Review Desk Queue & Receipts)
-- For Developer A review, numbering, and publication under supabase/migrations/.
-- Developer B MUST NOT apply this directly to shared/hosted databases.
-- Dependencies: app.grievances(id), app.staff_assignments(user_id, role, is_active, expires_at).

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_independent_review_entries (
    packet_id TEXT PRIMARY KEY,
    packet_version INTEGER NOT NULL CHECK (packet_version >= 1),
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    packet_digest TEXT NOT NULL,
    packet_payload JSONB NOT NULL,
    prior_owner_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    eligible_reviewer_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    prior_failed_repairs INTEGER NOT NULL DEFAULT 0 CHECK (prior_failed_repairs >= 0),
    status TEXT NOT NULL CHECK (
        status IN ('PENDING', 'HOLD_NO_REVIEWER', 'DECIDED', 'FORMAL_ADJUDICATION', 'STALE')
    ),
    due_supervisor_action BOOLEAN NOT NULL DEFAULT false,
    formal_adjudication_required BOOLEAN NOT NULL DEFAULT false,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_review_entries_grievance
    ON app.v4_independent_review_entries (grievance_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_v4_review_entries_queue
    ON app.v4_independent_review_entries (status, due_supervisor_action DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS app.v4_independent_review_receipts (
    receipt_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    packet_id TEXT NOT NULL REFERENCES app.v4_independent_review_entries(packet_id) ON DELETE RESTRICT,
    packet_version INTEGER NOT NULL CHECK (packet_version >= 1),
    reviewer_id UUID NOT NULL,
    reviewer_role TEXT NOT NULL CHECK (reviewer_role IN ('supervisor', 'independent_reviewer', 'platform_admin')),
    decision TEXT NOT NULL CHECK (decision IN ('accept', 'request_correction', 'require_site_inspection', 'escalate')),
    matching_digest TEXT NOT NULL,
    rationale TEXT NOT NULL,
    blocker_codes TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    decided_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    CHECK (expires_at > decided_at),
    UNIQUE (packet_id, packet_version, reviewer_id, matching_digest)
);

CREATE INDEX IF NOT EXISTS idx_v4_review_receipts_packet
    ON app.v4_independent_review_receipts (packet_id, packet_version, decided_at DESC);

ALTER TABLE app.v4_independent_review_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_independent_review_entries FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_independent_review_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_independent_review_receipts FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_independent_review_entries FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.v4_independent_review_receipts FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_independent_review_entries TO authenticated;
GRANT ALL ON TABLE app.v4_independent_review_entries TO service_role;
GRANT SELECT ON TABLE app.v4_independent_review_receipts TO authenticated;
GRANT ALL ON TABLE app.v4_independent_review_receipts TO service_role;

DROP POLICY IF EXISTS v4_review_entries_service_all ON app.v4_independent_review_entries;
CREATE POLICY v4_review_entries_service_all ON app.v4_independent_review_entries
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS v4_review_receipts_service_all ON app.v4_independent_review_receipts;
CREATE POLICY v4_review_receipts_service_all ON app.v4_independent_review_receipts
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_independent_review_entries TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_independent_review_receipts TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS v4_review_entries_worker_all ON app.v4_independent_review_entries';
        EXECUTE 'CREATE POLICY v4_review_entries_worker_all ON app.v4_independent_review_entries FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'DROP POLICY IF EXISTS v4_review_receipts_worker_all ON app.v4_independent_review_receipts';
        EXECUTE 'CREATE POLICY v4_review_receipts_worker_all ON app.v4_independent_review_receipts FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_review_entries_staff_select ON app.v4_independent_review_entries;
CREATE POLICY v4_review_entries_staff_select ON app.v4_independent_review_entries
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE g.id = grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_review_receipts_staff_select ON app.v4_independent_review_receipts;
CREATE POLICY v4_review_receipts_staff_select ON app.v4_independent_review_receipts
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.v4_independent_review_entries e
            JOIN app.grievances g ON g.id = e.grievance_id
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE e.packet_id = v4_independent_review_receipts.packet_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

COMMIT;

-- ROLLBACK NOTES:
-- Reverse DDL (child -> parent):
--   DROP TABLE IF EXISTS app.v4_independent_review_receipts;
--   DROP TABLE IF EXISTS app.v4_independent_review_entries;
-- Archive adjudication receipts before dropping in any environment with real decisions.
