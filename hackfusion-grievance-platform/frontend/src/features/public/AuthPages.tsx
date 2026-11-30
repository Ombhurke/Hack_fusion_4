import React, { useState } from 'react'
import { CitizenAuthPanel } from '../../components/CitizenAuthPanel'
import { PublicLayout } from '../../layouts/PublicLayout'
import { getSupabaseClient } from '../../lib/supabaseClient'

export const CitizenLoginPage: React.FC = () => (
  <CitizenAuthPanel
    isVerifyingCallback={false}
    callbackError={null}
    onClearAuthFeedback={() => undefined}
    compactAuthOnly={true}
  />
)

export const CitizenRegisterPage: React.FC = () => (
  <PublicLayout activePath="/register" showAuthActions={false}>
    <div className="mx-auto max-w-md px-4 py-12 space-y-4">
      <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-brand-50)] px-4 py-3 text-xs text-[var(--ls-brand-900)]">
        Citizen accounts are created automatically when you verify your email via Magic Link.
        Public registration never creates officer or administrator accounts.
      </div>
      <CitizenAuthPanel
        isVerifyingCallback={false}
        callbackError={null}
        onClearAuthFeedback={() => undefined}
        compactAuthOnly={true}
      />
    </div>
  </PublicLayout>
)

export const EmailConfirmPage: React.FC = () => (
  <PublicLayout activePath="/auth/confirm">
    <div className="mx-auto max-w-md px-4 py-12">
      <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-center space-y-4">
        <h1 className="text-xl font-bold text-[var(--ls-ink)]">Confirm your email</h1>
        <p className="text-sm text-[var(--ls-muted)]">
          Open the verification or sign-in link sent to your email address in the same browser to
          complete sign-in.
        </p>
        <div className="flex justify-center gap-3">
          <a
            href="/login"
            className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
          >
            Back to sign in
          </a>
        </div>
      </div>
    </div>
  </PublicLayout>
)

export const ForgotPasswordPage: React.FC = () => {
  const [email, setEmail] = useState('')
  const [sending, setSending] = useState(false)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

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
        redirectTo: `${window.location.origin}/auth/callback`,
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

  return (
    <PublicLayout activePath="/forgot-password">
      <div className="mx-auto max-w-md px-4 py-12">
        <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-4">
          <h1 className="text-xl font-bold text-[var(--ls-ink)]">Password recovery</h1>
          <p className="text-sm text-[var(--ls-muted)]">
            Enter your registered email address to receive a password reset link.
          </p>
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="recovery-email" className="block text-sm font-medium text-[var(--ls-ink)]">
                Email address
              </label>
              <input
                id="recovery-email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-1.5 w-full rounded-lg border border-[var(--ls-border)] px-3.5 py-2 text-sm text-[var(--ls-ink)]"
              />
            </div>
            {errorMsg && (
              <p role="alert" className="text-xs text-[var(--ls-danger)]">
                {errorMsg}
              </p>
            )}
            {statusMsg && (
              <p role="status" className="text-xs text-[var(--ls-brand-800)]">
                {statusMsg}
              </p>
            )}
            <button
              type="submit"
              disabled={sending}
              className="w-full rounded-lg bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
            >
              {sending ? 'Sending...' : 'Send recovery email'}
            </button>
          </form>
          <div className="pt-2 text-center">
            <a href="/login" className="text-xs font-medium text-[var(--ls-brand-700)] hover:underline">
              Back to sign in
            </a>
          </div>
        </div>
      </div>
    </PublicLayout>
  )
}
