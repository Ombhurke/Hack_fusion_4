# LokSuno Nyaya — Module 2: Coordination Unit, Officer Assignment & Referral Partner Directory (Handoff)

## 1. Module 1 Verification Summary
- **Pre-existing circular import confirmed:** Originated in commit `500f68f` (`feat(ai-support): add Olostep-backed civic rights lookup and UI panel`: `privacy_query_builder` ↔ `ai_support.router` ↔ `civic_rights` ↔ `olostep_source` ↔ `authority_ranking`), predating Module 1.
- **No 29th municipal department created:** The existing 28 municipal departments remain untouched; coordination runs through scoped `app.nyaya_officer_profiles` permissions.
- **Fail-closed rollout gates:** `nyaya_module1_enabled = False`, `nyaya_module2_enabled = False`, `nyaya_live_referrals_enabled = False`.

## 2. Files Added / Modified
- `supabase/migrations/20261231000200_nyaya_module2_coordination_and_directory.sql`
- `backend/app/features/nyaya/module2_schemas.py`
- `backend/app/features/nyaya/assignment.py`
- `backend/app/features/nyaya/directory.py`
- `backend/app/features/nyaya/module2_router.py`
- `backend/app/core/config.py` (`nyaya_module2_enabled`, `nyaya_live_referrals_enabled`)
- `backend/app/main.py` (registered `nyaya_module2_router` at `/api/v1`)
- `frontend/src/features/nyaya/NyayaOfficerWorkspacePage.tsx`
- `backend/tests/test_nyaya_module2.py`

## 3. Database Schema (Additive, `FORCE ROW LEVEL SECURITY`)
- `app.nyaya_officer_profiles` — scoped sensitive-case officer & directory manager permissions.
- `app.nyaya_case_conflicts` — conflict-of-interest declarations (`NAMED_IN_COMPLAINT`, `SELF_DECLARED`, etc.).
- `app.nyaya_case_assignments` — auditable assignment/reassignment history with idempotency & case versioning.
- `app.nyaya_private_case_notes` — private notes restricted by RLS strictly to the assigned authorized officer.
- `app.nyaya_referral_partners` — logically separate from `app.field_contacts`; `CHECK` constraint enforces `SUPPORT_PARTNER` records can never set `can_determine_legal_outcome = true`.
- `app.nyaya_partner_audit_logs` — provenance & verification audit history.

## 4. Key APIs & Module 3 Integration Contract
- `POST /api/v1/nyaya/coordination/officers` & `GET /officers`
- `POST /api/v1/nyaya/coordination/conflicts`
- `POST /api/v1/nyaya/coordination/assignments` (deterministic eligibility + conflict check before workload ranking; idempotent; never falls back to unauthorized officer)
- `GET /api/v1/nyaya/coordination/my-assigned-cases`
- `POST` / `GET /api/v1/nyaya/coordination/cases/{protected_case_id}/notes`
- `GET /api/v1/nyaya/coordination/cases/{protected_case_id}/assignments`
- **`GET /api/v1/nyaya/coordination/cases/{protected_case_id}/module3-context`** — stable read contract for Module 3 (`protected_case_id`, `tracking_ref`, `routing_track`, `concern_labels`, `safety_level`, `assigned_officer_user_id`, `assignment_id`, `eligible_partner_count`, `live_referrals_enabled: false`).
- `GET` / `POST /api/v1/nyaya/coordination/partners` & `POST /partners/import-csv` (validation, preview, duplicate detection, dry-run/commit).

## 5. Known Limitations
- Migrations `20261231000100` and `20261231000200` are ready and backward-compatible but **not yet applied** to the shared Supabase instance.
- Runtime services currently use thread-safe in-memory stores pending staging DB migration push and DB adapter wiring.
- External live referrals and Legal AI employee remain intentionally disabled/excluded until Module 3+.
