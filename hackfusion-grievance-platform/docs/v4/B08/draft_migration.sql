-- DRAFT SQL (B08 — Read-Only Recurrence Watch & Candidate Events)
-- For Developer A review, numbering, and publication under supabase/migrations/.

CREATE TABLE IF NOT EXISTS app.v4_recurrence_watches (
    watch_id TEXT PRIMARY KEY,
    grievance_id UUID NOT NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    prior_resolution_id TEXT NOT NULL,
    prior_epoch INTEGER NOT NULL CHECK (prior_epoch >= 1),
    department_code TEXT NOT NULL,
    category_id TEXT NOT NULL,
    asset_or_segment_id TEXT NOT NULL,
    opened_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    active BOOLEAN NOT NULL DEFAULT true,
    CHECK (expires_at > opened_at)
);

CREATE TABLE IF NOT EXISTS app.v4_recurrence_candidates (
    dedupe_key TEXT PRIMARY KEY,
    watch_id TEXT NOT NULL REFERENCES app.v4_recurrence_watches(watch_id) ON DELETE RESTRICT,
    source_event_id TEXT NOT NULL,
    candidate_grievance_id UUID NULL REFERENCES app.grievances(id) ON DELETE RESTRICT,
    classification TEXT NOT NULL CHECK (classification IN (
        'possible_recurrence',
        'adjacent_defect',
        'location_unavailable_manual_review',
        'expired_watch_ignored',
        'different_category'
    )),
    candidate_payload JSONB NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE app.v4_recurrence_watches ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_recurrence_watches FORCE ROW LEVEL SECURITY;
ALTER TABLE app.v4_recurrence_candidates ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.v4_recurrence_candidates FORCE ROW LEVEL SECURITY;
