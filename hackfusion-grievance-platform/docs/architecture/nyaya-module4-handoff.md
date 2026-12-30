# LokSuno Nyaya — Module 4: Confidential Referral, Tracking & Escalation (Handoff)

## 1. Status & Feature Flags
All Nyaya rollout flags remain **disabled by default**:
- `nyaya_module1_enabled = False`
- `nyaya_module2_enabled = False`
- `nyaya_module3_enabled = False`
- `nyaya_module4_enabled = False`
- `nyaya_live_referrals_enabled = False` (simulated demo dispatch ONLY — zero real external delivery)

## 2. Database Prerequisite & Migration Instructions
Because the runtime DB role is `loksuno_service_worker` (non-owner, no DDL privileges), run migrations in order via an authorized Supabase migration role / SQL editor:
1. `supabase/migrations/20261231000100_nyaya_module1_protected_foundation.sql`
2. `supabase/migrations/20261231000200_nyaya_module2_coordination_and_directory.sql`
3. `supabase/migrations/20261231000300_nyaya_module3_legal_assistant.sql`
4. `supabase/migrations/20261231000400_nyaya_module4_referrals_tracking.sql`

## 3. Files Added / Modified
- `supabase/migrations/20261231000400_nyaya_module4_referrals_tracking.sql`
- `backend/app/features/nyaya/module4_schemas.py`
- `backend/app/features/nyaya/referrals.py`
- `backend/app/features/nyaya/module4_router.py`
- `backend/app/core/config.py` (`nyaya_module4_enabled = False`)
- `backend/app/main.py` (registered `nyaya_module4_router` at `/api/v1`)
- `backend/tests/test_nyaya_module4.py`

## 4. Security Controls
- **Approval Digest Binding:** SHA-256 hash binds case, recommendation, assignment, partner, channel, draft, and disclosure scope. Any draft tamper or reassignment triggers `STALE_APPROVAL`.
- **Multi-partner isolation:** Separate immutable referral records and outbox entries per partner.
- **Callback security:** HMAC-SHA256 verification, `event_id` replay protection, cross-partner mismatch rejection, and mismatched external reference routing to `UNCERTAIN` human review.
- **Deadlines & Escalations:** Deduplicated reminders, independent-review escalation on missed deadlines, and **zero** 7-day silence auto-closure.
- **Citizen view:** Strictly redacted (`GET /api/v1/nyaya/referrals/my-status/{tracking_ref}`), blocking other citizens (`403`).

## 5. Module 5 Handoff Contract (`GET /api/v1/nyaya/referrals/cases/{protected_case_id}/module5-contract`)
Returns `Module5OutcomeContract` (`contract_version: "nyaya-m5-contract-v1"`) with `closure_automation_allowed: false`, containing `referrals`, `verified_official_outcomes`, `evidence_and_source_refs`, `citations`, `pending_actions`, `appeals_eligible_for_human_review`, and `audit_event_ids`.
