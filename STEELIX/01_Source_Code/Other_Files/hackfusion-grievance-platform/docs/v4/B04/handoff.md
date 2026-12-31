# Integration Handoff — Ticket B04 (Milestone Notification Delivery)

- **Ticket & Branch:** `B04` · `feat/v4-b-sprint`
- **Contract Version:** `contracts/v4` `1.0.0` (`C7NotificationReceipt`)
- **Changed Files:** `backend/app/features/v4_notices/{__init__,service}.py`, `backend/tests/v4/B04/test_b04_milestone_notifications.py`, `docs/v4/B04/{draft_migration.sql,handoff.md}`
- **Behavior Delivered:** Recipient matrix, PII scrubbing via `notifications.service.sanitize_operational_message`, idempotent logical notice IDs freezing original `template_revision`, distinct `queued`/`sent`/`delivered`/`failed`/`uncertain`/`suppressed` C7 receipts, uncommitted-event guard, opt-out handling (preserving in-app availability), uncertain receipt reconciliation without blind resend, trilingual (`en`/`hi`/`mr`) templates including `"Repair reported • please verify"` and partial-incident unresolved-case notice.
- **Fixture vs Real Evidence:** Isolated fake adapter + `VirtualClock`; zero real emails/SMS sent.
- **Required Steward Patch (A):** Review/number `docs/v4/B04/draft_migration.sql` and wire A08/A09 C7 intent producers.
- **Next Integration Gate:** `B05` (consultation delivery facts) and `B09` (notice center widget).
