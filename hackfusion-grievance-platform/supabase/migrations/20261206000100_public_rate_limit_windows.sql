-- Durable multi-worker PostgreSQL rate-limiting windows for I6 Public Grievance API.

CREATE TABLE IF NOT EXISTS app.public_rate_limit_windows (
    client_key text NOT NULL,
    endpoint_key text NOT NULL,
    window_epoch bigint NOT NULL,
    request_count integer NOT NULL DEFAULT 0,
    PRIMARY KEY (client_key, endpoint_key, window_epoch)
);

CREATE INDEX IF NOT EXISTS idx_public_rate_limit_windows_epoch
    ON app.public_rate_limit_windows (window_epoch);

ALTER TABLE app.public_rate_limit_windows ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.public_rate_limit_windows FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        EXECUTE 'REVOKE ALL ON TABLE app.public_rate_limit_windows FROM anon';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL ON TABLE app.public_rate_limit_windows FROM authenticated';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.public_rate_limit_windows TO loksuno_service_worker';
    END IF;
END
$$;
