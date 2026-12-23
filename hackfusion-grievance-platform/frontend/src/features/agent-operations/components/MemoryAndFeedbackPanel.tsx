import React, { useCallback, useEffect, useState } from 'react'
import {
  type ApprovedMemoryRecord,
  fetchApprovedAgentMemory,
  revokeApprovedAgentMemory,
  submitAgentFeedback,
} from '../api'
import type { FeedbackKind } from '../types'

interface MemoryDepartmentOption {
  code: string
  name: string
}

interface MemoryAndFeedbackPanelProps {
  defaultDepartmentCode?: string
  departments?: MemoryDepartmentOption[]
}

const FEEDBACK_KINDS: Array<{ id: FeedbackKind; label: string }> = [
  { id: 'helpful', label: 'Helpful' },
  { id: 'unhelpful', label: 'Unhelpful' },
  { id: 'incorrect_classification', label: 'Incorrect classification' },
  { id: 'incorrect_recommendation', label: 'Incorrect recommendation' },
  { id: 'missing_information', label: 'Missing information' },
  { id: 'unsupported_claim', label: 'Unsupported claim' },
  { id: 'incorrect_source', label: 'Incorrect source' },
]

export const MemoryAndFeedbackPanel: React.FC<MemoryAndFeedbackPanelProps> = ({
  defaultDepartmentCode = '',
  departments = [],
}) => {
  const [selectedDepartmentCode, setSelectedDepartmentCode] = useState(defaultDepartmentCode)
  const departmentCode = selectedDepartmentCode || defaultDepartmentCode || departments[0]?.code || ''
  const [memories, setMemories] = useState<ApprovedMemoryRecord[]>([])
  const [loading, setLoading] = useState(Boolean(departmentCode))
  const [unavailableMsg, setUnavailableMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const [recommendationId, setRecommendationId] = useState('')
  const [kind, setKind] = useState<FeedbackKind>('helpful')
  const [comment, setComment] = useState('')
  const [rejectionReason, setRejectionReason] = useState('')

  const loadMemories = useCallback(async (dept: string, signal?: AbortSignal) => {
    const cleaned = dept.trim().toUpperCase()
    if (!cleaned) {
      setMemories([])
      setUnavailableMsg(null)
      setError(null)
      setLoading(false)
      return
    }
    setLoading(true)
    setUnavailableMsg(null)
    setError(null)
    try {
      const res = await fetchApprovedAgentMemory(cleaned, signal)
      if (!signal?.aborted) setMemories(res.items)
    } catch (err) {
      if (signal?.aborted) return
      const msg = err instanceof Error ? err.message : 'Unable to load approved memory.'
      if (msg.includes('503') || msg.toLowerCase().includes('migration')) {
        setUnavailableMsg(msg)
        setMemories([])
      } else {
        setError(msg)
      }
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void loadMemories(departmentCode, controller.signal)
    }, 0)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [departmentCode, loadMemories])

  const handleSubmitFeedback = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!recommendationId.trim() || comment.trim().length < 5) {
      setError('Enter a recommendation reference and at least 5 characters of feedback.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const res = await submitAgentFeedback({
        department_id: departmentCode.trim().toUpperCase(),
        recommendation_id: recommendationId.trim(),
        kind,
        comment: comment.trim(),
        rejection_reason: rejectionReason.trim() || undefined,
      })
      setRecommendationId('')
      setComment('')
      setRejectionReason('')
      setNotice(`Feedback submitted (${res.feedback_id}). Pending manual supervisor review.`)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unable to submit feedback.'
      if (msg.includes('503') || msg.toLowerCase().includes('migration')) {
        setUnavailableMsg(msg)
      } else {
        setError(msg)
      }
    } finally {
      setBusy(false)
    }
  }

  const handleRevoke = async (memoryId: string) => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await revokeApprovedAgentMemory(memoryId, departmentCode)
      setMemories((prev) => prev.filter((m) => m.id !== memoryId))
      setNotice('Approved memory record revoked and excluded from future investigations.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to revoke memory record.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-border)] bg-white px-4 py-3 text-xs">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Approved Departmental Memory &amp; Feedback
          </h3>
          <p className="text-[var(--ls-muted)]">
            Feedback is reviewed by a supervisor before entering approved memory. Memory never
            overrides official policy or permissions.
          </p>
        </div>
        <label className="flex items-center gap-2 text-[var(--ls-muted)]">
          <span>Department</span>
          {departments.length > 0 ? (
            <select
              value={departmentCode}
              onChange={(e) => setSelectedDepartmentCode(e.target.value)}
              className="rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1 text-xs text-[var(--ls-ink)]"
            >
              {departments.map((d) => (
                <option key={d.code} value={d.code}>
                  {d.code} — {d.name}
                </option>
              ))}
            </select>
          ) : (
            <input
              type="text"
              value={departmentCode}
              placeholder="Dept code"
              onChange={(e) => setSelectedDepartmentCode(e.target.value.toUpperCase())}
              className="w-28 rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1 font-mono text-xs text-[var(--ls-ink)]"
            />
          )}
        </label>
      </div>

      {unavailableMsg ? (
        <div
          role="status"
          className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900"
        >
          <strong>Persistent storage unavailable:</strong> {unavailableMsg}
        </div>
      ) : null}

      {error ? (
        <div
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-900"
        >
          {error}
        </div>
      ) : null}

      {notice ? (
        <div
          role="status"
          className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-900"
        >
          {notice}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <form
          onSubmit={(e) => void handleSubmitFeedback(e)}
          className="space-y-3 rounded-xl border border-[var(--ls-border)] bg-white p-4 text-xs lg:col-span-5"
        >
          <h4 className="font-semibold text-[var(--ls-ink)]">Submit Officer Feedback</h4>
          <input
            type="text"
            value={recommendationId}
            onChange={(e) => setRecommendationId(e.target.value)}
            placeholder="Recommendation or run reference"
            aria-label="Recommendation reference"
            className="w-full rounded-md border border-[var(--ls-border-strong)] px-2.5 py-1.5"
          />
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value as FeedbackKind)}
            aria-label="Feedback category"
            className="w-full rounded-md border border-[var(--ls-border-strong)] px-2.5 py-1.5"
          >
            {FEEDBACK_KINDS.map((k) => (
              <option key={k.id} value={k.id}>
                {k.label}
              </option>
            ))}
          </select>
          <textarea
            rows={3}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Describe what was helpful, inaccurate, or missing..."
            aria-label="Feedback comment"
            className="w-full rounded-md border border-[var(--ls-border-strong)] p-2.5"
          />
          <input
            type="text"
            value={rejectionReason}
            onChange={(e) => setRejectionReason(e.target.value)}
            placeholder="Optional rejection reason"
            aria-label="Optional rejection reason"
            className="w-full rounded-md border border-[var(--ls-border-strong)] px-2.5 py-1.5"
          />
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-[var(--ls-brand)] px-3 py-1.5 font-medium text-white disabled:opacity-50"
          >
            Submit feedback
          </button>
        </form>

        <div className="rounded-xl border border-[var(--ls-border)] bg-white p-4 space-y-3 text-xs lg:col-span-7">
          <div className="flex items-center justify-between">
            <h4 className="font-semibold text-[var(--ls-ink)]">
              Approved Memory ({departmentCode})
            </h4>
            <button
              type="button"
              onClick={() => void loadMemories(departmentCode)}
              className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)]"
            >
              Refresh
            </button>
          </div>

          {loading ? (
            <p className="text-[var(--ls-muted)]">Loading approved memory records...</p>
          ) : memories.length === 0 ? (
            <p className="text-[var(--ls-muted)]">
              No active approved memory records found for {departmentCode}.
            </p>
          ) : (
            <ul className="divide-y divide-[var(--ls-border)]">
              {memories.map((m) => (
                <li key={m.id} className="py-2.5 space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                      {m.source_ref} · {m.trust_tier}
                    </span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleRevoke(m.id)}
                      className="rounded border border-rose-300 bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-900 disabled:opacity-50"
                    >
                      Revoke
                    </button>
                  </div>
                  <p className="text-[var(--ls-ink)] leading-relaxed">{m.content}</p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  )
}
