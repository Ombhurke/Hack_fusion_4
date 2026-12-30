-- Local migration proposal (DO NOT apply to hosted Supabase without approval).
-- Adds a narrow SECURITY DEFINER RPC for restricted worker/system AI_SYSTEM audit events
-- without relaxing RLS or impersonating any authenticated human user.

CREATE OR REPLACE FUNCTION app.append_system_audit_event(
    p_grievance_id uuid,
    p_actor_kind text,
    p_action text,
    p_target_table text,
    p_target_id text,
    p_policy_version text DEFAULT NULL,
    p_outcome text DEFAULT 'SUCCEEDED',
    p_safe_metadata jsonb DEFAULT '{}'::jsonb
)
RETURNS TABLE (event_id uuid, was_inserted boolean)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_idem_key text;
    v_existing_id uuid;
    v_new_id uuid;
BEGIN
    IF p_actor_kind NOT IN ('agent', 'system') THEN
        RAISE EXCEPTION 'System audit RPC permits only agent/system actor_kind (got %).', p_actor_kind
            USING ERRCODE = '22023';
    END IF;

    IF p_outcome NOT IN ('SUCCEEDED', 'DENIED', 'FAILED') THEN
        RAISE EXCEPTION 'Invalid audit outcome: %', p_outcome
            USING ERRCODE = '22023';
    END IF;

    -- Deduplicate retries/replays by stable idempotency_key inside safe_metadata.
    v_idem_key := NULLIF(trim(COALESCE(p_safe_metadata->>'idempotency_key', '')), '');
    IF v_idem_key IS NOT NULL THEN
        SELECT ae.id INTO v_existing_id
        FROM app.audit_events ae
        WHERE ae.grievance_id IS NOT DISTINCT FROM p_grievance_id
          AND ae.action = p_action
          AND ae.safe_metadata->>'idempotency_key' = v_idem_key
        ORDER BY ae.occurred_at DESC
        LIMIT 1;

        IF v_existing_id IS NOT NULL THEN
            RETURN QUERY SELECT v_existing_id, false;
            RETURN;
        END IF;
    END IF;

    -- Never impersonate a human user: actor_user_id is strictly NULL for AI_SYSTEM/worker events.
    INSERT INTO app.audit_events (
        grievance_id,
        actor_user_id,
        actor_kind,
        action,
        target_table,
        target_id,
        policy_version,
        outcome,
        safe_metadata
    )
    VALUES (
        p_grievance_id,
        NULL,
        p_actor_kind,
        p_action,
        p_target_table,
        p_target_id,
        p_policy_version,
        p_outcome,
        COALESCE(p_safe_metadata, '{}'::jsonb)
    )
    RETURNING id INTO v_new_id;

    RETURN QUERY SELECT v_new_id, true;
END;
$$;

REVOKE ALL ON FUNCTION app.append_system_audit_event(
    uuid, text, text, text, text, text, text, jsonb
) FROM PUBLIC, anon, authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT EXECUTE ON FUNCTION app.append_system_audit_event(
            uuid, text, text, text, text, text, text, jsonb
        ) TO loksuno_service_worker;
    END IF;
END;
$$;
