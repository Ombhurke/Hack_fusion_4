# LokSuno Hydrogen: Public Information Search & Policy Monitoring Runbook

## 1. Reversible Feature Flags (All Default `false`)
Configured under `AiSupportSettings` (`env_prefix="LOKSUNO_AI_SUPPORT_"`):

| Env Var | Default | Purpose | Kill-Switch Effect |
| --- | --- | --- | --- |
| `LOKSUNO_AI_SUPPORT_PUBLIC_INFORMATION_LOOKUP_ENABLED` | `false` | Enables external `google-genai` grounded web search & URL context inside `public_information_search` | Setting `false` immediately stops all outbound Gemini Search API calls and serves safe official-portal guidance without blocking grievance drafting. |
| `LOKSUNO_AI_SUPPORT_POLICY_MONITORING_ENABLED` | `false` | Enables conditional polling (`ETag` / `If-Modified-Since`) of Maharashtra GR & Nanded notices | Setting `false` skips background polling while leaving existing review items intact. |
| `LOKSUNO_AI_SUPPORT_POLICY_PUBLICATION_ENABLED` | `false` | Permits reviewer approval to publish/schedule versioned approved policy knowledge | Setting `false` blocks publication/mutation while allowing human inspection of diffs and rollbacks. |
| `LOKSUNO_AI_SUPPORT_POLICY_NOTIFICATIONS_ENABLED` | `false` | Queues once-per-version alerts to authorized officers and opt-in subscribers | Setting `false` records alerts with `status="suppressed_by_flag"` and sends zero external alerts. |

## 2. Emergency Kill-Switch & Rollback Procedure
1. **Disable Live Search Immediately**: Set `LOKSUNO_AI_SUPPORT_PUBLIC_INFORMATION_LOOKUP_ENABLED=false` and restart the API worker (or inject updated env config). Citizens continue receiving local RAG guidance, personal grievance tracking, and drafting flows uninterrupted.
2. **Rollback a Published Policy Knowledge Version**:
   - Via UI: `Admin -> Operations -> Policy Monitor -> Rollback Published Version`
   - Via API: `POST /api/v1/public-info/policy-monitor/reviews/{review_id}/rollback` with reviewer Bearer token and `{"reason": "<reason>"}`.
   - The previous active version is atomically restored without deleting audit history.

## 3. Privacy & Security Safeguards
- Only sanitized query structures (`topic`, `scheme_or_service`, `jurisdiction`, `locale`, `resolved_date_ist`, validated HTTPS official URL targets) may pass to `GoogleGenAIPublicSearchProvider`.
- Names, phone numbers, Aadhaar, PAN, IFSC, bank numbers, `LS-` grievance refs, private/localhost IPs, exact GPS coordinates, raw voice audio, and conversation history are scrubbed and blocked at the provider boundary (`PrivacyBoundaryError`).
- `url_context` only accepts HTTPS URLs verified against SSRF and `.gov.in` / `.nic.in` / allowlisted hosts (`LOKSUNO_AI_SUPPORT_PUBLIC_INFO_ALLOWED_HOSTS`).
- External text and `search_entry_point` metadata are never injected as raw HTML; only sanitized search query chips are rendered.

## 4. Operational Limits & Alerts
- Interactive timeout budget: `12.0s` (`LOKSUNO_AI_SUPPORT_PUBLIC_INFO_TIMEOUT_SECONDS`), max `1` transient retry within remaining budget, honoring `Retry-After` only when feasible inside budget.
- Per-turn bound: max `2` public provider requests (`LOKSUNO_AI_SUPPORT_PUBLIC_INFO_MAX_REQUESTS_PER_TURN`).
- Rate limits & concurrency: semaphore cap (`4`), per-user (`6/min`), global (`40/min`), plus automatic circuit breaker (`threshold=3`, `cooldown=30s`).
- Live Gemini web search verification requires authorized credentials in `GEMINI_API_KEY` / `LLM_API_KEY`; automated CI/QA suites exercise deterministic fakes and mock responses without unapproved external calls.

## 5. Finding notices with Olostep
Olostep feeds the existing policy monitor. There is no second monitor, review queue or version list.

1. A reviewer presses **Find notices** on a registered official source.
2. LokSuno sends Olostep fixed search words (source name, notice type, year) limited to that site. No citizen, case or typed text is sent.
3. Each new result on the same official site is read, directly when possible and through Olostep when not.
4. Fixed rules read the title, issuing authority, publication and effective dates, extract and document hash. Missing dates stay missing.
5. The notice enters the normal review as new, updated or withdrawn. A person decides. A missing page never revokes a policy.

| Env Var | Default | Purpose |
| --- | --- | --- |
| `OLOSTEP_API_KEY` | empty | Server-side key |
| `LOKSUNO_AI_SUPPORT_POLICY_OLOSTEP_ENABLED` | `false` | Turns the search on. `POLICY_MONITORING_ENABLED` must also be on |
| `LOKSUNO_AI_SUPPORT_POLICY_OLOSTEP_MAX_NOTICES` | `5` | New notices per search |
| `LOKSUNO_AI_SUPPORT_POLICY_OLOSTEP_DAILY_CREDIT_LIMIT` | `100` | A search costs 15 credits, a page read 1 (documented prices, 30 Dec 2026) |
| `LOKSUNO_AI_SUPPORT_POLICY_LAB_DATASET_AUTHORITATIVE` | `true` | While on, web notices can be reviewed or rejected but not published |

Limits: reviews, published versions and the credit count are held in memory by one API process and are lost on restart. This was
already so for the monitor. Because the worker has its own memory, searches are started by a reviewer, not on a timer.
