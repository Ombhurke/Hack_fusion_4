import React, { useEffect, useState } from 'react'
import { LanguageSelector } from '../../components/LanguageSelector'
import type { SanitizedTraceEvent } from './types'

interface PublicExecutionTracePayload {
  visibility: 'public_redacted_trace'
  title: string
  department_code?: string | null
  department_name?: string | null
  status?: string | null
  published_at: string
  expires_at: string
  events: SanitizedTraceEvent[]
  omitted_restricted_count: number
}

const API_BASE = ((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? '').replace(
  /\/+$/,
  '',
)

export interface PublicTraceViewerPageProps {
  shareToken: string
}

/**
 * Unauthenticated, read-only public execution trace viewer (`/trace/:shareToken`).
 * Renders strictly server-redacted B6 allowlist events with explicit redaction notice.
 */
export const PublicTraceViewerPage: React.FC<PublicTraceViewerPageProps> = ({ shareToken }) => {
  const [data, setData] = useState<PublicExecutionTracePayload | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [activeIdx, setActiveIdx] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          const resp = await fetch(
            `${API_BASE}/api/v1/public/execution-trace/${encodeURIComponent(shareToken)}`,
            { signal: controller.signal },
          )
          if (!resp.ok) {
            if (resp.status === 404) {
              throw new Error('This execution trace link is invalid, revoked, or expired.')
            }
            throw new Error(`Unable to load execution trace (${resp.status}).`)
          }
          const json = (await resp.json()) as PublicExecutionTracePayload
          if (controller.signal.aborted) return
          setData(json)
          setError(null)
        } catch (err) {
          if (controller.signal.aborted) return
          setError(err instanceof Error ? err.message : 'Unable to load execution trace.')
        } finally {
          if (!controller.signal.aborted) setLoading(false)
        }
      })()
    }, 0)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [shareToken])

  const events = data?.events ?? []
  const safeIdx = events.length > 0 ? Math.min(activeIdx, events.length - 1) : 0
  const selected = events[safeIdx]

  return (
    <main className="min-h-screen bg-[var(--ls-canvas)] px-4 py-8 text-[var(--ls-ink)]">
      <div className="mx-auto max-w-4xl space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-[var(--ls-brand)]">
              LokSuno · Redacted Execution Trace
            </p>
            <h1 className="mt-1 text-xl font-semibold text-[var(--ls-ink)]">
              {data?.title || 'AI Execution Trace'}
            </h1>
          </div>
          <div className="flex items-center gap-2">
            {data?.department_name ? (
              <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium">
                {data.department_name}
              </span>
            ) : null}
            <LanguageSelector compact />
          </div>
        </header>

        <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-3 text-xs text-[var(--ls-state-warning-fg)]">
          Public-safe view: citizen identity, private descriptions, raw prompts, internal notes,
          approval IDs, and storage URLs are removed server-side before publication.
        </div>

        {loading ? (
          <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-sm text-[var(--ls-muted)]">
            Loading redacted execution trace...
          </div>
        ) : null}

        {!loading && error ? (
          <div
            role="alert"
            className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-6 text-sm text-[var(--ls-state-danger-fg)]"
          >
            {error}
          </div>
        ) : null}

        {!loading && data ? (
          <>
            <section className="flex flex-wrap gap-3 text-xs tabular-nums">
              <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5">
                Outcome: <strong>{data.status || 'RECORDED'}</strong>
              </span>
              <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5">
                Public steps: <strong>{events.length}</strong>
              </span>
              <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5">
                Redacted steps omitted: <strong>{data.omitted_restricted_count}</strong>
              </span>
              <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-[var(--ls-muted)]">
                Expires {new Date(data.expires_at).toLocaleString()}
              </span>
            </section>

            {events.length === 0 ? (
              <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-sm text-[var(--ls-muted)]">
                No public-safe steps were recorded for this trace.
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
                <ol className="divide-y divide-[var(--ls-border)] rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] md:col-span-5">
                  {events.map((ev, idx) => (
                    <li key={`${ev.call_id ?? ev.tool_name}-${idx}`}>
                      <button
                        type="button"
                        onClick={() => setActiveIdx(idx)}
                        className={`flex w-full items-center justify-between gap-2 px-4 py-3 text-left text-xs transition-colors hover:bg-[var(--ls-hover)] ${
                          idx === safeIdx ? 'bg-[var(--ls-brand-50)]' : ''
                        }`}
                      >
                        <span className="font-mono font-medium text-[var(--ls-ink)]">
                          {ev.tool_name}
                        </span>
                        <span className="tabular-nums text-[var(--ls-muted)]">
                          {ev.policy_outcome}
                        </span>
                      </button>
                    </li>
                  ))}
                </ol>

                {selected ? (
                  <aside className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-3 md:col-span-7 h-fit">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-mono font-semibold text-[var(--ls-ink)]">
                        {selected.tool_name}
                      </span>
                      <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-canvas)] px-2 py-0.5 tabular-nums">
                        {selected.policy_outcome}
                        {typeof selected.duration_ms === 'number'
                          ? ` · ${selected.duration_ms}ms`
                          : ''}
                      </span>
                    </div>
                    <p className="text-sm leading-relaxed text-[var(--ls-ink)]">
                      {selected.summary}
                    </p>
                    <p className="text-[11px] text-[var(--ls-muted)]">
                      Step {safeIdx + 1} of {events.length} · Visibility: {selected.visibility}
                    </p>
                  </aside>
                ) : null}
              </div>
            )}
          </>
        ) : null}
      </div>
    </main>
  )
}
