import React, { useEffect, useState } from 'react'
import { NandedSkylineArtwork } from '../../components/NandedSkylineArtwork'
import { PublicLayout } from '../../layouts/PublicLayout'
import { getSupabaseClient } from '../../lib/supabaseClient'
import {
  processAuthCallbackAndRestoreSession,
  signUpWithEmailPassword,
  updateRecoveredPassword,
} from '../../services/authService'

export const CitizenRegisterPage: React.FC = () => {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [createdMsg, setCreatedMsg] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMsg(null)
    setCreatedMsg(null)
    if (!email.trim() || !password) {
      setErrorMsg('Please enter both your email address and a password.')
      return
    }
    setSubmitting(true)
    try {
      const res = await signUpWithEmailPassword(email, password)
      if (res.error) {
        setErrorMsg(res.error.message)
        return
      }
      if (res.session?.isAuthenticated && typeof window !== 'undefined') {
        window.location.assign('/portal')
        return
      }
      setCreatedMsg('Account created. You can now sign in with your email and password.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <PublicLayout activePath="/register" variant="auth" showAuthActions={false}>
      <div className="mx-auto max-w-2xl px-4 py-10 sm:px-6 space-y-6">
        <div className="space-y-3 border-b border-[var(--ls-border)] pb-5">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)] sm:text-4xl">
            Create a Citizen Account
          </h1>
          <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
            Get started with LokSuno using your email address and password. Public registration
            never creates officer or administrator accounts.
          </p>
        </div>

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
          {createdMsg ? (
            <div className="rounded-md border border-emerald-300 bg-[#E6F4EA] p-4 text-sm text-[#166534]">
              <p className="font-semibold">Account created</p>
              <p className="mt-1">{createdMsg}</p>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label htmlFor="register-email" className="block text-sm font-semibold text-[var(--ls-ink)]">
                  Email address <span className="text-[var(--ls-danger)]">*</span>
                </label>
                <input
                  id="register-email"
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="Enter your email (e.g. you@example.com)"
                  className="mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                />
              </div>
              <div>
                <label htmlFor="register-password" className="block text-sm font-semibold text-[var(--ls-ink)]">
                  Password <span className="text-[var(--ls-danger)]">*</span>
                </label>
                <div className="relative mt-1.5">
                  <input
                    id="register-password"
                    type={showPassword ? 'text' : 'password'}
                    required
                    minLength={6}
                    autoComplete="new-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Choose a password (min 6 characters)"
                    className="w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2.5 pr-16 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-xs font-semibold text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
                  >
                    {showPassword ? 'Hide' : 'Show'}
                  </button>
                </div>
              </div>
              {errorMsg && (
                <p role="alert" className="text-xs font-medium text-[var(--ls-danger)]">
                  {errorMsg}
                </p>
              )}
              <button
                type="submit"
                disabled={submitting}
                className="rounded-md bg-[var(--ls-brand-800)] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
              >
                {submitting ? 'Creating account...' : 'Create Account'}
              </button>
            </form>
          )}

          <p className="text-sm text-[var(--ls-muted)]">
            Already have an account?{' '}
            <a href="/login" className="font-semibold text-[var(--ls-brand-800)] underline underline-offset-4">
              Sign in
            </a>
          </p>
        </div>

        <NandedSkylineArtwork />
      </div>
    </PublicLayout>
  )
}

export const EmailConfirmPage: React.FC = () => (
  <PublicLayout activePath="/auth/confirm" variant="auth" showFooterArtwork={true}>
    <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6 space-y-6">
      <div className="border-b border-[var(--ls-border-strong)] pb-4">
        <p className="text-[11px] font-bold uppercase tracking-widest text-[var(--ls-muted)]">
          EMAIL CONFIRMATION
        </p>
        <h1 className="ls-serif mt-1 text-3xl font-bold text-[var(--ls-ink)]">
          Email Confirmation
        </h1>
      </div>

      <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-8 text-center space-y-4">
        <span className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[var(--ls-brand-800)] text-white">
          <svg viewBox="0 0 24 24" className="h-6 w-6" fill="none" stroke="currentColor" strokeWidth={2.5} aria-hidden="true">
            <polyline points="20 6 9 17 4 12" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
        <h2 className="ls-serif text-2xl font-bold text-[var(--ls-ink)]">Email confirmed</h2>
        <p className="mx-auto max-w-md text-sm text-[var(--ls-muted)]">
          Open the verification or sign-in link sent to your email address in the same browser to
          complete sign-in and access LokSuno.
        </p>
        <div className="pt-2">
          <a
            href="/login"
            className="inline-flex text-sm font-semibold text-[var(--ls-brand-800)] underline underline-offset-4 hover:text-[var(--ls-brand-700)]"
          >
            Continue to LokSuno &rarr;
          </a>
        </div>
      </div>
    </div>
  </PublicLayout>
)

export const ForgotPasswordPage: React.FC = () => {
  const [email, setEmail] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [recoveryReady, setRecoveryReady] = useState(false)
  const [passwordUpdated, setPasswordUpdated] = useState(false)
  const [sending, setSending] = useState(false)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    const hasResetSignal =
      typeof window !== 'undefined' &&
      (window.location.search.includes('mode=reset') ||
        window.location.search.includes('recovery=1') ||
        window.location.search.includes('type=recovery') ||
        window.location.hash.includes('type=recovery') ||
        window.location.search.includes('type=invite') ||
        window.location.hash.includes('type=invite') ||
        window.location.pathname.startsWith('/reset-password'))

    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      if (res.error) {
        setErrorMsg(res.error.message)
        return
      }
      if (res.callbackOutcome === 'password_recovery' || (hasResetSignal && res.session?.isAuthenticated)) {
        setRecoveryReady(true)
        setErrorMsg(null)
      }
    })

    const client = getSupabaseClient()
    const sub = client?.auth.onAuthStateChange((event) => {
      if (!active) return
      if (event === 'PASSWORD_RECOVERY') {
        setRecoveryReady(true)
        setErrorMsg(null)
      }
    })

    return () => {
      active = false
      sub?.data.subscription.unsubscribe()
    }
  }, [])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setStatusMsg(null)
    setErrorMsg(null)
    const client = getSupabaseClient()
    if (!client) {
      setErrorMsg('Supabase authentication is not configured in this environment.')
      return
    }
    if (!email.trim()) {
      setErrorMsg('Please enter your email address.')
      return
    }
    setSending(true)
    try {
      const { error } = await client.auth.resetPasswordForEmail(email.trim().toLowerCase(), {
        redirectTo: `${window.location.origin}/auth/callback?recovery=1`,
      })
      if (error) {
        setErrorMsg(error.message)
      } else {
        setStatusMsg('If an account exists for that email, a recovery link has been sent.')
      }
    } finally {
      setSending(false)
    }
  }

  const handlePasswordUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMsg(null)
    setStatusMsg(null)
    if (newPassword.length < 8) {
      setErrorMsg('New password must be at least 8 characters long.')
      return
    }
    if (newPassword !== confirmPassword) {
      setErrorMsg('Passwords do not match. Please re-enter carefully.')
      return
    }
    setSending(true)
    try {
      const res = await updateRecoveredPassword(newPassword)
      if (!res.ok) {
        setErrorMsg(res.error?.message ?? 'Unable to update password. Please request a fresh recovery link.')
        return
      }
      setPasswordUpdated(true)
      setStatusMsg('Your password has been updated. You can now sign in with your new password.')
    } finally {
      setSending(false)
    }
  }

  return (
    <PublicLayout activePath="/forgot-password" variant="auth">
      <div className="mx-auto max-w-2xl px-4 py-10 sm:px-6 space-y-6">
        <NandedSkylineArtwork />
        <div className="text-center">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)]">
            {recoveryReady ? 'Set New Password' : 'Reset Password / Account Recovery'}
          </h1>
        </div>

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-5">
          {recoveryReady ? (
            passwordUpdated ? (
              <div className="space-y-4 text-center">
                <p role="status" className="text-sm font-medium text-[#166534]">
                  {statusMsg}
                </p>
                <a
                  href="/login"
                  className="inline-flex rounded-md bg-[var(--ls-brand-800)] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
                >
                  Continue to Sign In
                </a>
              </div>
            ) : (
              <form onSubmit={handlePasswordUpdate} className="space-y-4">
                <div>
                  <label htmlFor="recovery-new-password" className="block text-sm font-semibold text-[var(--ls-ink)]">
                    New password <span className="text-[var(--ls-danger)]">*</span>
                  </label>
                  <input
                    id="recovery-new-password"
                    type="password"
                    required
                    minLength={8}
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="Minimum 8 characters"
                    className="mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                  />
                </div>
                <div>
                  <label htmlFor="recovery-confirm-password" className="block text-sm font-semibold text-[var(--ls-ink)]">
                    Confirm new password <span className="text-[var(--ls-danger)]">*</span>
                  </label>
                  <input
                    id="recovery-confirm-password"
                    type="password"
                    required
                    minLength={8}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Re-enter your new password"
                    className="mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                  />
                </div>
                {errorMsg && (
                  <p role="alert" className="text-xs font-medium text-[var(--ls-danger)]">
                    {errorMsg}
                  </p>
                )}
                <button
                  type="submit"
                  disabled={sending}
                  className="w-full rounded-md bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
                >
                  {sending ? 'Updating password...' : 'Update Password'}
                </button>
              </form>
            )
          ) : (
            <>
              <div className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-4 text-xs leading-relaxed text-[var(--ls-ink)] space-y-1.5">
                <p className="font-semibold">Account recovery guidance for LokSuno:</p>
                <ul className="list-disc pl-5 space-y-1 text-[var(--ls-muted)]">
                  <li>
                    <strong className="text-[var(--ls-ink)]">Citizens:</strong> Enter your registered
                    email address and we will send a password reset link.
                  </li>
                  <li>
                    <strong className="text-[var(--ls-ink)]">Staff / Admin:</strong> Use the recovery
                    form below or contact the Municipal IT Helpdesk for credential assistance.
                  </li>
                </ul>
              </div>

              <form onSubmit={handleSubmit} className="space-y-4">
                <div>
                  <label htmlFor="recovery-email" className="block text-sm font-semibold text-[var(--ls-ink)]">
                    Email address <span className="text-[var(--ls-danger)]">*</span>
                  </label>
                  <input
                    id="recovery-email"
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="Enter your registered email address"
                    className="mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                  />
                </div>
                {errorMsg && (
                  <p role="alert" className="text-xs font-medium text-[var(--ls-danger)]">
                    {errorMsg}
                  </p>
                )}
                {statusMsg && (
                  <p role="status" className="text-xs font-medium text-[#166534]">
                    {statusMsg}
                  </p>
                )}
                <button
                  type="submit"
                  disabled={sending}
                  className="w-full rounded-md bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
                >
                  {sending ? 'Sending...' : 'Send Recovery Link'}
                </button>
              </form>
            </>
          )}

          <div className="pt-1 text-center">
            <a
              href="/login"
              className="text-sm font-semibold text-[var(--ls-brand-800)] underline underline-offset-4 hover:text-[var(--ls-brand-700)]"
            >
              &larr; Back to Sign In
            </a>
          </div>
        </div>
      </div>
    </PublicLayout>
  )
}
