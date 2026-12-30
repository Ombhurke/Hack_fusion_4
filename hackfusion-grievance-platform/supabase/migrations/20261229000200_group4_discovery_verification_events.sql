-- Group 4 Expansion: Contractor Verification, Service Area / GIS Coordinates,
-- Auditable Discovery Snapshots, ON_HOLD Status, Idempotency & Assignment Event Contracts.
-- Strictly additive migration preserving Groups 1-3, Group 5 & Group 6 boundaries.

BEGIN;

-- 1. Extend centralized contractor directory (app.field_contacts) with verification & location metadata
ALTER TABLE app.field_contacts
    ADD COLUMN IF NOT EXISTS organization_name text NULL,
    ADD COLUMN IF NOT EXISTS verification_status text NOT NULL DEFAULT 'UNVERIFIED',
    ADD COLUMN IF NOT EXISTS service_areas text[] NOT NULL DEFAULT '{}'::text[],
    ADD COLUMN IF NOT EXISTS base_latitude double precision NULL,
    ADD COLUMN IF NOT EXISTS base_longitude double precision NULL,
    ADD COLUMN IF NOT EXISTS service_radius_km double precision NULL;

-- Existing active directory contacts already provisioned for operational testing remain VERIFIED
UPDATE app.field_contacts
SET verification_status = 'VERIFIED'
WHERE is_active = true
  AND verification_status = 'UNVERIFIED';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_verification_status_check'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_verification_status_check
            CHECK (verification_status IN ('UNVERIFIED', 'PENDING', 'VERIFIED', 'REJECTED'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_base_lat_check'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_base_lat_check
            CHECK (base_latitude IS NULL OR (base_latitude >= -90 AND base_latitude <= 90));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_base_lon_check'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_base_lon_check
            CHECK (base_longitude IS NULL OR (base_longitude >= -180 AND base_longitude <= 180));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_service_radius_km_check'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_service_radius_km_check
            CHECK (service_radius_km IS NULL OR (service_radius_km > 0 AND service_radius_km <= 500));
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_field_contacts_verification
    ON app.field_contacts (department_id, is_active, verification_status, availability_status);

CREATE INDEX IF NOT EXISTS idx_field_contacts_service_areas_gin
    ON app.field_contacts USING GIN (service_areas);

-- 2. Extend app.work_orders with ON_HOLD status, idempotency_key & correlation_id
DO $$
DECLARE
    v_conname text;
BEGIN
    FOR v_conname IN
        SELECT conname
        FROM pg_constraint
        WHERE conrelid = 'app.work_orders'::regclass
          AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%READY_FOR_ASSIGNMENT%'
    LOOP
        EXECUTE format('ALTER TABLE app.work_orders DROP CONSTRAINT IF EXISTS %I', v_conname);
    END LOOP;
END
$$;

ALTER TABLE app.work_orders
    ADD CONSTRAINT work_orders_status_check
    CHECK (
        status IN (
            'DRAFT',
            'READY_FOR_ASSIGNMENT',
            'ASSIGNED',
            'AWAITING_CONFIRMATION',
            'ACCEPTED',
            'REJECTED',
            'IN_PROGRESS',
            'ON_HOLD',
            'COMPLETION_SUBMITTED',
            'COMPLETED',
            'OVERDUE',
            'CANCELLED',
            'REASSIGNED'
        )
    );

ALTER TABLE app.work_orders
    ADD COLUMN IF NOT EXISTS idempotency_key text NULL,
    ADD COLUMN IF NOT EXISTS correlation_id text NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_work_orders_idempotency_key
    ON app.work_orders (idempotency_key)
    WHERE idempotency_key IS NOT NULL;

-- 3. Traceable, auditable contractor discovery & eligibility snapshots
CREATE TABLE IF NOT EXISTS app.work_order_discovery_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    work_order_id uuid NULL REFERENCES app.work_orders(id) ON DELETE SET NULL,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    actor_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    location_available boolean NOT NULL DEFAULT false,
    location_source text NULL,
    grievance_latitude double precision NULL,
    grievance_longitude double precision NULL,
    total_evaluated integer NOT NULL DEFAULT 0,
    eligible_count integer NOT NULL DEFAULT 0,
    recommended_contractor_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    unavailable_fields jsonb NOT NULL DEFAULT '[]'::jsonb,
    candidates_snapshot jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_wo_discovery_logs_grievance
    ON app.work_order_discovery_logs (grievance_id, created_at DESC);

ALTER TABLE app.work_order_discovery_logs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS wo_discovery_logs_staff_access ON app.work_order_discovery_logs;
CREATE POLICY wo_discovery_logs_staff_access ON app.work_order_discovery_logs
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
              AND sa.department_id = work_order_discovery_logs.department_id
        )
    );

DROP POLICY IF EXISTS wo_discovery_logs_staff_insert ON app.work_order_discovery_logs;
CREATE POLICY wo_discovery_logs_staff_insert ON app.work_order_discovery_logs
    FOR INSERT TO authenticated
    WITH CHECK (
        actor_user_id = app.current_actor_id()
        AND (
            app.is_platform_admin(app.current_actor_id())
            OR EXISTS (
                SELECT 1
                FROM app.staff_assignments sa
                WHERE sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.role IN ('officer', 'admin')
                  AND sa.department_id = work_order_discovery_logs.department_id
            )
        )
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.work_order_discovery_logs TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS wo_discovery_logs_worker_access ON app.work_order_discovery_logs';
        EXECUTE 'CREATE POLICY wo_discovery_logs_worker_access ON app.work_order_discovery_logs FOR ALL TO loksuno_service_worker USING (current_setting(''app.execution_context'', true) = ''backend_worker'') WITH CHECK (current_setting(''app.execution_context'', true) = ''backend_worker'')';
    END IF;
END
$$;

GRANT SELECT, INSERT ON TABLE app.work_order_discovery_logs TO authenticated;
GRANT ALL ON TABLE app.work_order_discovery_logs TO service_role;

-- 4. Group 4 Contractor Assignment & Work Order Event Contracts (for n8n / Group 3 / Python comms)
CREATE TABLE IF NOT EXISTS app.work_order_domain_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type text NOT NULL CHECK (
        event_type IN (
            'contractor.assignment.created',
            'contractor.assignment.updated',
            'contractor.acknowledgement.requested',
            'contractor.acknowledgement.received',
            'contractor.assignment.accepted',
            'contractor.assignment.declined',
            'contractor.assignment.timeout'
        )
    ),
    work_order_id uuid NULL REFERENCES app.work_orders(id) ON DELETE CASCADE,
    work_order_number text NULL,
    assignment_id uuid NULL REFERENCES app.contractor_assignments(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    contractor_contact_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    correlation_id text NOT NULL,
    idempotency_key text NULL UNIQUE,
    delivery_status text NULL,
    contractor_response text NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_wo_domain_events_wo
    ON app.work_order_domain_events (work_order_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_wo_domain_events_grievance
    ON app.work_order_domain_events (grievance_id, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_wo_domain_events_corr
    ON app.work_order_domain_events (correlation_id, occurred_at DESC);

ALTER TABLE app.work_order_domain_events ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS wo_domain_events_staff_select ON app.work_order_domain_events;
CREATE POLICY wo_domain_events_staff_select ON app.work_order_domain_events
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
              AND sa.department_id = work_order_domain_events.department_id
        )
    );

DROP POLICY IF EXISTS wo_domain_events_staff_insert ON app.work_order_domain_events;
CREATE POLICY wo_domain_events_staff_insert ON app.work_order_domain_events
    FOR INSERT TO authenticated
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1
            FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.role IN ('officer', 'admin')
                  AND sa.department_id = work_order_domain_events.department_id
        )
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT ON TABLE app.work_order_domain_events TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS wo_domain_events_worker_access ON app.work_order_domain_events';
        EXECUTE 'CREATE POLICY wo_domain_events_worker_access ON app.work_order_domain_events FOR ALL TO loksuno_service_worker USING (current_setting(''app.execution_context'', true) = ''backend_worker'') WITH CHECK (current_setting(''app.execution_context'', true) = ''backend_worker'')';
    END IF;
END
$$;

GRANT SELECT, INSERT ON TABLE app.work_order_domain_events TO authenticated;
GRANT ALL ON TABLE app.work_order_domain_events TO service_role;

COMMIT;
