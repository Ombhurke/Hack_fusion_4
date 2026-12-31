# Phase 4B — n8n Cloud Staging Workflow Report

Date: `2026-12-29`
Instance: `https://grievance.app.n8n.cloud` (19 total workflows: **12 canonical untouched** + **7 isolated `STAGING - ...` workflows**).

## 1. Isolated Staging Workflow Set (Zero Overlap With Canonical `00`–`11`)

| Staging Workflow Name | Actual Cloud ID | Nodes | Ingress / Trigger | Calls Only Staging IDs | Real Provider Nodes? | Active / Published |
|---|---|---:|---|---|---|---|
| `STAGING - HackFusion Communications Dispatcher` | `v1HiExYynldHAHi3` | 7 | `POST /webhook/staging/loksuno/communications` (`rawBody: true`) | `V3NnkF3adicVxoMx` | No | `false` / `not_published` |
| `STAGING - LokSuno - Central Notification Router` | `V3NnkF3adicVxoMx` | 5 | `executeWorkflowTrigger` | `5SzbX8ZzY0R7EeS3`, `KTYL8YB0a0PUuRns` | No | `false` / `not_published` |
| `STAGING - LokSuno - Citizen Email Notifications` | `5SzbX8ZzY0R7EeS3` | 5 | `executeWorkflowTrigger` | `mjvsqCODcDKlkdO2` | No | `false` / `not_published` |
| `STAGING - LokSuno - Contractor Communication Orchestrator` | `KTYL8YB0a0PUuRns` | 4 | `executeWorkflowTrigger` | `mjvsqCODcDKlkdO2`, `P8NN9XzEOp3nhyF1`, `SJ1uOCzdQhCST1fo` | No | `false` / `not_published` |
| `STAGING - LokSuno - Resend Email Delivery` | `mjvsqCODcDKlkdO2` | 2 | `executeWorkflowTrigger` | *(suppressor)* | **No** (mock/suppressor only) | `false` / `not_published` |
| `STAGING - LokSuno - WhatsApp Delivery` | `P8NN9XzEOp3nhyF1` | 2 | `executeWorkflowTrigger` | *(suppressor)* | **No** (mock/suppressor only) | `false` / `not_published` |
| `STAGING - LokSuno - Phone & AI Voice Delivery` | `SJ1uOCzdQhCST1fo` | 2 | `executeWorkflowTrigger` | *(suppressor)* | **No** (blocks citizens + mock only) | `false` / `not_published` |

All 7 staging workflows enforce `saveDataSuccessExecution: "none"`, `saveDataErrorExecution: "none"`, and `saveManualExecutions: false`.

## 2. Independent 19-Workflow Audit Results (`n8n/backups/phase4b/_phase4b_cloud_audit.json`)

- `total`: `19` (`canonical_count`: `12`, `staging_count`: `7`)
- `active_wfs`: `[]` (all 19 remain inactive & unpublished — staging was NOT activated because no public HTTPS staging FastAPI host exists yet)
- `cross_leaks`: `[]` (zero `STAGING -> CANONICAL` and zero `CANONICAL -> STAGING` links)
- `real_provider_in_staging`: `[]` (zero `api.resend.com`, `api.elevenlabs.io`, or `n8n-nodes-base.twilio` references in staging workflows)
- `compat_issues`: `[]`

## 3. Defect Caught & Fixed During Real JS Testing

- `Validate Staging HMAC Format & Strip PII` inside `v1HiExYynldHAHi3` originally had a Python string-escaping defect (`/^\d+/` collapsed to literal `d+`). Caught immediately by `test_end_to_end_synthetic_staging_pipeline_a_to_k`, fixed in n8n Cloud via MCP, and refreshed in `n8n/backups/phase4b/_staging_exports.json`.
