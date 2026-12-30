# P0 Policy Routing, 28-Department Employee Provisioning & RAG Readiness Plan

> **Strictly read-only / preview only.** Zero hosted writes, zero auto-published employees, zero live embedding calls, zero invented contractor contacts, and zero real messages.

## 1. Root Cause & Fix — Canonical Effective-Policy Routing

- **Verified defect:** On active V4 (`28` departments, `60` categories, `240` local rules — `52` changing department, `168` changing SLA, `42` adding `require_review`), **`C001` in Degloor, Kandhar, and Mudkhed** resolves to **`D001` with `2-day` SLA** via `app.policy_local_rules`, yet:
  1. `ClassificationCatalogue.resolve_department_id()` only checked `app.department_routing_overrides` (empty in strict mode), falling back to base **`D021`**.
  2. `canonical_catalog_service._load_v4_policy_extensions()` silently swallowed exceptions and returned `policy_version="V1"` / `local_rule=None`.
  3. `ai_support/catalog_grounding.py` cached only base `category_master` + `jurisdictions` for 60s without local rules, `required_fields`, `evidence_mode`, or cache invalidation on activation.
- **Fixes applied on `dev-b/unified-operations`:**
  - `backend/app/features/department_ai/classification_schemas.py`: added `CatalogueLocalRuleEntry`, `local_rules`, `policy_version`, `find_local_rule()`, and `resolve_effective_policy()`; `resolve_department_id()` now checks authoritative V2–V4 local rules **first** (matching exact `jurisdiction_id` or case-insensitive `taluka_name`!).
  - `backend/app/features/department_ai/classification_repository.py`: `_load_catalogue_in_conn()` loads `app.policy_snapshots` active tag + `app.policy_local_rules` joined with `app.departments`; strict mode raises explicit `RuntimeError` rather than falling back to V1.
  - `backend/app/services/canonical_catalog_service.py`: `_load_v4_policy_extensions()` raises HTTP `503` in strict mode if V4 columns/local rules cannot be read (zero silent V1 fallback).
  - `backend/app/features/ai_support/catalog_grounding.py`: extended `CatalogSnapshot` with `local_rules`, `policy_version`, `required_fields`, `evidence_mode`, `sensitive`, `identity_hiding`, `auto_resolution_allowed`; added `resolve_effective_catalog_policy()` and `invalidate_catalog_cache()`; updated `format_catalog_prompt_context()` to include active version + local taluka overrides.
  - `backend/app/services/policy_update_service.py`: calls `invalidate_catalog_cache()` immediately after updating `app.policy_snapshots`.

## 2. Idempotent 28-Department AI Employee Provisioning Preview

- Script: `backend/scripts/preview_department_employee_provisioning.py` (strictly dry-run, `auto_publish: false`).
- Template: `civic_grievance_coordinator` (existing single template).
- Revision pinning contract preserved: **new runs** load the currently published revision; **ongoing runs** keep their pinned revision ID.
- Preview command (read-only):
  ```powershell
  backend\.venv\Scripts\python.exe backend\scripts\preview_department_employee_provisioning.py --version V4 --json-out preview_employees_v4.json
  ```
- Optional diff against exported existing configs (never overwrites automatically):
  ```powershell
  backend\.venv\Scripts\python.exe backend\scripts\preview_department_employee_provisioning.py --version V4 --existing-json current_employees.json
  ```
- **Authorized hosted provisioning gate:** review every department's `CREATE` / `DIFF_REVIEW_REQUIRED` entry, confirm explicit tool allowlist & daily run limits, then approve publishing through the existing Admin AI Employees workflow (`department_ai` publish endpoint).

## 3. Historical Semantic Embeddings Readiness (`app.historical_embeddings`)

- **Current verified hosted status:** `800` rows in `app.historical_grievances`; **`0` rows in `app.historical_embeddings`**. **Do NOT claim vector RAG is active until rows are populated.**
- **Existing schema (`supabase/migrations/20261127000300_app_reference_tables.sql:105`):**
  - `UNIQUE (historical_grievance_id, model_name, model_version)`
  - `content_sha256` (64-hex SHA-256 deduplication check — unchanged rows skipped idempotently)
  - `dimensions integer NOT NULL CHECK (dimensions > 0)`
  - `embedding extensions.vector NOT NULL` (ANN index deferred until dimensions locked)
  - RLS enabled + forced (`ref_hist_embeddings_select`).
- **Existing transport (`backend/app/features/department_ai/embedding_client.py`):**
  - Default model: `gemini-embedding-001` (`v1beta`), `768` dimensions (configurable via `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_VERSION`, `EMBEDDING_DIMENSIONS`).
  - Uses `RETRIEVAL_DOCUMENT` for indexing and `RETRIEVAL_QUERY` for search; cosine similarity rejects dimension mismatch.
- **Safe indexing checklist (do NOT run live until approved with budget cap):**
  1. Filter `sensitive = false AND identity_hiding = false` (never embed protected grievances into shared retrieval).
  2. Deduplicate by `content_sha256` before calling provider.
  3. Batch in bounded chunks (e.g., 32–50 rows/batch) with retry/backoff and explicit dollar/request cap.
  4. Verify row count & dimension parity, then test multilingual top-k (`EN`/`HI`/`MR`) retrieval without treating precedent as routing or proof authority.

## 4. Authorized Contractor Directory Readiness (`app.field_contacts`)

- **Current verified hosted status:** **`0` rows in `app.field_contacts`**.
- **Readiness requirements before adding any row:**
  1. Scope strictly by `(department_id, jurisdiction_id)` — never global wildcard contractors.
  2. Require explicit verified contact identity, role, email/E.164 WhatsApp number, preferred channel, and recorded opt-in consent (`whatsapp_opt_in_status = 'opted_in'`).
  3. Never seed invented phone numbers, personal addresses without owner approval, or default fallback recipients.
  4. Keep `HACKFUSION_STRICT_PROFILE=true` / `WHATSAPP_SEND_ENABLED=false` during lab/demo previews.
