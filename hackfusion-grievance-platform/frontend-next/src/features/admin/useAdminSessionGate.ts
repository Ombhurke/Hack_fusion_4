'use client'
import { useCallback, useEffect, useRef, useState } from 'react'
import { verifyAdminMe } from '../../services/adminApi'
import {
  getCurrentCitizenSession,
  signOutCitizenSession,
  subscribeCitizenAuthState,
} from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'

export type AdminAuthStatus = 'checking' | 'authorized' | 'unauthenticated' | 'forbidden' | 'error'

export interface AdminSessionState {
  status: AdminAuthStatus
  userId: string | null
  email: string | null
  errorMessage: string | null
  retry: () => void
  signOutToLogin: () => Promise<void>
}

interface CachedAdminSession {
  userId: string
  email: string | null
  verifiedAt: number
  epoch: number
}

interface InFlightVerify {
  userId: string | null
  epoch: number
  promise: Promise<{ user_id: string; email: string | null }>
}

// Strictly in-memory (never persisted to localStorage/sessionStorage).
// Keyed by exact authenticated userId + epoch so stale completions after
// sign-out or account switch can never repopulate cache or privileged UI (AQA-10).
const ADMIN_VERIFY_TTL_MS = 60_000
let authEpoch = 0
let cachedAdminSession: CachedAdminSession | null = null
let inFlightVerify: InFlightVerify | null = null
let authListenerBound = false

export function invalidateAdminSessionCache(): void {
  authEpoch += 1
  cachedAdminSession = null
  inFlightVerify = null
}

function ensureAuthCacheSubscription(): void {
  if (authListenerBound || typeof window === 'undefined') return
  authListenerBound = true
  subscribeCitizenAuthState((nextSession) => {
    if (
      !nextSession ||
      !nextSession.isAuthenticated ||
      !nextSession.userId ||
      (cachedAdminSession && nextSession.userId !== cachedAdminSession.userId)
    ) {
      invalidateAdminSessionCache()
    }
  })
}

async function verifyAdminMeForIdentity(
  expectedUserId: string | null,
  expectedEpoch: number,
): Promise<{ user_id: string; email: string | null }> {
  if (
    !inFlightVerify ||
    inFlightVerify.userId !== expectedUserId ||
    inFlightVerify.epoch !== expectedEpoch
  ) {
    const reqEpoch = expectedEpoch
    const promise = verifyAdminMe()
      .then((me) => {
        if (
          authEpoch === reqEpoch &&
          (expectedUserId === null || me.user_id === expectedUserId)
        ) {
          cachedAdminSession = {
            userId: me.user_id,
            email: me.email,
            verifiedAt: Date.now(),
            epoch: reqEpoch,
          }
        }
        return me
      })
      .finally(() => {
        if (inFlightVerify && inFlightVerify.epoch === reqEpoch) {
          inFlightVerify = null
        }
      })
    inFlightVerify = { userId: expectedUserId, epoch: reqEpoch, promise }
  }
  return inFlightVerify.promise
}

export function useAdminSessionGate(): AdminSessionState {
  ensureAuthCacheSubscription()
  const initialCached = cachedAdminSession
  const [status, setStatus] = useState<AdminAuthStatus>(initialCached ? 'authorized' : 'checking')
  const [userId, setUserId] = useState<string | null>(initialCached?.userId ?? null)
  const [email, setEmail] = useState<string | null>(initialCached?.email ?? null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [retryNonce, setRetryNonce] = useState(0)

  // A05: Track mounted identity & epoch independently from module cache so sign-out/switch
  // always clears privileged UI regardless of subscription firing order.
  const mountedUserIdRef = useRef<string | null>(initialCached?.userId ?? null)
  const mountedEpochRef = useRef(0)

  // Mounted hook subscribes directly to auth transitions so privileged UI clears immediately
  // on sign-out or account switch even if no route remount occurs (AQA-10 / A05).
  useEffect(() => {
    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!nextSession || !nextSession.isAuthenticated || !nextSession.userId) {
        mountedEpochRef.current += 1
        mountedUserIdRef.current = null
        invalidateAdminSessionCache()
        setUserId(null)
        setEmail(null)
        setErrorMessage(null)
        setStatus('unauthenticated')
        return
      }
      if (
        (mountedUserIdRef.current && nextSession.userId !== mountedUserIdRef.current) ||
        (cachedAdminSession && nextSession.userId !== cachedAdminSession.userId)
      ) {
        mountedEpochRef.current += 1
        mountedUserIdRef.current = nextSession.userId
        invalidateAdminSessionCache()
        setUserId(null)
        setEmail(null)
        setErrorMessage(null)
        setStatus('checking')
        setRetryNonce((n) => n + 1)
      }
    })
    return unsubscribe
  }, [])

  useEffect(() => {
    let active = true
    const runMountedEpoch = mountedEpochRef.current
    const runVerify = async () => {
      try {
        const currentSession = await getCurrentCitizenSession()
        if (!active || mountedEpochRef.current !== runMountedEpoch) return
        const sessionUserId = currentSession?.userId ?? null
        if (
          (cachedAdminSession && sessionUserId && cachedAdminSession.userId !== sessionUserId) ||
          (mountedUserIdRef.current && sessionUserId && mountedUserIdRef.current !== sessionUserId)
        ) {
          invalidateAdminSessionCache()
          mountedUserIdRef.current = sessionUserId
          setStatus('checking')
          setUserId(null)
          setEmail(null)
        }
        const runEpoch = authEpoch

        // Skip blocking network call only when this exact user + epoch is fresh within TTL.
        if (
          retryNonce === 0 &&
          cachedAdminSession &&
          sessionUserId !== null &&
          cachedAdminSession.userId === sessionUserId &&
          cachedAdminSession.epoch === runEpoch &&
          Date.now() - cachedAdminSession.verifiedAt < ADMIN_VERIFY_TTL_MS
        ) {
          mountedUserIdRef.current = cachedAdminSession.userId
          setUserId(cachedAdminSession.userId)
          setEmail(cachedAdminSession.email)
          setStatus('authorized')
          return
        }

        const me = await verifyAdminMeForIdentity(sessionUserId, runEpoch)
        if (!active || authEpoch !== runEpoch || mountedEpochRef.current !== runMountedEpoch) return
        if (sessionUserId !== null && me.user_id !== sessionUserId) return
        mountedUserIdRef.current = me.user_id
        setUserId(me.user_id)
        setEmail(me.email)
        setErrorMessage(null)
        setStatus('authorized')
      } catch (err) {
        if (!active || mountedEpochRef.current !== runMountedEpoch) return
        if (err instanceof LokSunoApiError && err.status === 401) {
          mountedUserIdRef.current = null
          invalidateAdminSessionCache()
          setUserId(null)
          setEmail(null)
          setStatus('unauthenticated')
        } else if (err instanceof LokSunoApiError && err.status === 403) {
          mountedUserIdRef.current = null
          invalidateAdminSessionCache()
          setUserId(null)
          setEmail(null)
          setErrorMessage(err.message || 'Active platform administrator privileges are required.')
          setStatus('forbidden')
        } else {
          // On transient 5xx/network blip, keep valid in-memory session only while within TTL.
          const isCacheFresh =
            cachedAdminSession !== null &&
            Date.now() - cachedAdminSession.verifiedAt < ADMIN_VERIFY_TTL_MS
          if (!isCacheFresh) {
            setErrorMessage(
              err instanceof Error
                ? err.message
                : 'Unable to verify administrator session right now.',
            )
            setStatus('error')
          }
        }
      }
    }

    void runVerify()

    return () => {
      active = false
    }
  }, [retryNonce])

  const retry = useCallback(() => {
    invalidateAdminSessionCache()
    setStatus('checking')
    setErrorMessage(null)
    setRetryNonce((n) => n + 1)
  }, [])

  const signOutToLogin = useCallback(async () => {
    invalidateAdminSessionCache()
    const res = await signOutCitizenSession()
    if (!res || res.ok === false) {
      const errMsg =
        res && 'error' in res && res.error && typeof res.error === 'object'
          ? res.error.message
          : undefined
      setErrorMessage(errMsg || 'Sign-out failed. Please retry before closing this window.')
      setStatus('error')
      return
    }
    setUserId(null)
    setEmail(null)
    setErrorMessage(null)
    setStatus('unauthenticated')
    if (typeof window !== 'undefined') {
      window.location.assign('/admin/login')
    }
  }, [])

  return {
    status,
    userId,
    email,
    errorMessage,
    retry,
    signOutToLogin,
  }
}
