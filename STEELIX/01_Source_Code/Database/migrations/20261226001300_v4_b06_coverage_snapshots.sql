-- DRAFT SQL (B06 — Frozen Response Coverage Snapshots)
-- For Developer A review, numbering, and publication under supabase/migrations/.
-- Developer B MUST NOT apply this directly to shared/hosted databases.
-- Dependencies: app.v4_consultation_cycles(cycle_id) [B05], app.staff_assignments.

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_coverage_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    cycle_id TEXT NOT NULL REFERENCES app.v4_consultation_cycles(cycle_id) ON DELETE RESTRICT,
    evidence_version INTEGER NOT NULL CHECK (evidence_version >= 1),
    due_at TIMESTAMPTZ NOT NULL,
    frozen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    eligible_cohort_count INTEGER NOT NULL CHECK (eligible_cohort_count >= 0),
    contacted_count INTEGER NOT NULL CHECK (contacted_count >= 0),
    delivered_count INTEGER NOT NULL CHECK (delivered_count >= 0),
    responded_count INTEGER NOT NULL CHECK (responded_count >= 0),
    confirmed_count INTEGER NOT NULL CHECK (confirmed_count >= 0),
    partial_count INTEGER NOT NULL CHECK (partial_count >= 0),
    denied_count INTEGER NOT NULL CHECK (denied_count >= 0),
    unsure_count INTEGER NOT NULL CHECK (unsure_count >= 0),
    invalid_count INTEGER NOT NULL CHECK (invalid_count >= 0),
    timed_out_count INTEGER NOT NULL CHECK (timed_out_count >= 0),
    unreachable_count INTEGER NOT NULL CHECK (unreachable_count >= 0),
    coverage_ratio DOUBLE PRECISION NULL
        CHECK (coverage_ratio IS NULL OR (coverage_ratio >= 0.0 AND coverage_ratio <= 1.0)),
    unresolved_segments TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    read_only_counters BOOLEAN NOT NULL DEFAULT true CHECK (read_only_counters = true)
);

CREATE INDEX IF NOT EXISTS idx_v4_coverage_snapshots_cycle
    ON app.v4_coverage_snapshots (cycle_id, frozen_at DESC);

ALTER TABLE app.v4_coverage_snapshots ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_coverage_snapshots FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_coverage_snapshots FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_coverage_snapshots TO authenticated;
GRANT ALL ON TABLE app.v4_coverage_snapshots TO service_role;

DROP POLICY IF EXISTS v4_coverage_snapshots_service_all ON app.v4_coverage_snapshots;
CREATE POLICY v4_coverage_snapshots_service_all ON app.v4_coverage_snapshots
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.v4_coverage_snapshots TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS v4_coverage_snapshots_worker_all ON app.v4_coverage_snapshots';
        EXECUTE 'CREATE POLICY v4_coverage_snapshots_worker_all ON app.v4_coverage_snapshots FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

-- Cohort response coverage counters are staff-only (citizens never see other citizens' tallies).
DROP POLICY IF EXISTS v4_coverage_snapshots_staff_select ON app.v4_coverage_snapshots;
CREATE POLICY v4_coverage_snapshots_staff_select ON app.v4_coverage_snapshots
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.v4_consultation_cycles c
            JOIN app.grievances g ON g.id = c.grievance_id
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'
              OR (sa.role = 'supervisor' AND sa.department_id = g.department_id)
              OR (sa.role = 'officer' AND sa.department_id = g.department_id AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id))
            WHERE c.cycle_id = v4_coverage_snapshots.cycle_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

COMMIT;

-- ROLLBACK NOTES:
-- Reverse DDL (safe to drop before B05):
--   DROP TABLE IF EXISTS app.v4_coverage_snapshots;
-- Snapshots are immutable audit records derived from B05 replies; archive before dropping.
