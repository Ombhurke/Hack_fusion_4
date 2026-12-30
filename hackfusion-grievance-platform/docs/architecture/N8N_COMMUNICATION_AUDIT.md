# LokSuno — Communication & Email Architecture Audit (Phase 1)

**Date:** 2026-12-28  
**Branch:** `langfuse`  
**Scope:** Complete read-only audit of existing Python email, notification, Gmail OAuth, fieldwork contractor dispatch, and milestone notice implementations prior to migrating orchestration to n8n.

---

## 1. Existing Email & Notification Architecture

LokSuno currently has **four distinct notification/email layers** in `backend/app/`:

1. **I3 Email Notification Outbox & SMTP** — `backend/app/features/notifications/`
   - `SmtpNotificationTransport.send_email()` (`service.py`) uses Python stdlib `smtplib.SMTP` + `EmailMessage` (`starttls`, optional login, `X-Idempotency-Key` header, plain text + HTML alternative).
   - `enqueue_notification()` writes atomically into `app.notification_outbox` with `ON CONFLICT (idempotency_key) DO NOTHING` and checks `app.notification_suppressions`.
   - `dispatch_outbox_batch()` claims rows with `FOR UPDATE SKIP LOCKED`, leases `next_retry_at` (+5 min), performs external SMTP I/O **outside** the DB lock, retries with exponential backoff (`min(3600, 2**retries * 60)`), max 5 retries, and marks `SENT` / `PENDING` / `FAILED` / `SUPPRESSED`.
   - `emit_operational_notification_in_tx()` writes PII-scrubbed, idempotent in-app operational notifications into `app.notifications` (`sanitize_operational_message()`).
   - API routes (`prefix="/notifications"`): `POST /enqueue`, `POST /dispatch-outbox`, `GET /outbox`, `POST /suppress`, `GET /suppressions`.

2. **Phase 5 Department Gmail OAuth Mailbox Automation** — `backend/app/features/department_ai/`
   - `gmail_client.py`: Gmail REST OAuth client (`gmail.readonly`, `gmail.send`, `gmail.modify`), RFC 2822 raw email builder (`build_rfc2822_raw_email`), `generate_rfc822_message_id()`, Fernet token sealing, RFC 3834 loop/auto-reply guards.
   - `email_outbound_service.py`: `_EmailOutboundMixin.draft_outbound_reply()` and `execute_approved_email_send()` — enforces supervisor approval (`PENDING_APPROVAL` blocks send), uncertain-send reconciliation (`reconcile_uncertain_outbound`), and `enforce_email_delivery_policy()`.
   - `email_sync_service.py` / `email_routes.py`: Inbound mailbox polling, thread correlation, and approval-gated replies.

3. **V4 Fieldwork & Contractor Dispatch** — `backend/app/features/v4_workspace/lifecycle_service.py` & `backend/app/features/v4_dispatch/service.py`
   - `lifecycle_service.py` lines 850–884 constructs the formal contractor coordination email draft (`[{tracking_ref}] {department_name} Action Request — {title}`), sends via Gmail OAuth (or honest `MANUAL_COPY` fallback when mailbox unconfigured), and tracks reply correlation strictly via RFC 822 headers.
   - `v4_dispatch/service.py` provides `DispatchAndReplyService` with `FakeEmailProvider` (test isolation), A05 contractor eligibility revalidation, independent acknowledgement/commitment timers (`ack_due_hours`, `commitment_due_at`), and uncertain-send reconciliation.

4. **B04 Milestone Notification Service** — `backend/app/features/v4_notices/service.py`
   - Trilingual (`en`, `hi`, `mr`) milestone template registry (`TEMPLATES`, revision `v4-notice-tpl-1.0.0`).
   - Enforces `RECIPIENT_MATRIX` separating citizen-facing vs staff-facing milestones, respects opt-out (`opted_in`), blocks uncommitted transitions, and distinguishes `sent` vs `delivered` C7 receipts.

5. **Shared Outbound Email Delivery Policy** — `backend/app/core/email_delivery_policy.py`
   - Single source of truth for `EMAIL_DELIVERY_MODE` (`disabled` | `sandbox` | `live`) and `EMAIL_SANDBOX_ALLOWLIST`. Blocks arbitrary recipients in `sandbox` mode and forbids `sandbox` when `APP_ENV=production`.

6. **Existing ElevenLabs Speech Support (A04)** — `backend/app/features/ai_support/speech.py`
   - `ElevenLabsSpeechProvider` already integrates ElevenLabs STT (`scribe_v3`) and TTS (`eleven_v3`) using `LOKSUNO_AI_SPEECH_API_KEY` / `SPEECH_API_KEY`. No Conversational AI outbound-call integration existed prior to this phase.

---

## 2. Exact Functions & Call Sites Responsible for Notifications

| Module | Function / Method | Audience | Current Transport |
|---|---|---|---|
| `notifications/service.py` | `SmtpNotificationTransport.send_email()` | Citizen / Staff | `smtplib.SMTP` |
| `notifications/service.py` | `enqueue_notification()` / `dispatch_outbox_batch()` | Citizen / Staff | `app.notification_outbox` → SMTP |
| `notifications/service.py` | `emit_operational_notification_in_tx()` | Officer / Supervisor | `app.notifications` (in-app) |
| `assignments/service.py` (lines 740, 913, 1137, 1259) | Calls `emit_operational_notification_in_tx()` | Officer / Supervisor | `app.notifications` |
| `reassignment/service.py` (line 411) | Calls `emit_operational_notification_in_tx()` | New Officer | `app.notifications` |
| `supervisor_review/service.py` (lines 447, 989) | Calls `emit_operational_notification_in_tx()` | Assigned Officer | `app.notifications` |
| `department_ai/email_outbound_service.py` | `execute_approved_email_send()` | Citizen / External | Gmail OAuth API |
| `v4_workspace/lifecycle_service.py` | Draft builder (lines 850–884) & approve/send (line 2445) | Contractor / Field Team | Gmail OAuth API |
| `v4_dispatch/service.py` | `DispatchAndReplyService.authorize_and_send()` | Contractor / Field Team | `EmailProviderPort` (Gmail / Fake / Manual Copy) |
| `v4_notices/service.py` | `MilestoneNotificationService.dispatch_intent()` | Citizen / Officer / Supervisor | `NoticeDeliveryAdapter` / in-app |

*Note:* No active Resend SDK usage exists; occurrences of `resend` are retry-safety guards (`confirm_resend_risk`).

---

## 3. Existing Events, Recipients & Templates Preserved

### Citizen-Facing Events (`RECIPIENT_MATRIX` + existing lifecycle)
- `acknowledgement` (`citizen_owner`): `Case {ref} received and acknowledged.` (en/hi/mr)
- `assignment` (`citizen_owner`, `assigned_officer`): `Case {ref} assigned for action.` (en/hi/mr)
- `consultation` (`citizen_owner`): `Repair reported • please verify for case {ref}. Due: {due}.` (en/hi/mr — explicitly avoids claiming resolved prior to verification)
- `decision` (`citizen_owner`, `assigned_officer`): `Official decision recorded for case {ref}: {outcome}.` (en/hi/mr)
- Partial-incident note appended when general incident restoration occurs while individual case remains unresolved.
- Approved department email replies via `execute_approved_email_send()`.

### Worker / Officer / Contractor-Facing Events
- `ASSIGNMENT_CREATED`, `CASE_REASSIGNED`, `FIELD_TASK_DELEGATED`, `SAFE_QUEUE_FALLBACK`
- `SUPERVISOR_REVIEW_REQUESTED`, `SUPERVISOR_REVIEW_DECISION`
- `SLA_WARNING`, `SLA_ESCALATION`
- `DISPUTE_SUBMITTED`, `DISPUTE_DECIDED`
- `proof_review`, `additional_work`, `dispute`, `reassignment`, `recurrence` (`v4_notices`)
- **Contractor email template (`lifecycle_service.py`):**
  - Existing subject: `[{tracking_ref}] {department_name} Action Request — {title}`
  - Migration target subject for assignment confirmation: `New Work Assignment – Confirmation Required` (retains full case summary, work order ref, grievance ref, location, priority, SLA target, safe details, authorized attachment metadata, plus signed expiring ACCEPT / DECLINE / CLARIFY links).

---

## 4. Existing Database Tables & Fields
- `app.notifications`: `recipient_user_id`, `grievance_id`, `notification_type`, `template_key`, `safe_message`, `idempotency_key`.
- `app.notification_outbox`: `id`, `recipient_email`, `subject`, `body_html`, `body_text`, `status` (`PENDING`/`SENT`/`FAILED`/`SUPPRESSED`), `retry_count`, `max_retries`, `last_error`, `idempotency_key`, `next_retry_at`, `sent_at`, `created_at`, `department_id`, `grievance_id`.
- `app.notification_suppressions`: `email`, `reason`, `created_at`.
- `app.grievance_assignments`: `id`, `grievance_id`, `department_id`, `jurisdiction_id`, `assigned_officer_id`, `assigned_by_user_id`, `assignment_reason`, `effective_from`, `effective_to`.
- `v4` tables: `20261226001100_v4_b04_milestone_notices.sql`, `20261227000400_v4_reply_lifecycle_bindings_and_poll_cursors.sql`.

---

## 5. Detected Environment Keys (Names Only — Zero Secret Values)
- **Present in local `.env`:** `SPEECH_PROVIDER`, `SPEECH_API_KEY`, `LOKSUNO_AI_SPEECH_PROVIDER`, `LOKSUNO_AI_SPEECH_API_KEY`, `LOKSUNO_AI_SPEECH_STT_MODEL_ID`, `LOKSUNO_AI_SPEECH_TTS_MODEL_ID`, `LOKSUNO_AI_SPEECH_DEFAULT_VOICE_ID`, `GMAIL_OAUTH_CLIENT_ID`, `GMAIL_OAUTH_CLIENT_SECRET`, `GMAIL_OAUTH_REDIRECT_URI`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `WHATSAPP_PROVIDER`, `META_WHATSAPP_*`, `WHATSAPP_ENABLED`, `WHATSAPP_SEND_ENABLED`.
- **Missing / required for live multi-channel n8n cutover:**
  - `N8N_API_KEY` (for REST workflow sync) & fresh MCP Bearer token in `~/.gemini/config/mcp_config.json` (currently `REPLACE_WITH_NEW_TOKEN_LOCALLY`).
  - `N8N_WEBHOOK_URL` / `N8N_WEBHOOK_SECRET` (HMAC signing from FastAPI → n8n).
  - `COMMUNICATIONS_INTERNAL_TOKEN` (n8n → FastAPI `/internal/communications/*` & `/internal/assignments/*`).
  - `COMMUNICATIONS_ACTION_TOKEN_SECRET` (signed expiring worker email ACCEPT/DECLINE/CLARIFY links).
  - `TWILIO_WHATSAPP_FROM` (E.164 WhatsApp-enabled sender, e.g. `whatsapp:+14155238886` sandbox or approved Business number).
  - `TWILIO_PHONE_NUMBER` (voice-capable E.164 number linked to ElevenLabs).
  - `ELEVENLABS_AGENT_ID` & `ELEVENLABS_AGENT_PHONE_NUMBER_ID` & `ELEVENLABS_WEBHOOK_SECRET`.
  - `SMTP_HOST` / `SMTP_PORT` / `SMTP_USERNAME` / `SMTP_PASSWORD` / `SMTP_FROM_EMAIL` (if using SMTP in n8n instead of Gmail OAuth).

---

## 6. Current Limitations & Gaps
1. No centralized multi-channel **worker acknowledgement state machine** separating `delivery_status` (`QUEUED`/`SENT`/`DELIVERED`/`READ`/`FAILED`) from `acknowledgement_status` (`PENDING`/`EMAIL_SENT`/`WHATSAPP_SENT`/`CALL_INITIATED`/`ACCEPTED`/`DECLINED`/`CLARIFICATION_REQUESTED`/`NO_RESPONSE`/`FAILED`/`ESCALATED`).
2. No sequential timeout-driven escalation (**Email → Twilio WhatsApp → ElevenLabs + Twilio AI Voice Call**).
3. No signed expiring email action links (`ACCEPT` / `DECLINE` / `CLARIFY`).
4. No Twilio WhatsApp / status signature verification or ElevenLabs webhook HMAC verification.
5. No configurable `Asia/Kolkata` permitted calling-hours enforcement.
6. No feature flag switching between legacy Python delivery and n8n orchestration without duplicate sends.

---

## 7. Phased Rollback-Safe Migration Plan
- **Feature flag:** `COMMUNICATION_ORCHESTRATOR_MODE` = `python` (default, zero change to existing behavior) | `shadow` (emit to n8n audit/router without replacing Python send) | `n8n` (n8n becomes sole outbound communication orchestrator while Python stays source of truth).
- **Zero deletion of Python email code:** `SmtpNotificationTransport`, Gmail OAuth, `v4_notices`, and `v4_dispatch` remain intact for immediate rollback by flipping the flag back to `python`.
- **Single-source-of-truth invariant:** Python persists `app.communication_events`, `app.worker_acknowledgement_states`, and `app.communication_delivery_logs`; n8n checks `/internal/assignments/{id}/communication-state` immediately before every escalation channel and never owns authoritative assignment state.
