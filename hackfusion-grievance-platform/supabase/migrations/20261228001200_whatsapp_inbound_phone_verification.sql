-- =============================================================================
-- REVIEW PROPOSAL ONLY — DO NOT APPLY TO HOSTED SUPABASE WITHOUT OM'S APPROVAL
-- Additive table for secure inbound WhatsApp phone-ownership verification via
-- the existing Meta Cloud API signed webhook (no SMS dependency).
--
-- Security guarantees:
--   - Challenge codes are stored strictly as per-row salted SHA-256 hashes.
--   - Single active PENDING challenge per user (`uq_wa_verify_active_per_user`).
--   - Short-lived expiration (`expires_at`), atomic single-use consumption
--     bound to exact sender E.164 and unique `consumed_by_message_sid`.
--   - Citizens (`authenticated`) can read only non-secret status columns of
--     their own rows — ZERO direct INSERT/UPDATE/DELETE, ZERO hash/salt access.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS app.whatsapp_verification_challenges (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES app.user_profiles(id) ON DELETE CASCADE,
    whatsapp_e164 text NOT NULL
        CHECK (whatsapp_e164 ~ '^\+[1-9][0-9]{7,14}$'),
    challenge_salt text NOT NULL,
    challenge_hash text NOT NULL,
    status text NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'CONSUMED', 'EXPIRED', 'REVOKED')),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz NULL,
    consumed_by_message_sid text NULL UNIQUE,
    failed_attempts integer NOT NULL DEFAULT 0
        CHECK (failed_attempts >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_wa_verify_active_per_user
    ON app.whatsapp_verification_challenges (user_id)
    WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_wa_verify_pending_phone
    ON app.whatsapp_verification_challenges (whatsapp_e164, expires_at DESC)
    WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_wa_verify_user_recent
    ON app.whatsapp_verification_challenges (user_id, created_at DESC);

ALTER TABLE app.whatsapp_verification_challenges ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.whatsapp_verification_challenges FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS wa_verify_challenges_self_select ON app.whatsapp_verification_challenges;
CREATE POLICY wa_verify_challenges_self_select ON app.whatsapp_verification_challenges
    FOR SELECT TO authenticated
    USING (user_id = auth.uid());

DROP POLICY IF EXISTS wa_verify_challenges_worker_all ON app.whatsapp_verification_challenges;
CREATE POLICY wa_verify_challenges_worker_all ON app.whatsapp_verification_challenges
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

DROP POLICY IF EXISTS wa_verify_challenges_service_all ON app.whatsapp_verification_challenges;
CREATE POLICY wa_verify_challenges_service_all ON app.whatsapp_verification_challenges
    FOR ALL TO service_role
    USING (true)
    WITH CHECK (true);

REVOKE ALL ON TABLE app.whatsapp_verification_challenges FROM PUBLIC, anon, authenticated;
-- Citizens may inspect only non-secret status metadata of their own rows.
GRANT SELECT (id, user_id, whatsapp_e164, status, expires_at, consumed_at, created_at)
    ON TABLE app.whatsapp_verification_challenges TO authenticated;
GRANT SELECT, INSERT, UPDATE
    ON TABLE app.whatsapp_verification_challenges TO loksuno_service_worker;

COMMIT;
