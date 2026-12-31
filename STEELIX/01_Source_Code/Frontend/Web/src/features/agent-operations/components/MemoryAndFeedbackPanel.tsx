import React, { useCallback, useEffect, useState } from 'react'
import {
  type ApprovedMemoryRecord,
  type MemoryExplorerResponse,
  fetchAdminMemoryExplorer,
  reviewAdminMemoryRecord,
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

const STATUS_FILTERS: Array<{ id: string; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'approved', label: 'Trusted' },
  { id: 'pending_review', label: 'Pending' },
  { id: 'rejected', label: 'Rejected' },
  { id: 'revoked', label: 'Revoked' },
]

const PAGE_SIZE = 15

function statusBadgeClass(status: string): string {
  switch (status) {
    case 'approved':
      return 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
    case 'pending_review':
      return 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
    case 'rejected':
    case 'revoked':
      return 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
    default:
      return 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]'
  }
}

export const MemoryAndFeedbackPanel: React.FC<MemoryAndFeedbackPanelProps> = ({
  defaultDepartmentCode = '',
  departments = [],
}) => {
  const [selectedDepartmentCode, setSelectedDepartmentCode] = useState(defaultDepartmentCode)
  const departmentCode =
    selectedDepartmentCode || defaultDepartmentCode || departments[0]?.code || ''
  const [statusFilter, setStatusFilter] = useState<string>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [offset, setOffset] = useState(0)

  const [explorer, setExplorer] = useState<MemoryExplorerResponse | null>(null)
  const [memories, setMemories] = useState<ApprovedMemoryRecord[]>([])
  const [loading, setLoading] = useState(Boolean(departmentCode))
  const [unavailableMsg, setUnavailableMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const [reviewingId, setReviewingId] = useState<string | null>(null)
  const [reviewDecision, setReviewDecision] = useState<'approve' | 'reject' | 'revoke'>('approve')
  const [reviewReason, setReviewReason] = useState('')

  const [recommendationId, setRecommendationId] = useState('')
  const [kind, setKind] = useState<FeedbackKind>('helpful')
  const [comment, setComment] = useState('')
  const [rejectionReason, setRejectionReason] = useState('')

  const loadMemories = useCallback(
    async (
      dept: string,
      status: string,
      search: string,
      pageOffset: number,
      signal?: AbortSignal,
    ) => {
      const cleaned = dept.trim().toUpperCase()
      if (!cleaned) {
        setExplorer(null)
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
        const res = await fetchAdminMemoryExplorer(
          {
            departmentId: cleaned,
            reviewStatus: status,
            search,
            limit: PAGE_SIZE,
            offset: pageOffset,
          },
          signal,
        )
        if (!signal?.aborted) {
          setExplorer(res)
          setMemories(res.items)
        }
      } catch (err) {
        if (signal?.aborted) return
        const msg = err instanceof Error ? err.message : 'Unable to load departmental memory.'
        // Never render stale/empty "no records" as success when a DB/permission error occurred.
        setExplorer(null)
        setMemories([])
        if (msg.includes('503') || msg.toLowerCase().includes('migration')) {
          setUnavailableMsg(msg)
        } else {
          setError(msg)
        }
      } finally {
        if (!signal?.aborted) setLoading(false)
      }
    },
    [],
  )

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void loadMemories(departmentCode, statusFilter, searchQuery, offset, controller.signal)
    }, 150)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [departmentCode, statusFilter, searchQuery, offset, loadMemories])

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
      setNotice(`Feedback submitted (${res.feedback_id}). Pending manual admin review.`)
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

  const handleConfirmReview = async () => {
    if (!reviewingId) return
    if (reviewReason.trim().length < 5) {
      setError('Enter a review reason of at least 5 characters.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const res = await reviewAdminMemoryRecord({
        memoryId: reviewingId,
        departmentId: departmentCode,
        decision: reviewDecision,
        reason: reviewReason.trim(),
      })
      setReviewingId(null)
      setReviewReason('')
      setNotice(`Memory ${res.review_status} (receipt ${res.receipt_id.slice(0, 8)}).`)
      void loadMemories(departmentCode, statusFilter, searchQuery, offset)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to update memory record.')
    } finally {
      setBusy(false)
    }
  }

  const counts = explorer?.status_counts ?? {}
  const total = explorer?.total ?? memories.length
  const empScope = explorer?.employee_scope

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 text-xs">
        <div className="space-y-0.5">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Departmental Memory &amp; Feedback
          </h3>
          <p className="text-[var(--ls-muted)]">
            Scoped facts, pending AI proposals, and reviewed history. AI proposals stay pending
            until approved by an administrator.
          </p>
          {empScope?.employee_name ? (
            <p className="text-[11px] text-[var(--ls-ink-secondary)]">
              Employee: <span className="font-medium">{empScope.employee_name}</span> · Status:{' '}
              {empScope.status}
              {empScope.active_revision_number ? ` · Rev v${empScope.active_revision_number}` : ''}
            </p>
          ) : null}
        </div>
        <label className="flex items-center gap-2 text-[var(--ls-muted)]">
          <span>Department</span>
          {departments.length > 0 ? (
            <select
              value={departmentCode}
              onChange={(e) => {
                setSelectedDepartmentCode(e.target.value)
                setOffset(0)
              }}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs text-[var(--ls-ink)]"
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
              onChange={(e) => {
                setSelectedDepartmentCode(e.target.value.toUpperCase())
                setOffset(0)
              }}
              className="w-28 rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 font-mono text-xs text-[var(--ls-ink)]"
            />
          )}
        </label>
      </div>

      {unavailableMsg ? (
        <div
          role="status"
          className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-3 text-xs text-[var(--ls-state-warning-fg)]"
        >
          <strong>Persistent storage unavailable:</strong> {unavailableMsg}
        </div>
      ) : null}

      {error ? (
        <div
          role="alert"
          className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 py-3 text-xs text-[var(--ls-state-danger-fg)]"
        >
          {error}
        </div>
      ) : null}

      {notice ? (
        <div
          role="status"
          className="rounded-lg border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-4 py-3 text-xs text-[var(--ls-state-success-fg)]"
        >
          {notice}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="space-y-3 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-xs lg:col-span-8">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Memory status filter">
              {STATUS_FILTERS.map((sf) => {
                const count = sf.id === 'all' ? undefined : counts[sf.id]
                const active = statusFilter === sf.id
                return (
                  <button
                    key={sf.id}
                    type="button"
                    onClick={() => {
                      setStatusFilter(sf.id)
                      setOffset(0)
                    }}
                    className={`rounded-md border px-2.5 py-1 text-[11px] font-medium ${
                      active
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                        : 'border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]'
                    }`}
                  >
                    {sf.label}
                    {typeof count === 'number' ? ` (${count})` : ''}
                  </button>
                )
              })}
            </div>
            <div className="flex items-center gap-2">
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value)
                  setOffset(0)
                }}
                placeholder="Search content or source..."
                aria-label="Search memory records"
                className="w-44 rounded-md border border-[var(--ls-border-strong)] px-2.5 py-1 text-xs"
              />
              <button
                type="button"
                onClick={() => void loadMemories(departmentCode, statusFilter, searchQuery, offset)}
                className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)]"
              >
                Refresh
              </button>
            </div>
          </div>

          {reviewingId ? (
            <div className="space-y-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3">
              <div className="font-medium text-[var(--ls-ink)]">
                Confirm {reviewDecision} reason (required for audit log)
              </div>
              <input
                type="text"
                value={reviewReason}
                onChange={(e) => setReviewReason(e.target.value)}
                placeholder="Reason for this decision (min 5 characters)..."
                aria-label="Memory review reason"
                className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
              />
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleConfirmReview()}
                  className="rounded-md bg-[var(--ls-brand)] px-3 py-1 text-[11px] font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
                >
                  Confirm {reviewDecision}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    setReviewingId(null)
                    setReviewReason('')
                  }}
                  className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1 text-[11px] text-[var(--ls-ink)]"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : null}

          {loading ? (
            <p className="py-4 text-[var(--ls-muted)]">Loading departmental memory records...</p>
          ) : memories.length === 0 ? (
            <p className="py-4 text-[var(--ls-muted)]">
              No memory records match the current filter for {departmentCode || 'this department'}.
            </p>
          ) : (
            <ul className="divide-y divide-[var(--ls-border)]">
              {memories.map((m) => {
                const rStatus = m.review_status || (m.revoked_at ? 'revoked' : 'approved')
                return (
                  <li key={m.id} className="space-y-1.5 py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${statusBadgeClass(rStatus)}`}
                        >
                          {rStatus.replace(/_/g, ' ')}
                        </span>
                        <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                          {m.trust_tier} · {m.memory_type || m.category}
                          {m.tracking_ref ? ` · ${m.tracking_ref}` : ''}
                          {m.pinned_epoch ? ` · e${m.pinned_epoch}` : ''}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {rStatus === 'pending_review' ? (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => {
                                setReviewingId(m.id)
                                setReviewDecision('approve')
                                setReviewReason('')
                              }}
                              className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-success-fg)] disabled:opacity-50"
                            >
                              Approve
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => {
                                setReviewingId(m.id)
                                setReviewDecision('reject')
                                setReviewReason('')
                              }}
                              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink-secondary)] disabled:opacity-50"
                            >
                              Reject
                            </button>
                          </>
                        ) : null}
                        {rStatus === 'approved' ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => {
                              setReviewingId(m.id)
                              setReviewDecision('revoke')
                              setReviewReason('')
                            }}
                            className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-danger-fg)] disabled:opacity-50"
                          >
                            Revoke
                          </button>
                        ) : null}
                      </div>
                    </div>
                    <p className="leading-relaxed text-[var(--ls-ink)]">{m.content}</p>
                    <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--ls-muted)]">
                      <span className="font-mono">Source: {m.source_ref}</span>
                      {typeof m.retrieval_count === 'number' ? (
                        <span>Recalled: {m.retrieval_count}x</span>
                      ) : null}
                      {m.conflict_group_id ? (
                        <span className="text-[var(--ls-state-warning-fg)]">Conflict flagged</span>
                      ) : null}
                      {m.review_reason ? <span>Note: {m.review_reason}</span> : null}
                    </div>
                  </li>
                )
              })}
            </ul>
          )}

          {total > PAGE_SIZE ? (
            <div className="flex items-center justify-between border-t border-[var(--ls-border)] pt-2.5 text-[11px] text-[var(--ls-muted)]">
              <span>
                Showing {offset + 1}–{Math.min(offset + memories.length, total)} of {total}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={offset === 0 || loading}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                  className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1 text-[var(--ls-ink)] disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={offset + PAGE_SIZE >= total || loading}
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                  className="rounded border border-[var(--ls-border-strong)] px-2.5 py-1 text-[var(--ls-ink)] disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          ) : null}
        </div>

        <form
          onSubmit={(e) => void handleSubmitFeedback(e)}
          className="space-y-3 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-xs lg:col-span-4"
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
            className="rounded-md bg-[var(--ls-brand)] px-3 py-1.5 font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
          >
            Submit feedback
          </button>

          {explorer?.pending_workflows && explorer.pending_workflows.length > 0 ? (
            <div className="space-y-1.5 border-t border-[var(--ls-border)] pt-3">
              <div className="text-[11px] font-semibold text-[var(--ls-ink)]">
                Active / waiting workflows ({explorer.pending_workflows.length})
              </div>
              <ul className="space-y-1 text-[11px] text-[var(--ls-muted)]">
                {explorer.pending_workflows.slice(0, 5).map((wf) => (
                  <li key={wf.thread_id} className="font-mono">
                    {wf.tracking_ref} · e{wf.epoch} · {wf.status}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </form>
      </div>
    </section>
  )
}
