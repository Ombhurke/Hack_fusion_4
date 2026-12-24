-- Additive Migration: Durable sanitized execution trace shares + idempotent Civic Grievance Coordinator template seed.
-- Depends on:
--   20261127000700_app_ai_workflow_audit_notifications.sql (app.workflow_runs, app.execution_events)
--   20261202000100_department_ai_config.sql (app.agent_templates, app.agent_template_versions)

-- 1. Durable sanitized execution trace shares (replaces process-local _PUBLISHED_TRACE_SHARES dict).
CREATE TABLE IF NOT EXISTS app.execution_trace_shares (
    share_token text PRIMARY KEY CHECK (length(share_token) >= 16 AND length(share_token) <= 128),
    run_id uuid NULL,
    work_item_id uuid NULL,
    grievance_id uuid NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    title text NOT NULL CHECK (length(TRIM(BOTH FROM title)) >= 3 AND length(title) <= 120),
    department_code text NULL,
    department_name text NULL,
    status text NULL,
    events_json jsonb NOT NULL DEFAULT '[]'::jsonb,
    omitted_restricted_count integer NOT NULL DEFAULT 0 CHECK (omitted_restricted_count >= 0),
    is_synthetic boolean NOT NULL DEFAULT false,
    published_by uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    published_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz NULL,
    revoked_by uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    CHECK (expires_at > published_at)
);

CREATE INDEX IF NOT EXISTS idx_execution_trace_shares_active
    ON app.execution_trace_shares (published_at DESC)
    WHERE revoked_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_execution_trace_shares_grievance
    ON app.execution_trace_shares (grievance_id)
    WHERE grievance_id IS NOT NULL;

ALTER TABLE app.execution_trace_shares ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE app.execution_trace_shares FROM PUBLIC, anon;
GRANT SELECT, INSERT, UPDATE ON TABLE app.execution_trace_shares TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE app.execution_trace_shares TO loksuno_service_worker;

DROP POLICY IF EXISTS execution_trace_shares_admin_all ON app.execution_trace_shares;
CREATE POLICY execution_trace_shares_admin_all
    ON app.execution_trace_shares
    FOR ALL
    TO authenticated
    USING (app.is_platform_admin(app.current_actor_id()))
    WITH CHECK (app.is_platform_admin(app.current_actor_id()));

-- Strict public read RPC: returns non-revoked, non-expired, non-sensitive, non-identity-hiding trace rows only.
CREATE OR REPLACE FUNCTION app.get_public_execution_trace(p_share_token text)
RETURNS TABLE (
    share_token text,
    title text,
    department_code text,
    department_name text,
    status text,
    events_json jsonb,
    omitted_restricted_count integer,
    is_synthetic boolean,
    published_at timestamptz,
    expires_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $fn$
DECLARE
    v_row app.execution_trace_shares%ROWTYPE;
    v_sensitive boolean;
    v_identity_hiding boolean;
BEGIN
    SELECT * INTO v_row
    FROM app.execution_trace_shares s
    WHERE s.share_token = p_share_token;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    IF v_row.revoked_at IS NOT NULL OR v_row.expires_at <= now() THEN
        RETURN;
    END IF;

    -- Fail closed: re-verify live grievance sensitivity & identity hiding on every public fetch.
    IF v_row.grievance_id IS NOT NULL THEN
        SELECT g.is_sensitive, g.identity_hiding
        INTO v_sensitive, v_identity_hiding
        FROM app.grievances g
        WHERE g.id = v_row.grievance_id;

        IF NOT FOUND OR v_sensitive IS DISTINCT FROM false OR v_identity_hiding IS DISTINCT FROM false THEN
            RETURN;
        END IF;
    END IF;

    RETURN QUERY SELECT
        v_row.share_token,
        v_row.title,
        v_row.department_code,
        v_row.department_name,
        v_row.status,
        v_row.events_json,
        v_row.omitted_restricted_count,
        v_row.is_synthetic,
        v_row.published_at,
        v_row.expires_at;
END;
$fn$;

REVOKE ALL ON FUNCTION app.get_public_execution_trace(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.get_public_execution_trace(text) TO anon, authenticated, loksuno_service_worker;

-- 2. Idempotent seed of Civic Grievance Coordinator template (v1).
--    Never overwrites existing customized templates or versions.
DO $$
DECLARE
    v_template_id uuid;
    v_purpose text := 'Investigate assigned civic grievances within department scope using authoritative SOPs, case evidence, historical patterns, and SLA policy, then brief officers and stage approval-gated proposals.';
    v_instructions text := E'You are a scoped departmental Civic Grievance Coordinator assisting authorized municipal officers.\n'
        || E'- Adapt tool selection dynamically to the grievance facts and evidence returned; never fabricate SOPs, asset ownership, timelines, or field outcomes.\n'
        || E'- Ground every finding and recommendation in returned records, policy citations, and authorized case references.\n'
        || E'- Distinguish clearly between investigation findings, proposed actions awaiting human approval, and real-world resolution.\n'
        || E'- Request essential missing citizen details only when they genuinely block accurate assessment or routing.\n'
        || E'- Never auto-close, auto-reject, send external communications, or bypass human review for sensitive, identity-hiding, or safety-critical cases.\n'
        || E'- Flag immediate public safety hazards clearly for urgent human supervisor review.';
    v_capabilities text[] := ARRAY[
        'grievance_triage',
        'policy_lookup',
        'knowledge_retrieval',
        'evidence_review',
        'sla_monitoring',
        'escalation_routing',
        'communication_drafting'
    ];
    v_tool_grants jsonb := '[
        {"tool_name":"case.get","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"case.search","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"copilot_retrieve_sop","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"copilot_summarise_case","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"knowledge.retrieve","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"history.search","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"analyse_evidence","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"recommend_triage","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"detect_related_incidents","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"evaluate_sla_followup","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"supervisor.delegate","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"assignment.propose","permission_mode":"require_approval","scope_patterns":[],"constraints":{}},
        {"tool_name":"status.propose","permission_mode":"require_approval","scope_patterns":[],"constraints":{}},
        {"tool_name":"copilot_draft_reply","permission_mode":"require_approval","scope_patterns":[],"constraints":{}},
        {"tool_name":"incident.propose_link","permission_mode":"allow","scope_patterns":[],"constraints":{}},
        {"tool_name":"verify_resolution","permission_mode":"require_approval","scope_patterns":[],"constraints":{}}
    ]'::jsonb;
    v_limits jsonb := '{
        "max_steps_per_run": 8,
        "max_tool_calls_per_run": 12,
        "max_daily_runs": 200,
        "max_tokens_per_run": 8192,
        "timeout_seconds": 45
    }'::jsonb;
    v_escalation jsonb := '{
        "approval_mode": "strict_human_approval",
        "require_human_approval_for": [
            "status.propose",
            "assignment.propose",
            "copilot_draft_reply",
            "incident.propose_link",
            "verify_resolution"
        ],
        "escalation_role": "supervisor",
        "sla_breach_escalate_minutes": 120,
        "allow_auto_close_sensitive": false,
        "allow_auto_reject": false,
        "bypass_human_review_on_sensitive": false
    }'::jsonb;
    v_sha text;
BEGIN
    INSERT INTO app.agent_templates (
        template_key,
        display_name,
        description,
        category_scope,
        is_active
    )
    VALUES (
        'civic_grievance_coordinator',
        'Civic Grievance Coordinator',
        'Standard safe departmental coordinator for scoped investigation, SOP/RAG retrieval, related-incident checks, SLA assessment, officer briefing, and approval-gated proposals. No external mail writes, auto-closure, or blanket access.',
        ARRAY['C001','C002','C003','C004','C005','C006','C007','C008','C009','C010'],
        true
    )
    ON CONFLICT (template_key) DO NOTHING
    RETURNING id INTO v_template_id;

    IF v_template_id IS NOT NULL THEN
        v_sha := encode(
            sha256(convert_to(
                v_purpose || '|' || v_instructions || '|google_gemini|gemini-3.5-flash-lite|'
                || v_tool_grants::text || '|' || v_limits::text || '|' || v_escalation::text,
                'UTF8'
            )),
            'hex'
        );

        INSERT INTO app.agent_template_versions (
            template_id,
            version_number,
            default_purpose,
            default_instructions,
            default_provider,
            default_model,
            default_capabilities,
            default_tool_grants,
            default_operational_limits,
            default_escalation_policy,
            content_sha256
        )
        VALUES (
            v_template_id,
            1,
            v_purpose,
            v_instructions,
            'google_gemini',
            'gemini-3.5-flash-lite',
            v_capabilities,
            v_tool_grants,
            v_limits,
            v_escalation,
            v_sha
        )
        ON CONFLICT (template_id, version_number) DO NOTHING;
    END IF;
END
$$;
