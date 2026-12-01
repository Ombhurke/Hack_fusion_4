import React, { useState } from 'react'
import { CitizenAuthPanel } from '../../components/CitizenAuthPanel'
import { NandedSkylineArtwork } from '../../components/NandedSkylineArtwork'
import { PublicLayout } from '../../layouts/PublicLayout'
import { getSupabaseClient } from '../../lib/supabaseClient'
import { sendCitizenMagicLink } from '../../services/authService'

export const CitizenLoginPage: React.FC = () => (
  <CitizenAuthPanel
    isVerifyingCallback={false}
    callbackError={null}
    onClearAuthFeedback={() => undefined}
    compactAuthOnly={true}
  />
)

export const CitizenRegisterPage: React.FC = () => {
  const [email, setEmail] = useState('')
  const [sending, setSending] = useState(false)
  const [sentEmail, setSentEmail] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMsg(null)
    setSending(true)
    try {
      const res = await sendCitizenMagicLink(email)
      if (!res.ok) {
        setErrorMsg(res.error?.message ?? 'Unable to send registration link.')
        return
      }
      setSentEmail(res.normalizedEmail)
    } finally {
      setSending(false)
    }
  }

  return (
    <PublicLayout activePath="/register" showAuthActions={false}>
      <div className="mx-auto max-w-2xl px-4 py-10 sm:px-6 space-y-6">
        <div className="space-y-3 border-b border-[var(--ls-border)] pb-5">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)] sm:text-4xl">
            Create a Citizen Account
          </h1>
          <p className="text-sm leading-relaxed text-[var(--ls-muted)]">
            Get started with LokSuno. Create your citizen account with passwordless, secure
            sign-in. We&apos;ll send a registration link (Magic Link) to your email address. Public
            registration never creates officer or administrator accounts.
          </p>
        </div>

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
          {sentEmail ? (
            <div className="rounded-md border border-emerald-300 bg-[#E6F4EA] p-4 text-sm text-[#166534]">
              <p className="font-semibold">Registration link sent</p>
              <p className="mt-1">
                Check <strong>{sentEmail}</strong> and open the verification link to complete your
                account setup.
              </p>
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
              {errorMsg && (
                <p role="alert" className="text-xs font-medium text-[var(--ls-danger)]">
                  {errorMsg}
                </p>
              )}
              <button
                type="submit"
                disabled={sending}
                className="rounded-md bg-[var(--ls-brand-800)] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
              >
                {sending ? 'Sending link...' : 'Send Registration Link'}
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
  <PublicLayout activePath="/auth/confirm" showFooterArtwork={true}>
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
      <div className="mx-auto max-w-2xl px-4 py-10 sm:px-6 space-y-6">
        <NandedSkylineArtwork />
        <div className="text-center">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)]">
            Reset Password / Account Recovery
          </h1>
        </div>

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 space-y-5">
          <div className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-4 text-xs leading-relaxed text-[var(--ls-ink)] space-y-1.5">
            <p className="font-semibold">Account recovery guidance for LokSuno:</p>
            <ul className="list-disc pl-5 space-y-1 text-[var(--ls-muted)]">
              <li>
                <strong className="text-[var(--ls-ink)]">Citizens:</strong> We will send you a
                recovery link by email. Citizens normally sign in passwordlessly via Magic Link.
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
