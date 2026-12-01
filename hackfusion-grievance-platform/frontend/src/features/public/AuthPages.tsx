import React, { useEffect, useRef, useState } from 'react'
import { NandedSkylineArtwork } from '../../components/NandedSkylineArtwork'
import { PublicLayout } from '../../layouts/PublicLayout'
import { getSupabaseClient } from '../../lib/supabaseClient'
import { verifyAdminMe } from '../../services/adminApi'
import {
  processAuthCallbackAndRestoreSession,
  signInWithEmailPassword,
  signInWithGoogle,
  signOutCitizenSession,
  signUpWithEmailPassword,
  subscribeCitizenAuthState,
} from '../../services/authService'
import { checkIsActiveOfficer, LokSunoApiError } from '../../services/loksunoApi'

export interface CitizenLoginPageProps {
  onRedirect?: (path: string) => void
}

export const CitizenLoginPage: React.FC<CitizenLoginPageProps> = ({ onRedirect }) => {
  const [authMode, setAuthMode] = useState<'citizen' | 'officer'>('citizen')
  const [isSignUp, setIsSignUp] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [googleSubmitting, setGoogleSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [infoMsg, setInfoMsg] = useState<string | null>(null)
  const manualSubmitInFlightRef = useRef(false)

  const navigateToDashboard = (path: string) => {
    if (onRedirect) {
      onRedirect(path)
    } else if (typeof window !== 'undefined') {
      window.location.assign(path)
    }
  }

  useEffect(() => {
    let active = true

    const redirectAuthenticatedUser = async () => {
      const isOfficer = await checkIsActiveOfficer().catch(() => false)
      if (!active) return
      navigateToDashboard(isOfficer ? '/officer' : '/portal')
    }

    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      if (res.error) {
        setErrorMsg(res.error.message)
      }
      if (res.session?.isAuthenticated) {
        void redirectAuthenticatedUser()
      }
    })

    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active || manualSubmitInFlightRef.current) return
      if (nextSession?.isAuthenticated) {
        void redirectAuthenticatedUser()
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMsg(null)
    setInfoMsg(null)

    if (!email.trim() || !password) {
      setErrorMsg('Please enter both your email address and password.')
      return
    }

    manualSubmitInFlightRef.current = true
    setSubmitting(true)
    try {
      if (authMode === 'citizen' && isSignUp) {
        const res = await signUpWithEmailPassword(email, password)
        if (res.error) {
          setErrorMsg(res.error.message)
          return
        }
        if (res.needsConfirmation) {
          setInfoMsg('Account created. If email confirmation is enabled, check your inbox or sign in now.')
          setIsSignUp(false)
          return
        }
        if (res.session?.isAuthenticated) {
          navigateToDashboard('/portal')
        }
        return
      }

      const { session, error } = await signInWithEmailPassword(email, password)
      if (error || !session) {
        setErrorMsg(error?.message ?? 'Invalid email or password.')
        return
      }

      const isOfficer = await checkIsActiveOfficer().catch(() => false)
      if (authMode === 'officer') {
        if (isOfficer) {
          navigateToDashboard('/officer')
          return
        }
        try {
          await verifyAdminMe()
          navigateToDashboard('/officer')
          return
        } catch (err) {
          await signOutCitizenSession()
          if (err instanceof LokSunoApiError && err.status === 403) {
            setErrorMsg('This account does not have active Officer or Administrator privileges.')
            return
          }
          setErrorMsg(
            err instanceof Error ? err.message : 'Unable to verify officer privileges.',
          )
          return
        }
      }

      // Citizen sign-in: still route officers straight to Officer Dashboard if they hold officer access
      navigateToDashboard(isOfficer ? '/officer' : '/portal')
    } finally {
      manualSubmitInFlightRef.current = false
      setSubmitting(false)
    }
  }

  const handleGoogleLogin = async () => {
    setErrorMsg(null)
    setInfoMsg(null)
    setGoogleSubmitting(true)
    try {
      const res = await signInWithGoogle()
      if (!res.ok) {
        setErrorMsg(res.error?.message ?? 'Unable to start Google sign-in.')
      }
    } finally {
      setGoogleSubmitting(false)
    }
  }

  return (
    <div
      className="min-h-screen bg-[#f5f6f8] px-4 py-8 text-[#14161c] flex flex-col items-center justify-center"
      style={{ fontFamily: "'Inter Tight', 'Helvetica Neue', Arial, sans-serif" }}
    >
      <div className="w-full max-w-md mb-4 flex items-center justify-between">
        <a
          href="/"
          className="inline-flex items-center gap-2 text-sm font-medium text-[#7b7f8a] hover:text-[#14161c] transition"
        >
          <span aria-hidden="true">&larr;</span> Back to Home
        </a>
        <a href="/" className="inline-flex items-center gap-2 text-[#14161c] no-underline">
          <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <path d="M4 16A12 12 0 0 1 16 4" stroke="#14161c" strokeWidth="2.4" strokeLinecap="square" />
            <circle cx="15.5" cy="15.5" r="2" fill="#2b8bf2" />
          </svg>
          <span className="text-lg font-medium tracking-tight">LokSuno</span>
        </a>
      </div>

      <div className="w-full max-w-md border border-[#e6e7ea] bg-white p-7 sm:p-8 shadow-sm space-y-5">
        <div className="text-center space-y-1.5 border-b border-[#e6e7ea] pb-4">
          <h1
            className="text-3xl text-[#14161c]"
            style={{
              fontFamily: "'Newsreader', 'Iowan Old Style', Georgia, serif",
              fontWeight: 340,
              letterSpacing: '-0.03em',
            }}
          >
            {authMode === 'officer'
              ? 'Officer & Admin Sign In'
              : isSignUp
                ? 'Create Citizen Account'
                : 'Citizen Sign In'}
          </h1>
          <p className="text-xs text-[#7b7f8a]">
            {authMode === 'officer'
              ? 'Sign in with your authorised officer/admin credentials.'
              : 'Sign in with Email & Password or Google to access your dashboard.'}
          </p>
        </div>

        <div className="grid grid-cols-2 gap-2 bg-[#f5f6f8] p-1" role="tablist" aria-label="Sign-in role">
          <button
            type="button"
            role="tab"
            aria-selected={authMode === 'citizen'}
            onClick={() => {
              setAuthMode('citizen')
              setErrorMsg(null)
              setInfoMsg(null)
            }}
            className={`px-3 py-2 text-xs font-semibold tracking-wide transition ${
              authMode === 'citizen'
                ? 'bg-[#2b8bf2] text-white'
                : 'bg-transparent text-[#14161c] hover:bg-white'
            }`}
          >
            Citizen Sign In
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={authMode === 'officer'}
            onClick={() => {
              setAuthMode('officer')
              setIsSignUp(false)
              setErrorMsg(null)
              setInfoMsg(null)
            }}
            className={`px-3 py-2 text-xs font-semibold tracking-wide transition ${
              authMode === 'officer'
                ? 'bg-[#2b8bf2] text-white'
                : 'bg-transparent text-[#14161c] hover:bg-white'
            }`}
          >
            Officer / Admin Sign In
          </button>
        </div>

        {errorMsg && (
          <div
            role="alert"
            className="border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs font-medium text-red-700"
          >
            {errorMsg}
          </div>
        )}

        {infoMsg && (
          <div
            role="status"
            className="border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-800"
          >
            {infoMsg}
          </div>
        )}

        {authMode === 'citizen' && (
          <>
            <button
              type="button"
              disabled={googleSubmitting || submitting}
              onClick={() => void handleGoogleLogin()}
              className="flex w-full items-center justify-center gap-2.5 border border-[#e6e7ea] bg-white px-4 py-2.5 text-sm font-medium text-[#14161c] hover:bg-[#f5f6f8] disabled:opacity-60 transition"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  fill="#4285F4"
                  d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"
                />
                <path
                  fill="#34A853"
                  d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"
                />
                <path
                  fill="#FBBC05"
                  d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"
                />
                <path
                  fill="#EA4335"
                  d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"
                />
              </svg>
              {googleSubmitting ? 'Connecting to Google...' : 'Continue with Google'}
            </button>

            <div className="relative flex items-center py-1">
              <div className="flex-grow border-t border-[#e6e7ea]" />
              <span className="mx-3 shrink text-[11px] font-medium uppercase tracking-wider text-[#7b7f8a]">
                or with email
              </span>
              <div className="flex-grow border-t border-[#e6e7ea]" />
            </div>
          </>
        )}

        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <div>
            <label htmlFor="auth-email" className="block text-sm font-medium text-[#14161c]">
              Email address
            </label>
            <input
              id="auth-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder={authMode === 'officer' ? 'officer@loksuno.gov.in' : 'you@example.com'}
              className="mt-1.5 w-full border border-[#e6e7ea] bg-white px-3.5 py-2.5 text-sm text-[#14161c] focus:border-[#2b8bf2] focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="auth-password" className="block text-sm font-medium text-[#14161c]">
              Password
            </label>
            <div className="relative mt-1.5">
              <input
                id="auth-password"
                type={showPassword ? 'text' : 'password'}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                className="w-full border border-[#e6e7ea] bg-white px-3.5 py-2.5 pr-16 text-sm text-[#14161c] focus:border-[#2b8bf2] focus:outline-none"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-xs font-medium text-[#7b7f8a] hover:text-[#14161c]"
              >
                {showPassword ? 'Hide' : 'Show'}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting || googleSubmitting}
            className="w-full bg-[#2b8bf2] px-5 py-2.5 text-sm font-medium text-white hover:bg-[#1f78dc] disabled:opacity-60 transition"
          >
            {submitting
              ? 'Please wait...'
              : authMode === 'officer'
                ? 'Sign In to Officer Dashboard'
                : isSignUp
                  ? 'Create Citizen Account'
                  : 'Sign In'}
          </button>
        </form>

        {authMode === 'citizen' && (
          <p className="text-center text-xs text-[#7b7f8a]">
            {isSignUp ? 'Already have an account?' : "Don't have an account?"}{' '}
            <button
              type="button"
              onClick={() => {
                setIsSignUp((prev) => !prev)
                setErrorMsg(null)
                setInfoMsg(null)
              }}
              className="font-medium text-[#2b8bf2] underline underline-offset-4"
            >
              {isSignUp ? 'Sign In' : 'Create Account'}
            </button>
          </p>
        )}
      </div>
    </div>
  )
}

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
    <PublicLayout activePath="/register" showAuthActions={false}>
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
