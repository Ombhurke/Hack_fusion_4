-- =============================================================================
-- LokSuno Nyaya — Module 3: AI Legal and Referral Assistant
-- Additive, backward-compatible migration. Zero destructive operations.
--
-- ROLLBACK (run manually only if reverting Module 3):
--   DROP TABLE IF EXISTS app.nyaya_agent_execution_events;
--   DROP TABLE IF EXISTS app.nyaya_recommendation_decisions;
--   DROP TABLE IF EXISTS app.nyaya_recommendations;
--   DROP TABLE IF EXISTS app.nyaya_legal_sources;
-- =============================================================================

-- 1. Source-Grounded Legal Knowledge Base Metadata
CREATE TABLE IF NOT EXISTS app.nyaya_legal_sources (
  id UUID PRIMARY KEY,
  source_code TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  authority_body TEXT NOT NULL,
  jurisdiction TEXT NOT NULL,
  concern_labels JSONB NOT NULL DEFAULT '[]'::jsonb,
  provision_status TEXT NOT NULL CHECK (provision_status IN (
    'ACTIVE',
    'AMENDED',
    'REPEALED',
    'SUPERSEDED'
  )),
  effective_date DATE NULL,
  retrieved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  official_url TEXT NULL,
  summary TEXT NOT NULL,
  version TEXT NOT NULL DEFAULT '1.0',
  superseded_by_code TEXT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Structured AI Referral Recommendations (awaiting officer approval)
CREATE TABLE IF NOT EXISTS app.nyaya_recommendations (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  tracking_ref TEXT NOT NULL,
  concern_labels JSONB NOT NULL DEFAULT '[]'::jsonb,
  recommended_partners JSONB NOT NULL DEFAULT '[]'::jsonb,
  legal_frameworks JSONB NOT NULL DEFAULT '[]'::jsonb,
  citations JSONB NOT NULL DEFAULT '[]'::jsonb,
  missing_information JSONB NOT NULL DEFAULT '[]'::jsonb,
  safety_indicators JSONB NOT NULL DEFAULT '{}'::jsonb,
  consent_requirements JSONB NOT NULL DEFAULT '[]'::jsonb,
  draft_referral_text TEXT NOT NULL,
  justification TEXT NOT NULL,
  requires_qualified_human_review BOOLEAN NOT NULL DEFAULT true,
  approval_status TEXT NOT NULL DEFAULT 'PENDING_OFFICER_APPROVAL' CHECK (approval_status IN (
    'PENDING_OFFICER_APPROVAL',
    'APPROVED',
    'MODIFIED',
    'REJECTED'
  )),
  external_dispatch_allowed BOOLEAN NOT NULL DEFAULT false CHECK (external_dispatch_allowed = false),
  determines_guilt BOOLEAN NOT NULL DEFAULT false CHECK (determines_guilt = false),
  assistant_source TEXT NOT NULL,
  idempotency_key TEXT UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_recs_case
  ON app.nyaya_recommendations (protected_case_id, created_at DESC);

-- 3. Auditable Officer Approval / Modification / Rejection Decisions
CREATE TABLE IF NOT EXISTS app.nyaya_recommendation_decisions (
  id UUID PRIMARY KEY,
  recommendation_id UUID NOT NULL REFERENCES app.nyaya_recommendations(id) ON DELETE RESTRICT,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  officer_user_id UUID NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('APPROVE', 'MODIFY', 'REJECT')),
  selected_partner_codes JSONB NOT NULL DEFAULT '[]'::jsonb,
  modified_draft_text TEXT NULL,
  decision_note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Privacy-Safe Agent Execution Events (ZERO raw complaint text or PII)
CREATE TABLE IF NOT EXISTS app.nyaya_agent_execution_events (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  recommendation_id UUID NULL REFERENCES app.nyaya_recommendations(id) ON DELETE SET NULL,
  step_name TEXT NOT NULL,
  step_status TEXT NOT NULL CHECK (step_status IN ('STARTED', 'SUCCEEDED', 'WARNING', 'FAILED')),
  summary TEXT NOT NULL,
  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. Strict Row-Level Security (FORCE RLS on all Module 3 tables)
ALTER TABLE app.nyaya_legal_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_legal_sources FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_recommendations ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_recommendations FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_recommendation_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_recommendation_decisions FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_agent_execution_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_agent_execution_events FORCE ROW LEVEL SECURITY;

-- Legal knowledge base metadata is readable by authenticated users
DROP POLICY IF EXISTS nyaya_legal_sources_read ON app.nyaya_legal_sources;
CREATE POLICY nyaya_legal_sources_read
  ON app.nyaya_legal_sources
  FOR SELECT
  TO authenticated
  USING (true);

-- Recommendations, decisions, and events strictly restricted to assigned active officer
DROP POLICY IF EXISTS nyaya_recs_assigned_select ON app.nyaya_recommendations;
CREATE POLICY nyaya_recs_assigned_select
  ON app.nyaya_recommendations
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM app.nyaya_case_assignments a
      WHERE a.protected_case_id = nyaya_recommendations.protected_case_id
        AND a.officer_user_id = auth.uid()
        AND a.assignment_status = 'ACTIVE'
    )
    AND EXISTS (
      SELECT 1 FROM app.nyaya_officer_profiles op
      WHERE op.officer_user_id = auth.uid()
        AND op.is_active = true
        AND op.can_handle_sensitive_cases = true
    )
  );
