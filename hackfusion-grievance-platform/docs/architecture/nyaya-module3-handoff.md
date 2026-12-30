# LokSuno Nyaya — Module 3: AI Legal and Referral Assistant (Handoff)

## 1. Prerequisite Check Result (Honest Blocker Report)
Checked live Supabase directly using the configured runtime connection:
- **Active role:** `loksuno_service_worker` (restricted runtime worker — **not** migration owner/superuser).
- **Configured credentials:** No `migration_database_url` and no `supabase_service_role_key` present in `.env`.
- **Current DB state:** `0` `nyaya_*` tables and `0` `nyaya_*` columns on `app.grievances`.
- **Action required before enabling live intake:** Apply migrations in order using a migration-privileged Supabase SQL editor / DB role:
  1. `supabase/migrations/20261231000100_nyaya_module1_protected_foundation.sql`
  2. `supabase/migrations/20261231000200_nyaya_module2_coordination_and_directory.sql`
  3. `supabase/migrations/20261231000300_nyaya_module3_legal_assistant.sql`

All live flags remain fail-closed (`nyaya_module1_enabled=False`, `nyaya_module2_enabled=False`, `nyaya_module3_enabled=False`, `nyaya_live_referrals_enabled=False`).

## 2. Files Added / Modified
- `supabase/migrations/20261231000300_nyaya_module3_legal_assistant.sql`
- `backend/app/features/nyaya/module3_schemas.py`
- `backend/app/features/nyaya/legal_kb.py`
- `backend/app/features/nyaya/assistant.py`
- `backend/app/features/nyaya/module3_router.py`
- `backend/app/core/config.py` (`nyaya_module3_enabled: bool = False`)
- `backend/app/main.py` (registered `nyaya_module3_router` at `/api/v1`)
- `backend/tests/test_nyaya_module3.py`

## 3. Core Safety & Grounding Guarantees
- **Legal Knowledge Base:** Active/amended provisions grounded in official India Code / statutory sources (`IN-POSH-2013`, `IN-POCSO-2012`, `IN-JJACT-2015`, `IN-PWDVA-2005`, `IN-ITACT-2000`, `IN-BNS-2023`, `IN-SCST-POA-1989`, `IN-PCA-1988`, `IN-LSA-1987`, `MH-MMC-DISC`); superseded `IN-IPC-1860` is explicitly excluded and flagged.
- **Zero PII in search or traces:** `build_sanitized_legal_query()` strips emails, phones, and never accepts raw complaint text. Execution events contain only redacted metadata.
- **Prompt-injection defense:** `detect_prompt_injection()` neutralizes adversarial instructions and falls back to structured case metadata.
- **No hallucinations:** Optional AI ranker output is rejected if any partner code or citation code is not in the deterministically filtered eligible set.
- **Non-liability & no autonomous dispatch:** `determines_guilt=False`, `declares_allegations_false=False`, `external_dispatch_allowed=False`.

## 4. Module 4 Handoff Contract (`GET /api/v1/nyaya/assistant/recommendations/{id}/module4-contract`)
Returns `Module4ApprovedReferralContract` (`contract_version: "nyaya-m4-contract-v1"`) **only** after an authorized officer `APPROVE`s or `MODIFY`s a recommendation (`409` before approval, `403` for unauthorized actors), containing:
- `protected_case_id`, `tracking_ref`, `recommendation_id`, `approved_status`
- `selected_partners` (verified eligible subset)
- `officer_approval` (auditable decision record)
- `disclosure_and_consent_restrictions`
- `secure_referral_draft`
- `citations`
- `audit_event_ids`
- `idempotency_key`
- `live_external_comms_enabled: false`
