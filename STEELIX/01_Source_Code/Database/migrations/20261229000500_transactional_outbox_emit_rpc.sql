-- Least-privilege SECURITY DEFINER RPC enabling authenticated business transactions
-- (citizen submission, officer assign/reassign/transition/delegate, etc.) to emit minimal,
-- PII-free domain events atomically into app.outbox_events without granting direct table writes.
-- Local/staging migration only: DO NOT apply to hosted production without explicit approval.

CREATE OR REPLACE FUNCTION app.emit_outbox_event_secure(
    p_aggregate_type text,
    p_aggregate_id uuid,
    p_event_type text,
    p_correlation_id uuid,
    p_actor_kind text,
    p_actor_id text,
    p_safe_payload jsonb,
    p_idempotency_key text
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = app, pg_temp
AS $$
DECLARE
    v_id uuid;
    v_forbidden_keys text[] := ARRAY[
        'email', 'recipient_email', 'phone', 'phone_e164', 'whatsapp_e164',
        'raw_complaint_text', 'reporter_display_name', 'reporter_contact_hint',
        'password', 'token', 'secret', 'api_key', 'signature', 'raw_body'
    ];
    v_allowed_events text[] := ARRAY[
        'grievance.submitted', 'grievance.assigned', 'grievance.reassigned',
        'grievance.status_changed', 'grievance.resolved', 'grievance.disputed',
        'staff.assignment_changed', 'field.delegation_created', 'field.visit_scheduled',
        'contractor.assigned', 'contractor.acknowledged', 'contractor.decided',
        'work_order.status_changed', 'sla.warning', 'sla.escalated'
    ];
    v_key text;
BEGIN
    IF p_event_type IS NULL OR NOT (p_event_type = ANY (v_allowed_events)) THEN
        RAISE EXCEPTION 'Disallowed outbox event_type: %', COALESCE(p_event_type, 'NULL');
    END IF;
    IF p_actor_kind NOT IN ('citizen', 'officer', 'supervisor', 'agent', 'system') THEN
        RAISE EXCEPTION 'Invalid outbox actor_kind: %', COALESCE(p_actor_kind, 'NULL');
    END IF;
    IF p_idempotency_key IS NULL OR char_length(btrim(p_idempotency_key)) < 4 THEN
        RAISE EXCEPTION 'Invalid outbox idempotency_key';
    END IF;
    IF p_safe_payload IS NOT NULL AND jsonb_typeof(p_safe_payload) = 'object' THEN
        FOR v_key IN SELECT jsonb_object_keys(p_safe_payload) LOOP
            IF lower(v_key) = ANY (v_forbidden_keys) THEN
                RAISE EXCEPTION 'Forbidden sensitive key in outbox safe_payload: %', v_key;
            END IF;
        END LOOP;
    END IF;

    INSERT INTO app.outbox_events (
        aggregate_type, aggregate_id, event_type, schema_version,
        correlation_id, actor_kind, actor_id, safe_payload,
        idempotency_key, delivery_status
    )
    VALUES (
        left(COALESCE(p_aggregate_type, 'grievance'), 64),
        p_aggregate_id,
        left(p_event_type, 128),
        1,
        COALESCE(p_correlation_id, gen_random_uuid()),
        p_actor_kind,
        left(COALESCE(p_actor_id, 'system'), 128),
        COALESCE(p_safe_payload, '{}'::jsonb),
        left(btrim(p_idempotency_key), 160),
        'PENDING'
    )
    ON CONFLICT (idempotency_key) DO NOTHING
    RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

REVOKE ALL ON FUNCTION app.emit_outbox_event_secure(text, uuid, text, uuid, text, text, jsonb, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION app.emit_outbox_event_secure(text, uuid, text, uuid, text, text, jsonb, text) TO authenticated;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'loksuno_service_worker') THEN
        GRANT EXECUTE ON FUNCTION app.emit_outbox_event_secure(text, uuid, text, uuid, text, text, jsonb, text) TO loksuno_service_worker;
    END IF;
END
$$;
