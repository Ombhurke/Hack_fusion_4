export interface OfficerWorkspacePrefs {
  defaultQueue: 'work_queue' | 'priority_queue'
  pageSize: 10 | 20 | 50
  density: 'comfortable' | 'compact'
  slaCountdownAlerts: boolean
  emailDigestEnabled: boolean
  listPaneWidthPx?: number
}

const PREFS_STORAGE_KEY_PREFIX = 'loksuno_officer_workspace_prefs_v2'
const INBOX_STATE_KEY_PREFIX = 'loksuno_officer_inbox_state_v1'

export interface PersistedInboxState {
  selectedTrackingRef?: string | null
  scopeTab?: string
  scrollTop?: number
  search?: string
  status?: string
  department_id?: string
  category?: string
  subcategory?: string
  jurisdiction_id?: string
  priority?: string
  sort?: string
}

export const DEFAULT_OFFICER_PREFS: OfficerWorkspacePrefs = {
  defaultQueue: 'work_queue',
  pageSize: 20,
  density: 'compact',
  slaCountdownAlerts: true,
  emailDigestEnabled: false,
  listPaneWidthPx: 380,
}

function prefsStorageKey(userId?: string | null): string {
  return userId ? `${PREFS_STORAGE_KEY_PREFIX}:${userId}` : `${PREFS_STORAGE_KEY_PREFIX}:anon`
}

function inboxStateKey(userId?: string | null): string {
  return userId ? `${INBOX_STATE_KEY_PREFIX}:${userId}` : `${INBOX_STATE_KEY_PREFIX}:anon`
}

export function loadOfficerWorkspacePrefs(userId?: string | null): OfficerWorkspacePrefs {
  if (typeof window === 'undefined') return DEFAULT_OFFICER_PREFS
  try {
    const raw = window.localStorage.getItem(prefsStorageKey(userId))
    if (!raw) return DEFAULT_OFFICER_PREFS
    return { ...DEFAULT_OFFICER_PREFS, ...(JSON.parse(raw) as Partial<OfficerWorkspacePrefs>) }
  } catch {
    return DEFAULT_OFFICER_PREFS
  }
}

export function saveOfficerWorkspacePrefs(
  userId: string | null | undefined,
  prefs: OfficerWorkspacePrefs,
): boolean {
  if (typeof window === 'undefined') return false
  try {
    window.localStorage.setItem(prefsStorageKey(userId), JSON.stringify(prefs))
    return true
  } catch {
    return false
  }
}

export function loadPersistedInboxState(userId?: string | null): PersistedInboxState | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.sessionStorage.getItem(inboxStateKey(userId))
    if (!raw) return null
    return JSON.parse(raw) as PersistedInboxState
  } catch {
    return null
  }
}

export function savePersistedInboxState(
  userId: string | null | undefined,
  state: PersistedInboxState,
): void {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.setItem(inboxStateKey(userId), JSON.stringify(state))
  } catch {
    // ignore storage failures
  }
}
