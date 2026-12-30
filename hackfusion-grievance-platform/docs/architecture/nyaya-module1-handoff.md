# LokSuno Nyaya — Module 1: Protected Grievance Foundation (Handoff)

## 1. Scope & Status
Module 1 implements the confidential grievance foundation independently of Modules 2–5.
- **Included:** Hybrid multilingual sensitive classification, separate 4-track routing dimension, confidential intake without photo/GPS requirements, safety assessment & urgent escalation, minimal follow-up questions, durable protected review queue, strict isolation/redaction guards, additive Supabase migration with `FORCE ROW LEVEL SECURITY`, feature-flag-gated API endpoints, and tests.
- **Excluded (Modules 2–5):** External legal referrals, specialized officer assignment UI, Legal AI employee.
- **Rollout Gate:** `settings.nyaya_module1_enabled` defaults to **`False`** (fail-closed `503 NYAYA_MODULE_DISABLED`).

## 2. Files Changed / Added
- `supabase/migrations/20261231000100_nyaya_module1_protected_foundation.sql`
- `backend/app/features/nyaya/__init__.py`
- `backend/app/features/nyaya/schemas.py`
- `backend/app/features/nyaya/isolation.py`
- `backend/app/features/nyaya/classifier.py`
- `backend/app/features/nyaya/routing.py`
- `backend/app/features/nyaya/service.py`
- `backend/app/features/nyaya/router.py`
- `backend/app/core/config.py` (`nyaya_module1_enabled: bool = False`)
- `backend/app/main.py` (registered `nyaya_router` at `/api/v1`)
- `backend/tests/test_nyaya_module1.py`

## 3. Database Changes (Additive & Backward-Compatible)
- **Extended `app.grievances` (with safe defaults preserving all existing rows):**
  - `nyaya_routing_track` (`ORDINARY_MUNICIPAL` | `PROTECTED_MUNICIPAL` | `SENSITIVE_LEGAL` | `UNCERTAIN_CONFIDENTIAL_REVIEW`)
  - `nyaya_concern_labels` (`JSONB`, default `[]`)
  - `nyaya_safety_level` (`STANDARD` | `ELEVATED` | `URGENT_ESCALATION`)
  - `nyaya_protected_case` (`BOOLEAN`, default `false`)
  - `nyaya_requires_confidential_review` (`BOOLEAN`, default `false`)
- **New Tables (all with `ENABLE` + `FORCE ROW LEVEL SECURITY`):**
  - `app.nyaya_protected_cases` — confidential case record with `CHECK` invariants locking `photo_required = false`, `gps_required = false`, `auto_close_allowed = false`, `auto_dispatch_allowed = false`, `public_feed_visible = false`, `contractor_allowed = false`, `duplicate_linking_allowed = false`, `voting_allowed = false`, `external_comms_allowed = false`.
  - `app.nyaya_case_status_history` — append-only redacted lifecycle audit trail.
  - `app.nyaya_protected_review_queue` — durable priority queue for Module 2 (`QUEUED` | `CLAIMED` | `ESCALATED` | `RESOLVED` | `CLOSED`).
- **RLS Authorization:** Owning citizens may `SELECT` only their own protected case and history. Ordinary officers and ordinary platform admins have **no** automatic access to protected case tables or the review queue.

### Rollback SQL
```sql
DROP TABLE IF EXISTS app.nyaya_protected_review_queue;
DROP TABLE IF EXISTS app.nyaya_case_status_history;
DROP TABLE IF EXISTS app.nyaya_protected_cases;
ALTER TABLE app.grievances
  DROP COLUMN IF EXISTS nyaya_routing_track,
  DROP COLUMN IF EXISTS nyaya_concern_labels,
  DROP COLUMN IF EXISTS nyaya_safety_level,
  DROP COLUMN IF EXISTS nyaya_protected_case,
  DROP COLUMN IF EXISTS nyaya_requires_confidential_review;
```

## 4. Classification & Routing Architecture
- **10 Supported Concern Labels (multi-label):** `sexual_harassment`, `workplace_harassment`, `discrimination`, `physical_abuse`, `child_protection`, `domestic_abuse`, `cyber_harassment`, `threats_intimidation`, `corruption_abuse_of_authority`, `other_sensitive_legal`.
- **Languages:** English, Hindi (Devanagari), Marathi (Devanagari), mixed-language/Romanized text, and indirect descriptions.
- **Responsible-AI Invariant:** `determines_guilt = False`, `determines_legal_liability = False`, `output_label = "REPORTED_CONCERN_IDENTIFICATION_ONLY"`.
- **4-Track Routing Dimension (independent of existing Tier 1/2/3):**
  - `ORDINARY_MUNICIPAL` — normal civic workflow.
  - `PROTECTED_MUNICIPAL` — critical municipal hazards (e.g., live wire, gas leak) stay in Tier 3 municipal workflows and do **not** enter the legal workflow.
  - `SENSITIVE_LEGAL` — enters protected review queue; isolated from all ordinary automation.
  - `UNCERTAIN_CONFIDENTIAL_REVIEW` — ambiguous cues or AI failures fail closed to restricted human review.

## 5. Protected Case Lifecycle
`CONFIDENTIAL_RECEIVED` → `SAFETY_ASSESSMENT_COMPLETE` → `QUEUED_FOR_CONFIDENTIAL_REVIEW` (or `URGENT_HUMAN_ESCALATION`) → `CLOSED_BY_AUTHORIZED_REVIEW` *(never auto-closed)*.

## 6. API & Module 2 Event Contracts
- `GET /api/v1/nyaya/health` — module status, feature-flag state, and invariants.
- `POST /api/v1/nyaya/classify` — authenticated hybrid classification & routing decision.
- `POST /api/v1/nyaya/intake` — idempotent confidential case registration (no photo/GPS required).
- `GET /api/v1/nyaya/my-cases` — private citizen-only list.
- `GET /api/v1/nyaya/my-cases/{tracking_ref}` — private citizen detail (`403` for unauthorized actors).
- **Module 2 Queue Event (`NyayaQueueHandoffEvent`):** emits `nyaya.protected_case.queued` or `nyaya.protected_case.urgent_escalated` with zero raw complaint text, PII, or GPS coordinates.

## 7. Known Limitations
- Migration file is created and verified against the live `app.grievances` schema, **not** yet applied to the shared production Supabase database.
- `NyayaProtectedCaseService` currently defaults to the thread-safe in-memory store until the migration is applied and Postgres persistence is wired in Module 2.
- Pre-existing circular import noted during baseline test collection in `test_v4_policy_automation_matrix.py` (`public_info.privacy_query_builder` ↔ `ai_support.router` ↔ `civic_rights` ↔ `olostep_source` ↔ `authority_ranking`).
