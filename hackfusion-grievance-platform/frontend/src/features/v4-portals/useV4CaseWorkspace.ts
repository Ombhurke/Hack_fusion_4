/**
 * B09 real case-scoped API consumer for existing citizen/officer/supervisor/admin hosts.
 * Zero hardcoded LS-SIM fixtures; zero client-side role toggles; stale-response protected.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

export type ServerVerifiedV4Role = 'citizen' | 'officer' | 'supervisor' | 'admin'

export type V4WorkspaceFetchStatus =
  | 'idle'
  | 'loading'
  | 'ready'
  | 'empty'
  | 'forbidden'
  | 'unavailable'
  | 'stale'
  | 'failed'

export interface V4WorkspaceCapabilities {
  canUploadProof: boolean
  canSubmitConsultation: boolean
  canViewNotices: boolean
  canViewCoverage: boolean
  canSubmitReview: boolean
  canViewRecurrence: boolean
  canManageWorkOrder?: boolean
  disabledReason?: string | null
}

export interface V4WorkspaceWorkOrderView {
  taskId: string
  planId: string
  title: string
  workCode: string
  status: string
  taskRevision: number
  officerReviewed: boolean
  owningOfficerId: string | null
  responsiblePartyId: string | null
  dueIso: string | null
  blockerReasons: string[]
  deliveryOverrideNotice?: string | null
}

export interface V4WorkspaceCasePayload {
  caseId: string
  trackingRef: string
  epoch: number
  revision: number
  officialStatus: string
  role: ServerVerifiedV4Role
  ownerLabel: string | null
  blockerSummary: string | null
  nextPermittedAction: string | null
  slaDueIso: string | null
  consultation?: {
    cycleId: string
    evidenceVersion: number
    officialSlaDueIso: string
    acknowledgementDueIso: string
    committedCompletionIso: string
    citizenDueIso: string
  } | null
  proofPackage?: {
    packageId: string
    version: number
    attemptNumber?: number
    cycleId?: string | null
    requiresPhoto?: boolean
    consultationDueIso?: string | null
  } | null
  workOrder?: V4WorkspaceWorkOrderView | null
  capabilities?: V4WorkspaceCapabilities | null
}

export interface V4CaseWorkspaceState {
  status: V4WorkspaceFetchStatus
  data: V4WorkspaceCasePayload | null
  errorMessage: string | null
  httpStatus: number | null
  reload: () => void
}

const _DEFAULT_ORIGIN = (
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')
const DEFAULT_V4_API_BASE_URL = `${_DEFAULT_ORIGIN}/api/v1`

export function useV4CaseWorkspace(params: {
  caseId: string | null
  accountId: string | null
  serverRole: ServerVerifiedV4Role | null
  authToken: string | null
  apiBaseUrl?: string
}): V4CaseWorkspaceState {
  const { caseId, accountId, serverRole, authToken, apiBaseUrl = DEFAULT_V4_API_BASE_URL } = params
  const [refreshTick, setRefreshTick] = useState(0)
  const scopeKey = `${accountId ?? ''}|${serverRole ?? ''}|${caseId ?? ''}`
  const epochRef = useRef(0)

  const [entry, setEntry] = useState<{
    scopeKey: string
    state: Omit<V4CaseWorkspaceState, 'reload'>
  }>({
    scopeKey: '',
    state: { status: 'idle', data: null, errorMessage: null, httpStatus: null },
  })

  const reload = useCallback(() => {
    setRefreshTick((t) => t + 1)
  }, [])

  useEffect(() => {
    if (!caseId || !accountId || !serverRole || !authToken) {
      return
    }
    const requestEpoch = ++epochRef.current
    const controller = new AbortController()
    const url = `${apiBaseUrl}/v4/workspace/${encodeURIComponent(serverRole)}/cases/${encodeURIComponent(caseId)}`

    void (async () => {
      try {
        const res = await fetch(url, {
          method: 'GET',
          headers: {
            Authorization: `Bearer ${authToken}`,
            Accept: 'application/json',
          },
          signal: controller.signal,
        })
        if (controller.signal.aborted || epochRef.current !== requestEpoch) return

        if (res.status === 401 || res.status === 403) {
          setEntry({
            scopeKey,
            state: {
              status: 'forbidden',
              data: null,
              errorMessage: 'Access denied by server authorization policy.',
              httpStatus: res.status,
            },
          })
          return
        }
        if (res.status === 409) {
          setEntry({
            scopeKey,
            state: {
              status: 'stale',
              data: null,
              errorMessage: 'Case packet changed (epoch or revision stale). Refresh required.',
              httpStatus: res.status,
            },
          })
          return
        }
        if (res.status === 404) {
          let detail = ''
          try {
            const errJson = (await res.json()) as { detail?: unknown }
            if (typeof errJson?.detail === 'string') detail = errJson.detail.trim()
          } catch {
            // Non-JSON 404 (e.g., proxy miss or unregistered route)
          }
          const isCaseMissing = detail.toLowerCase().includes('case')
          setEntry({
            scopeKey,
            state: {
              status: isCaseMissing ? 'empty' : 'unavailable',
              data: null,
              errorMessage: detail || 'Requested v4 workspace route was not found on the API server.',
              httpStatus: res.status,
            },
          })
          return
        }
        if (res.status === 501 || res.status === 503) {
          let detail = ''
          try {
            const errJson = (await res.json()) as { detail?: unknown }
            if (typeof errJson?.detail === 'string') detail = errJson.detail.trim()
          } catch {
            // Empty or non-JSON body
          }
          setEntry({
            scopeKey,
            state: {
              status: 'unavailable',
              data: null,
              errorMessage:
                detail || `v4 workspace backend is temporarily unavailable (HTTP ${res.status}).`,
              httpStatus: res.status,
            },
          })
          return
        }
        if (!res.ok) {
          let detail = ''
          try {
            const errJson = (await res.json()) as { detail?: unknown }
            if (typeof errJson?.detail === 'string') detail = errJson.detail.trim()
          } catch {
            // Empty or non-JSON body
          }
          setEntry({
            scopeKey,
            state: {
              status: 'failed',
              data: null,
              errorMessage: detail || `Backend request failed (HTTP ${res.status}).`,
              httpStatus: res.status,
            },
          })
          return
        }

        let body: V4WorkspaceCasePayload | null = null
        try {
          body = (await res.json()) as V4WorkspaceCasePayload | null
        } catch {
          if (controller.signal.aborted || epochRef.current !== requestEpoch) return
          setEntry({
            scopeKey,
            state: {
              status: 'failed',
              data: null,
              errorMessage: 'Malformed JSON response received from v4 workspace API.',
              httpStatus: res.status,
            },
          })
          return
        }
        if (controller.signal.aborted || epochRef.current !== requestEpoch) return

        if (!body || body.caseId !== caseId || body.role !== serverRole) {
          setEntry({
            scopeKey,
            state: {
              status: 'forbidden',
              data: null,
              errorMessage: 'Response scope did not match the authenticated request.',
              httpStatus: res.status,
            },
          })
          return
        }

        setEntry({
          scopeKey,
          state: {
            status: 'ready',
            data: body,
            errorMessage: null,
            httpStatus: res.status,
          },
        })
      } catch (err) {
        if (controller.signal.aborted || epochRef.current !== requestEpoch) return
        setEntry({
          scopeKey,
          state: {
            status: 'failed',
            data: null,
            errorMessage:
              err instanceof Error && err.message.trim()
                ? err.message
                : 'Network error while loading case workspace.',
            httpStatus: null,
          },
        })
      }
    })()

    return () => {
      controller.abort()
    }
  }, [apiBaseUrl, authToken, caseId, accountId, serverRole, scopeKey, refreshTick])

  // Never flash previous case/account data while a new scope is loading or unauthenticated.
  if (!caseId || !accountId || !serverRole || !authToken) {
    return {
      status: 'empty',
      data: null,
      errorMessage: 'Sign in and select an authorized case to view v4 workflow details.',
      httpStatus: null,
      reload,
    }
  }
  if (entry.scopeKey !== scopeKey) {
    return {
      status: 'loading',
      data: null,
      errorMessage: null,
      httpStatus: null,
      reload,
    }
  }
  return { ...entry.state, reload }
}
