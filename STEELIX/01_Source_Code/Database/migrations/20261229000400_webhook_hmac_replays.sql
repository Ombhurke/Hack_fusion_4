-- Dedicated HMAC webhook replay & tamper-protection ledger (isolated from app.outbox_events).
-- Local/staging migration only: DO NOT apply to hosted production without explicit approval.

CREATE TABLE IF NOT EXISTS app.webhook_hmac_replays (
    event_id text PRIMARY KEY CHECK (char_length(event_id) BETWEEN 4 AND 160),
    body_sha256 text NOT NULL CHECK (body_sha256 ~ '^[a-f0-9]{64}$'),
    verified_timestamp bigint NOT NULL CHECK (verified_timestamp > 0),
    correlation_id uuid,
    verified_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT (now() + interval '7 days'),
    CONSTRAINT webhook_hmac_replays_expiry_check CHECK (expires_at > verified_at)
);

CREATE INDEX IF NOT EXISTS idx_webhook_hmac_replays_expires_at
    ON app.webhook_hmac_replays (expires_at);

REVOKE ALL ON TABLE app.webhook_hmac_replays FROM PUBLIC, anon, authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT SELECT, INSERT, DELETE ON TABLE app.webhook_hmac_replays TO loksuno_service_worker;
    END IF;
END
$$;

ALTER TABLE app.webhook_hmac_replays ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.webhook_hmac_replays FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS webhook_hmac_replays_worker_all ON app.webhook_hmac_replays;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        CREATE POLICY webhook_hmac_replays_worker_all
            ON app.webhook_hmac_replays
            FOR ALL
            TO loksuno_service_worker
            USING (current_setting('app.execution_context', true) = 'backend_worker')
            WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');
    END IF;
END
$$;

CREATE OR REPLACE FUNCTION app.prune_expired_webhook_replays(p_batch_limit integer DEFAULT 1000)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = app, pg_temp
AS $$
DECLARE
    v_deleted integer := 0;
    v_limit integer := GREATEST(1, LEAST(COALESCE(p_batch_limit, 1000), 10000));
BEGIN
    IF current_setting('app.execution_context', true) IS DISTINCT FROM 'backend_worker' THEN
        RAISE EXCEPTION 'prune_expired_webhook_replays requires backend_worker context';
    END IF;

    WITH doomed AS (
        SELECT event_id
        FROM app.webhook_hmac_replays
        WHERE expires_at <= now()
        ORDER BY expires_at ASC
        LIMIT v_limit
    )
    DELETE FROM app.webhook_hmac_replays r
    USING doomed d
    WHERE r.event_id = d.event_id;

    GET DIAGNOSTICS v_deleted = ROW_COUNT;
    RETURN v_deleted;
END;
$$;

REVOKE ALL ON FUNCTION app.prune_expired_webhook_replays(integer) FROM PUBLIC, anon, authenticated;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT EXECUTE ON FUNCTION app.prune_expired_webhook_replays(integer) TO loksuno_service_worker;
    END IF;
END
$$;
