-- =============================================================================
-- LokSuno Nyaya — Module 4: Confidential Referral, Tracking and Escalation
-- Additive, backward-compatible migration. Zero destructive operations.
--
-- ROLLBACK (run manually only if reverting Module 4):
--   DROP TABLE IF EXISTS app.nyaya_referral_deadlines;
--   DROP TABLE IF EXISTS app.nyaya_referral_callbacks_seen;
--   DROP TABLE IF EXISTS app.nyaya_referral_outbox;
--   DROP TABLE IF EXISTS app.nyaya_referral_status_history;
--   DROP TABLE IF EXISTS app.nyaya_referrals;
-- =============================================================================

-- 1. Immutable Confidential Referral Records (separate lifecycle per partner)
CREATE TABLE IF NOT EXISTS app.nyaya_referrals (
  id UUID PRIMARY KEY,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  recommendation_id UUID NOT NULL REFERENCES app.nyaya_recommendations(id) ON DELETE RESTRICT,
  partner_id UUID NULL REFERENCES app.nyaya_referral_partners(id) ON DELETE RESTRICT,
  partner_code TEXT NOT NULL,
  partner_class TEXT NOT NULL CHECK (partner_class IN ('STATUTORY_AUTHORITY', 'SUPPORT_PARTNER')),
  approved_channel TEXT NOT NULL,
  approval_digest TEXT NOT NULL,
  assignment_id UUID NOT NULL,
  case_version INTEGER NOT NULL DEFAULT 1,
  referral_state TEXT NOT NULL CHECK (referral_state IN (
    'DRAFT_AWAITING_AUTH',
    'APPROVED_QUEUED',
    'SIMULATED_DISPATCHED',
    'SENT',
    'DELIVERED',
    'ACKNOWLEDGED',
    'EXTERNAL_REF_RECORDED',
    'AWAITING_AUTHORITY_RESPONSE',
    'FAILED',
    'UNCERTAIN',
    'ESCALATION_REQUIRED',
    'OFFICIAL_OUTCOME_RECEIVED'
  )),
  external_reference TEXT NULL,
  is_simulated BOOLEAN NOT NULL DEFAULT true,
  permitted_disclosure_scope JSONB NOT NULL DEFAULT '[]'::jsonb,
  redacted_citizen_status TEXT NOT NULL DEFAULT 'Queued for confidential handling',
  idempotency_key TEXT NOT NULL UNIQUE,
  created_by_officer_id UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_nyaya_referrals_case
  ON app.nyaya_referrals (protected_case_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_nyaya_referrals_state
  ON app.nyaya_referrals (referral_state, updated_at ASC);

-- 2. Append-Only Confidential Referral Status History
CREATE TABLE IF NOT EXISTS app.nyaya_referral_status_history (
  id UUID PRIMARY KEY,
  referral_id UUID NOT NULL REFERENCES app.nyaya_referrals(id) ON DELETE RESTRICT,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  from_state TEXT NULL,
  to_state TEXT NOT NULL,
  actor_kind TEXT NOT NULL CHECK (actor_kind IN ('authorized_officer', 'system', 'verified_partner_callback')),
  reason_code TEXT NOT NULL,
  redacted_note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Transactional Outbox for Confidential Referral Dispatch
CREATE TABLE IF NOT EXISTS app.nyaya_referral_outbox (
  id UUID PRIMARY KEY,
  referral_id UUID NOT NULL REFERENCES app.nyaya_referrals(id) ON DELETE RESTRICT,
  partner_code TEXT NOT NULL,
  channel TEXT NOT NULL,
  dispatch_mode TEXT NOT NULL CHECK (dispatch_mode IN ('SIMULATED_DEMO', 'LIVE_DISABLED')),
  outbox_status TEXT NOT NULL CHECK (outbox_status IN ('QUEUED', 'SIMULATED', 'RETRYING', 'FAILED', 'UNCERTAIN')),
  attempt_count INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 3,
  idempotency_key TEXT NOT NULL UNIQUE,
  last_error_code TEXT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Replay-Protection Registry for Partner Callbacks / Replies
CREATE TABLE IF NOT EXISTS app.nyaya_referral_callbacks_seen (
  event_id TEXT PRIMARY KEY,
  referral_id UUID NOT NULL REFERENCES app.nyaya_referrals(id) ON DELETE RESTRICT,
  external_reference TEXT NULL,
  verified_signature BOOLEAN NOT NULL,
  received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 5. Durable Configurable Deadlines, Reminders & Escalations
CREATE TABLE IF NOT EXISTS app.nyaya_referral_deadlines (
  id UUID PRIMARY KEY,
  referral_id UUID NOT NULL REFERENCES app.nyaya_referrals(id) ON DELETE RESTRICT,
  protected_case_id UUID NOT NULL REFERENCES app.nyaya_protected_cases(id) ON DELETE RESTRICT,
  deadline_kind TEXT NOT NULL CHECK (deadline_kind IN (
    'PENDING_ACKNOWLEDGMENT',
    'MISSING_UPDATE',
    'STATUTORY_DEADLINE_REVIEW',
    'URGENT_SAFETY_FOLLOWUP'
  )),
  due_at TIMESTAMPTZ NOT NULL,
  alert_status TEXT NOT NULL DEFAULT 'ARMED' CHECK (alert_status IN ('ARMED', 'FIRED', 'ESCALATED', 'CANCELLED')),
  dedupe_key TEXT NOT NULL UNIQUE,
  escalated_to_independent_review BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Strict Row-Level Security (FORCE RLS on all Module 4 tables)
ALTER TABLE app.nyaya_referrals ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_referrals FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_referral_status_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_referral_status_history FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_referral_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_referral_outbox FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_referral_callbacks_seen ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_referral_callbacks_seen FORCE ROW LEVEL SECURITY;

ALTER TABLE app.nyaya_referral_deadlines ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.nyaya_referral_deadlines FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS nyaya_referrals_assigned_select ON app.nyaya_referrals;
CREATE POLICY nyaya_referrals_assigned_select
  ON app.nyaya_referrals
  FOR SELECT
  TO authenticated
  USING (
    EXISTS (
      SELECT 1 FROM app.nyaya_case_assignments a
      WHERE a.protected_case_id = nyaya_referrals.protected_case_id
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
