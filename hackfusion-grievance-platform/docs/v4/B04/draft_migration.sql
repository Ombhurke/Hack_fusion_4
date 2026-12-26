-- DRAFT SQL (B04 — Milestone Notification Delivery Receipts)
-- For Developer A review, numbering, and publication under supabase/migrations/.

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

ALTER TABLE app.v4_notification_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_notification_receipts FORCE ROW LEVEL SECURITY;
