-- Additive local migration for LokSuno Twilio WhatsApp integration.
-- DO NOT apply to hosted Supabase without explicit review and approval.
-- Preserves all existing Gmail, V4 workflow, evidence, consultation, and specialist tables.

-- 1. Extend approved departmental contact directory with optional verified E.164 WhatsApp number,
--    preferred channel, and explicit consent (identity/role/department/jurisdiction stay separate).
ALTER TABLE app.field_contacts
    ADD COLUMN IF NOT EXISTS whatsapp_e164 text NULL,
    ADD COLUMN IF NOT EXISTS whatsapp_verified boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS whatsapp_consent boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS whatsapp_consent_updated_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS preferred_channel text NOT NULL DEFAULT 'email';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_whatsapp_e164_chk'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_whatsapp_e164_chk
            CHECK (whatsapp_e164 IS NULL OR whatsapp_e164 ~ '^\+[1-9][0-9]{7,14}$');
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'field_contacts_preferred_channel_chk'
    ) THEN
        ALTER TABLE app.field_contacts
            ADD CONSTRAINT field_contacts_preferred_channel_chk
            CHECK (preferred_channel IN ('email', 'whatsapp', 'both'));
    END IF;
END;
$$;

-- 2. Citizen WhatsApp notification preferences & explicit opt-in/opt-out.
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

-- Prevent citizens from self-certifying whatsapp_verified=true via PostgREST/RLS.
-- Changing whatsapp_e164 always revokes verification until real OTP confirmation runs.
CREATE OR REPLACE FUNCTION app.enforce_citizen_whatsapp_verification_guard()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.whatsapp_verified = true
           AND current_user NOT IN ('loksuno_service_worker', 'service_role', 'postgres')
           AND COALESCE(current_setting('loksuno.trusted_otp_sync', true), '') <> '1' THEN
            NEW.whatsapp_verified := false;
        END IF;
    ELSIF TG_OP = 'UPDATE' THEN
        IF NEW.whatsapp_e164 IS DISTINCT FROM OLD.whatsapp_e164 THEN
            IF COALESCE(current_setting('loksuno.trusted_otp_sync', true), '') <> '1' THEN
                NEW.whatsapp_verified := false;
            END IF;
        ELSIF NEW.whatsapp_verified = true
              AND OLD.whatsapp_verified = false
              AND current_user NOT IN ('loksuno_service_worker', 'service_role', 'postgres')
              AND COALESCE(current_setting('loksuno.trusted_otp_sync', true), '') <> '1' THEN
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

-- 3. Shared durable WhatsApp outbox / inbound message log / receipt state.
CREATE TABLE IF NOT EXISTS app.whatsapp_messages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    direction text NOT NULL CHECK (direction IN ('outbound', 'inbound')),
    flow_kind text NOT NULL CHECK (
        flow_kind IN (
            'contractor_coordination',
            'citizen_verification',
            'milestone_notification',
            'clarification',
            'uncorrelated'
        )
    ),
    idempotency_key text NOT NULL UNIQUE,
    provider_message_sid text NULL UNIQUE,
    provider_reply_to_sid text NULL,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE SET NULL,
    tracking_ref text NULL,
    department_id uuid NULL REFERENCES app.departments(id) ON DELETE SET NULL,
    work_order_task_id text NULL,
    consultation_cycle_id text NULL,
    workflow_epoch integer NULL CHECK (workflow_epoch IS NULL OR workflow_epoch >= 1),
    case_version integer NULL CHECK (case_version IS NULL OR case_version >= 1),
    recipient_user_id uuid NULL REFERENCES app.user_profiles(id) ON DELETE SET NULL,
    contact_id uuid NULL REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    from_e164 text NULL,
    to_e164 text NULL,
    template_sid text NULL,
    template_variables jsonb NOT NULL DEFAULT '{}'::jsonb,
    body_text text NOT NULL DEFAULT '',
    button_payload text NULL,
    delivery_status text NOT NULL DEFAULT 'QUEUED' CHECK (
        delivery_status IN (
            'QUEUED', 'SENT', 'DELIVERED', 'READ', 'FAILED',
            'RECEIVED', 'SUPPRESSED', 'QUARANTINED'
        )
    ),
    error_code text NULL,
    error_detail text NULL,
    estimated_cost_usd numeric(8,4) NOT NULL DEFAULT 0.0000,
    media_count integer NOT NULL DEFAULT 0 CHECK (media_count >= 0),
    retry_count integer NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    next_retry_at timestamptz NULL,
    provider_created_at timestamptz NULL,
    last_status_at timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_wa_messages_grievance
    ON app.whatsapp_messages (grievance_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wa_messages_outbox_pending
    ON app.whatsapp_messages (delivery_status, next_retry_at)
    WHERE direction = 'outbound' AND delivery_status = 'QUEUED';
CREATE INDEX IF NOT EXISTS idx_wa_messages_contact_from
    ON app.whatsapp_messages (from_e164, created_at DESC);

ALTER TABLE app.whatsapp_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.whatsapp_messages FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS wa_messages_citizen_select ON app.whatsapp_messages;
CREATE POLICY wa_messages_citizen_select ON app.whatsapp_messages
    FOR SELECT TO authenticated
    USING (recipient_user_id = auth.uid());

-- 4. Webhook event deduplication table (MessageSid + status callback idempotency).
CREATE TABLE IF NOT EXISTS app.whatsapp_webhook_events (
    dedup_key text PRIMARY KEY,
    message_sid text NOT NULL,
    event_kind text NOT NULL CHECK (event_kind IN ('inbound', 'status_callback')),
    callback_status text NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz NULL
);

ALTER TABLE app.whatsapp_webhook_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.whatsapp_webhook_events FORCE ROW LEVEL SECURITY;

-- 5. Bounded inbound media attachment metadata (stored privately; validated before proof review).
CREATE TABLE IF NOT EXISTS app.whatsapp_media_attachments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    whatsapp_message_id uuid NOT NULL REFERENCES app.whatsapp_messages(id) ON DELETE CASCADE,
    media_index integer NOT NULL CHECK (media_index >= 0),
    content_type text NOT NULL,
    source_url_host text NOT NULL,
    size_bytes bigint NULL CHECK (size_bytes IS NULL OR size_bytes >= 0),
    sha256 text NULL,
    validation_status text NOT NULL CHECK (
        validation_status IN ('PENDING_FETCH', 'VALIDATED', 'REJECTED', 'FAILED_FETCH', 'FAILED_UPLOAD')
    ),
    rejection_reason text NULL,
    storage_object_path text NULL,
    pending_source_url text NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (whatsapp_message_id, media_index)
);

ALTER TABLE app.whatsapp_media_attachments ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.whatsapp_media_attachments FORCE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.whatsapp_messages, app.whatsapp_webhook_events, app.whatsapp_media_attachments
    FROM PUBLIC, anon;

DROP POLICY IF EXISTS wa_messages_service_all ON app.whatsapp_messages;
CREATE POLICY wa_messages_service_all ON app.whatsapp_messages
    FOR ALL TO service_role USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS wa_webhook_events_service_all ON app.whatsapp_webhook_events;
CREATE POLICY wa_webhook_events_service_all ON app.whatsapp_webhook_events
    FOR ALL TO service_role USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS wa_media_service_all ON app.whatsapp_media_attachments;
CREATE POLICY wa_media_service_all ON app.whatsapp_media_attachments
    FOR ALL TO service_role USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS citizen_notif_prefs_service_all ON app.citizen_notification_preferences;
CREATE POLICY citizen_notif_prefs_service_all ON app.citizen_notification_preferences
    FOR ALL TO service_role USING (true) WITH CHECK (true);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT SELECT, INSERT, UPDATE ON TABLE
            app.whatsapp_messages,
            app.whatsapp_webhook_events,
            app.whatsapp_media_attachments,
            app.citizen_notification_preferences
        TO loksuno_service_worker;
        EXECUTE 'DROP POLICY IF EXISTS wa_messages_worker_all ON app.whatsapp_messages';
        EXECUTE 'CREATE POLICY wa_messages_worker_all ON app.whatsapp_messages FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'DROP POLICY IF EXISTS wa_webhook_events_worker_all ON app.whatsapp_webhook_events';
        EXECUTE 'CREATE POLICY wa_webhook_events_worker_all ON app.whatsapp_webhook_events FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'DROP POLICY IF EXISTS wa_media_worker_all ON app.whatsapp_media_attachments';
        EXECUTE 'CREATE POLICY wa_media_worker_all ON app.whatsapp_media_attachments FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
        EXECUTE 'DROP POLICY IF EXISTS citizen_notif_prefs_worker_all ON app.citizen_notification_preferences';
        EXECUTE 'CREATE POLICY citizen_notif_prefs_worker_all ON app.citizen_notification_preferences FOR ALL TO loksuno_service_worker USING (true) WITH CHECK (true)';
    END IF;
END;
$$;
