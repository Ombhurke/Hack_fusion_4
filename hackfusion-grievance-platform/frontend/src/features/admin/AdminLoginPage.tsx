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
    <div className="min-h-screen bg-slate-50 flex flex-col justify-center py-12 px-4 sm:px-6 lg:px-8">
      <div className="sm:mx-auto sm:w-full sm:max-w-md">
        <div className="flex items-center justify-center gap-3">
          <div
            className="h-10 w-10 rounded-lg bg-slate-900 text-white flex items-center justify-center font-bold text-lg tracking-tight"
            aria-hidden="true"
          >
            LS
          </div>
          <span className="text-xl font-semibold text-slate-900 tracking-tight">LokSuno</span>
        </div>
        <h1 className="mt-6 text-center text-2xl font-bold tracking-tight text-slate-900">
          Admin Login
        </h1>
        <p className="mt-2 text-center text-sm text-slate-600">
          Sign in with an authorised platform administrator account.
        </p>
      </div>

      <div className="mt-8 sm:mx-auto sm:w-full sm:max-w-md">
        <div className="bg-white py-8 px-6 shadow-sm border border-slate-200 rounded-xl sm:px-8">
          <form className="space-y-5" onSubmit={handleSubmit} noValidate>
            <div>
              <label htmlFor="admin-email" className="block text-sm font-medium text-slate-700">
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
                placeholder="admin@loksuno.gov.in"
                className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
              />
            </div>

            <div>
              <label htmlFor="admin-password" className="block text-sm font-medium text-slate-700">
                Password
              </label>
              <div className="mt-1.5 relative">
                <input
                  id="admin-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="block w-full rounded-lg border border-slate-300 px-3 py-2 pr-16 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  className="absolute inset-y-0 right-0 px-3 text-xs font-medium text-slate-600 hover:text-slate-900"
                >
                  {showPassword ? 'Hide' : 'Show'}
                </button>
              </div>
            </div>

            {errorMessage && (
              <div
                role="alert"
                className="rounded-lg border border-red-200 bg-red-50 px-3 py-2.5 text-sm text-red-700"
              >
                {errorMessage}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full flex justify-center py-2.5 px-4 border border-transparent rounded-lg shadow-sm text-sm font-semibold text-white bg-slate-900 hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-slate-900 disabled:opacity-60"
            >
              {submitting ? 'Signing in...' : 'Login'}
            </button>
          </form>

          <div className="mt-6 pt-5 border-t border-slate-100 text-center">
            <a href="/" className="text-xs font-medium text-slate-600 hover:text-slate-900">
              Back to Citizen Portal
            </a>
          </div>
        </div>
      </div>
    </div>
  )
}
