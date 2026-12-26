-- DRAFT SQL (B05 — Seven-Day Citizen Consultation Rounds)
-- For Developer A review, numbering, and publication under supabase/migrations/.
-- Developer B MUST NOT apply this directly to shared/hosted databases.
-- Dependencies: app.grievances(id), app.staff_assignments(user_id, role, is_active, expires_at).

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_consultation_cycles (
    cycle_id TEXT PRIMARY KEY,
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    evidence_version INTEGER NOT NULL CHECK (evidence_version >= 1),
    prior_cycle_id TEXT NULL REFERENCES app.v4_consultation_cycles(cycle_id),
    eligible_case_ids TEXT[] NOT NULL,
    calendar_version TEXT NOT NULL DEFAULT 'ist-gregorian-v1',
    notice_verified_at TIMESTAMPTZ NOT NULL,
    proof_accessible_at TIMESTAMPTZ NOT NULL,
    official_sla_due_at TIMESTAMPTZ NOT NULL,
    acknowledgement_due_at TIMESTAMPTZ NOT NULL,
    committed_completion_at TIMESTAMPTZ NOT NULL,
    citizen_due_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'REPLACED', 'EXPIRED', 'CLOSED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (citizen_due_at >= GREATEST(notice_verified_at, proof_accessible_at))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_v4_active_cycle_per_attempt
    ON app.v4_consultation_cycles (grievance_id, attempt_number)
    WHERE status = 'ACTIVE';

CREATE INDEX IF NOT EXISTS idx_v4_consultation_cycles_grievance
    ON app.v4_consultation_cycles (grievance_id, created_at DESC);

CREATE TABLE IF NOT EXISTS app.v4_consultation_replies (
    reply_id TEXT PRIMARY KEY,
    cycle_id TEXT NOT NULL REFERENCES app.v4_consultation_cycles(cycle_id) ON DELETE RESTRICT,
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    owner_user_id UUID NOT NULL,
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    outcome TEXT NOT NULL CHECK (outcome IN ('confirm', 'partial', 'unresolved', 'unsure')),
    server_received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_late BOOLEAN NOT NULL DEFAULT false,
    is_effective BOOLEAN NOT NULL DEFAULT true,
    counter_evidence_package_id TEXT NULL,
    segment_hint TEXT NULL,
    note TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_v4_consultation_replies_cycle
    ON app.v4_consultation_replies (cycle_id, server_received_at ASC);

-- At most one effective timely reply per case inside a single consultation round.
CREATE UNIQUE INDEX IF NOT EXISTS idx_v4_consultation_one_effective_timely
    ON app.v4_consultation_replies (cycle_id, grievance_id)
    WHERE is_effective = true AND is_late = false;

ALTER TABLE app.v4_consultation_cycles ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_consultation_cycles FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_consultation_replies ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_consultation_replies FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_consultation_cycles FROM PUBLIC, anon;
REVOKE ALL ON TABLE app.v4_consultation_replies FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_consultation_cycles TO authenticated;
GRANT ALL ON TABLE app.v4_consultation_cycles TO service_role;
GRANT SELECT ON TABLE app.v4_consultation_replies TO authenticated;
GRANT ALL ON TABLE app.v4_consultation_replies TO service_role;

DROP POLICY IF EXISTS v4_consultation_cycles_service_all ON app.v4_consultation_cycles;
CREATE POLICY v4_consultation_cycles_service_all ON app.v4_consultation_cycles
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS v4_consultation_replies_service_all ON app.v4_consultation_replies;
CREATE POLICY v4_consultation_replies_service_all ON app.v4_consultation_replies
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_consultation_cycles TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_consultation_replies TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS v4_consultation_cycles_worker_all ON app.v4_consultation_cycles';
        EXECUTE 'CREATE POLICY v4_consultation_cycles_worker_all ON app.v4_consultation_cycles FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'DROP POLICY IF EXISTS v4_consultation_replies_worker_all ON app.v4_consultation_replies';
        EXECUTE 'CREATE POLICY v4_consultation_replies_worker_all ON app.v4_consultation_replies FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_consultation_cycles_scoped_select ON app.v4_consultation_cycles;
CREATE POLICY v4_consultation_cycles_scoped_select ON app.v4_consultation_cycles
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = grievance_id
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
    );

DROP POLICY IF EXISTS v4_consultation_replies_scoped_select ON app.v4_consultation_replies;
CREATE POLICY v4_consultation_replies_scoped_select ON app.v4_consultation_replies
    FOR SELECT TO authenticated
    USING (
        owner_user_id = app.current_actor_id()
        OR EXISTS (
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

COMMIT;

-- ROLLBACK NOTES:
-- Reverse DDL (child -> parent; drop B06 coverage snapshots first if applied):
--   DROP TABLE IF EXISTS app.v4_consultation_replies;
--   DROP TABLE IF EXISTS app.v4_consultation_cycles;
-- Never discard immutable citizen reply history in environments holding active disputes.
