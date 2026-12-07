/**
 * Shared agent-to-portal drafting bridge and persistent citizen preference memory.
 * Enables LokSuno Sahayak to store reusable citizen area/taluka details for future
 * drafts and pre-fill every Raise Grievance input (including confirmed GPS & photos).
 */

import type { IncidentDurationCode } from '../../types/citizen'

export const CITIZEN_MEMORY_STORAGE_KEY = 'loksuno_sahayak_citizen_memory_v1'
export const AGENT_PREFILL_STORAGE_KEY = 'loksuno_sahayak_prefill_v1'
export const AGENT_DRAFT_READY_EVENT = 'loksuno:agent-draft-ready'
export const OPEN_NEW_GRIEVANCE_EVENT = 'loksuno:open-new-grievance'

const MAX_SERIALIZED_TOTAL_BYTES = 3_500_000

export interface StoredCitizenDraftMemory {
  jurisdictionId?: string
  talukaName?: string
  locality?: string
  lastAddress?: string
  updatedAt: string
}

export interface AgentGpsPayload {
  latitude: number
  longitude: number
  accuracyMetres: number | null
  capturedAt: string
  displayAddress?: string | null
}

export interface SerializedAgentAttachment {
  name: string
  type: string
  lastModified: number
  dataUrl: string
}

export interface AgentFilledGrievanceDraft {
  createdAt: string
  source: 'sahayak_agent'
  title: string
  description: string
  categoryName: string
  categoryId: string
  categoryHint?: string
  departmentHint?: string
  jurisdictionId: string
  talukaName?: string
  locality: string
  incidentDate?: string
  incidentDuration?: IncidentDurationCode | ''
  referenceNumber?: string
  desiredOutcome?: string
  confirmedRouting: boolean
  gpsLocation?: AgentGpsPayload | null
  serializedFiles?: SerializedAgentAttachment[]
}

let inMemoryStagedFiles: File[] = []

function resolveMemoryBucketKey(userKey?: string | null): string {
  const clean = userKey?.trim()
  return clean && clean.length > 0 ? clean : 'default'
}

export function loadCitizenDraftMemory(userKey?: string | null): StoredCitizenDraftMemory | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.localStorage.getItem(CITIZEN_MEMORY_STORAGE_KEY)
    if (!raw) return null
    const map = JSON.parse(raw) as Record<string, StoredCitizenDraftMemory>
    const key = resolveMemoryBucketKey(userKey)
    return map[key] ?? map.default ?? null
  } catch {
    return null
  }
}

export function saveCitizenDraftMemory(
  patch: Partial<StoredCitizenDraftMemory>,
  userKey?: string | null,
): StoredCitizenDraftMemory {
  const nowIso = new Date().toISOString()
  const existing = loadCitizenDraftMemory(userKey)
  const merged: StoredCitizenDraftMemory = {
    ...(existing ?? {}),
    ...patch,
    updatedAt: nowIso,
  }
  if (typeof window !== 'undefined') {
    try {
      const raw = window.localStorage.getItem(CITIZEN_MEMORY_STORAGE_KEY)
      const map: Record<string, StoredCitizenDraftMemory> = raw ? JSON.parse(raw) : {}
      const key = resolveMemoryBucketKey(userKey)
      map[key] = merged
      if (key !== 'default') {
        map.default = merged
      }
      window.localStorage.setItem(CITIZEN_MEMORY_STORAGE_KEY, JSON.stringify(map))
    } catch {
      // Ignore storage quota / disabled localStorage
    }
  }
  return merged
}

async function serializeFilesForReload(files: File[]): Promise<SerializedAgentAttachment[]> {
  if (typeof FileReader === 'undefined' || files.length === 0) return []
  const results: SerializedAgentAttachment[] = []
  let runningBytes = 0
  for (const file of files) {
    if (runningBytes + file.size > MAX_SERIALIZED_TOTAL_BYTES) {
      continue
    }
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result ?? ''))
        reader.onerror = () => reject(new Error('read_failed'))
        reader.readAsDataURL(file)
      })
      if (dataUrl) {
        runningBytes += file.size
        results.push({
          name: file.name,
          type: file.type || 'image/jpeg',
          lastModified: file.lastModified || Date.now(),
          dataUrl,
        })
      }
    } catch {
      // Skip non-readable file for reload persistence; still preserved in inMemoryStagedFiles
    }
  }
  return results
}

function dataUrlToFile(item: SerializedAgentAttachment): File | null {
  try {
    const parts = item.dataUrl.split(',')
    if (parts.length !== 2) return null
    const binary = atob(parts[1])
    const len = binary.length
    const bytes = new Uint8Array(len)
    for (let i = 0; i < len; i += 1) {
      bytes[i] = binary.charCodeAt(i)
    }
    return new File([bytes], item.name, {
      type: item.type || 'image/jpeg',
      lastModified: item.lastModified || Date.now(),
    })
  } catch {
    return null
  }
}

export interface PublishPrefillResult {
  totalRequested: number
  stagedInMemoryCount: number
  persistedReloadCount: number
  failedFiles: { name: string; reason: string }[]
}

export async function publishAgentPrefillDraft(
  draft: AgentFilledGrievanceDraft,
  files: File[] = [],
): Promise<PublishPrefillResult> {
  inMemoryStagedFiles = [...files]
  const serializedFiles = await serializeFilesForReload(files)
  const serializedNames = new Set(serializedFiles.map((f) => f.name))
  const failedFiles: { name: string; reason: string }[] = []
  for (const file of files) {
    if (!serializedNames.has(file.name) && typeof window === 'undefined') {
      failedFiles.push({ name: file.name, reason: 'Could not stage file for form handoff.' })
    }
  }
  const payload: AgentFilledGrievanceDraft = {
    ...draft,
    serializedFiles: serializedFiles.length > 0 ? serializedFiles : undefined,
  }
  if (typeof window !== 'undefined') {
    try {
      window.sessionStorage.setItem(AGENT_PREFILL_STORAGE_KEY, JSON.stringify(payload))
    } catch {
      // If attachments exceed sessionStorage quota, persist form fields without serialized bytes
      try {
        window.sessionStorage.setItem(
          AGENT_PREFILL_STORAGE_KEY,
          JSON.stringify({ ...draft, serializedFiles: undefined }),
        )
      } catch {
        // Ignore
      }
    }
    window.dispatchEvent(new CustomEvent(AGENT_DRAFT_READY_EVENT, { detail: payload }))
  }
  return {
    totalRequested: files.length,
    stagedInMemoryCount: inMemoryStagedFiles.length,
    persistedReloadCount: serializedFiles.length,
    failedFiles,
  }
}

export function peekAgentPrefillDraft(): AgentFilledGrievanceDraft | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.sessionStorage.getItem(AGENT_PREFILL_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<AgentFilledGrievanceDraft>
    if (parsed.source !== 'sahayak_agent' || typeof parsed.title !== 'string') {
      return null
    }
    return parsed as AgentFilledGrievanceDraft
  } catch {
    return null
  }
}

export function consumeAgentPrefillFiles(draft?: AgentFilledGrievanceDraft | null): File[] {
  if (inMemoryStagedFiles.length > 0) {
    const copy = [...inMemoryStagedFiles]
    inMemoryStagedFiles = []
    return copy
  }
  const sourceDraft = draft ?? peekAgentPrefillDraft()
  if (!sourceDraft?.serializedFiles?.length) return []
  return sourceDraft.serializedFiles
    .map(dataUrlToFile)
    .filter((f): f is File => f !== null)
}

export function clearAgentPrefillDraft(): void {
  inMemoryStagedFiles = []
  if (typeof window !== 'undefined') {
    try {
      window.sessionStorage.removeItem(AGENT_PREFILL_STORAGE_KEY)
    } catch {
      // Ignore
    }
  }
}

export function requestCitizenPortalNewGrievance(
  onNavigateRoute?: (route: string) => void,
): void {
  if (typeof window === 'undefined') return
  const evt = new CustomEvent(OPEN_NEW_GRIEVANCE_EVENT, { cancelable: true })
  window.dispatchEvent(evt)

  // If CitizenPortal is mounted at /portal and handled the SPA transition via preventDefault(), stay in-SPA
  if (evt.defaultPrevented) {
    return
  }

  const target = '/portal?view=new_grievance'
  if (onNavigateRoute) {
    onNavigateRoute(target)
    return
  }
  window.location.assign(target)
}
