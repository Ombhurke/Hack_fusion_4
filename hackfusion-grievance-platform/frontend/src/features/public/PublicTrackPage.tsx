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
      <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
        <div className="border-b border-[var(--ls-border-strong)] pb-4">
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)] sm:text-4xl">
            Track a Grievance
          </h1>
          <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
            Check the current status of a civic grievance using its tracking reference. This is a{' '}
            <em className="not-italic font-semibold text-[var(--ls-ink)]">privacy-safe</em>, public
            lookup that shows only non-sensitive status and progress information.
          </p>
        </div>

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 sm:p-6 space-y-3">
          <label htmlFor="track-ref-input" className="block text-sm font-semibold text-[var(--ls-ink)]">
            Tracking reference
          </label>
          <form onSubmit={handleTrack} className="flex flex-col gap-3 sm:flex-row">
            <input
              id="track-ref-input"
              type="text"
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              placeholder="e.g. LS-2026-A1B2C3D4"
              className="flex-1 rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3.5 py-2.5 font-mono text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
            />
            <button
              type="submit"
              disabled={loading}
              className="rounded-md bg-[var(--ls-brand-800)] px-6 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
            >
              {loading ? 'Searching...' : 'Check Status'}
            </button>
          </form>
          <p className="text-xs text-[var(--ls-muted)]">Example: LS-2026-0001</p>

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
          <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-4">
              <span className="rounded bg-[var(--ls-brand-100)] px-2.5 py-1 font-mono text-xs font-bold text-[var(--ls-brand-800)]">
                {result.public_reference}
              </span>
              {result.canonical_status && (
                <span className="rounded-full border border-emerald-300 bg-[#E6F4EA] px-3 py-0.5 text-xs font-semibold text-[#166534]">
                  {result.canonical_status}
                </span>
              )}
            </div>

            {result.title && (
              <h2 className="ls-serif text-2xl font-bold text-[var(--ls-ink)]">{result.title}</h2>
            )}
            {result.public_summary && (
              <p className="text-sm text-[var(--ls-muted)]">{result.public_summary}</p>
            )}

            <dl className="grid grid-cols-1 gap-4 border-t border-b border-[var(--ls-border)] py-4 text-xs sm:grid-cols-3">
              {result.department_name && (
                <div>
                  <dt className="font-semibold text-[var(--ls-muted)]">Department</dt>
                  <dd className="mt-1 text-sm font-medium text-[var(--ls-ink)]">
                    {result.department_name}
                  </dd>
                </div>
              )}
              {result.broad_taluka && (
                <div>
                  <dt className="font-semibold text-[var(--ls-muted)]">Jurisdiction / Locality</dt>
                  <dd className="mt-1 text-sm font-medium text-[var(--ls-ink)]">
                    {result.broad_taluka}
                  </dd>
                </div>
              )}
              {result.created_at && (
                <div>
                  <dt className="font-semibold text-[var(--ls-muted)]">Submitted on</dt>
                  <dd className="mt-1 text-sm font-medium text-[var(--ls-ink)]">
                    {new Date(result.created_at).toLocaleDateString('en-IN')}
                  </dd>
                </div>
              )}
            </dl>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-xs">
              <a
                href="/login"
                className="font-semibold text-[var(--ls-brand-800)] underline underline-offset-4 hover:text-[var(--ls-brand-700)]"
              >
                Sign in for full details &rarr;
              </a>
              <span className="text-[var(--ls-muted)]">
                Sign in to view detailed updates, add a follow-up, or provide additional information.
              </span>
            </div>
          </section>
        )}
      </div>
    </PublicLayout>
  )
}
