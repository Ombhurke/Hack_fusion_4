-- Group 3: Contractor/Worker Assignment & Multi-Channel Automation
-- Strictly additive migration preserving Citizen Portal, Group 1, Group 2, and Group 4 schemas.

BEGIN;

-- 1. Persisted contractor/worker assignments with DB-enforced unique active assignment per grievance
CREATE TABLE IF NOT EXISTS app.contractor_assignments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    contractor_contact_id uuid NOT NULL REFERENCES app.field_contacts(id) ON DELETE RESTRICT,
    field_visit_schedule_id uuid NULL REFERENCES app.field_visit_schedules(id) ON DELETE SET NULL,
    assigned_by_officer_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    assignment_status text NOT NULL DEFAULT 'PENDING_CONFIRMATION' CHECK (
        assignment_status IN (
            'PENDING_CONFIRMATION',
            'ACCEPTED',
            'REJECTED',
            'EXPIRED',
            'IN_PROGRESS',
            'COMPLETED',
            'REASSIGNED',
            'CANCELLED'
        )
    ),
    work_instructions text NOT NULL CHECK (char_length(btrim(work_instructions)) >= 5),
    visit_date date NOT NULL,
    visit_window_start time NOT NULL,
    visit_window_end time NOT NULL,
    resolution_deadline timestamptz NOT NULL,
    confirmation_deadline timestamptz NOT NULL,
    confirmation_token_hash text NOT NULL,
    confirmation_decision_note text NULL,
    confirmed_at timestamptz NULL,
    started_at timestamptz NULL,
    completed_at timestamptz NULL,
    reassigned_from_id uuid NULL REFERENCES app.contractor_assignments(id) ON DELETE SET NULL,
    phone_fallback_attempts integer NOT NULL DEFAULT 0,
    phone_fallback_max_attempts integer NOT NULL DEFAULT 2,
    phone_fallback_next_at timestamptz NULL,
    phone_fallback_last_status text NULL,
    idempotency_key text NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT contractor_assignments_window_check CHECK (visit_window_end > visit_window_start)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_contractor_assignment_active_grievance
    ON app.contractor_assignments (grievance_id)
    WHERE assignment_status IN ('PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS');

CREATE INDEX IF NOT EXISTS idx_contractor_assignments_dept_status
    ON app.contractor_assignments (department_id, assignment_status, confirmation_deadline);

CREATE INDEX IF NOT EXISTS idx_contractor_assignments_grievance
    ON app.contractor_assignments (grievance_id, created_at DESC);

ALTER TABLE app.contractor_assignments ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS contractor_assignments_staff_access ON app.contractor_assignments;
CREATE POLICY contractor_assignments_staff_access ON app.contractor_assignments
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
              AND sa.department_id = contractor_assignments.department_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
              AND sa.department_id = contractor_assignments.department_id
        )
    );

DROP POLICY IF EXISTS contractor_assignments_worker_access ON app.contractor_assignments;
CREATE POLICY contractor_assignments_worker_access ON app.contractor_assignments
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_assignments TO authenticated;
GRANT ALL ON TABLE app.contractor_assignments TO service_role, loksuno_service_worker;

-- 2. Unified Multi-Channel Communication & Citizen Notification Delivery Logs
CREATE TABLE IF NOT EXISTS app.contractor_communication_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id uuid NULL REFERENCES app.contractor_assignments(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    audience text NOT NULL CHECK (audience IN ('CONTRACTOR', 'CITIZEN', 'OFFICER')),
    channel text NOT NULL CHECK (channel IN ('EMAIL', 'WHATSAPP', 'PHONE_CALL', 'IN_APP')),
    event_stage text NOT NULL,
    recipient_masked text NOT NULL,
    subject text NULL,
    body_preview text NOT NULL,
    delivery_status text NOT NULL CHECK (
        delivery_status IN (
            'QUEUED',
            'SENT',
            'DELIVERED',
            'FAILED',
            'PROVIDER_NOT_CONFIGURED',
            'SKIPPED_SANDBOX_POLICY',
            'RECEIVED'
        )
    ),
    provider_name text NULL,
    provider_message_sid text NULL,
    error_code text NULL,
    error_detail text NULL,
    retry_count integer NOT NULL DEFAULT 0,
    idempotency_key text NOT NULL UNIQUE,
    attempted_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_contractor_comm_logs_assignment
    ON app.contractor_communication_logs (assignment_id, attempted_at DESC);

CREATE INDEX IF NOT EXISTS idx_contractor_comm_logs_grievance
    ON app.contractor_communication_logs (grievance_id, attempted_at DESC);

ALTER TABLE app.contractor_communication_logs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS contractor_comm_logs_staff_access ON app.contractor_communication_logs;
CREATE POLICY contractor_comm_logs_staff_access ON app.contractor_communication_logs
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id
            WHERE g.id = contractor_communication_logs.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id
            WHERE g.id = contractor_communication_logs.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
        )
    );

DROP POLICY IF EXISTS contractor_comm_logs_worker_access ON app.contractor_communication_logs;
CREATE POLICY contractor_comm_logs_worker_access ON app.contractor_communication_logs
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

GRANT SELECT, INSERT ON TABLE app.contractor_communication_logs TO authenticated;
GRANT ALL ON TABLE app.contractor_communication_logs TO service_role, loksuno_service_worker;

-- 3. Contractor Completion Evidence & Officer Verification Gate
CREATE TABLE IF NOT EXISTS app.contractor_completion_evidence (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id uuid NOT NULL REFERENCES app.contractor_assignments(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    storage_bucket text NOT NULL,
    storage_object_key text NOT NULL,
    original_filename text NOT NULL,
    verified_mime_type text NOT NULL,
    file_size_bytes integer NOT NULL,
    sha256 text NOT NULL,
    gps_latitude double precision NULL,
    gps_longitude double precision NULL,
    gps_source text NOT NULL DEFAULT 'unavailable' CHECK (
        gps_source IN ('exif', 'device_reported', 'unavailable')
    ),
    completion_notes text NOT NULL DEFAULT '',
    verification_status text NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (
        verification_status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED')
    ),
    reviewed_by_officer_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    review_reason text NULL,
    reviewed_at timestamptz NULL,
    submitted_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_contractor_completion_ev_assign
    ON app.contractor_completion_evidence (assignment_id, submitted_at DESC);

ALTER TABLE app.contractor_completion_evidence ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS contractor_completion_ev_staff_access ON app.contractor_completion_evidence;
CREATE POLICY contractor_completion_ev_staff_access ON app.contractor_completion_evidence
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id
            WHERE g.id = contractor_completion_evidence.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.department_id = g.department_id
            WHERE g.id = contractor_completion_evidence.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
        )
    );

DROP POLICY IF EXISTS contractor_completion_ev_worker_access ON app.contractor_completion_evidence;
CREATE POLICY contractor_completion_ev_worker_access ON app.contractor_completion_evidence
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_completion_evidence TO authenticated;
GRANT ALL ON TABLE app.contractor_completion_evidence TO service_role, loksuno_service_worker;

COMMIT;
