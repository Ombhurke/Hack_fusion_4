# Integration Handoff — Ticket B05 (Seven-Day Citizen Rounds)

- **Ticket & Branch:** `B05` · `feat/v4-b-sprint`
- **Contract Version:** `contracts/v4` `1.0.0` (`C4ParticipantResponse`)
- **Changed Files:** `backend/app/features/v4_consultation/{__init__,service}.py`, `backend/tests/v4/B05/test_b05_citizen_rounds.py`, `docs/v4/B05/{draft_migration.sql,handoff.md}`
- **Behavior Delivered:** Durable consultation cycle per `(case_id, attempt_number)`, 4 independent UTC/IST clocks, configurable 7-day window with reminders on days 2/5/6, exact cutoff boundary (`X21`), late reply preservation & re-evaluation, day-5 substantive proof replacement opening a linked fresh round with NO silent SLA reset (`X22`), denial triggering immediate work.
- **Required Steward Patch (A):** Review/number `docs/v4/B05/draft_migration.sql` and wire A02 virtual timer wake.
