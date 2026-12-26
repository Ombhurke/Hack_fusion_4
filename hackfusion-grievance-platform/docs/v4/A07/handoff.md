# LokSuno v4 Ticket A07 Handoff — Dispatch and Reply Processing

## 1. Assignment & Branch Context
- **Owner:** Developer A (`Jaykrishna`)
- **Ticket:** `A07` — Dispatch and reply processing (`Phase 3 / CP08–11 / G04, G12, G17`)
- **Branch:** `jk-verified` (following A06 commit `9b2a617`)
- **Additive Migration:** `supabase/migrations/20261226000600_v4_a07_dispatch_and_replies.sql` (strictly ordered after `20261226000500_v4_a06_work_orders_and_dependencies.sql`)

## 2. Exported Contracts, Ports & Mail Integration
- **`backend/app/features/v4_dispatch/`**:
  - `schemas.py` & `classifier.py`: `EmailProviderPort`, `B02AttachmentPort`, `DispatchCommand`, `DispatchRecordView`, `InboundReplyWebhook`, `InboundReplyResult`, `DispatchEscalationRecord`, `UncertainSendError`, prompt-injection mail stripper (`strip_untrusted_mail_instructions`), auto-reply loop guard, and 6-way reply classifier (`accepted`, `declined`, `blocked`, `completed`, `unclear`, `unrelated`).
  - `service.py`: `DispatchAndReplyService`, `FakeEmailProvider`, `StubB02AttachmentPort`:
    - Revalidates A05 (`revalidate_before_dispatch`) and blocks live mail for synthetic cases/unconfigured credentials (`MANUAL_COPY` + `log_manual_send`).
    - Keeps `UNCERTAIN` sends out of automatic retries and reconciles by RFC822 lookup (`reconcile_uncertain_send`) to achieve 1 effective send (`G12`).
    - Emits distinct `C7NotificationReceipt` events (`suppressed`, `queued`, `sent`, `delivered`, `uncertain`, `failed`) for **B04**.
    - Schedules independent acknowledgement and commitment timers on A02 (`C1RuntimeAdapters`), buffering declines arriving before wait commit and creating bounded accountable escalations (`ACK_TIMER_EXPIRED`, `MISSED_COMMITMENT_DEADLINE`, `EMAIL_BOUNCED`, `CONTRACTOR_DECLINED`).
- **`backend/app/features/department_ai/fieldwork_service.py` & `fieldwork_routes.py` & `v4_dispatch_adapter.py`**:
  - Binds `dispatch_fieldwork_email` optionally to `outbound_email_id` + `execute_approved_email_send` while preserving `MANUAL_COPY` and backward compatibility.
- **Scoped UI Export (`frontend/src/features/v4-dispatch/`):**
  - `V4DispatchAndReplyPanel.tsx`, `types.ts`, `index.ts`, `v4Dispatch.test.tsx`.
