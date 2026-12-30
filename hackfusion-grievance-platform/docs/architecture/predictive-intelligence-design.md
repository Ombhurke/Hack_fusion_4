# Predictive Intelligence Architecture & Design Note

**Status:** Experimental `SYNTHETIC_DEMO` prototype enabled; production ML **disabled**.  
**Scope:** Officer Portal + Department AI Employees (`D001`–`D028`) only. Citizen-facing AI (`ai_support`) is intentionally excluded.

## 1. Core Architectural Decision

Following the HackFusion Predictive Intelligence implementation brief:
- **One experimental supervised ML model** is trained first: case-level SLA-breach probability (`sla_breach_classifier`, `model_version="sla-breach-logreg-demo-v1"`).
- Existing deterministic services remain authoritative and unchanged:
  - `backend/app/features/sla/risk.py` (`is_ml_model=False`) computes official SLA deadline risk.
  - `backend/app/features/priority_intelligence/` handles deterministic priority rules and overrides.
  - `backend/app/features/v4_incidents/matching.py` handles same-incident candidate matching without merging citizen IDs.
  - `backend/app/features/v4_recurrence/` handles recurrence watch reports.
- Time-series demand forecasting, photo fraud CV, contractor performance ML, and supervised category classification are **explicitly deferred** due to data insufficiency.

## 2. Module Map

- **ML Pipeline:** `backend/scripts/ml/train_sla_breach.py`
  - Reads immutable `data/source/*.csv` files; validates hashes, row counts, unique IDs, and referential joins.
  - Writes artifacts outside source control under `data/processed/ml_artifacts/sla_breach_demo_v2/` (`model.joblib`, `manifest.json`, `evaluation_report.json`) and splits under `data/processed/ml_splits/`.
- **Service & API:** `backend/app/features/predictive_intelligence/`
  - `schemas.py` — strict Pydantic v2 DTOs enforcing `source_kind` (`SYNTHETIC_DEMO` vs `LIVE_OPERATIONAL`), `enabled_for_production: false`, `human_review_required: true`, and `auto_close_allowed: false`.
  - `service.py` — SHA-256-verified artifact loading with fail-closed deterministic fallback; k-suppressed, sensitive-excluded hotspot aggregation; honest `INSUFFICIENT_DATA` demand reporting.
  - `router.py` — registered in `backend/app/main.py` under `/api/v1/officer/predictive/*`.
- **Database Migration:** `supabase/migrations/20261230001000_predictive_intelligence_and_agent_grants.sql`
  - Adds `app.predictive_model_registry` and `app.prediction_snapshots` with `ENABLE` + `FORCE ROW LEVEL SECURITY` and zero raw PII/complaint text.
  - Grants the 5 read-only `predictive.*` tools to existing `app.department_agents`.
- **Department AI Agent Integration (all 28 departments `D001`–`D028`):**
  - `backend/app/features/department_ai/catalog.py` — lists the 5 tools in `TOOL_CATALOG` so they appear in the Officer Portal AI Companion (`Scope -> Authorized Tools`).
  - `backend/app/features/department_ai/tools.py` — registers the 5 read-only tools in `PHASE2_READ_TOOLS` and executes them through `Phase2ToolExecutor` pinned strictly to `ctx.department_id` / `ctx.source_department_id` and `ctx.allowed_jurisdiction_ids`.
  - `backend/app/features/department_ai/agent_runtime.py` — injects the Predictive Intelligence policy contract into `build_pinned_system_prompt` whenever any `predictive.*` tool is granted.
  - `backend/scripts/enable_predictive_tools_all_departments.py` — idempotently grants and publishes the 5 tools across active department AI employees.

## 3. API Endpoints

| Endpoint | Method | Access | Purpose |
| --- | --- | --- | --- |
| `/api/v1/officer/predictive/cases/{ref}/risk` | `GET` | Officer / Admin (RLS) | Authoritative deterministic SLA state + optional `SYNTHETIC_DEMO` ML breach probability |
| `/api/v1/officer/predictive/hotspots` | `GET` | Officer / Admin (RLS) | k-suppressed, sensitive-excluded locality/category clusters |
| `/api/v1/officer/predictive/departments/{department_id}/demand` | `GET` | Officer / Admin (RLS) | Descriptive weekly volume or explicit `INSUFFICIENT_DATA` |
| `/api/v1/officer/predictive/recommendations` | `GET` | Officer / Admin (RLS) | Read-only candidate preventive inspection proposals |
| `/api/v1/officer/predictive/models` | `GET` | Officer / Admin | Provenance, SHA-256 verification, metrics, baselines, and deferred list |

## 4. Hard Policy Invariants & Rollback

- `sensitive`, `identity_hiding`, and `auto_resolution_allowed=false` cases are enforced deterministically outside the model and always require human review.
- Prompt injection inside complaint text is untrusted data and cannot modify tool permissions or case state.
- `SYNTHETIC_DEMO` and `LIVE_OPERATIONAL` data are never blended silently.
- **Rollback:** Set `enabled_in_demo: false` in `manifest.json` (or remove `model.joblib`); inference immediately fails closed to `deterministic_sla_risk`. To revoke agent tool grants: `DELETE FROM app.agent_tool_grants WHERE tool_name LIKE 'predictive.%';`.
