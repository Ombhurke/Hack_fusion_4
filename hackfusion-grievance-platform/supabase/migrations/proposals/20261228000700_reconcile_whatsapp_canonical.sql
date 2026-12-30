-- =============================================================================
-- REVIEW PROPOSAL ONLY — DO NOT APPLY WITHOUT OM'S APPROVAL
-- Reconciles LokSuno WhatsApp onto the EXISTING hosted canonical schema
-- deployed by 20261228000100 (twilio_whatsapp_fieldwork) and
-- 20261228000200 (whatsapp_service_worker_rls_policies).
--
-- ZERO duplicate tables created:
--   - Reuses app.whatsapp_dispatches         (NOT app.whatsapp_messages)
--   - Reuses app.whatsapp_dispatch_attempts
--   - Reuses app.whatsapp_budget_ledger
--   - Reuses app.whatsapp_service_windows
--   - Reuses app.twilio_webhook_events       (NOT app.whatsapp_webhook_events)
--   - Reuses app.whatsapp_inbound_attachments (NOT app.whatsapp_media_attachments)
--   - Reuses app.whatsapp_media_tokens
--   - Reuses app.field_contacts existing columns (whatsapp_phone, whatsapp_phone_valid,
--     allowed_channels, preferred_channel, whatsapp_opt_in_status, whatsapp_opt_in_purpose,
--     whatsapp_opted_in_at, whatsapp_opt_in_source)
-- ZERO tables dropped, ZERO existing rows altered.
-- =============================================================================

BEGIN;

-- 1. Extend existing field_contacts preferred_channel CHECK to allow 'both'
--    (existing constraint only permits 'email' and 'whatsapp').
ALTER TABLE app.field_contacts
    DROP CONSTRAINT IF EXISTS field_contacts_preferred_channel_check;
ALTER TABLE app.field_contacts
    ADD CONSTRAINT field_contacts_preferred_channel_check
    CHECK (preferred_channel IN ('email', 'whatsapp', 'both'));

-- 2. Extend existing app.whatsapp_dispatches so ONE dispatch table supports:
--    contractor coordination, citizen YES/NO verification, and milestone alerts.
ALTER TABLE app.whatsapp_dispatches
    ADD COLUMN IF NOT EXISTS flow_kind text NOT NULL DEFAULT 'contractor_coordination',
    ADD COLUMN IF NOT EXISTS consultation_cycle_id text NULL,
    ADD COLUMN IF NOT EXISTS recipient_user_id uuid NULL REFERENCES app.user_profiles(id) ON DELETE SET NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'whatsapp_dispatches_flow_kind_check'
          AND conrelid = 'app.whatsapp_dispatches'::regclass
    ) THEN
        ALTER TABLE app.whatsapp_dispatches
            ADD CONSTRAINT whatsapp_dispatches_flow_kind_check
            CHECK (flow_kind IN (
                'contractor_coordination',
                'citizen_verification',
                'milestone_notification',
                'clarification'
            ));
    END IF;
END;
$$;

CREATE INDEX IF NOT EXISTS idx_wa_dispatches_cycle
    ON app.whatsapp_dispatches (consultation_cycle_id)
    WHERE consultation_cycle_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_wa_dispatches_recipient_user
    ON app.whatsapp_dispatches (recipient_user_id, created_at DESC)
    WHERE recipient_user_id IS NOT NULL;

-- 3. Add genuinely missing citizen WhatsApp preferences table (with anti-self-certification trigger).
CREATE TABLE IF NOT EXISTS app.citizen_notification_preferences (
    user_id uuid PRIMARY KEY REFERENCES app.user_profiles(id) ON DELETE CASCADE,
    whatsapp_e164 text NULL
        CHECK (whatsapp_e164 IS NULL OR whatsapp_e164 ~ '^\+[1-9][0-9]{7,14}$'),
    whatsapp_verified boolean NOT NULL DEFAULT false,
    whatsapp_opt_in boolean NOT NULL DEFAULT false,
    whatsapp_opted_out_at timestamptz NULL,
    preferred_language text NOT NULL DEFAULT 'en'
        CHECK (preferred_language IN ('en', 'hi', 'mr')),
    milestone_events_enabled boolean NOT NULL DEFAULT true,
    verification_requests_enabled boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE app.citizen_notification_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.citizen_notification_preferences FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS citizen_notif_prefs_self_select ON app.citizen_notification_preferences;
CREATE POLICY citizen_notif_prefs_self_select ON app.citizen_notification_preferences
    FOR SELECT TO authenticated
    USING (user_id = auth.uid());

DROP POLICY IF EXISTS citizen_notif_prefs_self_upsert ON app.citizen_notification_preferences;
CREATE POLICY citizen_notif_prefs_self_upsert ON app.citizen_notification_preferences
    FOR ALL TO authenticated
    USING (user_id = auth.uid())
    WITH CHECK (user_id = auth.uid());

DROP POLICY IF EXISTS citizen_notif_prefs_service_all ON app.citizen_notification_preferences;
CREATE POLICY citizen_notif_prefs_service_all ON app.citizen_notification_preferences
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS citizen_notif_prefs_worker_all ON app.citizen_notification_preferences;
CREATE POLICY citizen_notif_prefs_worker_all ON app.citizen_notification_preferences
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE OR REPLACE FUNCTION app.enforce_citizen_whatsapp_verification_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $fn$
DECLARE
    v_is_authenticated_client boolean := (
        session_user = 'authenticated'
        OR COALESCE(current_setting('role', true), '') = 'authenticated'
    );
    v_is_trusted_otp_sync boolean := (
        COALESCE(current_setting('loksuno.trusted_otp_sync', true), '') = '1'
        AND NOT v_is_authenticated_client
    );
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.whatsapp_verified = true AND NOT v_is_trusted_otp_sync THEN
            NEW.whatsapp_verified := false;
        END IF;
    ELSIF TG_OP = 'UPDATE' THEN
        IF NEW.whatsapp_e164 IS DISTINCT FROM OLD.whatsapp_e164 THEN
            IF NOT v_is_trusted_otp_sync THEN
                NEW.whatsapp_verified := false;
            END IF;
        ELSIF NEW.whatsapp_verified = true
              AND OLD.whatsapp_verified = false
              AND NOT v_is_trusted_otp_sync THEN
            NEW.whatsapp_verified := false;
        END IF;
    END IF;
    RETURN NEW;
END;
$fn$;

DROP TRIGGER IF EXISTS trg_citizen_whatsapp_verification_guard ON app.citizen_notification_preferences;
CREATE TRIGGER trg_citizen_whatsapp_verification_guard
    BEFORE INSERT OR UPDATE ON app.citizen_notification_preferences
    FOR EACH ROW EXECUTE FUNCTION app.enforce_citizen_whatsapp_verification_guard();

REVOKE ALL ON TABLE app.citizen_notification_preferences FROM PUBLIC, anon;
GRANT SELECT, INSERT, UPDATE ON TABLE app.citizen_notification_preferences TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.citizen_notification_preferences TO loksuno_service_worker;

COMMIT;
