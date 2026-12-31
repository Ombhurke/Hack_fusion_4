import React, { useState } from 'react'
import { ArrowLeft, Eye, EyeOff, LockKeyhole, LogIn, Mail, ShieldCheck } from 'lucide-react'
import { AuthSplitShell } from '../../components/AuthSplitShell'
import { Button, InlineNotice, Input } from '../../components/ui'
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
    <AuthSplitShell
      activePath="/admin/login"
      showShieldBadge={true}
      asideTitle="Platform administration"
      asideDescription="Manage LokSuno securely. Access is restricted to authorised platform administrators."
    >
      <div className="space-y-1.5">
        <div className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ls-muted)]">
          <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[var(--ls-ink)]" strokeWidth={1.75} aria-hidden="true" />
          Restricted access
        </div>
        <h1 className="ls-page-title">Admin Login</h1>
        <p className="text-sm text-[var(--ls-muted)]">
          For authorised platform administrators. Public accounts cannot register here.
        </p>
      </div>

      <form className="space-y-4" onSubmit={handleSubmit} noValidate>
        {errorMessage && (
          <InlineNotice tone="danger" description={errorMessage} />
        )}

        <div className="space-y-1.5">
          <label htmlFor="admin-email" className="block text-sm font-medium text-[var(--ls-ink)]">
            Email address
          </label>
          <Input
            id="admin-email"
            name="email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Administrator email"
            leadingIcon={<Mail className="h-4 w-4" strokeWidth={1.75} />}
            className="min-h-11"
          />
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor="admin-password"
              className="block text-sm font-medium text-[var(--ls-ink)]"
            >
              Password
            </label>
            <a
              href="/forgot-password"
              className="text-xs font-medium text-[var(--ls-link)] hover:underline"
            >
              Forgot password?
            </a>
          </div>
          <div className="relative">
            <Input
              id="admin-password"
              name="password"
              type={showPassword ? 'text' : 'password'}
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter your password"
              leadingIcon={<LockKeyhole className="h-4 w-4" strokeWidth={1.75} />}
              className="min-h-11 pr-20"
            />
            <button
              type="button"
              onClick={() => setShowPassword((prev) => !prev)}
              aria-pressed={showPassword}
              className="absolute right-2 top-1/2 inline-flex -translate-y-1/2 items-center gap-1 rounded-[var(--ls-radius-sm)] px-2 py-1 text-xs font-medium text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
            >
              {showPassword ? (
                <EyeOff className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              ) : (
                <Eye className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              )}
              {showPassword ? 'Hide' : 'Show'}
            </button>
          </div>
        </div>

        <Button
          type="submit"
          variant="primary"
          size="lg"
          fullWidth
          loading={submitting}
          loadingText="Signing in..."
          leadingIcon={<LogIn className="h-4 w-4" strokeWidth={1.75} />}
        >
          Login
        </Button>
      </form>

      <div className="pt-1">
        <a
          href="/"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] transition-colors hover:text-[var(--ls-ink)] hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          Return to public website
        </a>
      </div>
    </AuthSplitShell>
  )
}
