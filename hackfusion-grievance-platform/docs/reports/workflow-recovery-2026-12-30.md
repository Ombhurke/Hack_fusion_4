# Grievance workflow recovery, 30 December 2026

The path from a new grievance to the contractor stopped at several places. Causes, all checked against the code and the live database (read-only):

| Problem | Cause | Fix |
|---|---|---|
| Nothing is processed after submission | `run_project.py` never started the background worker | It starts, watches and restarts it. `--no-worker` when another computer runs it |
| Saving a backend file froze the backend | uvicorn's own reload hangs on Windows | The launcher restarts backend and worker itself, in about 10 s |
| `AttributeError`, dispatch step | It read `policy_version`; the field is `version_tag`. The same bug was in the AI employee's work step | Both fixed |
| `NameError`, planning step | Not in any version on GitHub. The worker that crashed ran the unpushed commit `f2df124` | This code passes the step. Push or drop that commit |
| Planning would crash next | The live database no longer has `v4_contractor_providers` and `v4_contractor_contracts` | Without the registry, a case has no verified contract and uses approved contacts |
| AI-proposed officer cannot be approved | Wrong argument name, and the approval routes had been removed | Fixed and restored (DEC-044) |
| No button to approve a work order | Removed when the tab became read-only | Card in Final Review |
| WhatsApp approval, contractor photo upload and viewing, voice intake, status and eligibility | Calls that did not fit the functions they use | Fixed |

A crash in the worker now logs its file and line, without complaint text. `tests/test_workflow_call_contracts.py` checks every call in the server against the function it calls.

Checked with the real worker on a local database with synthetic cases: investigation, planning, officer proposal and approval, work order approval, dispatch preparation, the wake-up after no reply, and retry of a failed job. Not checked: real email, WhatsApp or phone delivery, and anything on the live database.

Still open: the failed live jobs need a retry; department D022 has no published AI employee (4 cases) and only D002 has a mailbox and officers; Twilio calls are off; Meta templates wait for review. `HACKFUSION_STRICT_PROFILE` can stay on: allow-listed WhatsApp numbers work with it.
Seen in passing, not fixed: three report exports (pivot, trends, scorecards) use field names that no longer exist.
