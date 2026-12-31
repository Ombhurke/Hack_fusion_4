# Phase 3 — n8n Cloud Workflow Inventory (Verified via Independent MCP Audit)

Verified: `2026-12-29` against `https://grievance.app.n8n.cloud/mcp-server/http` (12 total workflows, **`COMPAT_ISSUES=[]`**).

Every workflow below is **inactive** (`active: false`), **unpublished** (`publicationStatus: not_published`), has **`saveDataSuccessExecution: "none"`**, **`saveDataErrorExecution: "none"`**, **`saveManualExecutions: false`**, zero `$env.*` references, zero legacy SMTP `emailSend` nodes, zero placeholder workflow/credential IDs, and zero embedded secrets.

| # | Workflow Name | Actual Cloud ID | Synced Local File (`n8n/workflows/`) | Nodes | Trigger | Sub-Workflow Targets | Credentials (Name + ID) | Retention (`ok`/`err`) | Active / Published | API Placeholder |
|---|---|---|---|---:|---|---|---|---|---|---|
| 00 | HackFusion Communications Dispatcher | `qPvOXdIZInnHtfsI` | `00_hackfusion_communications_dispatcher.json` | 6 | `webhook` (`POST /webhook/hackfusion/communications`, `rawBody: true`) | `2U55qHY1Tj05dw8Q` (Router) | `Header Auth account` (`KgznHmNPYz8qQfpf`) | `none` / `none` | `false` / `not_published` | No |
| 01 | LokSuno - Central Notification Router | `2U55qHY1Tj05dw8Q` | `01_central_notification_router.json` | 11 | `executeWorkflowTrigger` | `T3mkfJjCxfAsRztG` (Citizen), `yP3wkUHeHR6lwTst` (Contractor), `6p1vRiT5kr47DLo2` (Officer), `D65s9hcN3Fzzcvlg` (Field) | *(none)* | `none` / `none` | `false` / `not_published` | No |
| 02 | LokSuno - Citizen Email Notifications | `T3mkfJjCxfAsRztG` | `02_citizen_email_notifications.json` | 8 | `executeWorkflowTrigger` | `Xue8jSqXcMZhxleY` (Resend) | `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) | `none` / `none` | `false` / `not_published` | Yes (`PUBLIC_API_BASE_URL`) |
| 03 | LokSuno - Worker Assignment Email | `n0ZAOhJREo2ZKOa8` | `03_worker_assignment_email.json` | 8 | `executeWorkflowTrigger` | `Xue8jSqXcMZhxleY` (Resend) | `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) | `none` / `none` | `false` / `not_published` | Yes (`PUBLIC_API_BASE_URL`) |
| 04 | LokSuno - Contractor Communication Orchestrator | `yP3wkUHeHR6lwTst` | `04_contractor_communication_orchestrator.json` | 15 | `executeWorkflowTrigger` | `n0ZAOhJREo2ZKOa8` (WF03), `dAZCcC4FkHL4fjeF` (WA), `NtKJKYk8BwwpcFmr` (Voice) | `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) | `none` / `none` | `false` / `not_published` | Yes (`PUBLIC_API_BASE_URL`) |
| 05 | LokSuno - Inbound Communication Handler | `hY9jIBwyEsEBjM1T` | `05_inbound_communication_handler.json` | 15 | 5x `webhook` (email action, Twilio WA, Twilio status, ElevenLabs decision, ElevenLabs post-call) | *(none — forwards raw signed requests to FastAPI)* | *(none)* | `none` / `none` | `false` / `not_published` | Yes (`PUBLIC_API_BASE_URL`) |
| 06 | LokSuno - Communication Error Handler | `PC6tRjVuwOOkIwH8` | `06_communication_error_handler.json` | 3 | `errorTrigger` | *(none — zero recursive error handling)* | `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) | `none` / `none` | `false` / `not_published` | Yes (`PUBLIC_API_BASE_URL`) |
| 07 | LokSuno - Resend Email Delivery | `Xue8jSqXcMZhxleY` | `07_resend_email_delivery.json` | 6 | `executeWorkflowTrigger` | *(none)* | `LokSuno Resend API` (`desoJ9wNgQumSiA7`) | `none` / `none` | `false` / `not_published` | No |
| 08 | LokSuno - WhatsApp Delivery | `dAZCcC4FkHL4fjeF` | `08_whatsapp_delivery.json` | 6 | `executeWorkflowTrigger` | *(none)* | `LokSuno Twilio` (`VA4mu8akW4zSPgMt`) | `none` / `none` | `false` / `not_published` | No |
| 09 | LokSuno - Phone & AI Voice Delivery | `NtKJKYk8BwwpcFmr` | `09_phone_ai_voice_delivery.json` | 6 | `executeWorkflowTrigger` | *(none)* | `LokSuno ElevenLabs` (`tdoBQ5YUmdYUTJ7V`) | `none` / `none` | `false` / `not_published` | No |
| 10 | LokSuno - Officer & Staff Communication | `6p1vRiT5kr47DLo2` | `10_officer_staff_communication.json` | 6 | `executeWorkflowTrigger` | `Xue8jSqXcMZhxleY` (Resend) | `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) | `none` / `none` | `false` / `not_published` | Yes (`PUBLIC_API_BASE_URL`) |
| 11 | LokSuno - Field Personnel Communication | `D65s9hcN3Fzzcvlg` | `11_field_personnel_communication.json` | 6 | `executeWorkflowTrigger` | `Xue8jSqXcMZhxleY` (Resend) | `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) | `none` / `none` | `false` / `not_published` | Yes (`PUBLIC_API_BASE_URL`) |

## Cloud-vs-Local Synchronization

All 12 local files in `n8n/workflows/` were freshly exported from n8n Cloud after the final independent MCP audit (`inspect_and_sync_phase3.py`), so local JSON matches the saved cloud workflows 1:1.

## Sub-Workflow Compatibility Check

- Every `n8n-nodes-base.executeWorkflow` reference resolves to an existing cloud workflow ID whose trigger is `n8n-nodes-base.executeWorkflowTrigger`.
- Initial audit caught that `2U55qHY1Tj05dw8Q` (`Central Notification Router`) still used `n8n-nodes-base.webhook`; it was refactored to `n8n-nodes-base.executeWorkflowTrigger` so `qPvOXdIZInnHtfsI` (`HackFusion Communications Dispatcher`) is the single canonical public ingress. Re-audit returned `COMPAT_ISSUES=[]`.
