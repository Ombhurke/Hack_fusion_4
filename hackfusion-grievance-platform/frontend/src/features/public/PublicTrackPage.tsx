import React, { useState } from 'react'
import { ErrorStateCard, LoadingStateCard } from '../../components/SystemStates'
import { PublicLayout } from '../../layouts/PublicLayout'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? ''

interface PublicTrackResult {
  public_reference: string
  title?: string
  public_summary?: string
  department_name?: string
  broad_taluka?: string | null
  canonical_status?: string
  created_at?: string
}

export const PublicTrackPage: React.FC = () => {
  const [reference, setReference] = useState('')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<PublicTrackResult | null>(null)
  const [errorCode, setErrorCode] = useState<404 | 429 | 503 | 500 | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  const handleTrack = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = reference.trim()
    if (!trimmed) {
      setErrorMessage('Please enter a valid grievance tracking reference.')
      return
    }
    setLoading(true)
    setErrorCode(null)
    setErrorMessage(null)
    setResult(null)
    try {
      const resp = await fetch(
        `${API_BASE_URL}/api/v1/public/grievances/${encodeURIComponent(trimmed)}`,
      )
      if (!resp.ok) {
        if (resp.status === 404) setErrorCode(404)
        else if (resp.status === 429) setErrorCode(429)
        else if (resp.status === 503) setErrorCode(503)
        else setErrorCode(500)
        try {
          const body = (await resp.json()) as { detail?: string }
          if (body?.detail) setErrorMessage(body.detail)
        } catch {
          // keep default
        }
        return
      }
      const data = (await resp.json()) as PublicTrackResult
      setResult(data)
    } catch {
      setErrorCode(503)
      setErrorMessage('Unable to reach the public tracking service.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <PublicLayout activePath="/track">
      <div className="mx-auto max-w-3xl px-4 py-10 sm:px-6 lg:px-8 space-y-6">
        <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 shadow-xs space-y-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
              Public Reference Lookup
            </p>
            <h1 className="mt-1 text-2xl font-bold text-[var(--ls-ink)]">Track a Grievance</h1>
            <p className="mt-1 text-sm text-[var(--ls-muted)]">
              Enter your LokSuno tracking reference to view public-safe status information. Private
              details and sensitive cases require citizen sign-in.
            </p>
          </div>

          <form onSubmit={handleTrack} className="flex flex-col gap-3 sm:flex-row">
            <label htmlFor="track-ref-input" className="sr-only">
              Tracking Reference
            </label>
            <input
              id="track-ref-input"
              type="text"
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              placeholder="e.g. LS-2026-A1B2C3D4"
              className="flex-1 rounded-lg border border-[var(--ls-border)] px-3.5 py-2.5 text-sm text-[var(--ls-ink)]"
            />
            <button
              type="submit"
              disabled={loading}
              className="rounded-lg bg-[var(--ls-brand-800)] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
            >
              {loading ? 'Searching...' : 'Track now'}
            </button>
          </form>

          {errorMessage && !errorCode && (
            <p role="alert" className="text-xs font-medium text-[var(--ls-danger)]">
              {errorMessage}
            </p>
          )}
        </div>

        {loading && <LoadingStateCard title="Looking up reference" />}

        {errorCode && (
          <ErrorStateCard
            code={errorCode}
            description={errorMessage ?? undefined}
            primaryAction={{ label: 'Sign in for full case view', href: '/login' }}
            secondaryAction={{
              label: 'Clear search',
              onClick: () => {
                setErrorCode(null)
                setErrorMessage(null)
              },
            }}
          />
        )}

        {result && (
          <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
              <span className="font-mono text-sm font-bold text-[var(--ls-brand-800)]">
                {result.public_reference}
              </span>
              {result.canonical_status && (
                <span className="rounded-full bg-[var(--ls-brand-100)] px-3 py-0.5 text-xs font-semibold text-[var(--ls-brand-900)]">
                  {result.canonical_status}
                </span>
              )}
            </div>
            {result.title && (
              <h2 className="text-lg font-semibold text-[var(--ls-ink)]">{result.title}</h2>
            )}
            {result.public_summary && (
              <p className="text-sm text-[var(--ls-muted)]">{result.public_summary}</p>
            )}
            <dl className="grid grid-cols-1 gap-3 pt-2 text-xs sm:grid-cols-2">
              {result.department_name && (
                <div>
                  <dt className="text-[var(--ls-muted)]">Department</dt>
                  <dd className="font-semibold text-[var(--ls-ink)]">{result.department_name}</dd>
                </div>
              )}
              {result.broad_taluka && (
                <div>
                  <dt className="text-[var(--ls-muted)]">Area / Taluka</dt>
                  <dd className="font-semibold text-[var(--ls-ink)]">{result.broad_taluka}</dd>
                </div>
              )}
            </dl>
          </section>
        )}
      </div>
    </PublicLayout>
  )
}
