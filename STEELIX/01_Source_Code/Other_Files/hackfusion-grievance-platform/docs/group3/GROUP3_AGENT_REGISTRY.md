# Group 3: Agent Registry & Capability Matrix

## Registered Agent Source of Truth
All displayed agents come directly from PostgreSQL:
- `app.department_agents` — unique ID, display name, description, status, department mapping.
- `app.agent_tool_grants` — allowed operations (`allow` / `require_approval`).
- `app.department_ai_runs` — real completed, failed, running, waiting-for-approval run counts and latest activity timestamp.

## Health Derivation (`_derive_agent_health`)
- **`disabled`**: Agent disabled, paused, archived, or inactive.
- **`idle`**: Active agent with `0` executions recorded.
- **`degraded`**: Active agent with failure rate `>= 25%`.
- **`healthy`**: Active agent with failure rate `< 25%`.

## Intelligence Capabilities (Honest Runtime Status)
| Capability | Module | Status Source |
|---|---|---|
| Grievance Classification | `app.features.department_ai.classification_service` | `LLM_API_KEY` / `GEMINI_API_KEY` |
| Priority & Urgency Analysis | `app.features.priority_intelligence` | `DATABASE_URL` |
| Duplicate Grievance Detection | `app.features.department_ai.historical_case_retrieval` | `DATABASE_URL` |
| SLA Monitoring Intelligence | `app.features.department_ai.proactive_monitoring` | `DATABASE_URL` |
| Department Coordination Recommendations | `app.features.department_ai.supervisor_coordination_service` | `LLM_API_KEY` / `GEMINI_API_KEY` |
| Communication Intelligence | `app.features.ai_support.langgraph_agent` | `LLM_API_KEY` / `GEMINI_API_KEY` |
| Resolution Verification Intelligence | `app.features.department_ai.cnn_image_evaluator` | `LLM_API_KEY` / `GEMINI_API_KEY` |

Every capability reports `operational`, `unavailable_missing_config`, or `planned` dynamically from server configuration — never fabricated.
