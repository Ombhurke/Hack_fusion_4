import { useCallback, useEffect, useState } from 'react'
import type { CategoryMasterItem, CitizenProfile, JurisdictionItem } from '../../types/citizen'

const API_BASE_URL = (
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')

const OFFLINE_SESSION_KEY = 'loksuno_offline_session_grace_v1'
const OFFLINE_CATALOG_KEY = 'loksuno_offline_catalog_cache_v1'
const OFFLINE_SESSION_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000 // 7 days

export type ConnectivityStatus = 'online' | 'offline' | 'checking'
export type OfflineReason = 'navigator_offline' | 'network_error' | null

export interface ConnectivitySnapshot {
  status: ConnectivityStatus
  isOnline: boolean
  reason: OfflineReason
  lastOnlineAt: string | null
  lastOfflineAt: string | null
  popupDismissedForEpisode: boolean
}

export interface CachedOfflineSessionSnapshot {
  userId: string
  email: string | null
  accountRole: 'citizen'
  profile: CitizenProfile | null
  lastVerifiedAt: string
  expiresAt: string
}

export interface CachedOfflineCatalogSnapshot {
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
  districts: JurisdictionItem[]
  savedAt: string
}

type Listener = (snapshot: ConnectivitySnapshot) => void

let state: ConnectivitySnapshot = {
  status: typeof navigator !== 'undefined' && navigator.onLine === false ? 'offline' : 'online',
  isOnline: typeof navigator === 'undefined' ? true : navigator.onLine !== false,
  reason: typeof navigator !== 'undefined' && navigator.onLine === false ? 'navigator_offline' : null,
  lastOnlineAt:
    typeof navigator === 'undefined' || navigator.onLine !== false ? new Date().toISOString() : null,
  lastOfflineAt:
    typeof navigator !== 'undefined' && navigator.onLine === false ? new Date().toISOString() : null,
  popupDismissedForEpisode: false,
}

const listeners = new Set<Listener>()
let listenersAttached = false
let inFlightProbe: Promise<boolean> | null = null

function emit(): void {
  const snapshot = { ...state }
  listeners.forEach((listener) => listener(snapshot))
}

function setState(patch: Partial<ConnectivitySnapshot>): void {
  state = { ...state, ...patch }
  emit()
}

export function getConnectivitySnapshot(): ConnectivitySnapshot {
  return { ...state }
}

export function isLikelyNetworkError(err: unknown): boolean {
  if (!err) return false
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return true
  if (typeof err === 'object' && 'status' in err) {
    const status = (err as { status?: unknown }).status
    if (status === 0 || status === 502 || status === 503 || status === 504) {
      return true
    }
  }
  const message =
    err instanceof Error ? err.message.toLowerCase() : String(err).toLowerCase()
  const name = err instanceof Error ? err.name.toLowerCase() : ''
  return (
    name === 'typeerror' && (message.includes('fetch') || message.includes('network'))
  ) || (
    name === 'aborterror' && message.includes('offline')
  ) || (
    message.includes('failed to fetch') ||
    message.includes('networkerror') ||
    message.includes('network request failed') ||
    message.includes('network connection lost') ||
    message.includes('load failed') ||
    message.includes('unable to reach the loksuno server') ||
    message.includes('unable to reach the support service') ||
    message.includes('authentication signing keys') ||
    message.includes('jwks') ||
    message.includes('getaddrinfo') ||
    message.includes('name resolution') ||
    message.includes('failed to resolve') ||
    message.includes('connection refused') ||
    message.includes('connection reset') ||
    message.includes('enotfound') ||
    message.includes('econnrefused') ||
    message.includes('etimedout') ||
    message.includes('timed out waiting for') ||
    message.includes('err_internet_disconnected') ||
    message.includes('aborted')
  )
}

export function reportNetworkFailure(reason: OfflineReason = 'network_error'): void {
  const now = new Date().toISOString()
  const wasOnline = state.isOnline
  setState({
    status: 'offline',
    isOnline: false,
    reason,
    lastOfflineAt: state.lastOfflineAt && !wasOnline ? state.lastOfflineAt : now,
    // Re-open the popup only on a fresh online -> offline transition.
    popupDismissedForEpisode: wasOnline ? false : state.popupDismissedForEpisode,
  })
}

export function reportNetworkSuccess(): void {
  if (state.isOnline && state.status === 'online' && state.reason === null) {
    return
  }
  setState({
    status: 'online',
    isOnline: true,
    reason: null,
    lastOnlineAt: new Date().toISOString(),
    popupDismissedForEpisode: false,
  })
}

export function dismissOfflinePopup(): void {
  if (state.popupDismissedForEpisode) return
  setState({ popupDismissedForEpisode: true })
}

export async function probeServerReachability(timeoutMs = 3500): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    reportNetworkFailure('navigator_offline')
    return false
  }
  if (inFlightProbe) return inFlightProbe

  setState({ status: 'checking' })
  inFlightProbe = (async () => {
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null
    const timer =
      controller && typeof window !== 'undefined'
        ? window.setTimeout(() => controller.abort(), timeoutMs)
        : null
    try {
      const res = await fetch(`${API_BASE_URL}/health`, {
        method: 'GET',
        cache: 'no-store',
        ...(controller ? { signal: controller.signal } : {}),
      })
      if (res.ok) {
        reportNetworkSuccess()
        return true
      }
      // Server responded with an HTTP status, so network connectivity exists even if degraded.
      reportNetworkSuccess()
      return true
    } catch {
      reportNetworkFailure(
        typeof navigator !== 'undefined' && navigator.onLine === false
          ? 'navigator_offline'
          : 'network_error',
      )
      return false
    } finally {
      if (timer !== null && typeof window !== 'undefined') {
        window.clearTimeout(timer)
      }
      inFlightProbe = null
    }
  })()
  return inFlightProbe
}

function attachWindowListeners(): void {
  if (listenersAttached || typeof window === 'undefined') return
  listenersAttached = true

  window.addEventListener('offline', () => {
    reportNetworkFailure('navigator_offline')
  })
  window.addEventListener('online', () => {
    void probeServerReachability()
  })
}

export function subscribeConnectivity(listener: Listener): () => void {
  attachWindowListeners()
  listeners.add(listener)
  listener(getConnectivitySnapshot())
  return () => {
    listeners.delete(listener)
  }
}

export function resetConnectivityForTests(initialOnline = true): void {
  state = {
    status: initialOnline ? 'online' : 'offline',
    isOnline: initialOnline,
    reason: initialOnline ? null : 'navigator_offline',
    lastOnlineAt: initialOnline ? new Date().toISOString() : null,
    lastOfflineAt: initialOnline ? null : new Date().toISOString(),
    popupDismissedForEpisode: false,
  }
  inFlightProbe = null
  emit()
}

export function useOfflineConnectivity(): ConnectivitySnapshot & {
  checkNow: () => Promise<boolean>
  dismissPopup: () => void
} {
  const [snapshot, setSnapshot] = useState<ConnectivitySnapshot>(() => getConnectivitySnapshot())

  useEffect(() => subscribeConnectivity(setSnapshot), [])

  const checkNow = useCallback(() => probeServerReachability(), [])
  const dismissPopup = useCallback(() => dismissOfflinePopup(), [])

  return {
    ...snapshot,
    checkNow,
    dismissPopup,
  }
}

/**
 * Non-secret local session grace cache so a citizen is never logged out immediately
 * just because their network dropped or they refreshed while offline.
 * Purged immediately on explicit sign-out or authoritative server 401 when online.
 */
export function saveOfflineSessionSnapshot(
  session: { userId: string | null; email: string | null },
  profile?: CitizenProfile | null,
): void {
  if (typeof window === 'undefined' || !window.localStorage || !session.userId) return
  try {
    const now = Date.now()
    const payload: CachedOfflineSessionSnapshot = {
      userId: session.userId,
      email: session.email,
      accountRole: 'citizen',
      profile: profile && profile.id === session.userId ? profile : null,
      lastVerifiedAt: new Date(now).toISOString(),
      expiresAt: new Date(now + OFFLINE_SESSION_MAX_AGE_MS).toISOString(),
    }
    window.localStorage.setItem(OFFLINE_SESSION_KEY, JSON.stringify(payload))
  } catch {
    // ignore quota errors
  }
}

export function loadOfflineSessionSnapshot(
  nowMs = Date.now(),
): CachedOfflineSessionSnapshot | null {
  if (typeof window === 'undefined' || !window.localStorage) return null
  try {
    const raw = window.localStorage.getItem(OFFLINE_SESSION_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<CachedOfflineSessionSnapshot>
    if (
      typeof parsed.userId !== 'string' ||
      !parsed.userId.trim() ||
      parsed.accountRole !== 'citizen' ||
      typeof parsed.expiresAt !== 'string' ||
      Date.parse(parsed.expiresAt) <= nowMs
    ) {
      window.localStorage.removeItem(OFFLINE_SESSION_KEY)
      return null
    }
    return parsed as CachedOfflineSessionSnapshot
  } catch {
    return null
  }
}

export function clearOfflineSessionSnapshot(): void {
  if (typeof window === 'undefined' || !window.localStorage) return
  try {
    window.localStorage.removeItem(OFFLINE_SESSION_KEY)
  } catch {
    // ignore
  }
}

export function saveOfflineCatalogCache(
  categories: CategoryMasterItem[],
  jurisdictions: JurisdictionItem[],
  districts: JurisdictionItem[] = [],
): void {
  if (typeof window === 'undefined' || !window.localStorage) return
  if (categories.length === 0 && jurisdictions.length === 0) return
  try {
    const payload: CachedOfflineCatalogSnapshot = {
      categories,
      jurisdictions,
      districts,
      savedAt: new Date().toISOString(),
    }
    window.localStorage.setItem(OFFLINE_CATALOG_KEY, JSON.stringify(payload))
  } catch {
    // ignore quota errors
  }
}

export function loadOfflineCatalogCache(): CachedOfflineCatalogSnapshot | null {
  if (typeof window === 'undefined' || !window.localStorage) return null
  try {
    const raw = window.localStorage.getItem(OFFLINE_CATALOG_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<CachedOfflineCatalogSnapshot>
    if (!Array.isArray(parsed.categories) || !Array.isArray(parsed.jurisdictions)) {
      return null
    }
    return {
      categories: parsed.categories,
      jurisdictions: parsed.jurisdictions,
      districts: Array.isArray(parsed.districts) ? parsed.districts : [],
      savedAt: typeof parsed.savedAt === 'string' ? parsed.savedAt : new Date().toISOString(),
    }
  } catch {
    return null
  }
}
