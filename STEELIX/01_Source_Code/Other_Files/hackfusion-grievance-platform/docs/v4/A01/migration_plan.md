# A01 Database Migration Ordering & Rehearsal Plan (`master @ d118e706`)

> **Stewardship Rule (Playbook pp. 4, 29):** Developer A (`jk-verified`) alone assigns sequential timestamps under `supabase/migrations/`, reviews B's draft SQL under `docs/v4/Bxx/`, and never modifies previously applied migration files or mutates hosted Supabase without explicit authorization.

---

## 1. Current Repository Migration Head (Verified on `d118e706`)
Latest files in `supabase/migrations/` (53 files total through `20261225000200`):
1. `20261224000100_hydrogen_public_info_and_policy_monitor.sql`
2. `20261224000150_qa_sprint_worker_and_governance_fixes.sql`
3. `20261224000200_admin_get_user_by_id.sql`
4. `20261224000300_people_security_classification_and_lifecycle.sql`
5. `20261224000400_phase1_rls_legal_hold_and_lifecycle_fixes.sql`
6. `20261224000500_bounded_concurrency_and_fair_scheduling.sql`
7. `20261224000600_trace_shares_and_civic_template.sql`
8. `20261224000700_admin_explorer_rls.sql`
9. `20261224000800_admin_explorer_grievance_meta_rpc.sql`
10. `20261224000900_fieldwork_tasks_and_contact_directory.sql`
11. `20261225000100_stabilization_job_and_triage_fixes.sql`
12. `20261225000200_frontend_qa_fixes.sql` **(Current HEAD)**

*(A01 itself makes **zero** database schema changes — contract package v1 is pure Python Pydantic + JSON Schema.)*

---

## 2. Planned Sequential Migration Slots (For Upcoming v4 Tickets)

All timestamps must monotonically follow `20261225000200` and stay strictly additive (`CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, `FORCE ROW LEVEL SECURITY`, explicit least-privilege grants to `authenticated` and `loksuno_service_worker`):

| Target Timestamp | Owning Ticket | Scope | Key Compatibility & Rollback Requirement |
| --- | --- | --- | --- |
| `20261226000100` | **A02** | `v4_event_inbox`, `v4_action_intents`, `v4_case_epochs` (`workflow_jobs` epoch/timer extensions) | Existing `workflow_jobs` readers continue working cleanly; add nullable/defaulted columns only. |
| `20261226000200` | **A03 / A04** | Shared incident lock / lead columns & case investigation receipts | Non-destructive columns on incident links; zero auto-merge triggers on `app.grievances`. |
| `20261226000300` | **B02 (via A)** | Proof package metadata, content-sha256 reuse index, redacted derivative ACL | Drafted in `docs/v4/B02/`, reviewed & published by A; no public buckets. |
| `20261226000400` | **A05** | 22-column contractor contracts, ward/owner mapping & versioned capacity tables | Preserve existing `A–G` `field_contact_records`; stage + atomic switch by `document_version_id`. |
| `20261226000500` | **A06 / A07** | Work-order DAG dependencies, outbound digest correlation & reply quarantine link | Separate `SENT` vs `UNCERTAIN` vs `MANUAL_COPY` constraints cleanly. |
| `20261226000600` | **B04 / B05 (via A)** | Notice logical dedup key, 7-day citizen consultation cycles & frozen C4 snapshots | Drafted by B, published by A; counter updates blocked from mutating `app.grievances.status`. |
| `20261226000700` | **A08 / B07 / A09 / B08** | C5 decision packets, independent review receipts, C6 epoch reopen & asset watch | Enforce unique active epoch constraint & non-self-approval CHECK/trigger guards. |
| `20261226000800` | **A10** | Sanitized trace export receipts & telemetry rollup cursors | Zero complainant text, GPS, or secret columns. |

---

## 3. Pre-Apply & Rollback Rehearsal Checklist (Playbook p. 29 & p. 36)
1. **Isolated Local Postgres Check:** Apply sequentially from empty baseline AND against an upgrade copy seeded with `20261225000200`.
2. **RLS Role Verification:** Test queries under:
   - Citizen JWT (`SET LOCAL ROLE authenticated; SET LOCAL request.jwt.claim.sub = '<citizen>';`)
   - Department Officer JWT (verify cross-department isolation)
   - `loksuno_service_worker` (verify least-privilege grants without `BYPASSRLS`)
3. **Down/Feature-Off Safety:** New runtime tables are additive; disabling any v4 feature flag restores prior Phase A–G code paths without rolling back DDL history.
