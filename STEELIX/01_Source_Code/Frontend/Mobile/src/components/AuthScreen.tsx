import React, { useState } from 'react'
import { Search, ShieldCheck } from 'lucide-react'
import { trackPublicGrievance } from '../lib/api'
import { getStrings } from '../lib/i18n'
import { getSupabase, isSupabaseConfigured } from '../lib/supabase'
import type { LanguageCode } from '../types'

interface AuthScreenProps {
  locale: LanguageCode
  onChangeLocale: (next: LanguageCode) => void
  onSignedIn: () => void
}

export const AuthScreen: React.FC<AuthScreenProps> = ({
  locale,
  onChangeLocale,
  onSignedIn,
}) => {
  const s = getStrings(locale)
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [publicRef, setPublicRef] = useState('')
  const [trackBusy, setTrackBusy] = useState(false)
  const [trackError, setTrackError] = useState<string | null>(null)
  const [trackResult, setTrackResult] = useState<{
    public_reference: string
    status_label?: string
    category_name?: string
    department_name?: string
    taluka_name?: string
  } | null>(null)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setNotice(null)
    const sb = getSupabase()
    if (!sb) {
      setError('Supabase URL and publishable key are not configured in .env.local.')
      return
    }
    setBusy(true)
    try {
      if (mode === 'login') {
        const { error: err } = await sb.auth.signInWithPassword({
          email: email.trim(),
          password,
        })
        if (err) throw err
        onSignedIn()
      } else {
        const { data, error: err } = await sb.auth.signUp({
          email: email.trim(),
          password,
        })
        if (err) throw err
        if (data.session) {
          onSignedIn()
        } else {
          setNotice('Account created. Check your email to verify and then sign in.')
          setMode('login')
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed.')
    } finally {
      setBusy(false)
    }
  }

  const handleTrack = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!publicRef.trim()) return
    setTrackBusy(true)
    setTrackError(null)
    setTrackResult(null)
    try {
      const res = await trackPublicGrievance(publicRef.trim())
      setTrackResult(res)
    } catch (err) {
      setTrackError(err instanceof Error ? err.message : 'Reference not found.')
    } finally {
      setTrackBusy(false)
    }
  }

  return (
    <div className="safe-top safe-bottom mx-auto flex min-h-screen max-w-md flex-col justify-center gap-6 px-4 py-8">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--ls-brand)] text-white">
            <ShieldCheck className="h-5 w-5" strokeWidth={1.5} />
          </div>
          <div>
            <h1 className="text-lg font-semibold leading-tight text-[var(--ls-ink)]">
              {s.brand}
            </h1>
            <p className="text-xs text-[var(--ls-muted)]">{s.subtitle}</p>
          </div>
        </div>
        <select
          aria-label={s.language}
          value={locale}
          onChange={(e) => onChangeLocale(e.target.value as LanguageCode)}
          className="h-9 rounded-lg border border-[var(--ls-divider)] bg-white px-2 text-xs text-[var(--ls-ink)]"
        >
          <option value="en">EN</option>
          <option value="hi">HI</option>
          <option value="mr">MR</option>
        </select>
      </div>

      <section className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5">
        <div className="mb-4 grid grid-cols-2 gap-1 rounded-lg bg-[var(--ls-surface-subtle)] p-1">
          <button
            type="button"
            onClick={() => setMode('login')}
            className={`min-h-10 rounded-md text-xs font-medium transition-colors ${
              mode === 'login' ? 'bg-white text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'
            }`}
          >
            {s.signIn}
          </button>
          <button
            type="button"
            onClick={() => setMode('register')}
            className={`min-h-10 rounded-md text-xs font-medium transition-colors ${
              mode === 'register' ? 'bg-white text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'
            }`}
          >
            {s.createAccount}
          </button>
        </div>

        {!isSupabaseConfigured() ? (
          <p className="mb-3 rounded-lg border border-[var(--ls-warning-border)] bg-[var(--ls-warning-bg)] p-3 text-xs text-[var(--ls-warning-fg)]">
            Add VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY in loksuno-mobile/.env.local to
            enable sign in.
          </p>
        ) : null}

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
          <div>
            <label htmlFor="mob-email" className="mb-1 block text-xs text-[var(--ls-muted)]">
              {s.email}
            </label>
            <input
              id="mob-email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm text-[var(--ls-ink)]"
            />
          </div>
          <div>
            <label htmlFor="mob-password" className="mb-1 block text-xs text-[var(--ls-muted)]">
              {s.password}
            </label>
            <input
              id="mob-password"
              type="password"
              required
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm text-[var(--ls-ink)]"
            />
          </div>
          {error ? (
            <p
              role="alert"
              className="rounded-lg border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] px-3 py-2 text-xs text-[var(--ls-danger-fg)]"
            >
              {error}
            </p>
          ) : null}
          {notice ? (
            <p className="rounded-lg border border-[var(--ls-success-border)] bg-[var(--ls-success-bg)] px-3 py-2 text-xs text-[var(--ls-success-fg)]">
              {notice}
            </p>
          ) : null}
          <button
            type="submit"
            disabled={busy}
            className="min-h-11 w-full rounded-lg bg-[var(--ls-brand)] px-4 text-sm font-medium text-white transition-colors hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
          >
            {busy ? 'Please wait...' : mode === 'login' ? s.signIn : s.createAccount}
          </button>
        </form>
      </section>

      <section className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
        <h2 className="mb-2 text-xs font-medium text-[var(--ls-ink)]">{s.trackTitle}</h2>
        <form onSubmit={(e) => void handleTrack(e)} className="flex gap-2">
          <input
            type="text"
            placeholder={s.trackPlaceholder}
            value={publicRef}
            onChange={(e) => setPublicRef(e.target.value)}
            className="h-11 min-w-0 flex-1 rounded-lg border border-[var(--ls-divider)] bg-white px-3 font-mono text-sm text-[var(--ls-ink)]"
          />
          <button
            type="submit"
            disabled={trackBusy}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-[var(--ls-divider)] bg-white px-4 text-xs font-medium text-[var(--ls-brand)]"
          >
            <Search className="h-4 w-4" strokeWidth={1.5} />
            {s.trackBtn}
          </button>
        </form>
        {trackError ? (
          <p className="mt-2 text-xs text-[var(--ls-danger-fg)]">{trackError}</p>
        ) : null}
        {trackResult ? (
          <div className="mt-3 rounded-lg border border-[var(--ls-divider)] bg-white p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono font-medium">{trackResult.public_reference}</span>
              <span className="text-[var(--ls-brand)]">{trackResult.status_label}</span>
            </div>
            <p className="mt-1 text-[var(--ls-muted)]">
              {[trackResult.category_name, trackResult.department_name, trackResult.taluka_name]
                .filter(Boolean)
                .join(' · ')}
            </p>
          </div>
        ) : null}
      </section>
    </div>
  )
}
