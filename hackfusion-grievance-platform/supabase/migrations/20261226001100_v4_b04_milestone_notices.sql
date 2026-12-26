-- DRAFT SQL (B04 — Milestone Notification Delivery Receipts)
-- For Developer A review, numbering, and publication under supabase/migrations/.
-- Developer B MUST NOT apply this directly to shared/hosted databases.
-- Dependencies: app.grievances(id), app.staff_assignments(user_id, role, is_active, expires_at).

BEGIN;

CREATE TABLE IF NOT EXISTS app.v4_notification_receipts (
    action_id TEXT PRIMARY KEY,
    logical_notice_id TEXT NOT NULL UNIQUE,
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    channel TEXT NOT NULL CHECK (channel IN ('in_app', 'email', 'sms', 'webhook_disabled')),
    audience_key TEXT NOT NULL,
    visibility TEXT NOT NULL CHECK (visibility IN ('citizen_owner', 'staff_scoped', 'public_synthetic_sanitized')),
    receipt_status TEXT NOT NULL CHECK (receipt_status IN ('queued', 'sent', 'delivered', 'failed', 'uncertain', 'suppressed')),
    redacted_facts JSONB NOT NULL DEFAULT '{}'::jsonb,
    template_revision TEXT NOT NULL,
    error_class TEXT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at TIMESTAMPTZ NULL,
    CHECK (receipt_status <> 'delivered' OR delivered_at IS NOT NULL),
    CHECK (receipt_status <> 'sent' OR delivered_at IS NULL)
);

CREATE INDEX IF NOT EXISTS idx_v4_notification_receipts_grievance
    ON app.v4_notification_receipts (grievance_id, recorded_at DESC);

CREATE INDEX IF NOT EXISTS idx_v4_notification_receipts_uncertain
    ON app.v4_notification_receipts (receipt_status, recorded_at ASC)
    WHERE receipt_status = 'uncertain';

ALTER TABLE app.v4_notification_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_notification_receipts FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.v4_notification_receipts FROM PUBLIC, anon;
GRANT SELECT ON TABLE app.v4_notification_receipts TO authenticated;
GRANT ALL ON TABLE app.v4_notification_receipts TO service_role;

DROP POLICY IF EXISTS v4_notification_receipts_service_all ON app.v4_notification_receipts;
CREATE POLICY v4_notification_receipts_service_all ON app.v4_notification_receipts
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE ON TABLE app.v4_notification_receipts TO loksuno_service_worker';
        EXECUTE 'DROP POLICY IF EXISTS v4_notification_receipts_worker_all ON app.v4_notification_receipts';
        EXECUTE 'CREATE POLICY v4_notification_receipts_worker_all ON app.v4_notification_receipts FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END
$$;

DROP POLICY IF EXISTS v4_notification_receipts_scoped_select ON app.v4_notification_receipts;
CREATE POLICY v4_notification_receipts_scoped_select ON app.v4_notification_receipts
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
        OR (
            visibility = 'citizen_owner'
            AND audience_key = app.current_actor_id()::text
        )
    );

COMMIT;

-- ROLLBACK NOTES:
-- Reverse DDL:
--   DROP TABLE IF EXISTS app.v4_notification_receipts;
-- Export receipt audit history before dropping in any environment with real dispatches.
