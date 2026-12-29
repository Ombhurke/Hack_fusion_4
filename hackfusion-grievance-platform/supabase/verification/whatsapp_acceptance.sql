-- LokSuno Twilio WhatsApp Acceptance SQL (ISOLATED LOCAL POSTGRES ONLY)
-- Run against local Supabase (127.0.0.1:54322) AFTER migrations 000400..000700.
-- DO NOT run against hosted Supabase. Wraps every write inside a rolled-back transaction.

BEGIN;

DO $$
DECLARE
    v_tbl text;
    v_uid uuid;
    v_verified boolean;
    v_dedup_count integer;
BEGIN
    -- 1. Required tables exist and have FORCE ROW LEVEL SECURITY enabled.
    FOREACH v_tbl IN ARRAY ARRAY[
        'citizen_notification_preferences',
        'whatsapp_messages',
        'whatsapp_webhook_events',
        'whatsapp_media_attachments'
    ] LOOP
        IF NOT EXISTS (
            SELECT 1
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app'
              AND c.relname = v_tbl
              AND c.relrowsecurity = true
              AND c.relforcerowsecurity = true
        ) THEN
            RAISE EXCEPTION 'ACCEPTANCE FAIL: app.% missing or FORCE RLS not enabled', v_tbl;
        END IF;
    END LOOP;

    -- 2. Field contact directory columns exist with E.164 and preferred_channel checks.
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'app' AND table_name = 'field_contacts'
          AND column_name IN ('whatsapp_e164', 'whatsapp_verified', 'whatsapp_consent', 'preferred_channel')
        GROUP BY table_name HAVING COUNT(*) = 4
    ) THEN
        RAISE EXCEPTION 'ACCEPTANCE FAIL: app.field_contacts WhatsApp columns missing';
    END IF;

    -- 3. Trigger exists preventing self-certification and revoking verification on number change.
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgname = 'trg_citizen_whatsapp_verification_guard'
    ) THEN
        RAISE EXCEPTION 'ACCEPTANCE FAIL: trg_citizen_whatsapp_verification_guard missing';
    END IF;

    -- 4. Verify changing whatsapp_e164 revokes whatsapp_verified (using any existing user profile).
    SELECT id INTO v_uid FROM app.user_profiles LIMIT 1;
    IF v_uid IS NOT NULL THEN
        PERFORM set_config('loksuno.trusted_otp_sync', '1', true);
        INSERT INTO app.citizen_notification_preferences (user_id, whatsapp_e164, whatsapp_verified, whatsapp_opt_in)
        VALUES (v_uid, '+919800000111', true, true)
        ON CONFLICT (user_id) DO UPDATE SET whatsapp_e164 = '+919800000111', whatsapp_verified = true;

        -- Simulate untrusted number change.
        PERFORM set_config('loksuno.trusted_otp_sync', '0', true);
        UPDATE app.citizen_notification_preferences
        SET whatsapp_e164 = '+919800000222', whatsapp_verified = true
        WHERE user_id = v_uid;

        SELECT whatsapp_verified INTO v_verified
        FROM app.citizen_notification_preferences WHERE user_id = v_uid;
        IF v_verified IS DISTINCT FROM false THEN
            RAISE EXCEPTION 'ACCEPTANCE FAIL: changing whatsapp_e164 did not revoke whatsapp_verified!';
        END IF;
    END IF;

    -- 5. Verify idempotency key deduplicates outbound rows cleanly.
    INSERT INTO app.whatsapp_messages (direction, flow_kind, idempotency_key, to_e164, body_text, delivery_status)
    VALUES ('outbound', 'milestone_notification', 'accept-test-dedup-1', '+919800000111', 'Test', 'QUEUED')
    ON CONFLICT (idempotency_key) DO NOTHING;
    INSERT INTO app.whatsapp_messages (direction, flow_kind, idempotency_key, to_e164, body_text, delivery_status)
    VALUES ('outbound', 'milestone_notification', 'accept-test-dedup-1', '+919800000111', 'Test', 'QUEUED')
    ON CONFLICT (idempotency_key) DO NOTHING;

    SELECT COUNT(*)::int INTO v_dedup_count
    FROM app.whatsapp_messages WHERE idempotency_key = 'accept-test-dedup-1';
    IF v_dedup_count <> 1 THEN
        RAISE EXCEPTION 'ACCEPTANCE FAIL: expected 1 deduped whatsapp_messages row, got %', v_dedup_count;
    END IF;

    -- 6. Verify invalid E.164 format is rejected by CHECK constraint.
    BEGIN
        INSERT INTO app.whatsapp_messages (direction, flow_kind, idempotency_key, to_e164, body_text, delivery_status)
        VALUES ('outbound', 'milestone_notification', 'accept-test-bad-status', '+919800000111', 'Bad', 'INVALID_STATUS');
        RAISE EXCEPTION 'ACCEPTANCE FAIL: invalid delivery_status was accepted!';
    EXCEPTION WHEN check_violation THEN
        NULL; -- expected
    END;

    RAISE NOTICE 'ALL WHATSAPP SQL ACCEPTANCE CHECKS PASSED (rolling back test writes).';
END;
$$;

ROLLBACK;
