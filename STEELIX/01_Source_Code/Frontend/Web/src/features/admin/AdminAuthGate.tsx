import React from 'react'
import { LoaderCircle, ShieldAlert, ShieldCheck, WifiOff } from 'lucide-react'
import { Button, InlineNotice } from '../../components/ui'
import type { AdminSessionState } from './useAdminSessionGate'

export const AdminAuthStateView: React.FC<{
  auth: AdminSessionState
}> = ({ auth }) => {
  if (auth.status === 'checking') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-6">
        <div className="inline-flex items-center gap-2 text-sm text-[var(--ls-muted)]">
          <LoaderCircle className="h-4 w-4 animate-spin shrink-0" strokeWidth={1.75} aria-hidden="true" />
          <p>Verifying administrator session…</p>
        </div>
      </div>
    )
  }

  if (auth.status === 'unauthenticated') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-6">
        <div className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-center">
          <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-full border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)]">
            <ShieldCheck className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
          </div>
          <h1 className="text-lg font-semibold text-[var(--ls-heading)]">
            Administrator Sign-In Required
          </h1>
          <p className="text-sm text-[var(--ls-muted)]">
            Sign in with a verified platform administrator account to open this workspace.
          </p>
          <a
            href="/admin/login"
            className="inline-flex min-h-9 items-center justify-center rounded-[var(--ls-radius-button)] bg-[var(--ls-brand)] px-4 py-2 text-xs font-medium text-[var(--ls-on-brand)] transition-colors hover:bg-[var(--ls-brand-hover)]"
          >
            Go to Admin Login
          </a>
        </div>
      </div>
    )
  }

  if (auth.status === 'forbidden') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-6">
        <div className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-center">
          <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-full border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]">
            <ShieldAlert className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
          </div>
          <h1 className="text-lg font-semibold text-[var(--ls-state-danger-fg)]">Access Denied</h1>
          <p className="text-sm text-[var(--ls-muted)]">
            {auth.errorMessage || 'This account does not have active platform administrator access.'}
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            <Button variant="primary" size="sm" onClick={() => void auth.signOutToLogin()}>
              Sign out to Admin Login
            </Button>
            <a
              href="/portal"
              className="inline-flex items-center rounded-[var(--ls-radius-md)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-alt)]"
            >
              Return to Citizen Portal
            </a>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-6">
      <div className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
        <div className="flex items-center gap-2">
          <WifiOff className="h-5 w-5 shrink-0 text-[var(--ls-state-warning-icon)]" strokeWidth={1.75} aria-hidden="true" />
          <h1 className="text-lg font-semibold text-[var(--ls-heading)]">
            Unable to Verify Administrator Session
          </h1>
        </div>
        <InlineNotice
          tone="warning"
          title="Verification service unavailable"
          description={
            auth.errorMessage || 'A temporary connection or server error prevented verification.'
          }
        />
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" size="sm" onClick={auth.retry}>
            Retry verification
          </Button>
          <a
            href="/admin/login"
            className="inline-flex items-center rounded-[var(--ls-radius-md)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-alt)]"
          >
            Admin Login
          </a>
        </div>
      </div>
    </div>
  )
}
