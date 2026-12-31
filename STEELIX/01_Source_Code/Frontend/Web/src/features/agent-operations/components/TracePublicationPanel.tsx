import React, { useEffect, useState } from 'react'
import {
  type PublishedTraceMeta,
  listPublishedTraces,
  publishExecutionTrace,
  revokePublishedTrace,
} from '../api'
import type { DepartmentWorkExecutionRecord } from '../../department-ai/types'

interface TracePublicationPanelProps {
  workItems: DepartmentWorkExecutionRecord[]
}

export const TracePublicationPanel: React.FC<TracePublicationPanelProps> = ({ workItems }) => {
  const [selectedRunId, setSelectedRunId] = useState('')
  const [title, setTitle] = useState('')
  const [expiryMinutes, setExpiryMinutes] = useState(60)
  const [shares, setShares] = useState<PublishedTraceMeta[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const eligible = workItems.filter((w) => Boolean(w.employee_run_id || w.work_item.id))

  const loadShares = async () => {
    try {
      const res = await listPublishedTraces()
      setShares(res.shares)
    } catch {
      // Non-admin staff cannot list admin shares; stay quiet & keep preview available.
    }
  }

  useEffect(() => {
    const t = window.setTimeout(() => {
      void loadShares()
    }, 0)
    return () => window.clearTimeout(t)
  }, [])

  const handlePublish = async (e: React.FormEvent) => {
    e.preventDefault()
    const runId = selectedRunId || eligible[0]?.employee_run_id || eligible[0]?.work_item.id || ''
    if (!runId) {
      setError('Select an eligible execution run to publish.')
      return
    }
    if (title.trim().length < 3) {
      setError('Enter a safe public title (at least 3 characters).')
      return
    }
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      const pub = await publishExecutionTrace({
        run_id: runId,
        title: title.trim(),
        expires_in_minutes: expiryMinutes,
      })
      setTitle('')
      setMessage(`Published public-safe link: ${pub.viewer_path}`)
      await loadShares()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to publish execution trace.')
    } finally {
      setBusy(false)
    }
  }

  const handleRevoke = async (token: string) => {
    setBusy(true)
    setError(null)
    try {
      await revokePublishedTrace(token)
      setMessage('Published execution trace revoked.')
      await loadShares()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to revoke share.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4">
      <form
        onSubmit={handlePublish}
        className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-3 text-xs"
      >
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Publish Redacted Public Execution Trace
          </h3>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Admin only. Sensitive and identity-hiding runs are refused server-side. Links are
            process-local for single-instance hosting, expire automatically, and can be revoked.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="space-y-1">
            <span className="font-medium text-[var(--ls-ink)]">Eligible execution</span>
            <select
              aria-label="Select execution run to publish"
              value={selectedRunId || eligible[0]?.employee_run_id || eligible[0]?.work_item.id || ''}
              onChange={(e) => setSelectedRunId(e.target.value)}
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            >
              {eligible.length === 0 ? <option value="">No executions available</option> : null}
              {eligible.map((w) => {
                const rid = w.employee_run_id || w.work_item.id
                return (
                  <option key={rid} value={rid}>
                    {w.department_code || 'DEPT'} · {w.work_item.status} ({rid.slice(0, 8)})
                  </option>
                )
              })}
            </select>
          </label>
          <label className="space-y-1">
            <span className="font-medium text-[var(--ls-ink)]">Safe public title</span>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Water pipeline investigation trace"
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          </label>
          <label className="space-y-1">
            <span className="font-medium text-[var(--ls-ink)]">Expiry</span>
            <select
              aria-label="Execution trace expiry"
              value={expiryMinutes}
              onChange={(e) => setExpiryMinutes(Number(e.target.value))}
              className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            >
              <option value={15}>15 minutes</option>
              <option value={60}>1 hour</option>
              <option value={240}>4 hours</option>
              <option value={1440}>24 hours</option>
            </select>
          </label>
        </div>

        {error ? <p className="text-[var(--ls-state-danger-fg)]">{error}</p> : null}
        {message ? <p className="text-[var(--ls-state-success-fg)]">{message}</p> : null}

        <button
          type="submit"
          disabled={busy || eligible.length === 0}
          className="rounded-md border border-[var(--ls-brand)] bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
        >
          {busy ? 'Publishing...' : 'Publish trace link'}
        </button>
      </form>

      {shares.length > 0 ? (
        <div className="divide-y divide-[var(--ls-border)] rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] text-xs">
          {shares.map((s) => (
            <div key={s.share_token} className="flex flex-wrap items-center justify-between gap-2 p-3">
              <div>
                <p className="font-semibold text-[var(--ls-ink)]">{s.title}</p>
                <p className="text-[11px] text-[var(--ls-muted)] tabular-nums">
                  {s.revoked ? 'Revoked' : s.expired ? 'Expired' : 'Active'} ·{' '}
                  {s.included_events} public step(s) · expires{' '}
                  {new Date(s.expires_at).toLocaleString()}
                </p>
              </div>
              <div className="flex items-center gap-2">
                {!s.revoked && !s.expired ? (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard?.writeText(
                          `${window.location.origin}${s.viewer_path}`,
                        )
                        setMessage(`Copied ${window.location.origin}${s.viewer_path}`)
                      }}
                      className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 font-medium text-[var(--ls-ink)]"
                    >
                      Copy URL
                    </button>
                    <a
                      href={s.viewer_path}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded border border-[var(--ls-brand)] bg-[var(--ls-surface)] px-2.5 py-1 font-medium text-[var(--ls-brand)]"
                    >
                      Open viewer
                    </a>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleRevoke(s.share_token)}
                      className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2.5 py-1 font-medium text-[var(--ls-state-danger-fg)] disabled:opacity-50"
                    >
                      Revoke
                    </button>
                  </>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}
