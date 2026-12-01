import React, { useEffect, useState } from 'react'
import { CitizenAuthPanel } from '../../components/CitizenAuthPanel'
import {
  processAuthCallbackAndRestoreSession,
  signOutCitizenSession,
  subscribeCitizenAuthState,
  type AuthActionError,
} from '../../services/authService'
import { fetchOfficerWorkQueue, LokSunoApiError } from '../../services/loksunoApi'

type GuardState = 'checking' | 'authorized' | 'unauthenticated' | 'forbidden'

/**
 * Route-level RBAC guard for all `/officer/*` routes.
 * Blocks unauthenticated users and normal citizens BEFORE rendering any
 * Officer Workspace shell, navigation links, filters, or case content.
 */
export const OfficerRouteGuard: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [guardState, setGuardState] = useState<GuardState>('checking')
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  useEffect(() => {
    let active = true

    const checkAccess = async () => {
      const res = await processAuthCallbackAndRestoreSession()
      if (!active) return
      if (res.callbackOutcome === 'error' && res.error) {
        setAuthCallbackError(res.error)
      }
      if (!res.session?.isAuthenticated) {
        setGuardState('unauthenticated')
        return
      }
      try {
        await fetchOfficerWorkQueue({ limit: 1, offset: 0 })
        if (active) setGuardState('authorized')
      } catch (err) {
        if (!active) return
        if (err instanceof LokSunoApiError && err.status === 401) {
          setGuardState('unauthenticated')
        } else {
          setGuardState('forbidden')
        }
      }
    }

    void checkAccess()
    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active) return
      if (!nextSession?.isAuthenticated) {
        setGuardState('unauthenticated')
      } else {
        void checkAccess()
      }
    })
    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  if (guardState === 'checking') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] px-4">
        <p role="status" className="text-sm text-[var(--ls-muted)]">
          Verifying officer access...
        </p>
      </div>
    )
  }

  if (guardState === 'unauthenticated') {
    return (
      <div className="min-h-screen bg-[var(--ls-canvas)]">
        <div className="mx-auto max-w-md px-4 pt-6 text-center text-xs text-[var(--ls-muted)]">
          Officer sign-in required to access the Municipal Officer Portal.
        </div>
        <CitizenAuthPanel
          isVerifyingCallback={false}
          callbackError={authCallbackError}
          onClearAuthFeedback={() => setAuthCallbackError(null)}
        />
      </div>
    )
  }

  if (guardState === 'forbidden') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-6">
        <section
          role="alert"
          className="w-full max-w-md space-y-4 rounded-lg border border-red-300 bg-[var(--ls-surface)] p-6 text-center shadow-xs"
        >
          <h1 className="ls-serif text-xl font-bold text-[var(--ls-brand-800)]">
            Officer Access Denied
          </h1>
          <p className="text-sm text-[var(--ls-muted)]">
            Your account does not have an active municipal officer assignment. Normal citizen
            accounts cannot access the Officer Portal.
          </p>
          <div className="flex justify-center gap-3">
            <a
              href="/"
              className="rounded-md border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              Return to Citizen Portal
            </a>
            <button
              type="button"
              onClick={() => void signOutCitizenSession()}
              className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              Sign Out
            </button>
          </div>
        </section>
      </div>
    )
  }

  return <>{children}</>
}
