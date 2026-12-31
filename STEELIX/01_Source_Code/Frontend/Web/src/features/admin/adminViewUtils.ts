export type AdminOperationsViewKey =
  | 'overview'
  | 'manager'
  | 'executions'
  | 'delivery'
  | 'integrations'
  | 'policy_monitor'

export function normalizeOperationsView(raw?: string | null): AdminOperationsViewKey {
  const key = (raw ?? '').trim().toLowerCase()
  switch (key) {
    case 'manager':
    case 'onboarding':
      return 'manager'
    case 'executions':
    case 'ops_control':
      return 'executions'
    case 'delivery':
    case 'outbox_i3':
      return 'delivery'
    case 'integrations':
    case 'open311_i1':
      return 'integrations'
    case 'policy_monitor':
    case 'policy-monitor':
      return 'policy_monitor'
    case 'overview':
    default:
      return 'overview'
  }
}

export type GovernanceViewKey = 'permissions' | 'retention' | 'holds' | 'suppressions'

export function normalizeGovernanceView(raw?: string | null): GovernanceViewKey {
  const key = (raw ?? '').trim().toLowerCase()
  switch (key) {
    case 'retention':
    case 'retention_p8':
      return 'retention'
    case 'holds':
    case 'legal-holds':
      return 'holds'
    case 'suppressions':
      return 'suppressions'
    case 'permissions':
    case 'access_p6':
    default:
      return 'permissions'
  }
}
