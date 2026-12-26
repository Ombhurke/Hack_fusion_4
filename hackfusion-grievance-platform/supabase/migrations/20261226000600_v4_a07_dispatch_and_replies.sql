-- Local Additive Migration (NOT applied to hosted Supabase; NOT pushed).
-- LokSuno v4 Ticket A07: Dispatch and Reply Processing (Phase 3 / CP08-11 / G04, G12, G17).
--
-- Depends on:
--   20261226000500_v4_a06_work_orders_and_dependencies.sql
--
-- Preserves MANUAL_COPY honesty, outbound email approvals, and uncertain reconciliation.

-- =============================================================================
-- 1. Link app.field_work_communications cleanly to approved outbound records & digest
-- =============================================================================
ALTER TABLE app.field_work_communications
    ADD COLUMN IF NOT EXISTS outbound_email_id uuid NULL REFERENCES app.department_email_outbound(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS message_digest text NULL;

-- =============================================================================
-- 2. Durable dispatch records, independent ack/commitment timers & C7 linkage
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_dispatch_records (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_id text NOT NULL,
    task_id text NOT NULL,
    case_id text NOT NULL,
    incident_id text NULL,
    department_id text NOT NULL,
    dispatch_dedup_key text NOT NULL UNIQUE,
    responsible_party_id text NOT NULL,
    recipient_email text NOT NULL,
    contact_version text NOT NULL,
    message_version text NOT NULL,
    message_digest text NOT NULL,
    send_mode text NOT NULL CHECK (send_mode IN ('MANUAL_COPY', 'MANUAL_LOGGED', 'SANDBOX', 'GMAIL_OAUTH')),
    send_status text NOT NULL CHECK (
        send_status IN (
            'DRAFT',
            'MANUAL_COPY',
            'QUEUED',
            'SENDING',
            'SENT',
            'DELIVERED',
            'UNCERTAIN',
            'RECONCILED_ALREADY_SENT',
            'FAILED',
            'BOUNCED'
        )
    ),
    rfc822_message_id text NOT NULL UNIQUE,
    provider_message_id text NULL,
    provider_thread_id text NULL,
    ack_due_at timestamptz NULL,
    commitment_due_at timestamptz NULL,
    reminder_count integer NOT NULL DEFAULT 0 CHECK (reminder_count >= 0),
    max_reminders integer NOT NULL DEFAULT 2 CHECK (max_reminders >= 0),
    error_code text NULL,
    error_detail text NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_v4_dispatch_case_status
    ON app.v4_dispatch_records (case_id, send_status, updated_at DESC);

ALTER TABLE app.v4_dispatch_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_dispatch_records FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_dispatch_records FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_dispatch_records TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_dispatch_records TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_dispatch_service_worker_all ON app.v4_dispatch_records;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_dispatch_service_worker_all ON app.v4_dispatch_records FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_dispatch_staff_select ON app.v4_dispatch_records;
CREATE POLICY v4_dispatch_staff_select ON app.v4_dispatch_records
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

-- =============================================================================
-- 3. Reply classifications, quarantine log & escalation records
-- =============================================================================
CREATE TABLE IF NOT EXISTS app.v4_reply_classifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dispatch_id uuid NULL REFERENCES app.v4_dispatch_records(id) ON DELETE SET NULL,
    webhook_idempotency_key text NOT NULL UNIQUE,
    sender_email text NOT NULL,
    correlation_status text NOT NULL CHECK (
        correlation_status IN ('MATCHED', 'QUARANTINED', 'DUPLICATE_IGNORED')
    ),
    quarantine_reason text NULL,
    reply_category text NULL CHECK (
        reply_category IS NULL OR reply_category IN ('accepted', 'declined', 'blocked', 'completed', 'unclear', 'unrelated')
    ),
    b02_attachment_status text NULL,
    proof_verified boolean NOT NULL DEFAULT false,
    received_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.v4_dispatch_escalations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dispatch_id uuid NOT NULL REFERENCES app.v4_dispatch_records(id) ON DELETE CASCADE,
    case_id text NOT NULL,
    reason_code text NOT NULL,
    owner_id text NOT NULL,
    due_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED')),
    created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE app.v4_reply_classifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_reply_classifications FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_reply_classifications FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_reply_classifications TO authenticated;

ALTER TABLE app.v4_dispatch_escalations ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_dispatch_escalations FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE app.v4_dispatch_escalations FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_dispatch_escalations TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_reply_classifications TO loksuno_service_worker';
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_dispatch_escalations TO loksuno_service_worker';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_reply_class_service_worker_all ON app.v4_reply_classifications;
DROP POLICY IF EXISTS v4_dispatch_esc_service_worker_all ON app.v4_dispatch_escalations;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'CREATE POLICY v4_reply_class_service_worker_all ON app.v4_reply_classifications FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'CREATE POLICY v4_dispatch_esc_service_worker_all ON app.v4_dispatch_escalations FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_reply_class_staff_select ON app.v4_reply_classifications;
CREATE POLICY v4_reply_class_staff_select ON app.v4_reply_classifications
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_dispatch_esc_staff_select ON app.v4_dispatch_escalations;
CREATE POLICY v4_dispatch_esc_staff_select ON app.v4_dispatch_escalations
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );
