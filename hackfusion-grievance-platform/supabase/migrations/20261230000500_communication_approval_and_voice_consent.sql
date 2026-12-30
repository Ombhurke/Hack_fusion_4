-- Additive REVIEW-ONLY migration: DO NOT apply to hosted Supabase without explicit approval.
-- Reconciled against live read-only hosted constraints & grants on 2026-12-30:
--   * Preserves exact constraint names: ai_action_approvals_action_type_check,
--     consent_records_purpose_check.
--   * Preserves preexisting SEND_FIELDWORK_WHATSAPP in ai_action_approvals_action_type_check.
--   * Preserves all preexisting authenticated grants on app.consent_records and adds
--     read-only SELECT (plus RLS policy) for loksuno_service_worker so explicit voice
--     consent checks work without widening write privileges.
--   * Adds explicit contractor voice consent columns on app.field_contacts defaulting
--     to 'unknown' (never inferred from whatsapp_opt_in_status or caller ID).
--   * Does NOT alter C005, sensitive flags, or any existing rows.

BEGIN;

-- 1. Extend app.ai_action_approvals.action_type (preserving SEND_FIELDWORK_WHATSAPP)
ALTER TABLE app.ai_action_approvals
    DROP CONSTRAINT IF EXISTS ai_action_approvals_action_type_check;

ALTER TABLE app.ai_action_approvals
    ADD CONSTRAINT ai_action_approvals_action_type_check CHECK (
        action_type = ANY (
            ARRAY[
                'PROPOSE_STATUS_TRANSITION'::text,
                'PROPOSE_ASSIGNMENT'::text,
                'DRAFT_CITIZEN_REPLY'::text,
                'VERIFY_RESOLUTION'::text,
                'CROSS_DEPT_DELEGATION'::text,
                'SEND_DEPARTMENT_EMAIL'::text,
                'SEND_FIELDWORK_WHATSAPP'::text,
                'PROPOSE_COMMUNICATION'::text
            ]
        )
    );

-- 2. Extend app.consent_records.purpose with explicit voice purposes (preserving all 4 existing)
ALTER TABLE app.consent_records
    DROP CONSTRAINT IF EXISTS consent_records_purpose_check;

ALTER TABLE app.consent_records
    ADD CONSTRAINT consent_records_purpose_check CHECK (
        purpose = ANY (
            ARRAY[
                'GRIEVANCE_SUBMISSION_ROUTING'::text,
                'DEVICE_GPS_LOCATION'::text,
                'EVIDENCE_ATTACHMENT_PROCESSING'::text,
                'NOTIFICATION_UPDATES'::text,
                'VOICE_OUTBOUND_CALL'::text,
                'VOICE_BROWSER_SESSION'::text
            ]
        )
    );

-- 3. Preserve authenticated grants on app.consent_records & add worker read-only SELECT
GRANT SELECT ON TABLE app.consent_records TO authenticated;
GRANT INSERT (actor_user_id, purpose, consent_version, grievance_id, status, context_note, granted_at)
    ON TABLE app.consent_records TO authenticated;
GRANT UPDATE (status, revoked_at, revocation_reason)
    ON TABLE app.consent_records TO authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT SELECT ON TABLE app.consent_records TO loksuno_service_worker;
        DROP POLICY IF EXISTS consent_records_worker_select ON app.consent_records;
        CREATE POLICY consent_records_worker_select ON app.consent_records
            FOR SELECT TO loksuno_service_worker
            USING (
                purpose = ANY (
                    ARRAY[
                        'VOICE_OUTBOUND_CALL'::text,
                        'VOICE_BROWSER_SESSION'::text
                    ]
                )
            );
    END IF;
END $$;

-- 4. Explicit contractor voice consent on app.field_contacts (fail-closed default 'unknown')
ALTER TABLE app.field_contacts
    ADD COLUMN IF NOT EXISTS voice_opt_in_status text NOT NULL DEFAULT 'unknown'
        CHECK (voice_opt_in_status = ANY (ARRAY['opted_in'::text, 'opted_out'::text, 'unknown'::text])),
    ADD COLUMN IF NOT EXISTS voice_consent_recorded_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS voice_consent_source text NULL
        CHECK (voice_consent_source IS NULL OR char_length(voice_consent_source) <= 80);

COMMIT;
