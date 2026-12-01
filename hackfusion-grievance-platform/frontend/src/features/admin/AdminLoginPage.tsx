import React, { useState } from 'react'
import { verifyAdminMe } from '../../services/adminApi'
import { signInWithEmailPassword, signOutCitizenSession } from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'

export interface AdminLoginPageProps {
  onSuccessNavigate?: (path: string) => void
}

export const AdminLoginPage: React.FC<AdminLoginPageProps> = ({ onSuccessNavigate }) => {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMessage(null)

    if (!email.trim() || !password) {
      setErrorMessage('Please enter both your administrator email and password.')
      return
    }

    setSubmitting(true)
    try {
      const { session, error } = await signInWithEmailPassword(email, password)
      if (error || !session) {
        setErrorMessage(error?.message ?? 'Invalid email or password.')
        return
      }

      try {
        await verifyAdminMe()
      } catch (err) {
        await signOutCitizenSession()
        if (err instanceof LokSunoApiError && err.status === 403) {
          setErrorMessage('This account does not have active platform administrator privileges.')
          return
        }
        setErrorMessage(
          err instanceof Error ? err.message : 'Unable to verify administrator privileges.',
        )
        return
      }

      if (onSuccessNavigate) {
        onSuccessNavigate('/admin')
      } else if (typeof window !== 'undefined') {
        window.location.assign('/admin')
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="min-h-screen bg-[var(--ls-canvas)] flex flex-col justify-center py-12 px-4 sm:px-6 lg:px-8">
      <div className="mx-auto w-full max-w-md rounded-sm border-2 border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-7 shadow-sm sm:p-9">
        <div className="text-center space-y-2 border-b border-[var(--ls-border)] pb-5">
          <p
            translate="no"
            className="notranslate ls-serif text-4xl font-bold tracking-tight text-[var(--ls-brand-800)]"
          >
            LokSuno
          </p>
          <p className="text-[11px] font-bold uppercase tracking-widest text-[var(--ls-ink)]">
            &mdash; NANDED CIVIC GRIEVANCE PORTAL &mdash;
          </p>
          <p className="text-xs italic text-[var(--ls-muted)]">
            Nanded Municipal Corporation
          </p>
        </div>

        <div className="mt-5 text-center">
          <h1 className="ls-serif text-2xl font-bold tracking-tight text-[var(--ls-ink)]">
            Admin Login
          </h1>
          <p className="mt-1 text-xs italic text-[var(--ls-muted)]">
            Sign in with an authorised platform administrator account.
          </p>
        </div>

        <form className="mt-5 space-y-4" onSubmit={handleSubmit} noValidate>
          {errorMessage && (
            <div
              role="alert"
              className="rounded-md border border-red-300 bg-[#FDECEC] px-3.5 py-2.5 text-xs font-medium text-[var(--ls-brand-800)]"
            >
              {errorMessage}
            </div>
          )}

          <div>
            <label htmlFor="admin-email" className="block text-sm font-semibold text-[var(--ls-ink)]">
              Email / Login ID
            </label>
            <input
              id="admin-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="greviance@gmail.com"
              className="mt-1.5 block w-full rounded-md border border-[var(--ls-border-strong)]/50 bg-white px-3.5 py-2.5 text-sm text-[var(--ls-ink)] placeholder:text-stone-400 focus:border-[var(--ls-brand-800)] focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="admin-password" className="block text-sm font-semibold text-[var(--ls-ink)]">
              Password
            </label>
            <div className="mt-1.5 flex rounded-md border border-[var(--ls-border-strong)]/50 bg-white focus-within:border-[var(--ls-brand-800)]">
              <input
                id="admin-password"
                name="password"
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="block w-full rounded-l-md bg-transparent px-3.5 py-2.5 text-sm text-[var(--ls-ink)] placeholder:text-stone-400 focus:outline-none"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                className="border-l border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-3.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-100)] rounded-r-md"
              >
                {showPassword ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full flex justify-center py-2.5 px-4 rounded-md text-sm font-semibold text-white bg-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-700)] focus:outline-none disabled:opacity-60"
          >
            {submitting ? 'Signing in...' : 'Login'}
          </button>
        </form>

        <div className="mt-5 pt-4 border-t border-[var(--ls-border)] text-center">
          <a
            href="/"
            className="text-xs font-semibold text-[var(--ls-brand-800)] underline underline-offset-4 hover:text-[var(--ls-brand-700)]"
          >
            Back to Citizen Portal
          </a>
        </div>
      </div>
    </div>
  )
}
