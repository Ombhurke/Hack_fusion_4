-- DRAFT SQL (B07 — Independent Review Desk Queue & Receipts)
-- For Developer A review, numbering, and publication under supabase/migrations/.

CREATE TABLE IF NOT EXISTS app.v4_independent_review_entries (
    packet_id TEXT PRIMARY KEY,
    packet_version INTEGER NOT NULL CHECK (packet_version >= 1),
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    epoch INTEGER NOT NULL CHECK (epoch >= 1),
    packet_digest TEXT NOT NULL,
    prior_owner_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    eligible_reviewer_ids TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    prior_failed_repairs INTEGER NOT NULL DEFAULT 0 CHECK (prior_failed_repairs >= 0),
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'HOLD_NO_REVIEWER', 'DECIDED', 'FORMAL_ADJUDICATION', 'STALE')),
    due_supervisor_action BOOLEAN NOT NULL DEFAULT false,
    formal_adjudication_required BOOLEAN NOT NULL DEFAULT false,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app.v4_independent_review_receipts (
    receipt_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    packet_id TEXT NOT NULL REFERENCES app.v4_independent_review_entries(packet_id) ON DELETE RESTRICT,
    packet_version INTEGER NOT NULL CHECK (packet_version >= 1),
    reviewer_id UUID NOT NULL,
    reviewer_role TEXT NOT NULL CHECK (reviewer_role IN ('supervisor', 'independent_reviewer', 'platform_admin')),
    decision TEXT NOT NULL CHECK (decision IN ('accept', 'request_correction', 'require_site_inspection', 'escalate')),
    matching_digest TEXT NOT NULL,
    rationale TEXT NOT NULL,
    blocker_codes TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    decided_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    CHECK (expires_at > decided_at)
);

ALTER TABLE app.v4_independent_review_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_independent_review_entries FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_independent_review_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_independent_review_receipts FORCE ROW LEVEL SECURITY;
