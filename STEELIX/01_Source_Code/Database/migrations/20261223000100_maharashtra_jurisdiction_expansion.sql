-- Additive migration: Extend app.jurisdictions for statewide Maharashtra hierarchy (B02).
-- Strictly preserves all existing Nanded rows, foreign keys, and historical grievances.
-- DO NOT run automatically against hosted Supabase without explicit authorization.

BEGIN;

ALTER TABLE app.jurisdictions
    ADD COLUMN IF NOT EXISTS state_code text NOT NULL DEFAULT '27',
    ADD COLUMN IF NOT EXISTS lgd_code text NULL,
    ADD COLUMN IF NOT EXISTS local_name_mr text NULL,
    ADD COLUMN IF NOT EXISTS local_name_hi text NULL,
    ADD COLUMN IF NOT EXISTS aliases text[] NOT NULL DEFAULT '{}'::text[],
    ADD COLUMN IF NOT EXISTS source_dataset text NULL,
    ADD COLUMN IF NOT EXISTS source_version text NULL,
    ADD COLUMN IF NOT EXISTS updated_on date NULL;

-- Expand allowed jurisdiction levels while retaining all existing levels.
ALTER TABLE app.jurisdictions
    DROP CONSTRAINT IF EXISTS jurisdictions_jurisdiction_level_check;

ALTER TABLE app.jurisdictions
    ADD CONSTRAINT jurisdictions_jurisdiction_level_check CHECK (
        jurisdiction_level IN (
            'STATE',
            'DISTRICT',
            'TALUKA',
            'MUNICIPAL_CORPORATION',
            'MUNICIPAL_COUNCIL',
            'NAGAR_PANCHAYAT',
            'WARD',
            'ZONE'
        )
    );

-- Indexes for fast dependent dropdowns, search pagination, and LGD resolution.
CREATE INDEX IF NOT EXISTS idx_jurisdictions_parent
    ON app.jurisdictions (parent_jurisdiction_id);

CREATE INDEX IF NOT EXISTS idx_jurisdictions_level_name
    ON app.jurisdictions (jurisdiction_level, lower(name));

CREATE UNIQUE INDEX IF NOT EXISTS idx_jurisdictions_lgd_level
    ON app.jurisdictions (jurisdiction_level, lgd_code)
    WHERE lgd_code IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_jurisdictions_aliases_gin
    ON app.jurisdictions USING gin (aliases);

COMMIT;
