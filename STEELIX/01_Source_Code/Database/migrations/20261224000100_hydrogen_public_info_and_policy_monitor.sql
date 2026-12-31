-- LokSuno Hydrogen Additive Migration: Public Policy Monitoring & Human-Approved Knowledge Workflow
-- NOTE: Prepare locally only. Do NOT apply to hosted Supabase without explicit authorization.

CREATE TABLE IF NOT EXISTS app.public_policy_sources (
    source_id text PRIMARY KEY,
    name text NOT NULL,
    jurisdiction text NOT NULL,
    authority_tier integer NOT NULL CHECK (authority_tier BETWEEN 1 AND 5),
    source_kind text NOT NULL CHECK (
        source_kind IN ('state_gr', 'municipal_notice', 'district_circular', 'department_faq')
    ),
    url text NOT NULL,
    department_code text NULL,
    enabled boolean NOT NULL DEFAULT true,
    poll_interval_minutes integer NOT NULL DEFAULT 60 CHECK (poll_interval_minutes >= 5),
    last_etag text NULL,
    last_modified text NULL,
    last_content_hash text NULL,
    last_normalized_hash text NULL,
    last_checked_at timestamptz NULL,
    health_status text NOT NULL DEFAULT 'healthy' CHECK (
        health_status IN ('healthy', 'source_unreachable', 'low_confidence_ocr', 'unconfigured')
    ),
    failure_streak integer NOT NULL DEFAULT 0 CHECK (failure_streak >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.public_policy_review_items (
    review_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id text NOT NULL REFERENCES app.public_policy_sources(source_id) ON DELETE CASCADE,
    source_name text NOT NULL,
    jurisdiction text NOT NULL,
    title text NOT NULL,
    source_url text NOT NULL,
    replacement_pdf_url text NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (
        status IN ('draft', 'pending', 'approved', 'rejected', 'superseded')
    ),
    publish_state text NOT NULL DEFAULT 'unpublished' CHECK (
        publish_state IN ('unpublished', 'scheduled', 'published', 'rolled_back')
    ),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    content_hash text NOT NULL,
    normalized_hash text NOT NULL,
    diff_summary text NOT NULL,
    added_lines jsonb NOT NULL DEFAULT '[]'::jsonb,
    removed_lines jsonb NOT NULL DEFAULT '[]'::jsonb,
    low_confidence_ocr boolean NOT NULL DEFAULT false,
    ocr_confidence_note text NULL,
    affected_department_codes jsonb NOT NULL DEFAULT '[]'::jsonb,
    affected_active_grievance_count integer NOT NULL DEFAULT 0 CHECK (affected_active_grievance_count >= 0),
    impact_summary text NOT NULL DEFAULT '',
    proposed_knowledge_markdown text NOT NULL DEFAULT '',
    published_knowledge_version integer NULL,
    effective_at timestamptz NULL,
    detected_at timestamptz NOT NULL DEFAULT now(),
    decided_at timestamptz NULL,
    decided_by_user_id text NULL,
    decision_note text NULL,
    notifications_queued_for_version integer NULL,
    CONSTRAINT uq_public_policy_review_source_norm_hash UNIQUE (source_id, normalized_hash)
);

CREATE INDEX IF NOT EXISTS idx_public_policy_review_status
    ON app.public_policy_review_items (status, publish_state, detected_at DESC);

CREATE TABLE IF NOT EXISTS app.public_policy_knowledge_versions (
    knowledge_version integer PRIMARY KEY,
    review_id uuid NOT NULL REFERENCES app.public_policy_review_items(review_id) ON DELETE RESTRICT,
    source_id text NOT NULL REFERENCES app.public_policy_sources(source_id) ON DELETE RESTRICT,
    title text NOT NULL,
    jurisdiction text NOT NULL,
    department_codes jsonb NOT NULL DEFAULT '[]'::jsonb,
    content_markdown text NOT NULL,
    source_url text NOT NULL,
    published_at timestamptz NOT NULL DEFAULT now(),
    effective_at timestamptz NOT NULL,
    published_by_user_id text NOT NULL,
    superseded_by_version integer NULL,
    active boolean NOT NULL DEFAULT true
);

CREATE INDEX IF NOT EXISTS idx_public_policy_knowledge_active
    ON app.public_policy_knowledge_versions (active, effective_at DESC);

CREATE TABLE IF NOT EXISTS app.public_policy_subscribers (
    subscriber_id text PRIMARY KEY,
    opt_in boolean NOT NULL DEFAULT false,
    jurisdiction text NOT NULL DEFAULT 'Nanded, Maharashtra',
    topics jsonb NOT NULL DEFAULT '[]'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.public_policy_notifications (
    notification_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    review_id uuid NOT NULL REFERENCES app.public_policy_review_items(review_id) ON DELETE CASCADE,
    knowledge_version integer NOT NULL,
    recipient_kind text NOT NULL CHECK (recipient_kind IN ('authorized_officer', 'opt_in_subscriber')),
    recipient_id text NOT NULL,
    channel text NOT NULL DEFAULT 'in_app' CHECK (channel IN ('in_app', 'email_digest')),
    title text NOT NULL,
    summary text NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'suppressed_by_flag')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_public_policy_notif_version_recipient UNIQUE (
        review_id,
        knowledge_version,
        recipient_kind,
        recipient_id
    )
);

ALTER TABLE app.public_policy_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.public_policy_review_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.public_policy_knowledge_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.public_policy_subscribers ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.public_policy_notifications ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS public_policy_sources_staff_select ON app.public_policy_sources;
CREATE POLICY public_policy_sources_staff_select ON app.public_policy_sources
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id() AND sa.is_active = true
        )
    );

DROP POLICY IF EXISTS public_policy_review_admin_all ON app.public_policy_review_items;
CREATE POLICY public_policy_review_admin_all ON app.public_policy_review_items
    FOR ALL TO authenticated
    USING (app.is_platform_admin(app.current_actor_id()))
    WITH CHECK (app.is_platform_admin(app.current_actor_id()));

DROP POLICY IF EXISTS public_policy_knowledge_public_read ON app.public_policy_knowledge_versions;
CREATE POLICY public_policy_knowledge_public_read ON app.public_policy_knowledge_versions
    FOR SELECT TO authenticated
    USING (active = true OR app.is_platform_admin(app.current_actor_id()));

DROP POLICY IF EXISTS public_policy_subscribers_self ON app.public_policy_subscribers;
CREATE POLICY public_policy_subscribers_self ON app.public_policy_subscribers
    FOR ALL TO authenticated
    USING (
        subscriber_id = app.current_actor_id()::text
        OR app.is_platform_admin(app.current_actor_id())
    )
    WITH CHECK (
        subscriber_id = app.current_actor_id()::text
        OR app.is_platform_admin(app.current_actor_id())
    );

DROP POLICY IF EXISTS public_policy_notifications_recipient ON app.public_policy_notifications;
CREATE POLICY public_policy_notifications_recipient ON app.public_policy_notifications
    FOR SELECT TO authenticated
    USING (
        recipient_id = app.current_actor_id()::text
        OR app.is_platform_admin(app.current_actor_id())
    );
