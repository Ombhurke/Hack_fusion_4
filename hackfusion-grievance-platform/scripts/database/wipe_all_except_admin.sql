-- PERMANENTLY deletes all LokSuno data except the single platform admin account.
-- There is no undo: take a backup first, and stop the backend and worker.
-- Run by hand in the Supabase SQL Editor (role: postgres). NOT a migration.
-- Runs as one block: if any check fails, nothing is deleted.
-- Does not touch table structure, migration history, or uploaded files (Storage).

DO $wipe$
DECLARE
    v_admin uuid;
    v_tables text;
    v_left bigint;
    t record;
BEGIN
    SET LOCAL lock_timeout = '10s';
    SET LOCAL statement_timeout = '120s';

    -- STRICT aborts unless exactly one active admin with a real login exists.
    SELECT a.user_id INTO STRICT v_admin
    FROM app.platform_admins a
    JOIN app.user_profiles p ON p.id = a.user_id
    JOIN auth.users u ON u.id = a.user_id
    WHERE a.is_active;

    CREATE TEMP TABLE keep_profile ON COMMIT DROP AS
        SELECT * FROM app.user_profiles WHERE id = v_admin;
    CREATE TEMP TABLE keep_admin ON COMMIT DROP AS
        SELECT * FROM app.platform_admins WHERE user_id = v_admin;

    -- These point at rows that are about to be deleted.
    UPDATE keep_profile SET home_jurisdiction_id = NULL, home_district_jurisdiction_id = NULL;
    UPDATE keep_admin SET granted_by = NULL WHERE granted_by <> v_admin;

    -- Naming every table avoids CASCADE, which could reach tables not listed here.
    SELECT string_agg(format('%I.%I', schemaname, tablename), ', ') INTO v_tables
    FROM pg_tables WHERE schemaname IN ('app', 'source_raw');
    EXECUTE 'TRUNCATE TABLE ' || v_tables || ' RESTART IDENTITY';

    INSERT INTO app.user_profiles SELECT * FROM keep_profile;
    INSERT INTO app.platform_admins SELECT * FROM keep_admin;

    -- Also removes those users' sessions and identities.
    DELETE FROM auth.users WHERE id <> v_admin;

    FOR t IN SELECT schemaname, tablename FROM pg_tables
             WHERE schemaname IN ('app', 'source_raw')
    LOOP
        EXECUTE format('SELECT count(*) FROM %I.%I', t.schemaname, t.tablename) INTO v_left;
        IF v_left <> (CASE WHEN t.schemaname = 'app'
                            AND t.tablename IN ('user_profiles', 'platform_admins')
                           THEN 1 ELSE 0 END) THEN
            RAISE EXCEPTION 'Wipe cancelled: %.% has % rows', t.schemaname, t.tablename, v_left;
        END IF;
    END LOOP;
    IF (SELECT count(*) FROM auth.users) <> 1
       OR NOT EXISTS (SELECT 1 FROM app.platform_admins WHERE user_id = v_admin AND is_active) THEN
        RAISE EXCEPTION 'Wipe cancelled: the admin account was not preserved';
    END IF;
END
$wipe$;

SELECT (SELECT count(*) FROM auth.users) AS logins_left,
       (SELECT count(*) FROM app.platform_admins WHERE is_active) AS admins_left,
       (SELECT count(*) FROM app.grievances) AS complaints_left;
