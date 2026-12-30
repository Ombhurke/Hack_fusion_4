# Operations intelligence, Execution Explorer and civic digital twin

File-level plan and design decisions for the Manager Agent, observability, the 3D city and browser-extension
hardening. Existing engines (grievance lifecycle, contractor assignment, work orders, communication gateway,
policy) are consumed, never reimplemented.

## Decisions

| Topic | Decision | Reason |
|---|---|---|
| Incident ledger | Append-only `manager.incident.*` rows in the existing `app.execution_events` table, folded into current state on read | No schema change; `seq_id` already gives order and a cursor |
| Incident identity | `uuid5(category : subject kind : subject id)` stored as `correlation_id` | Re-detecting the same fault updates one incident; a cleared fault that returns reopens it |
| Ledger privacy | `grievance_id` column stays NULL and the id is held in `safe_payload` | `execution_events` RLS lets a citizen read rows of their own grievance; internal fault evidence must not be exposed there |
| Audit | Every Manager operation also writes `app.append_audit_event` (including denied and failed ones) | Existing immutable audit path; its id is the audit reference |
| Scope | Visible grievances are resolved in the caller's RLS transaction; worker-only tables are then read filtered by those ids | `workflow_jobs` and tool receipts are not selectable by staff directly |
| Analysis | Deterministic rules with cited evidence; no model call | A model must not decide policy, and each statement must be reproducible |
| Real time | Cursor polling (`after` cursor, overlap window, de-duplication, back-off) | No SSE, WebSocket or Supabase realtime channel exists in the application. DEC-026 approves SSE later; the cursor contract can sit behind it |
| Location | Coordinates never leave the backend; the city shows an area label and says when no location is recorded | Privacy rule, and field crews are not GPS tracked |

## Authority levels

1. **Read-only**: detect, classify, summarise, recommend.
2. **Bounded recovery**: acknowledge, retry a job (existing `retry_job`, never forced, at most 3 per incident), stop a
   repeatedly failing job (existing `dead_letter_job`). Existing department/platform administrator checks apply.
3. **Human-authorised**: reassignment, approval override, closure and reopening are never executed here. The Manager
   records an escalation with a copy of the evidence and links to the existing authorised screen.

An uncertain provider result (`UNKNOWN` dispatch, `uncertain` tool call) is reported as uncertain. It is neither
success nor failure, and blocks retry of that case until a person reconciles it.

## Files

| Area | Files |
|---|---|
| Backend | `backend/app/features/operations_intelligence/{schemas,detection,ledger,metrics,stages,repository,service,router,controls,escalation,config_proposals}.py`; registered in `main.py`; periodic check in `jobs/workflow_worker.py` |
| Backend tests | `backend/tests/test_operations_intelligence.py`, and `..._postgres.py`, which needs a local database (`OPS_TEST_DATABASE_URL`) |
| Frontend data | `features/officer-portal/operations/{operationsApi,useOperationsFeed,replayClock,cityModel}.ts` |
| Frontend UI | `features/officer-portal/operations/*.tsx`, `cityEngine.ts` (three.js), `AgenticCommandCenterPage.tsx` |
| City maps | `operations/maps/<map>.json` and `public/city/<map>_ground.glb` (and `hazur_sahib.glb`), made by `scripts/build-city-map.mjs` from the owner's Mini Skyline models. `cityMap.ts` turns latitude and longitude into map metres; `cityBuildings.ts` draws walls, roofs and ground. Map data under ODbL: keep the credits. To add a map, add its name to the script and to `MAPS` A project of several tiles becomes one map. A map with more than 1,500 buildings draws distant tiles without small parts. |
| Street objects | The other `public/city/*.glb`, made by `scripts/build-city-assets.mjs`. Original work |
| Extension | `extension/*`, `frontend/src/features/browser-extension/ExtensionConnectPage.tsx`, `backend/app/features/browser_extension/*`, `docs/reports/browser-extension-security-qa.md` |

## API (all under `/api/v1/officer/operations`, staff or platform admin)

| Method and path | Purpose |
|---|---|
| `GET /overview` | Live Office counters, channel health, source freshness |
| `GET /incidents` | Current findings merged with the ledger |
| `POST /incidents/reconcile` | Record new, changed and cleared incidents |
| `POST /incidents/{incident_id}/actions` | Acknowledge, retry, stop, pause a channel, lower concurrency, escalate, resolve |
| `GET /briefing` | Summary, bottlenecks, SLA risk, prioritised recommendations |
| `GET /metrics?period_days=` | Twelve metrics with period and denominator |
| `GET /timeline` | Filterable unified event timeline with cursors |
| `GET /grievances/{ref}/execution` | Evidence-backed stages, traces and tool receipts |
| `GET /city` | Read model for the city |
| `GET /costs?period_days=` | Recorded provider usage. Platform administrators only |
| `GET, POST /controls` | List, start or end a pause or a lower job limit. Only platform administrators change one |
| `GET, POST /config-proposals` | List or propose AI employee changes. Administrators only |
| `POST /config-proposals/{proposal_id}/decision` | Approve, reject or roll back. Platform administrators only |

## Known boundaries

- Controls and proposals are `manager.control.*` and `manager.config_proposal.*` rows in `app.execution_events`. The newest
  row for a target decides. The worker and the senders read the controls before they send or claim work.
- ElevenLabs and browser voice sessions are stored in a local file, so no incident can be raised for them.

- `grievance_disputes`, `grievance_resolution_feedback` and `sla_escalations` are not readable by the service role, so
  they are read through the caller's own RLS transaction.
- `app.outbox_events` is readable by neither runtime role; outbox lag is reported as unavailable.
