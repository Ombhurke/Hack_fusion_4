# LokSuno Stage 2 — Staging n8n Workflow Integration Report

Date: `2026-12-29`
Instance: `https://grievance.app.n8n.cloud` (`24` total workflows: **12 canonical untouched** + **12 isolated `STAGING - ...`**).

## Status: **Architecture Complete & Audited Inactive — Live HTTPS Test Blocked on Stage 1**

Because Stage 1 ([STAGE_1_HOSTED_STAGING_REPORT.md](STAGE_1_HOSTED_STAGING_REPORT.md)) confirmed that **no hosted staging Supabase project or public HTTPS staging FastAPI URL exists yet**, all 12 `STAGING - ...` workflows remain **`active: false` / `not_published`** with explicit `https://REPLACE_WITH_STAGING_PUBLIC_API_URL` placeholders. **No staging workflow was activated against a placeholder URL, and zero fake HTTPS execution IDs are claimed.**

---

## 1. Backups Saved Before Modifications

All 7 pre-existing staging workflows + full baseline inventory (`12` canonical + `7` staging) were backed up to `n8n/backups/stage2/` prior to creating the 5 missing staging workflows or modifying `V3NnkF3adicVxoMx`.

## 2. Complete Isolated `STAGING - ...` Workflow Inventory (12 Workflows — Live Verified)

| Workflow Name | Cloud ID | Nodes | Sub-Workflow Targets (Staging Only) | Retention (`ok`/`err`) | Active / Published | Real Provider Nodes? |
|---|---|---:|---|---|---|---|
| `STAGING - HackFusion Communications Dispatcher` | `v1HiExYynldHAHi3` | 7 | `V3NnkF3adicVxoMx` | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Central Notification Router` | `V3NnkF3adicVxoMx` | 7 | `5SzbX8ZzY0R7EeS3`, `KTYL8YB0a0PUuRns`, `6MN8FXQkbM1JxTNm`, `cmxvX1Unn98NziOt` | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Citizen Email Notifications` | `5SzbX8ZzY0R7EeS3` | 5 | `mjvsqCODcDKlkdO2` | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Worker Assignment Email` *(new)* | `JmBoRPxabfpr0jAb` | 3 | `mjvsqCODcDKlkdO2` | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Contractor Communication Orchestrator` | `KTYL8YB0a0PUuRns` | 4 | `mjvsqCODcDKlkdO2`, `P8NN9XzEOp3nhyF1`, `SJ1uOCzdQhCST1fo` | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Officer & Staff Communication` *(new)* | `6MN8FXQkbM1JxTNm` | 3 | `mjvsqCODcDKlkdO2` | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Field Personnel Communication` *(new)* | `cmxvX1Unn98NziOt` | 3 | `mjvsqCODcDKlkdO2` | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Inbound Communication Handler` *(new)* | `kY7KoTwrVIbAh6FO` | 6 | *(forwards raw signed callbacks to staging backend)* | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Communication Error Handler` *(new)* | `w1OCJn2roRX8xwcF` | 3 | *(PII-scrubbed escalation to staging backend; no SMTP)* | `none` / `none` | `false` / `not_published` | No |
| `STAGING - LokSuno - Resend Email Delivery` | `mjvsqCODcDKlkdO2` | 2 | *(hard suppressor)* | `none` / `none` | `false` / `not_published` | **No** |
| `STAGING - LokSuno - WhatsApp Delivery` | `P8NN9XzEOp3nhyF1` | 2 | *(hard suppressor)* | `none` / `none` | `false` / `not_published` | **No** |
| `STAGING - LokSuno - Phone & AI Voice Delivery` | `SJ1uOCzdQhCST1fo` | 2 | *(blocks citizens + hard suppressor)* | `none` / `none` | `false` / `not_published` | **No** |

**Distinct Staging Webhook Paths:**
- `POST /webhook/staging/loksuno/communications` (`v1HiExYynldHAHi3`)
- `POST /webhook/staging-loksuno-twilio-whatsapp` (`kY7KoTwrVIbAh6FO`)
- `POST /webhook/staging-loksuno-twilio-status` (`kY7KoTwrVIbAh6FO`)
- `POST /webhook/staging-loksuno-elevenlabs-post-call` (`kY7KoTwrVIbAh6FO`)

**Credentials Referenced (Names & Types Only — Zero Secrets):**
- `LokSuno Backend API` (`httpHeaderAuth`, `QCs0ddl5yoTKsHI2`) — create a dedicated staging credential in n8n UI once Stage 1 staging backend token is issued.
- Zero Resend, Twilio, ElevenLabs, or SMTP credentials bound inside any staging workflow.

## 3. Independent 24-Workflow Audit (`n8n/backups/stage2/_stage2_final_audit.json`)

- `total`: **`24`** (`canonical_count`: **`12`**, `staging_count`: **`12`**)
- `active_wfs`: **`[]`** (all 24 inactive & unpublished)
- `cross_leaks`: **`[]`** (zero `STAGING -> CANONICAL` and zero `CANONICAL -> STAGING` links)
- `real_provider_in_staging`: **`[]`** (zero `api.resend.com`, `api.elevenlabs.io`, or `n8n-nodes-base.twilio` references)
- `compat_issues`: **`[]`** (all `executeWorkflow` targets exist and expose `executeWorkflowTrigger`)

## 4. What Remains Blocked on Stage 1
1. Provision hosted staging Supabase + public HTTPS staging FastAPI backend (see `STAGE_1_HOSTED_STAGING_REPORT.md`).
2. Create dedicated staging `httpHeaderAuth` credential in n8n Cloud matching the staging `COMMUNICATIONS_INTERNAL_TOKEN` and bind it across staging HTTP nodes.
3. Replace `https://REPLACE_WITH_STAGING_PUBLIC_API_URL` in staging workflows `v1HiExYynldHAHi3`, `5SzbX8ZzY0R7EeS3`, `JmBoRPxabfpr0jAb`, `6MN8FXQkbM1JxTNm`, `cmxvX1Unn98NziOt`, `kY7KoTwrVIbAh6FO`, `w1OCJn2roRX8xwcF`.
4. Activate ONLY the staging ingress & required staging child flows temporarily, execute the live HTTPS backend → n8n Cloud → backend synthetic test campaign, record real webhook execution IDs, and deactivate staging afterwards.
