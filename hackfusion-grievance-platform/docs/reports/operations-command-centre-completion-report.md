# Operations command centre: completion report

30 December 2026. Manager Agent, observability, 3D civic city and browser extension.

The first part is in commit `d71d34b`. The Olostep and remaining Dev C work is not committed. Nothing is deployed. One permission-only migration file was added and has not been run on the hosted
database, which was only read.
All checks used a local database built from the repository's migrations and filled with synthetic records.
**No part is "Live verified"**, because the hosted database holds almost no operational data.

| Area | Status |
|---|---|
| Manager Agent | Integration verified (local) |
| Observability and Execution Explorer | Integration verified (local) |
| 3D city and 2D map | Integration verified (local). Uses the owner's model of the Hazur Sahib area |
| Browser extension | Integration verified (local, Chrome). Reading photos with a real AI provider: not run |
| WhatsApp, voice, Gmail and SMTP delivery | Blocked by dependency: not configured. Shown as unavailable |

## 1. Audit findings
- Operational records were spread over many tables with no single view, and no incident record existed.
- The old twin showed nine fixed stations for one grievance, built from simple shapes, with no city assets.
- No SSE, WebSocket or realtime channel exists (DEC-026 plans SSE).
- The extension API was open to anyone, and the extension could read every website. See the extension report.

## 2. Reused
Grievance, contractor, work-order, approval and evidence records; `DepartmentOperationsService` for retry and stop;
`append_audit_event`; the shared event envelope; the nine-stage mapper; signed evidence links; agent registry and
integration status; redaction, file-signature and rate-limit helpers; the officer guard, shell and UI kit.

## 3. Files added
- `backend/app/features/operations_intelligence/` (9 files)
- `backend/tests/test_operations_intelligence.py`, `test_operations_intelligence_postgres.py`
- `frontend/src/features/officer-portal/operations/` (city, panels, feed, replay, tests)
- `frontend/public/city/` (street objects, streets and shrine as GLB, with the map credits), made by `frontend/scripts/build-city-assets.mjs` and `build-nanded-city.mjs`
- `frontend/src/features/browser-extension/ExtensionConnectPage.tsx`
- `extension/api.js`, `config.js`, `session.js`, `tests/extension.test.js`
- `docs/architecture/operations-intelligence-and-civic-twin.md`, this report, the extension report and screenshots

## 4. Files modified
- Backend: `main.py`, `jobs/workflow_worker.py`, `department_ai/action_policy_and_execution.py` and `phase4_approval_repository.py` (approval requests stay open 36 hours, DEC-036), `browser_extension/router.py` and `service.py`, `test_browser_extension.py`
- Frontend: `App.tsx`, `AgenticCommandCenterPage.tsx` (rewritten), `agenticApi.ts`, `vite.config.ts`
- Extension: `manifest.json`, `background.js`, `content.js`, `sidepanel.*`, `vault.js`, `README.md`
- `docs/planning/decision-log.md`: DEC-034 and DEC-035, both approved by the owner on 30 December 2026

## 5. Database changes
No table or column changes. `20261230000200_fix_ai_action_approvals_update_grant.sql` adds the missing permission for deciding
AI approvals, limited to the outcome columns. The hosted database already has a wider one. Incidents are appended to the existing `app.execution_events` table. The running worker will start writing those
rows once this code is deployed.

## 6. API contracts
New, staff only: fifteen routes under `/api/v1/officer/operations` (listed in the architecture document).
Consumed: officer attachments and evidence links, contractor assignments, `/officer/ai/registry`, `/officer/ai/integration-status`.
**Breaking:** `/extension/extract-document` and `/map-fields` now need a sign-in.

## 7. Event contracts
Consumed as recorded: `grievance.*`, `agent.execution.*`, `agent.tool.*`, `agent.approval.*`, `contractor.*`, `work_order.*`,
`EVIDENCE_*`, `community.*`, `resolution.*` and message records. Added: `manager.incident.*`. Unknown types are listed but not animated.

## 8. Manager Agent
Seventeen incident types from fixed rules, each with evidence, a stable identity, history and an audit reference. A repeated
fault updates one incident; a returning fault reopens it. Officers can acknowledge and escalate. Only administrators can
retry or stop a job, at most three times. An uncertain message or call blocks retry. Escalation stores the evidence and
links to the authorised page; the agent cannot approve, reject, close or reassign.

## 9. Observability
Live figures with source age; 18 stages that say "No record" when nothing is recorded; redacted traces and tool receipts; a
timeline with ten filters; replay with play, pause, step, speed, scrub and stage jump; twelve metrics with period and sample size.

## 10. 3D city
One city for all categories, with clustering, eight filters, city and case views, highlighted pipes, roads, poles and drains,
inspectable objects, layers, fullscreen, keyboard control and a working 2D map. Records have no coordinates, so cases are
grouped by recorded area, and the screen says positions are illustrative. Crews appear only while work is recorded as in progress.

Measured with 58 cases on integrated AMD graphics: 656,000 triangles and 314 draw calls; 7 ms per frame while turning
(21 ms at the 95th percentile); nothing drawn while still; memory unchanged after six reopenings.

## 11. Extension
Sixteen findings fixed, seven items open: `docs/reports/browser-extension-security-qa.md`.

## 12. Tests
| Check | Before | After |
|---|---|---|
| Backend suite | 47 failed | The same 47 failed, 1,132 passed, 46 skipped (13 of these need the local database, next row) |
| Local-database tests (run separately) | none | 13 passed, on a database rebuilt from the migrations |
| Frontend suite with extension tests | 54 failed, 400 passed | The same 54 failed, 458 passed |
| Backend lint | 924 problems | 922 |
| Frontend lint | 26 problems | 26, none in new files |
| TypeScript | pass | pass |
| Accessibility scan (axe, WCAG 2.1 A/AA) | not run | 0 problems on 6 views at desktop and phone width |
| Interface checks in Chrome | none | 17 of 17 |
| Extension checks in Chrome | none | 14 of 14 |

The backend suite ran on the final code. The frontend suite ran before two last display changes (a replay notice and the
stage connector); types, lint, build, the affected tests and the browser checks were repeated after them.

Security: no private `.env` value in the changed files or the built site, and the CI secret scan is clean. No dependency was
added. A dependency vulnerability audit was not run.

## 13. Builds
Frontend production build passes. 3D code loads only when the city opens. The backend has no build step.

## 14. Screenshots
Real interface, synthetic data, in `docs/reports/operations-command-centre/`: city, case view, replay, fullscreen, 2D map,
Manager Agent, Execution Explorer, metrics, confirmed incidents, escalation packet, proposals and usage.

## 15. Integration verification
A row inserted in the local database reached the open page by itself. Replay sent no write requests. An officer saw only their
department's cases, another department's case returned "not found", and a citizen was refused. A retry went through the
existing service and was audited. Reloading rebuilt the same view.

## 16. Known limitations
- The approved reference image was never available. The owner's model of the Hazur Sahib area replaced the first design.
- Screens update by polling every 10 seconds, not by push.
- `/officer` needs a department assignment, so a platform administrator without one cannot open the page. This is existing behaviour.
- For platform administrators, routing, feedback and dispute history is not readable and is reported as such.
- Incident time limits (for example 72 hours without activity) are engineering defaults, except the 36 hours for evidence review and approvals, set by the owner.
- A reader sees at most 5,000 grievances in scope and 300 in the city, with a notice when limited.
- New interface text is English only.

## 17. Waiting on other modules
WhatsApp, voice, Gmail and SMTP configuration; the SSE channel (DEC-026); worker access to `app.outbox_events`.

## Addition: government policy monitor with Olostep
Added to the existing policy monitor (DEC-037). Status: tested with a simulated Olostep, and **one live search was made on
30 December 2026** with the owner's key: two notices found, one waiting for review, 15 credits. The query held no personal data.
The key is only in the git-ignored `.env`. The background check now waits for each source's own interval; before, it contacted
every source in every loop. Review items are kept in memory and are lost when the API restarts. See the runbook, section 5.

## Addition: the remaining Dev C items
All built. Status: integration verified (local, synthetic data). No migration was needed.

| Plan item | Result |
|---|---|
| C0 policy version and budgets | Policy version on cases, executions and packets. An incident when a provider budget is used up |
| C1 channel incidents | Separate incidents for a lost or stale mailbox, failed WhatsApp media, refused credentials, undelivered messages and calls without an outcome. Each names its owner and correction |
| C1 safe remediation | Pause a channel or lower AI job concurrency, 15 to 240 minutes, platform administrator only (DEC-038). The worker and senders obey it |
| C1 escalation packets | Policy version, attempts, evidence, dissent, blockers, earlier deadline, next permitted action and an independent reviewer. One packet per level (DEC-040) |
| C1 configuration proposals | Propose, approve, reject and roll back (DEC-039) |
| C2 cost counters | Recorded requests, tokens, WhatsApp cost and calls. A missing price is shown as missing, not as zero |
| C3 city | Taluka filter, multi-select, a layer for each grievance type. Purple squares are incidents that a person confirmed; circles only mean "close together" |
| C4 extension | A labelled text file is read in the browser and nothing is sent |

The plan's acceptance test passes on the local database: failed media, a lost mailbox and an uncertain call give three separate
incidents with exact IDs, a second check repeats nothing, the pause stays within its limit, one packet is linked once, roles are
enforced and no other department's data appears.

| Check, on the current commit | Before | After |
|---|---|---|
| Backend suite | 47 failed | The same 47 failed, 1,163 passed, 51 skipped |
| Local-database tests | 13 passed | 18 passed |
| Frontend suite with extension tests | 54 failed | The same 54 failed, 477 passed. One more test, in an untouched file, failed once under load and passed 3 of 3 times alone |
| Types, production build, accessibility scan | pass | pass, 0 accessibility problems on 12 views |

Limits:
- ElevenLabs and browser voice sessions are kept in a local file, not the database, so the Manager Agent cannot see them.
- A pause stops new sends. It cannot recall a message or call that has already left.
- The city's group view compares cases. It offers no bulk decision on purpose.
- PDF and photo reading still needs the server.

## Addition: the real Hazur Sahib area instead of the made-up city
The owner supplied a 3D model of about 600 by 600 m around Hazur Sahib, Nanded (`hazur-sahib.3mf`). It replaces the invented city
in 3D and 2D, in true metres.

- **From the model:** the outlines and heights of 905 buildings, the streets, pavements and terrain, and the shrine with its enclosure.
- **Added and illustrative:** all colours, windows, shop fronts, roof objects, trees, vehicles and people. The source has no photos.
- Routes, pipes and power lines follow the real streets. That is a drawing: no utility map or navigation data exists.
- **Grievance places are still illustrative.** Records hold an area name, not coordinates, so cases from anywhere appear inside
  these streets. The screen says so. No case is placed inside the shrine. A filter no longer moves an area or a department.
- Department offices and the operations office are ordinary buildings chosen as stand-ins.
- The licence allows changes and public display when the credits are shown. They are linked in the city and kept in
  `public/city/NANDED-CREDITS.txt` and `nanded-sources.json`. Keep both files.
- Rebuild: from `frontend/`, `node scripts/build-nanded-city.mjs <path to the 3MF>`. The source file is not in the repository.
- Checks: 58 tests of this page pass, no new failure in the full frontend suite (483 passed), production build passes, 0 accessibility
  problems on 12 views, and clicks on buildings, streets and the shrine work in Chrome.

## 18. Remaining work
1. Owner: approve the remaining incident time limits.
2. Verify with real operational data after deployment.
3. Existing: the 47 backend and 54 frontend failures. They are the same tests with and without this work.
4. Existing: seven WhatsApp and Twilio tables exist in the hosted database but not in the migrations, and
   `20261228001100_meta_cloud_provider_reconciliation.sql` failed on my local rebuild, which used stand-ins for those tables.
5. Owner: decide whether to narrow the hosted approvals permission to the same columns. It currently covers the whole table.
6. `AgenticDigitalTwin3D.tsx` and `digitalTwinStations.ts` are no longer used. They were left in place for the owner to remove.
7. Translate the new screens to Hindi and Marathi.
