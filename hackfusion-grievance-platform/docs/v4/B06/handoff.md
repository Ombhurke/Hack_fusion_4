# Integration Handoff — Ticket B06 (Response Coverage & Local Failure)

- **Ticket & Branch:** `B06` · `feat/v4-b-sprint`
- **Contract Version:** `contracts/v4` `1.0.0` (`C4ConsultationCoverageSnapshot`)
- **Changed Files:** `backend/app/features/v4_coverage/{__init__,service}.py`, `backend/tests/v4/B06/test_b06_coverage_and_local_failure.py`, `docs/v4/B06/handoff.md`
- **Behavior Delivered:** Distinct eligible-case denominator (`4/5` water, `100/100` localized branch, `unavailable` on empty cohort), never counts silence as agreement, deduplicates repeat submissions, detects localized branch failure (`X25`) without overriding dissent, routes missing-location unresolved reports to targeted human review.
