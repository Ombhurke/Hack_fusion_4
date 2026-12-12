import { useCallback, useEffect, useState } from 'react'
import { verifyAdminMe } from '../../services/adminApi'
import { signOutCitizenSession } from '../../services/authService'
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

export function useAdminSessionGate(): AdminSessionState {
  const [status, setStatus] = useState<AdminAuthStatus>('checking')
  const [userId, setUserId] = useState<string | null>(null)
  const [email, setEmail] = useState<string | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [retryNonce, setRetryNonce] = useState(0)

  useEffect(() => {
    let active = true
    void verifyAdminMe()
      .then((me) => {
        if (!active) return
        setUserId(me.user_id)
        setEmail(me.email)
        setStatus('authorized')
      })
      .catch((err) => {
        if (!active) return
        if (err instanceof LokSunoApiError && err.status === 401) {
          setStatus('unauthenticated')
        } else if (err instanceof LokSunoApiError && err.status === 403) {
          setErrorMessage(err.message || 'Active platform administrator privileges are required.')
          setStatus('forbidden')
        } else {
          setErrorMessage(
            err instanceof Error
              ? err.message
              : 'Unable to verify administrator session right now.',
          )
          setStatus('error')
        }
      })

    return () => {
      active = false
    }
  }, [retryNonce])

  const retry = useCallback(() => {
    setStatus('checking')
    setErrorMessage(null)
    setRetryNonce((n) => n + 1)
  }, [])

  const signOutToLogin = useCallback(async () => {
    await signOutCitizenSession()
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
