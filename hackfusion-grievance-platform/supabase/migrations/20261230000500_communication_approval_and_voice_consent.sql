-- Additive review-only migration: DO NOT apply to hosted Supabase without explicit approval.
-- 1. Extend app.ai_action_approvals.action_type to support PROPOSE_COMMUNICATION
--    (reusing the existing authoritative approval store — zero parallel proposal table).
-- 2. Extend app.consent_records.purpose to support explicit VOICE_OUTBOUND_CALL and
--    VOICE_BROWSER_SESSION consent (reusing existing RLS-protected citizen consent store).
-- 3. Add explicit contractor voice consent columns on app.field_contacts defaulting to
--    'unknown' (never inferred from whatsapp_opt_in_status or caller ID).

BEGIN;

DO $$
DECLARE
    v_conname text;
BEGIN
    SELECT c.conname INTO v_conname
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'app'
      AND t.relname = 'ai_action_approvals'
      AND c.contype = 'c'
      AND pg_get_constraintdef(c.oid) ILIKE '%action_type%';
    IF v_conname IS NOT NULL THEN
        EXECUTE format('ALTER TABLE app.ai_action_approvals DROP CONSTRAINT %I', v_conname);
    END IF;
END $$;

ALTER TABLE app.ai_action_approvals
    ADD CONSTRAINT chk_ai_action_approvals_action_type CHECK (
        action_type IN (
            'PROPOSE_STATUS_TRANSITION',
            'PROPOSE_ASSIGNMENT',
            'DRAFT_CITIZEN_REPLY',
            'VERIFY_RESOLUTION',
            'CROSS_DEPT_DELEGATION',
            'SEND_DEPARTMENT_EMAIL',
            'PROPOSE_COMMUNICATION'
        )
    );

DO $$
DECLARE
    v_conname text;
BEGIN
    SELECT c.conname INTO v_conname
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    WHERE n.nspname = 'app'
      AND t.relname = 'consent_records'
      AND c.contype = 'c'
      AND pg_get_constraintdef(c.oid) ILIKE '%purpose%';
    IF v_conname IS NOT NULL THEN
        EXECUTE format('ALTER TABLE app.consent_records DROP CONSTRAINT %I', v_conname);
    END IF;
END $$;

ALTER TABLE app.consent_records
    ADD CONSTRAINT chk_consent_records_purpose CHECK (
        purpose IN (
            'GRIEVANCE_SUBMISSION_ROUTING',
            'DEVICE_GPS_LOCATION',
            'EVIDENCE_ATTACHMENT_PROCESSING',
            'NOTIFICATION_UPDATES',
            'VOICE_OUTBOUND_CALL',
            'VOICE_BROWSER_SESSION'
        )
    );

ALTER TABLE app.field_contacts
    ADD COLUMN IF NOT EXISTS voice_opt_in_status text NOT NULL DEFAULT 'unknown'
        CHECK (voice_opt_in_status IN ('unknown', 'opted_in', 'opted_out')),
    ADD COLUMN IF NOT EXISTS voice_consent_recorded_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS voice_consent_source text NULL
        CHECK (voice_consent_source IS NULL OR char_length(voice_consent_source) <= 80);

COMMIT;
