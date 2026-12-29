-- Group 2: Officer Command Center additive schema support
-- Strictly additive migration preserving Citizen Portal, Group 3, Group 4, and 3-role RBAC (citizen, officer, admin).

BEGIN;

-- 1. Optional verified public-safety assets registry (hospitals, schools, anganwadis, etc.)
-- Rows must ONLY come from verified authoritative datasets; never fabricate coordinates or assets.
CREATE TABLE IF NOT EXISTS app.public_safety_assets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    asset_name text NOT NULL,
    asset_type text NOT NULL CHECK (
        asset_type IN ('hospital', 'school', 'anganwadi', 'emergency_service', 'water_plant', 'transit_hub')
    ),
    jurisdiction_id uuid NULL REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    address text NOT NULL DEFAULT '',
    location extensions.geography(Point, 4326) NULL,
    verified_source text NOT NULL,
    verified_at timestamptz NULL,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_public_safety_assets_jur
    ON app.public_safety_assets (jurisdiction_id, asset_type)
    WHERE is_active = true;

CREATE INDEX IF NOT EXISTS idx_public_safety_assets_geo
    ON app.public_safety_assets USING GIST (location)
    WHERE is_active = true AND location IS NOT NULL;

ALTER TABLE app.public_safety_assets ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS public_safety_assets_staff_read ON app.public_safety_assets;
CREATE POLICY public_safety_assets_staff_read ON app.public_safety_assets
    FOR SELECT TO authenticated
    USING (
        is_active = true
        AND (
            app.is_platform_admin(app.current_actor_id())
            OR EXISTS (
                SELECT 1
                FROM app.staff_assignments sa
                WHERE sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.role IN ('officer', 'admin')
            )
        )
    );

GRANT SELECT ON TABLE app.public_safety_assets TO authenticated;
GRANT ALL ON TABLE app.public_safety_assets TO service_role;

-- 2. Immutable priority intelligence decisions (Intelligence recommends; authorized officer decides)
CREATE TABLE IF NOT EXISTS app.grievance_priority_decisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    original_priority text NULL,
    recommended_priority text NOT NULL CHECK (
        recommended_priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')
    ),
    decided_priority text NOT NULL CHECK (
        decided_priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')
    ),
    decision_kind text NOT NULL CHECK (
        decision_kind IN ('APPROVED_RECOMMENDATION', 'MANUAL_OVERRIDE')
    ),
    explanation text NOT NULL CHECK (char_length(btrim(explanation)) >= 5),
    recommendation_reason text NOT NULL DEFAULT '',
    factors_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    data_availability_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    decided_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    actor_role text NOT NULL CHECK (actor_role IN ('officer', 'admin')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_grievance_priority_decisions_grievance
    ON app.grievance_priority_decisions (grievance_id, created_at DESC);

ALTER TABLE app.grievance_priority_decisions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS grievance_priority_decisions_staff_select ON app.grievance_priority_decisions;
CREATE POLICY grievance_priority_decisions_staff_select ON app.grievance_priority_decisions
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id
            WHERE g.id = grievance_priority_decisions.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
              AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id = sa.jurisdiction_id OR sa.role = 'admin')
        )
    );

DROP POLICY IF EXISTS grievance_priority_decisions_staff_insert ON app.grievance_priority_decisions;
CREATE POLICY grievance_priority_decisions_staff_insert ON app.grievance_priority_decisions
    FOR INSERT TO authenticated
    WITH CHECK (
        decided_by_user_id = app.current_actor_id()
        AND (
            app.is_platform_admin(app.current_actor_id())
            OR EXISTS (
                SELECT 1
                FROM app.grievances g
                JOIN app.staff_assignments sa ON sa.department_id = g.department_id
                WHERE g.id = grievance_priority_decisions.grievance_id
                  AND sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.role IN ('officer', 'admin')
                  AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id = sa.jurisdiction_id OR sa.role = 'admin')
            )
        )
    );

GRANT SELECT, INSERT ON TABLE app.grievance_priority_decisions TO authenticated;
GRANT ALL ON TABLE app.grievance_priority_decisions TO service_role;

-- 3. Field visit scheduling & reschedule audit trail (linked to existing field_work_tasks & field_contacts)
CREATE TABLE IF NOT EXISTS app.field_visit_schedules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    scheduled_date date NOT NULL,
    time_window_start time NOT NULL,
    time_window_end time NOT NULL,
    assigned_officer_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    contractor_contact_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    field_work_task_id uuid NULL REFERENCES app.field_work_tasks(id) ON DELETE SET NULL,
    schedule_status text NOT NULL DEFAULT 'SCHEDULED' CHECK (
        schedule_status IN ('SCHEDULED', 'RESCHEDULED', 'COMPLETED', 'CANCELLED')
    ),
    reschedule_count integer NOT NULL DEFAULT 0,
    reschedule_reason text NULL,
    notes text NOT NULL DEFAULT '',
    created_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    updated_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT field_visit_schedules_window_check CHECK (time_window_end > time_window_start)
);

CREATE INDEX IF NOT EXISTS idx_field_visit_schedules_date_dept
    ON app.field_visit_schedules (scheduled_date, department_id, schedule_status);

CREATE INDEX IF NOT EXISTS idx_field_visit_schedules_grievance
    ON app.field_visit_schedules (grievance_id, scheduled_date);

CREATE INDEX IF NOT EXISTS idx_field_visit_schedules_assignee
    ON app.field_visit_schedules (assigned_officer_id, scheduled_date)
    WHERE assigned_officer_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_field_visit_schedules_contractor
    ON app.field_visit_schedules (contractor_contact_id, scheduled_date)
    WHERE contractor_contact_id IS NOT NULL;

ALTER TABLE app.field_visit_schedules ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS field_visit_schedules_dept_access ON app.field_visit_schedules;
CREATE POLICY field_visit_schedules_dept_access ON app.field_visit_schedules
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
              AND sa.department_id = field_visit_schedules.department_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
              AND sa.department_id = field_visit_schedules.department_id
        )
    );

GRANT SELECT, INSERT, UPDATE ON TABLE app.field_visit_schedules TO authenticated;
GRANT ALL ON TABLE app.field_visit_schedules TO service_role;

CREATE TABLE IF NOT EXISTS app.field_visit_schedule_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    schedule_id uuid NOT NULL REFERENCES app.field_visit_schedules(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    action text NOT NULL CHECK (
        action IN ('SCHEDULED', 'RESCHEDULED', 'COMPLETED', 'CANCELLED', 'REASSIGNED')
    ),
    previous_date date NULL,
    previous_window_start time NULL,
    previous_window_end time NULL,
    new_date date NOT NULL,
    new_window_start time NOT NULL,
    new_window_end time NOT NULL,
    reason text NOT NULL DEFAULT '',
    changed_by_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    actor_role text NOT NULL CHECK (actor_role IN ('officer', 'admin')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_field_visit_schedule_history_sched
    ON app.field_visit_schedule_history (schedule_id, created_at DESC);

ALTER TABLE app.field_visit_schedule_history ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS field_visit_schedule_history_dept_select ON app.field_visit_schedule_history;
CREATE POLICY field_visit_schedule_history_dept_select ON app.field_visit_schedule_history
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.field_visit_schedules s
            JOIN app.staff_assignments sa ON sa.department_id = s.department_id
            WHERE s.id = field_visit_schedule_history.schedule_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
        )
    );

DROP POLICY IF EXISTS field_visit_schedule_history_dept_insert ON app.field_visit_schedule_history;
CREATE POLICY field_visit_schedule_history_dept_insert ON app.field_visit_schedule_history
    FOR INSERT TO authenticated
    WITH CHECK (
        changed_by_user_id = app.current_actor_id()
        AND (
            app.is_platform_admin(app.current_actor_id())
            OR EXISTS (
                SELECT 1
                FROM app.field_visit_schedules s
                JOIN app.staff_assignments sa ON sa.department_id = s.department_id
                WHERE s.id = field_visit_schedule_history.schedule_id
                  AND sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.role IN ('officer', 'admin')
            )
        )
    );

GRANT SELECT, INSERT ON TABLE app.field_visit_schedule_history TO authenticated;
GRANT ALL ON TABLE app.field_visit_schedule_history TO service_role;

-- 4. Optional manual escalation metadata on app.sla_escalations (backward compatible)
ALTER TABLE app.sla_escalations
    ADD COLUMN IF NOT EXISTS escalated_by_user_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS escalation_reason text NULL;

COMMIT;
