# Group 3: Orchestration Flow & Event Contracts

## Shared Correlation Model
Every cross-group workflow links events using:
- `correlation_id` — end-to-end trace identifier
- `grievance_id` — canonical grievance UUID
- `work_order_id` — optional Group 4 work-order UUID
- `execution_id` / `agent_id` — Group 3 agent execution identity

## Canonical Event Contracts
| Event | Producer | Correlation Fields |
|---|---|---|
| `agent.execution.started` | `group3.department_ai` | `correlation_id`, `execution_id`, `agent_id`, `grievance_id`, `work_order_id` |
| `agent.execution.completed` | `group3.department_ai` | `correlation_id`, `execution_id`, `agent_id`, `grievance_id`, `work_order_id` |
| `agent.execution.failed` | `group3.department_ai` | `correlation_id`, `execution_id`, `agent_id`, `grievance_id`, `work_order_id` |
| `agent.approval.requested` | `group3.approval_service` | `correlation_id`, `approval_id`, `execution_id`, `grievance_id` |
| `agent.approval.completed` | `group3.approval_service` | `correlation_id`, `approval_id`, `decision`, `actor_user_id`, `grievance_id` |

## Group 4 Integration Responsibilities
- Group 4 owns contractor registry, eligibility, nearest discovery, and work-order lifecycle.
- Group 4 passes `correlation_id`, `grievance_id`, and `work_order_id` when requesting analysis or emitting status events.
- Group 3 records recommendations and approval decisions without mutating contractor/work-order tables directly.
- n8n orchestrates cross-service triggers; the Python communication service executes email/WhatsApp/phone delivery.
