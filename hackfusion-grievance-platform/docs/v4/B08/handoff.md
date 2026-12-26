# Integration Handoff — Ticket B08 (Recurrence & Asset History Watch)

- **Ticket & Branch:** `B08` · `feat/v4-b-sprint`
- **Contract Version:** `contracts/v4` `1.0.0` (`C6RecurrenceOrDisputeEvent`)
- **Changed Files:** `backend/app/features/v4_recurrence/{__init__,service}.py`, `backend/tests/v4/B08/test_b08_recurrence_watch.py`, `docs/v4/B08/handoff.md`
- **Behavior Delivered:** Read-only category-bounded watch window with deterministic expiry, deduplicated qualifying match, distinguishes same-segment recurrence vs adjacent defect vs denied GPS vs expired watch, emits `C6RecurrenceOrDisputeEvent(kind="recurrence_candidate", no_fanout_reopening=True)` without mutating prior official status or inferring contractor fault.
