-- Additive migration: Citizen profile onboarding, structured Maharashtra address fields,
-- contact verification challenges, and server-derived completion/verification flags.
-- Safety:
--   - Does NOT modify any previously applied migration.
--   - Does NOT fabricate identity, address, phone numbers, or verification states.
--   - Backfills ONLY real existing values from app.user_profiles and auth.users.
--   - Preserves all existing grievances and routing metadata untouched.

BEGIN;

-- 1. Structured profile & server-managed verification columns on app.user_profiles
ALTER TABLE app.user_profiles
    ADD COLUMN IF NOT EXISTS country_code text NOT NULL DEFAULT 'IN',
    ADD COLUMN IF NOT EXISTS residency_status text NULL,
    ADD COLUMN IF NOT EXISTS home_state_name text NOT NULL DEFAULT 'Maharashtra',
    ADD COLUMN IF NOT EXISTS home_district_jurisdiction_id uuid NULL REFERENCES app.jurisdictions(id),
    ADD COLUMN IF NOT EXISTS home_district_name text NULL,
    ADD COLUMN IF NOT EXISTS street_address text NULL,
    ADD COLUMN IF NOT EXISTS gender text NULL,
    ADD COLUMN IF NOT EXISTS email_verified boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS email_verified_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS phone_verified boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS phone_verified_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS verified_phone_e164 text NULL,
    ADD COLUMN IF NOT EXISTS identity_verification_level text NOT NULL DEFAULT 'none',
    ADD COLUMN IF NOT EXISTS profile_fields_complete boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS profile_complete boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS profile_completed_at timestamptz NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'user_profiles_country_code_check'
          AND conrelid = 'app.user_profiles'::regclass
    ) THEN
        ALTER TABLE app.user_profiles
            ADD CONSTRAINT user_profiles_country_code_check
            CHECK (country_code ~ '^[A-Z]{2}$');
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'user_profiles_identity_level_check'
          AND conrelid = 'app.user_profiles'::regclass
    ) THEN
        ALTER TABLE app.user_profiles
            ADD CONSTRAINT user_profiles_identity_level_check
            CHECK (identity_verification_level IN (
                'none', 'email', 'phone', 'email_and_phone', 'government_verified'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'user_profiles_gender_check'
          AND conrelid = 'app.user_profiles'::regclass
    ) THEN
        ALTER TABLE app.user_profiles
            ADD CONSTRAINT user_profiles_gender_check
            CHECK (gender IS NULL OR gender IN ('female', 'male', 'non_binary', 'prefer_not_to_say'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'user_profiles_residency_status_check'
          AND conrelid = 'app.user_profiles'::regclass
    ) THEN
        ALTER TABLE app.user_profiles
            ADD CONSTRAINT user_profiles_residency_status_check
            CHECK (residency_status IS NULL OR residency_status IN (
                'resident_citizen', 'nri_overseas', 'non_resident_visitor'
            ));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'user_profiles_home_postal_in_check'
          AND conrelid = 'app.user_profiles'::regclass
    ) THEN
        ALTER TABLE app.user_profiles
            ADD CONSTRAINT user_profiles_home_postal_in_check
            CHECK (
                home_postal_code IS NULL
                OR country_code <> 'IN'
                OR home_postal_code ~ '^[1-9][0-9]{5}$'
            );
    END IF;
END;
$$;

-- Enforce unique verified normalized mobile number across citizen accounts
CREATE UNIQUE INDEX IF NOT EXISTS uq_user_profiles_verified_phone_e164
    ON app.user_profiles (verified_phone_e164)
    WHERE verified_phone_e164 IS NOT NULL;

-- 2. Contact verification challenge table (OTP & email-change verification)
CREATE TABLE IF NOT EXISTS app.citizen_contact_verifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    channel text NOT NULL CHECK (channel IN ('email', 'phone')),
    target_value_normalized text NOT NULL,
    challenge_hash text NULL,
    status text NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'VERIFIED', 'EXPIRED', 'LOCKED', 'CANCELLED')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts integer NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 10),
    expires_at timestamptz NOT NULL,
    resend_available_at timestamptz NOT NULL,
    verified_at timestamptz NULL,
    provider_name text NULL,
    provider_ref text NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_citizen_contact_verif_user_channel_created
    ON app.citizen_contact_verifications (user_id, channel, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_citizen_contact_verif_active
    ON app.citizen_contact_verifications (user_id, channel, status)
    WHERE status = 'PENDING';

ALTER TABLE app.citizen_contact_verifications ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'app'
          AND tablename = 'citizen_contact_verifications'
          AND policyname = 'citizen_contact_verif_self_select'
    ) THEN
        CREATE POLICY citizen_contact_verif_self_select
            ON app.citizen_contact_verifications
            FOR SELECT
            TO authenticated
            USING (user_id = app.current_actor_id());
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'app'
          AND tablename = 'citizen_contact_verifications'
          AND policyname = 'citizen_contact_verif_worker_all'
    ) THEN
        CREATE POLICY citizen_contact_verif_worker_all
            ON app.citizen_contact_verifications
            FOR ALL
            TO loksuno_service_worker
            USING (current_setting('app.execution_context'::text, true) = 'backend_worker'::text)
            WITH CHECK (current_setting('app.execution_context'::text, true) = 'backend_worker'::text);
    END IF;
END;
$$;

-- Never expose challenge_hash to authenticated clients
REVOKE ALL ON TABLE app.citizen_contact_verifications FROM anon, authenticated;
GRANT SELECT (
    id, user_id, channel, target_value_normalized, status,
    attempts, max_attempts, expires_at, resend_available_at,
    verified_at, provider_name, created_at, updated_at
) ON TABLE app.citizen_contact_verifications TO authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE app.citizen_contact_verifications TO loksuno_service_worker;

-- 3. Narrow SECURITY DEFINER helper to compute server-authoritative profile completion
--    from persisted profile fields + auth.users verification timestamps.
CREATE OR REPLACE FUNCTION app.sync_user_profile_derived_state()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = app, auth, pg_temp
AS $$
DECLARE
    v_email_confirmed_at timestamptz;
    v_phone_confirmed_at timestamptz;
    v_auth_phone text;
    v_parent_district_id uuid;
    v_parent_district_name text;
    v_fields_ok boolean := false;
    v_has_valid_pin boolean := false;
    v_is_verified_phone boolean := false;
    v_new_level text := 'none';
BEGIN
    -- Prevent direct tampering by authenticated role on server-managed verification fields.
    -- Note: inside SECURITY DEFINER, current_user is the owner, so inspect session_user / role setting.
    IF session_user = 'authenticated' OR current_setting('role', true) = 'authenticated' THEN
        IF TG_OP = 'UPDATE' THEN
            NEW.email_verified := OLD.email_verified;
            NEW.email_verified_at := OLD.email_verified_at;
            NEW.phone_verified := OLD.phone_verified;
            NEW.phone_verified_at := OLD.phone_verified_at;
            NEW.verified_phone_e164 := OLD.verified_phone_e164;
            NEW.identity_verification_level := OLD.identity_verification_level;
        ELSE
            NEW.email_verified := false;
            NEW.email_verified_at := NULL;
            NEW.phone_verified := false;
            NEW.phone_verified_at := NULL;
            NEW.verified_phone_e164 := NULL;
            NEW.identity_verification_level := 'none';
        END IF;
    END IF;

    -- Refresh email/phone verification timestamps directly from auth.users
    SELECT u.email_confirmed_at, u.phone_confirmed_at, NULLIF(btrim(u.phone), '')
    INTO v_email_confirmed_at, v_phone_confirmed_at, v_auth_phone
    FROM auth.users u
    WHERE u.id = NEW.id;

    IF v_email_confirmed_at IS NOT NULL THEN
        NEW.email_verified := true;
        NEW.email_verified_at := v_email_confirmed_at;
    ELSE
        NEW.email_verified := false;
        NEW.email_verified_at := NULL;
    END IF;

    IF v_phone_confirmed_at IS NOT NULL AND v_auth_phone IS NOT NULL THEN
        NEW.phone_verified := true;
        NEW.phone_verified_at := v_phone_confirmed_at;
        NEW.verified_phone_e164 := v_auth_phone;
    ELSIF NEW.verified_phone_e164 IS NOT NULL
          AND NEW.phone_verified = true
          AND NEW.phone_verified_at IS NOT NULL THEN
        -- Preserve service-verified phone from app.citizen_contact_verifications
        NULL;
    ELSE
        NEW.phone_verified := false;
        NEW.phone_verified_at := NULL;
        NEW.verified_phone_e164 := NULL;
    END IF;

    -- Derive district from linked TALUKA jurisdiction when available (never invent one)
    IF NEW.home_jurisdiction_id IS NOT NULL THEN
        SELECT p.id, p.name
        INTO v_parent_district_id, v_parent_district_name
        FROM app.jurisdictions t
        JOIN app.jurisdictions p ON p.id = t.parent_jurisdiction_id
        WHERE t.id = NEW.home_jurisdiction_id
          AND t.jurisdiction_level = 'TALUKA'
          AND p.jurisdiction_level = 'DISTRICT';

        IF v_parent_district_id IS NOT NULL THEN
            NEW.home_district_jurisdiction_id := v_parent_district_id;
            NEW.home_district_name := v_parent_district_name;
        END IF;
    END IF;

    -- Normalize country_code
    NEW.country_code := upper(COALESCE(NULLIF(btrim(NEW.country_code), ''), 'IN'));

    -- Validate identity verification level from actual flags (preserve future government_verified)
    IF NEW.identity_verification_level = 'government_verified' AND TG_OP = 'UPDATE' AND OLD.identity_verification_level = 'government_verified' THEN
        v_new_level := 'government_verified';
    ELSIF NEW.email_verified AND NEW.phone_verified THEN
        v_new_level := 'email_and_phone';
    ELSIF NEW.email_verified THEN
        v_new_level := 'email';
    ELSIF NEW.phone_verified THEN
        v_new_level := 'phone';
    ELSE
        v_new_level := 'none';
    END IF;
    NEW.identity_verification_level := v_new_level;

    -- Validate postal code for Indian addresses
    v_has_valid_pin := (
        NEW.country_code <> 'IN'
        OR (NEW.home_postal_code IS NOT NULL AND NEW.home_postal_code ~ '^[1-9][0-9]{5}$')
    );

    -- Check all required citizen profile fields (no Nagpur default, no fabricated values)
    v_fields_ok := (
        NEW.display_name IS NOT NULL AND char_length(btrim(NEW.display_name)) >= 2
        AND NEW.country_code ~ '^[A-Z]{2}$'
        AND NEW.home_state_name IS NOT NULL AND char_length(btrim(NEW.home_state_name)) >= 2
        AND (
            NEW.home_district_jurisdiction_id IS NOT NULL
            OR (NEW.home_district_name IS NOT NULL AND char_length(btrim(NEW.home_district_name)) >= 2)
        )
        AND NEW.home_jurisdiction_id IS NOT NULL
        AND NEW.home_locality IS NOT NULL AND char_length(btrim(NEW.home_locality)) >= 2
        AND v_has_valid_pin
        AND NEW.contact_phone IS NOT NULL AND NEW.contact_phone ~ '^\+?[1-9][0-9]{9,14}$'
    );

    -- Separate profile completeness from verified phone ownership:
    --   profile_fields_complete: required identity/address/phone fields are present and valid
    --   profile_complete: profile_fields_complete AND email_verified
    --   phone_verified: strictly true ONLY after genuine OTP confirmation / auth.users.phone_confirmed_at
    -- Submission eligibility is evaluated server-side according to the configured rollout policy.
    v_is_verified_phone := (
        NEW.phone_verified = true
        AND NEW.verified_phone_e164 IS NOT NULL
    );

    NEW.profile_fields_complete := v_fields_ok;
    NEW.profile_complete := (v_fields_ok AND NEW.email_verified);
    IF NEW.profile_complete AND (TG_OP = 'INSERT' OR NOT COALESCE(OLD.profile_complete, false)) THEN
        NEW.profile_completed_at := COALESCE(NEW.profile_completed_at, now());
    ELSIF NOT NEW.profile_complete THEN
        NEW.profile_completed_at := NULL;
    END IF;

    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION app.sync_user_profile_derived_state() FROM PUBLIC;

DROP TRIGGER IF EXISTS trg_user_profiles_sync_derived_state ON app.user_profiles;
CREATE TRIGGER trg_user_profiles_sync_derived_state
    BEFORE INSERT OR UPDATE ON app.user_profiles
    FOR EACH ROW
    EXECUTE FUNCTION app.sync_user_profile_derived_state();

-- 4. Keep authenticated column-level grants strict: editable profile fields only,
--    read-only on all server-managed verification & completion columns.
GRANT SELECT (
    country_code,
    residency_status,
    home_state_name,
    home_district_jurisdiction_id,
    home_district_name,
    street_address,
    gender,
    email_verified,
    email_verified_at,
    phone_verified,
    phone_verified_at,
    verified_phone_e164,
    identity_verification_level,
    profile_fields_complete,
    profile_complete,
    profile_completed_at
) ON TABLE app.user_profiles TO authenticated;

GRANT INSERT, UPDATE (
    country_code,
    residency_status,
    home_state_name,
    home_district_jurisdiction_id,
    home_district_name,
    street_address,
    gender
) ON TABLE app.user_profiles TO authenticated;

-- 5. Safe backfill strictly from existing real records & auth.users metadata.
--    Missing name/locality/PIN/phone stay NULL/incomplete; phone_verified stays false
--    unless auth.users.phone_confirmed_at is actually populated.
UPDATE app.user_profiles p
SET updated_at = p.updated_at;

-- 6. Sync auth.users verification changes (e.g., email confirmation, phone OTP confirmation)
--    into app.user_profiles automatically.
CREATE OR REPLACE FUNCTION app.handle_auth_user_verification_sync()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = app, auth, pg_temp
AS $$
BEGIN
    IF (OLD.email_confirmed_at IS DISTINCT FROM NEW.email_confirmed_at)
       OR (OLD.phone_confirmed_at IS DISTINCT FROM NEW.phone_confirmed_at)
       OR (OLD.phone IS DISTINCT FROM NEW.phone) THEN
        UPDATE app.user_profiles
        SET updated_at = now()
        WHERE id = NEW.id;
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION app.handle_auth_user_verification_sync() FROM PUBLIC;

DROP TRIGGER IF EXISTS trg_auth_users_verification_sync ON auth.users;
CREATE TRIGGER trg_auth_users_verification_sync
    AFTER UPDATE OF email_confirmed_at, phone_confirmed_at, phone ON auth.users
    FOR EACH ROW
    EXECUTE FUNCTION app.handle_auth_user_verification_sync();

COMMIT;
