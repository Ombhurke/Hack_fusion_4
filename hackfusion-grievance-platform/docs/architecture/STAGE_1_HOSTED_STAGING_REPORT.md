# LokSuno Stage 1 — Hosted Staging Infrastructure & FastAPI Deployment Report

Date: `2026-12-29`
Branch: `feat/phase0-comms-reconciliation`

## Verdict: **BLOCKED — Account-Level Provisioning & Interactive Auth Required**

No paid resources were created, no hosted production Supabase project was touched, no canonical n8n workflow was activated, no fabricated URLs/project IDs were invented, and zero real communications were sent.

---

## 1. Local Baseline Verified Healthy Before Stage 1

| Service | Address | Result |
|---|---|---|
| FastAPI Backend | `http://127.0.0.1:8000/health` | **`200 OK`** |
| Vite React Frontend | `http://127.0.0.1:5173/` | **`200 OK`** |
| Local Supabase PostgreSQL 17 | `127.0.0.1:54322` | **Healthy** (`80` local migrations, `147/147` `app.*` tables with `FORCE RLS`) |
| Test Baseline (carried from Final Remediation) | All 12 pytest suites + Ruff + `tsc --noEmit` | **`74 passed, 0 failed, 0 skipped`**, Ruff clean, `TSC_EXIT=0` |

---

## 2. Supabase Staging Project Discovery (Read-Only)

- **Hosted production project ref (referenced in `.env`, UNTOUCHED):** `derkqrxjvjwyhkpbugsf.supabase.co` (`DATABASE_URL` points to `pooler.supabase.co`).
- **Supabase CLI (`v2.67.1`) `projects list`:** sees **only 1 unrelated project**:
  - `idfrgyltqhpfxvdyjlga` — `California Farms Organics` (region `South Asia (Mumbai)`, org `yamgrwchediwwmcpcgpk`, **not linked**).
- **Supabase CLI `orgs list`:** failed with **`403 Forbidden`** (`Missing required permission(s): organizations_read`).
- **Result:** **No separate hosted LokSuno staging Supabase project exists**, and the CLI token lacks org/project-creation permission.

## 3. Hosting Provider / FastAPI Deployment Discovery (Read-Only)

- **`gcloud` CLI:** installed (`D:\Downloads\google-cloud-sdk\bin\gcloud.ps1`), **token expired** (`invalid_grant: Bad Request` — requires interactive `gcloud auth login`). No active GCP project configured.
- **Other CLIs:** `railway`, `flyctl`, `render`, `cloudflared`, and `ngrok` are **not installed**.
- **Result:** **No approved public HTTPS staging backend URL exists yet.**

## 4. Schema & Migration Status (Carried Verified)

- **Local isolated DB (`127.0.0.1:54322`):** `80` migrations applied (incl. `20261229000200`, `20261229000300`, `20261229000400_webhook_hmac_replays.sql`, `20261229000500_transactional_outbox_emit_rpc.sql`).
- **Hosted delta (honest gap):** `147` local `app.*` tables vs `165` hosted `app.*` tables (19 hosted-only tables incl. `app.contractor_communication_logs` from 11 missing historical migrations `20261228000100–20261229000100`). Authoritative column/constraint/RLS catalog snapshot is saved in `supabase/baselines/20261229_live_only_catalog_baseline.txt`; no speculative migrations were invented.

## 5. Additional Config Hygiene Finding

- `backend/.env` exists separately from root `.env` and still lists the same duplicate keys (`LLM_API_KEY`, `TWILIO_PHONE_NUMBER`) plus `N8N_access_Token` and `N8N_Server_URL`. When cleaning/rotating secrets, update **both** `.env` and `backend/.env` locally (never commit either).

## 6. Deployment Artifacts Ready (NOT Deployed)

- [Dockerfile.staging](../../infrastructure/deployment/Dockerfile.staging) — Python 3.12-slim, `--proxy-headers --forwarded-allow-ips=${FORWARDED_ALLOW_IPS:-127.0.0.1}` (no wildcard `*`).
- [staging.env.example](../../infrastructure/deployment/staging.env.example) — zero secrets; `APP_ENV=staging`, `COMMUNICATION_ORCHESTRATOR_MODE=shadow`, `EMAIL_DELIVERY_MODE=sandbox`, points strictly to `https://grievance.app.n8n.cloud/webhook/staging/loksuno/communications`.
- **Isolated `STAGING - ...` n8n Cloud workflows (7 workflows):** already created in Phase 4B, all `active: false` / `not_published`, zero cross-links to canonical `00`–`11`.

---

## 7. Exact Manual Steps & Provider Cost Notes (User Action Required)

### A. Create Separate Hosted Supabase Staging Project
1. Sign in to https://supabase.com/dashboard -> select your LokSuno organization -> **New project**.
2. Name: `loksuno-staging` (Region: `ap-south-1` Mumbai to match production latency).
3. **Cost note (verify in dashboard before clicking Create):** Supabase Free tier allows up to **2 active free projects** per org at \$0/mo (auto-pauses after inactivity); Pro/additional projects typically start around **\$25/mo** + compute add-ons.
4. Save the new **project ref**, **anon/publishable key**, **service secret**, and **database pooler URL** into your staging secret manager (do **NOT** paste them into chat).
5. Take a **read-only `pg_dump --schema-only`** snapshot of production (`derkqrxjvjwyhkpbugsf`) to restore the authoritative 165-table baseline into `loksuno-staging` (never copy production citizen/officer PII!).
6. Once ready, apply `20261229000200` through `20261229000500` **to `loksuno-staging` ONLY**.

### B. Deploy FastAPI Staging Backend Behind HTTPS (Google Cloud Run)
1. Run interactively in PowerShell:
   ```powershell
   & 'D:\Downloads\google-cloud-sdk\bin\gcloud.ps1' auth login
   & 'D:\Downloads\google-cloud-sdk\bin\gcloud.ps1' projects list
   & 'D:\Downloads\google-cloud-sdk\bin\gcloud.ps1' config set project <YOUR_STAGING_PROJECT_ID>
   ```
2. **Cost note (verify in GCP billing console):** Cloud Run has a monthly free tier (request/CPU/memory-seconds) and scales to zero (`--min-instances=0`), so low-volume staging typically costs **\$0–\$5/mo** depending on region & Artifact Registry storage.
3. Deploy `infrastructure/deployment/Dockerfile.staging` using Secret Manager for all staging secrets (`COMMUNICATION_ORCHESTRATOR_MODE=shadow`, `EMAIL_DELIVERY_MODE=sandbox`, `FORWARDED_ALLOW_IPS=<verified proxy CIDR>`).
4. Record the resulting `https://<service-url>` as `PUBLIC_API_BASE_URL` and replace `https://REPLACE_WITH_STAGING_PUBLIC_API_URL` in the 7 `STAGING - ...` n8n workflows ONLY (never canonical `00`–`11`).

### C. Remaining Prerequisites After Staging URL Is Live
- Update `LokSuno Backend API` credential (`QCs0ddl5yoTKsHI2`) if rotating `COMMUNICATIONS_INTERNAL_TOKEN`.
- Rotate screenshot-exposed tokens/keys (`N8N_access_Token`, `RESEND_API_KEY`, `TWILIO_AUTH_TOKEN`, `ELEVENLABS_API_KEY`, `N8N_WEBHOOK_SECRET`).
- Choose canonical `LLM_API_KEY` and E.164 `TWILIO_PHONE_NUMBER`; add `ELEVENLABS_WEBHOOK_SECRET`.
- Verify Resend sending domain DNS (`SPF`/`DKIM`/`DMARC`) before any real email test.

## 8. Safety Confirmation

- **Production Supabase (`derkqrxjvjwyhkpbugsf`):** Untouched.
- **Unrelated Supabase project (`idfrgyltqhpfxvdyjlga`):** Untouched.
- **All 19 n8n Cloud workflows (12 canonical + 7 staging):** Inactive & unpublished.
- **Real emails / WhatsApp / calls sent:** `0`.
