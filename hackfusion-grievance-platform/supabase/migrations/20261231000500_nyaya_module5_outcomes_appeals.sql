-- =============================================================================
-- LokSuno Nyaya — Module 5: Outcome Management, Appeals and Final Integration
-- Additive, backward-compatible migration. Zero destructive operations.
--
-- ROLLBACK (run manually only if reverting Module 5):
--   DROP TABLE IF EXISTS app.nyaya_admin_closures;
--   DROP TABLE IF EXISTS app.nyaya_appeal_requests;
--   DROP TABLE IF EXISTS app.nyaya_citizen_responses;
--   DROP TABLE IF EXISTS app.nyaya_official_outcomes;
-- =============================================================================

-- 1. Versioned Official Outcomes (separates REPORTED from HUMAN_VERIFIED_OFFICIAL)
CREATE TABLE IF NOT EXISTS app.nyaya_official_outcomes (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  referral_id UUID NOT NULL REFERENCES app.nyaya_referrals(id) ON DELETE RESTRICT,
  partner_code TEXT NOT NULL,
  external_reference TEXT NULL,
  issuing_authority TEXT NOT NULL,
  outcome_status TEXT NOT NULL CHECK (outcome_status IN (
    'AUTHORITY_REPORTED',
    'HUMAN_VERIFIED_OFFICIAL',
    'SUPERSEDED',
    'REJECTED_UNAUTHENTIC'
  )),
  outcome_summary TEXT NOT NULL,
  restricted_evidence_ref TEXT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  superseded_by_outcome_id UUID NULL REFERENCES app.nyaya_official_outcomes(id),
  verified_by_officer_id UUID NULL,
  verified_at TIMESTAMPTZ NULL,
  determines_guilt BOOLEAN NOT NULL DEFAULT false CHECK (determines_guilt = false),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_outcomes_case
  ON app.nyaya_official_outcomes (protected_case_id, referral_id, version DESC);

-- 2. Citizen Acknowledgements & Feedback (acknowledgement != agreement)
CREATE TABLE IF NOT EXISTS app.nyaya_citizen_responses (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  outcome_id UUID NOT NULL REFERENCES app.nyaya_official_outcomes(id) ON DELETE RESTRICT,
  citizen_user_id UUID NOT NULL,
  response_kind TEXT NOT NULL CHECK (response_kind IN (
    'ACKNOWLEDGED_RECEIPT',
    'EXPRESS_DISSATISFACTION',
    'REQUEST_CLARIFICATION',
    'SUBMIT_ADDITIONAL_INFO',
    'REQUEST_APPEAL_ASSISTANCE'
  )),
  message TEXT NOT NULL DEFAULT '',
  triggers_auto_close BOOLEAN NOT NULL DEFAULT false CHECK (triggers_auto_close = false),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Review / Appeal Assistance Requests (human verification mandatory)
CREATE TABLE IF NOT EXISTS app.nyaya_appeal_requests (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  outcome_id UUID NOT NULL REFERENCES app.nyaya_official_outcomes(id) ON DELETE RESTRICT,
  citizen_user_id UUID NOT NULL,
  appeal_reason TEXT NOT NULL,
  citations JSONB NOT NULL DEFAULT '[]'::jsonb,
  human_legal_verification_required BOOLEAN NOT NULL DEFAULT true CHECK (human_legal_verification_required = true),
  status TEXT NOT NULL DEFAULT 'OPEN_FOR_HUMAN_REVIEW' CHECK (status IN (
    'OPEN_FOR_HUMAN_REVIEW',
    'IN_REVIEW',
    'ESCALATED',
    'CLOSED_BY_OFFICER'
  )),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Authorized Human Administrative Closures (NEVER silence-based)
CREATE TABLE IF NOT EXISTS app.nyaya_admin_closures (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL UNIQUE REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  authorized_by_officer_id UUID NOT NULL,
  closure_basis TEXT NOT NULL,
  documented_outcome_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
  external_proceeding_note TEXT NOT NULL DEFAULT '',
  auto_closed BOOLEAN NOT NULL DEFAULT false CHECK (auto_closed = false),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. Strict Row-Level Security (FORCE RLS on all Module 5 tables)
ALTER TABLE app.nyaya_official_outcomes ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_official_outcomes FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_citizen_responses ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_citizen_responses FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_appeal_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_appeal_requests FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_admin_closures ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_admin_closures FORCE ROW LEVEL SECURITY;

-- Citizens may view only their own responses & appeal requests
DROP POLICY IF EXISTS nyaya_citizen_responses_owner_select ON app.nyaya_citizen_responses;
CREATE POLICY nyaya_citizen_responses_owner_select
  ON app.nyaya_citizen_responses
  FOR SELECT
  TO authenticated
  USING (citizen_user_id = auth.uid());

DROP POLICY IF EXISTS nyaya_appeals_owner_select ON app.nyaya_appeal_requests;
CREATE POLICY nyaya_appeals_owner_select
  ON app.nyaya_appeal_requests
  FOR SELECT
  TO authenticated
  USING (citizen_user_id = auth.uid());
