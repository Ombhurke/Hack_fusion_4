-- Anti-abuse nearby grievance community support ("I'm affected too") & weighted grouping.
-- Enforces 1 authenticated citizen = 1 vote per grievance and stores verification tier.

CREATE TABLE IF NOT EXISTS app.grievance_supports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    citizen_user_id uuid NOT NULL,
    trust_tier text NOT NULL CHECK (
        trust_tier IN ('photo_verified_report', 'nearby_gps', 'nearby_locality', 'unverified')
    ),
    weight numeric(4, 2) NOT NULL DEFAULT 0.10 CHECK (weight >= 0 AND weight <= 1.0),
    distance_meters integer NULL CHECK (distance_meters IS NULL OR distance_meters >= 0),
    support_note text NULL CHECK (support_note IS NULL OR char_length(support_note) <= 280),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_grievance_supports_citizen UNIQUE (grievance_id, citizen_user_id)
);

CREATE INDEX IF NOT EXISTS idx_grievance_supports_grievance_created
    ON app.grievance_supports (grievance_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_grievance_supports_citizen_created
    ON app.grievance_supports (citizen_user_id, created_at DESC);

REVOKE ALL ON TABLE app.grievance_supports FROM PUBLIC, anon;

ALTER TABLE app.grievance_supports ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.grievance_supports FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS grievance_supports_select_own ON app.grievance_supports;
CREATE POLICY grievance_supports_select_own
    ON app.grievance_supports
    FOR SELECT
    TO authenticated
    USING (
        citizen_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1
            FROM app.grievances g
            LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
            WHERE g.id = grievance_id
              AND COALESCE(g.is_sensitive, false) = false
              AND COALESCE(g.identity_hiding, false) = false
              AND COALESCE(cm.sensitive, false) = false
              AND COALESCE(cm.identity_hiding, false) = false
        )
    );

DROP POLICY IF EXISTS grievance_supports_insert_own ON app.grievance_supports;
CREATE POLICY grievance_supports_insert_own
    ON app.grievance_supports
    FOR INSERT
    TO authenticated
    WITH CHECK (
        citizen_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1
            FROM app.grievances g
            LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
            WHERE g.id = grievance_id
              AND g.citizen_user_id <> app.current_actor_id()
              AND COALESCE(g.is_sensitive, false) = false
              AND COALESCE(g.identity_hiding, false) = false
              AND COALESCE(cm.sensitive, false) = false
              AND COALESCE(cm.identity_hiding, false) = false
              AND g.status NOT IN ('CLOSED', 'REJECTED', 'DRAFT', 'WITHDRAWN')
        )
    );

DROP POLICY IF EXISTS grievance_supports_delete_own ON app.grievance_supports;
CREATE POLICY grievance_supports_delete_own
    ON app.grievance_supports
    FOR DELETE
    TO authenticated
    USING (citizen_user_id = app.current_actor_id());

GRANT SELECT, INSERT, DELETE ON app.grievance_supports TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT SELECT, INSERT, DELETE ON TABLE app.grievance_supports TO loksuno_service_worker;
        DROP POLICY IF EXISTS grievance_supports_worker_all ON app.grievance_supports;
        CREATE POLICY grievance_supports_worker_all
            ON app.grievance_supports
            FOR ALL
            TO loksuno_service_worker
            USING (true)
            WITH CHECK (true);
    END IF;
END $$;
