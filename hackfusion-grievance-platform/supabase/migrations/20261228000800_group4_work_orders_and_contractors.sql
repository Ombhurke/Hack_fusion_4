-- Group 4: Work Orders & Contractor Management
-- Strictly additive migration extending Group 2 scheduling and Group 3 contractor assignments.
-- Preserves Citizen Portal, Groups 1-3, Group 5 (comms automation), and Group 6 (worker portal) boundaries.

BEGIN;

-- 1. Extend centralized contractor directory (app.field_contacts) for direct officer/admin management
ALTER TABLE app.field_contacts
    ALTER COLUMN document_id DROP NOT NULL,
    ALTER COLUMN document_version_id DROP NOT NULL;

ALTER TABLE app.field_contacts
    ADD COLUMN IF NOT EXISTS jurisdiction_id uuid NULL REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS skills text[] NOT NULL DEFAULT '{}'::text[],
    ADD COLUMN IF NOT EXISTS service_categories text[] NOT NULL DEFAULT '{}'::text[],
    ADD COLUMN IF NOT EXISTS availability_status text NOT NULL DEFAULT 'AVAILABLE',
    ADD COLUMN IF NOT EXISTS max_concurrent_work_orders integer NOT NULL DEFAULT 5,
    ADD COLUMN IF NOT EXISTS notes text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_availability_status_check'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_availability_status_check
            CHECK (availability_status IN ('AVAILABLE', 'BUSY', 'ON_LEAVE', 'UNAVAILABLE'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_max_concurrent_check'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_max_concurrent_check
            CHECK (max_concurrent_work_orders >= 1 AND max_concurrent_work_orders <= 100);
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_field_contacts_dept_active_avail
    ON app.field_contacts (department_id, is_active, availability_status);

CREATE INDEX IF NOT EXISTS idx_field_contacts_skills_gin
    ON app.field_contacts USING GIN (skills);

-- Ensure both authenticated officers and service worker can read/update scheduling tables cleanly when syncing
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.field_visit_schedules TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.field_visit_schedule_history TO loksuno_service_worker';

        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = 'app' AND tablename = 'field_visit_schedules'
              AND policyname = 'field_visit_schedules_worker_access'
        ) THEN
            EXECUTE 'CREATE POLICY field_visit_schedules_worker_access ON app.field_visit_schedules FOR ALL TO loksuno_service_worker USING (current_setting(''app.execution_context'', true) = ''backend_worker'') WITH CHECK (current_setting(''app.execution_context'', true) = ''backend_worker'')';
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = 'app' AND tablename = 'field_visit_schedule_history'
              AND policyname = 'field_visit_schedule_history_worker_access'
        ) THEN
            EXECUTE 'CREATE POLICY field_visit_schedule_history_worker_access ON app.field_visit_schedule_history FOR ALL TO loksuno_service_worker USING (current_setting(''app.execution_context'', true) = ''backend_worker'') WITH CHECK (current_setting(''app.execution_context'', true) = ''backend_worker'')';
        END IF;
    END IF;
END
$$;

-- 2. Structured Work Orders (12-state validated lifecycle, linked to Group 2 schedules & Group 3 assignments)
CREATE TABLE IF NOT EXISTS app.work_orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_number text NOT NULL UNIQUE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    jurisdiction_id uuid NULL REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    contractor_contact_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    field_visit_schedule_id uuid NULL REFERENCES app.field_visit_schedules(id) ON DELETE SET NULL,
    contractor_assignment_id uuid NULL REFERENCES app.contractor_assignments(id) ON DELETE SET NULL,
    created_by_officer_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    assigned_by_officer_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    status text NOT NULL DEFAULT 'DRAFT' CHECK (
        status IN (
            'DRAFT',
            'READY_FOR_ASSIGNMENT',
            'ASSIGNED',
            'AWAITING_CONFIRMATION',
            'ACCEPTED',
            'REJECTED',
            'IN_PROGRESS',
            'COMPLETION_SUBMITTED',
            'COMPLETED',
            'OVERDUE',
            'CANCELLED',
            'REASSIGNED'
        )
    ),
    priority text NOT NULL DEFAULT 'MEDIUM' CHECK (
        priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')
    ),
    title text NOT NULL CHECK (char_length(btrim(title)) >= 3),
    issue_description text NOT NULL,
    location_label text NOT NULL DEFAULT '',
    service_category text NULL,
    required_skills text[] NOT NULL DEFAULT '{}'::text[],
    work_instructions text NOT NULL CHECK (char_length(btrim(work_instructions)) >= 5),
    visit_date date NULL,
    visit_window_start time NULL,
    visit_window_end time NULL,
    confirmation_deadline timestamptz NULL,
    resolution_deadline timestamptz NULL,
    accepted_at timestamptz NULL,
    started_at timestamptz NULL,
    completion_submitted_at timestamptz NULL,
    completed_at timestamptz NULL,
    cancelled_at timestamptz NULL,
    reassigned_from_id uuid NULL REFERENCES app.work_orders(id) ON DELETE SET NULL,
    reassignment_reason text NULL,
    cancellation_reason text NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT work_orders_window_check CHECK (
        (visit_window_start IS NULL AND visit_window_end IS NULL)
        OR (visit_window_start IS NOT NULL AND visit_window_end IS NOT NULL AND visit_window_end > visit_window_start)
    )
);

-- Database-level prevention of duplicate active work orders for the same grievance
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_order_active_grievance
    ON app.work_orders (grievance_id)
    WHERE status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED');

CREATE INDEX IF NOT EXISTS idx_work_orders_dept_status
    ON app.work_orders (department_id, status, resolution_deadline NULLS LAST);

CREATE INDEX IF NOT EXISTS idx_work_orders_contractor
    ON app.work_orders (contractor_contact_id, status)
    WHERE contractor_contact_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_work_orders_assignment_sync
    ON app.work_orders (contractor_assignment_id)
    WHERE contractor_assignment_id IS NOT NULL;

ALTER TABLE app.work_orders ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS work_orders_staff_access ON app.work_orders;
CREATE POLICY work_orders_staff_access ON app.work_orders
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
              AND sa.department_id = work_orders.department_id
              AND (
                  sa.jurisdiction_id IS NULL
                  OR work_orders.jurisdiction_id IS NULL
                  OR sa.jurisdiction_id = work_orders.jurisdiction_id
                  OR sa.role = 'admin'
              )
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
              AND sa.department_id = work_orders.department_id
              AND (
                  sa.jurisdiction_id IS NULL
                  OR work_orders.jurisdiction_id IS NULL
                  OR sa.jurisdiction_id = work_orders.jurisdiction_id
                  OR sa.role = 'admin'
              )
        )
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.work_orders TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS work_orders_worker_access ON app.work_orders';
        EXECUTE 'CREATE POLICY work_orders_worker_access ON app.work_orders FOR ALL TO loksuno_service_worker USING (current_setting(''app.execution_context'', true) = ''backend_worker'') WITH CHECK (current_setting(''app.execution_context'', true) = ''backend_worker'')';
    END IF;
END
$$;

GRANT SELECT, INSERT, UPDATE ON TABLE app.work_orders TO authenticated;
GRANT ALL ON TABLE app.work_orders TO service_role;

-- 3. Immutable Work Order Activity Timeline & Reassignment History
CREATE TABLE IF NOT EXISTS app.work_order_history (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_id uuid NOT NULL REFERENCES app.work_orders(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    event_type text NOT NULL,
    from_status text NULL,
    to_status text NULL,
    previous_contractor_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    new_contractor_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    actor_user_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    actor_role text NOT NULL DEFAULT 'officer',
    reason text NOT NULL DEFAULT '',
    metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_work_order_history_wo
    ON app.work_order_history (work_order_id, created_at DESC);

ALTER TABLE app.work_order_history ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS work_order_history_staff_access ON app.work_order_history;
CREATE POLICY work_order_history_staff_access ON app.work_order_history
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.work_orders wo
            WHERE wo.id = work_order_history.work_order_id
        )
    );

DROP POLICY IF EXISTS work_order_history_staff_insert ON app.work_order_history;
CREATE POLICY work_order_history_staff_insert ON app.work_order_history
    FOR INSERT TO authenticated
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM app.work_orders wo
            WHERE wo.id = work_order_history.work_order_id
        )
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.work_order_history TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS work_order_history_worker_access ON app.work_order_history';
        EXECUTE 'CREATE POLICY work_order_history_worker_access ON app.work_order_history FOR ALL TO loksuno_service_worker USING (current_setting(''app.execution_context'', true) = ''backend_worker'') WITH CHECK (current_setting(''app.execution_context'', true) = ''backend_worker'')';
    END IF;
END
$$;

GRANT SELECT, INSERT ON TABLE app.work_order_history TO authenticated;
GRANT ALL ON TABLE app.work_order_history TO service_role;

COMMIT;
