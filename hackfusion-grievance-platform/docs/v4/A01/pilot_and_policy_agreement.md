# A01 Pilot Configuration, Decision Authority & Policy Agreement (Proposal for B01 Sign-Off)

> **Baseline:** `master @ d118e706` · **Contract Package:** `contracts/v4` (`1.0.0`) · **Playbook Reference:** pp. 6, 26, 33–35.

---

## 1. Pilot City, Zones & Synthetic Isolation Defaults
- **Synthetic Pilot City:** `SIM-CITY` (used strictly in automated contract/workflow tests and demo harnesses; never uploaded to live municipal databases).
- **Synthetic Wards / Service Zones:** `W01` through `W08` across four seeded departments matching `LokSuno_Contractors_Synthetic.xlsx` (`72` rows) and `configure_four_demo_employees.py`:
  - `D001` — Public Works Department (`POTHOLE`, `RESURFACE`) — AI persona: *Road & Infrastructure Coordinator*
  - `D002` — Water Supply Department (`PIPE_LEAK`, `VALVE_REPAIR`) — AI persona: *Water Service Coordinator*
  - `D003` — Sanitation Department (`WASTE_PICKUP`, `DRAIN_CLEAR`) — AI persona: *Sanitation Coordinator*
  - `D005` — Electricity Distribution Department (`STREETLIGHT`, `POLE_REPAIR`) — AI persona: *Electrical Service Coordinator*
- **Reference Virtual Clock:** `2026-12-25 09:00:00 IST` (`Asia/Kolkata`, `contracts.v4.common.PILOT_FREEZE_INSTANT`).
- **Authorized Production Cutover Gate:** Replacing synthetic fixtures with municipal records requires custodian provenance, ward/owner mapping validation, isolated staging verification with delivery disabled, and explicit officer sign-off (Playbook p. 35).

---

## 2. Canonical States & Authoritative Category Policy
- **Canonical `app.grievances.status` Values (from `app/features/status_transitions/schemas.py`):**
  `DRAFT`, `SUBMITTED`, `TRIAGE_PENDING`, `NEEDS_CLARIFICATION`, `ASSIGNED`, `IN_PROGRESS`, `RESOLUTION_PENDING_REVIEW`, `RESOLVED`, `REOPENED`, `CLOSED`.
- **Category Master Precedence (`AGENTS.md` + `docs/AGENTS.md`):**
  - `app.category_master` owns SLA days, default priority, department mapping, `sensitive`, `identity_hiding`, and `auto_resolution_allowed`.
  - Model confidence (`CONFIDENCE_REVIEW_THRESHOLD = 0.7`) can **never** override `sensitive`, `identity_hiding`, missing mandatory proof (`C3`), or `R00–R07` blockers.
  - Sensitive grievances and physical work cannot auto-resolve or auto-close (`R01`, `R09`).

---

## 3. Shared Ordered Decision Hierarchy (`R00`–`R10`, `R99` — Playbook p. 26)
Backend (`A08`) evaluates in exact order, returns all active blockers, and commits only the highest-priority rule inside a version-locked transaction:
1. `R00` Scope — Wrong scope, obsolete epoch, or stale/modified packet digest (`409` / refresh required)
2. `R01` Risk — Urgent, sensitive, or identity-restricted -> human queue only
3. `R02` Owner — Missing valid authority or mandatory task owner
4. `R03` Proof — Pending, incomplete, contradictory, or unavailable evidence (`C3`)
5. `R04` Dissent — Recorded correction/denial keeps case open (`C4`)
6. `R05` Waiting — Active consultation or service observation window before cutoff
7. `R06` Review — Missing, expired, or conflicted independent review (`C5`)
8. `R07` Silence — Non-response recorded separately from unreachable; requires explicit scoped approval
9. `R08` Digital — Only permitted non-sensitive routine digital action with read-back (`AI_SYSTEM`)
10. `R09` Physical — Sufficient proof + all gates + explicit authorized human decision
11. `R10` / `R99` — Ready for approval or unsupported fallback -> human reviewer (never silent rejection)

---

## 4. Proposed Citizen Verification Round & Feature Flag Defaults
- **Consultation Timing Defaults (pending policy owner confirmation):** `7` calendar days from verified notice + accessible proof link; reminders on days `2`, `5`, and `6`; page reload never resets deadline; authoritative server receipt time governs ties.
- **Safety / Feature Flags Defaulting `false`:**
  - Live external connectors (`mcp`, `webhook`, external contractor dispatch without verified Gmail credentials -> falls back cleanly to `MANUAL_COPY`)
  - `proactive_monitoring_enabled = false`
  - `enable_cnn_image_similarity = false`
  - `LOKSUNO_AI_SUPPORT_PUBLIC_INFORMATION_LOOKUP_ENABLED = false` (and all Hydrogen monitor/publish/notify flags default `false` in code)
