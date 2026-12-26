-- DRAFT SQL (B08 — Read-Only Recurrence Watch & Candidate Events)
-- For Developer A review, numbering, and publication under supabase/migrations/.
-- Developer B MUST NOT apply this directly to shared/hosted databases.
-- Dependencies: app.grievances(id), app.staff_assignments(user_id, role, is_active, expires_at).

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_recurrence_watches (
    watch_id TEXT PRIMARY KEY,
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    prior_resolution_id TEXT NOT NULL,
    prior_epoch INTEGER NOT NULL CHECK (prior_epoch >= 1),
    department_code TEXT NOT NULL,
    category_id TEXT NOT NULL,
    asset_or_segment_id TEXT NOT NULL,
    opened_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    active BOOLEAN NOT NULL DEFAULT true,
    CHECK (expires_at > opened_at)
);

CREATE INDEX IF NOT EXISTS idx_v4_recurrence_watches_grievance
    ON app.v4_recurrence_watches (grievance_id, opened_at DESC);

CREATE INDEX IF NOT EXISTS idx_v4_recurrence_watches_active_asset
    ON app.v4_recurrence_watches (department_code, category_id, asset_or_segment_id)
    WHERE active = true;

CREATE TABLE IF NOT EXISTS app.v4_recurrence_candidates (
    dedupe_key TEXT PRIMARY KEY,
    watch_id TEXT NOT NULL REFERENCES app.v4_recurrence_watches(watch_id) ON DELETE RESTRICT,
    source_event_id TEXT NOT NULL,
    candidate_grievance_id UUID NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    classification TEXT NOT NULL CHECK (classification IN (
        'possible_recurrence',
        'adjacent_defect',
        'location_unavailable_manual_review',
        'expired_watch_ignored',
        'different_category'
    )),
    candidate_payload JSONB NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_recurrence_candidates_watch
    ON app.v4_recurrence_candidates (watch_id, recorded_at DESC);

ALTER TABLE app.v4_recurrence_watches ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_recurrence_watches FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_recurrence_candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_recurrence_candidates FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_recurrence_watches FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.v4_recurrence_candidates FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_recurrence_watches TO authenticated;
GRANT ALL ON TABLE app.v4_recurrence_watches TO service_role;
GRANT SELECT ON TABLE app.v4_recurrence_candidates TO authenticated;
GRANT ALL ON TABLE app.v4_recurrence_candidates TO service_role;

DROP POLICY IF EXISTS v4_recurrence_watches_service_all ON app.v4_recurrence_watches;
CREATE POLICY v4_recurrence_watches_service_all ON app.v4_recurrence_watches
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS v4_recurrence_candidates_service_all ON app.v4_recurrence_candidates;
CREATE POLICY v4_recurrence_candidates_service_all ON app.v4_recurrence_candidates
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS v4_recurrence_watches_staff_select ON app.v4_recurrence_watches;
CREATE POLICY v4_recurrence_watches_staff_select ON app.v4_recurrence_watches
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id OR sa.role = 'admin'
            WHERE g.id = grievance_id
              AND sa.user_id = auth.uid()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'supervisor', 'admin')
        )
    );

DROP POLICY IF EXISTS v4_recurrence_candidates_staff_select ON app.v4_recurrence_candidates;
CREATE POLICY v4_recurrence_candidates_staff_select ON app.v4_recurrence_candidates
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.v4_recurrence_watches w
            JOIN app.grievances g ON g.id = w.grievance_id
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id OR sa.role = 'admin'
            WHERE w.watch_id = v4_recurrence_candidates.watch_id
              AND sa.user_id = auth.uid()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'supervisor', 'admin')
        )
    );

COMMIT;

-- ROLLBACK NOTES:
-- Reverse DDL (child -> parent):
--   DROP TABLE IF EXISTS app.v4_recurrence_candidates;
--   DROP TABLE IF EXISTS app.v4_recurrence_watches;
-- Dropping watches/candidates never alters official prior grievance resolution statuses.
