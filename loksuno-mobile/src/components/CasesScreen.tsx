import React, { useEffect, useState } from 'react'
import { ArrowLeft, Download, Send } from 'lucide-react'
import {
  downloadReceiptPdf,
  fetchGrievanceDetail,
  fetchMessages,
  fetchWardQueueStatus,
  sendCitizenMessage,
  submitResolutionFeedback,
} from '../lib/api'
import { getStrings } from '../lib/i18n'
import type {
  GrievanceDetail,
  GrievanceFilterGroup,
  GrievanceListResponse,
  GrievanceMessageItem,
  LanguageCode,
  WardQueueStatus,
} from '../types'
import { CivicRightsBlock } from './CivicRightsBlock'
import { StatusBadge } from './StatusBadge'

interface CasesScreenProps {
  locale: LanguageCode
  list: GrievanceListResponse | null
  filter: GrievanceFilterGroup
  loading: boolean
  initialOpenRef?: string | null
  onClearInitialRef?: () => void
  onFilterChange: (next: GrievanceFilterGroup) => void
  onRefresh: () => void
}

const FILTERS: Array<{ id: GrievanceFilterGroup; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'under_review', label: 'Review' },
  { id: 'in_progress', label: 'Active' },
  { id: 'resolved', label: 'Resolved' },
  { id: 'closed', label: 'Closed' },
]

export const CasesScreen: React.FC<CasesScreenProps> = ({
  locale,
  list,
  filter,
  loading,
  initialOpenRef,
  onClearInitialRef,
  onFilterChange,
}) => {
  const s = getStrings(locale)
  const [search, setSearch] = useState('')
  const [detail, setDetail] = useState<GrievanceDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [queue, setQueue] = useState<WardQueueStatus | null>(null)
  const [messages, setMessages] = useState<GrievanceMessageItem[]>([])
  const [replyText, setReplyText] = useState('')
  const [sending, setSending] = useState(false)
  const [rating, setRating] = useState(5)
  const [feedbackComment, setFeedbackComment] = useState('')
  const [feedbackDone, setFeedbackDone] = useState(false)

  const openCase = async (ref: string) => {
    setDetailLoading(true)
    setDetailError(null)
    setFeedbackDone(false)
    try {
      const d = await fetchGrievanceDetail(ref)
      setDetail(d)
      void fetchWardQueueStatus(d.tracking_ref).then(setQueue).catch(() => setQueue(null))
      void fetchMessages(d.tracking_ref)
        .then((p) => setMessages(p.items))
        .catch(() => setMessages([]))
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : 'Unable to open grievance.')
    } finally {
      setDetailLoading(false)
    }
  }

  useEffect(() => {
    if (initialOpenRef) {
      void openCase(initialOpenRef)
      onClearInitialRef?.()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialOpenRef])

  const sendReply = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!detail || !replyText.trim()) return
    setSending(true)
    setDetailError(null)
    try {
      const posted = await sendCitizenMessage(detail.tracking_ref, replyText.trim())
      setMessages((prev) => [...prev, posted])
      setReplyText('')
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : 'Unable to send reply.')
    } finally {
      setSending(false)
    }
  }

  if (detail || detailLoading) {
    return (
      <div className="space-y-4">
        <button
          type="button"
          onClick={() => {
            setDetail(null)
            setQueue(null)
            setMessages([])
          }}
          className="inline-flex min-h-10 items-center gap-1.5 text-xs font-medium text-[var(--ls-brand)]"
        >
          <ArrowLeft className="h-4 w-4" strokeWidth={1.5} />
          Back to {s.casesTitle}
        </button>

        {detailLoading ? (
          <p className="text-xs text-[var(--ls-muted)]">Loading grievance details...</p>
        ) : detail ? (
          <>
            <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="rounded border border-[var(--ls-divider)] bg-white px-2 py-0.5 font-mono text-xs font-medium">
                  {detail.tracking_ref}
                </span>
                <StatusBadge
                  canonicalStatus={detail.canonical_status}
                  label={detail.status_label}
                />
              </div>
              <h2 className="text-base font-semibold text-[var(--ls-ink)]">{detail.title}</h2>
              <p className="whitespace-pre-wrap text-xs leading-relaxed text-[var(--ls-ink-secondary)]">
                {detail.description}
              </p>
              <div className="grid grid-cols-2 gap-2 rounded-lg bg-white p-3 text-xs">
                <div>
                  <span className="block text-[11px] text-[var(--ls-muted)]">Department</span>
                  <span className="font-medium">{detail.department_name}</span>
                </div>
                <div>
                  <span className="block text-[11px] text-[var(--ls-muted)]">SLA</span>
                  <span className="font-mono font-medium">{detail.sla_days} days</span>
                </div>
                <div className="col-span-2">
                  <span className="block text-[11px] text-[var(--ls-muted)]">Location</span>
                  <span className="font-medium">
                    {[detail.locality, detail.taluka_name].filter(Boolean).join(', ')}
                  </span>
                </div>
              </div>
              <button
                type="button"
                onClick={() => void downloadReceiptPdf(detail.tracking_ref)}
                className="inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-lg border border-[var(--ls-divider)] bg-white text-xs font-medium text-[var(--ls-brand)]"
              >
                <Download className="h-4 w-4" strokeWidth={1.5} />
                Download PDF receipt
              </button>
            </section>

            {queue && (queue.queue_position || queue.estimated_visit_window) ? (
              <section className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs">
                <h3 className="font-medium text-[var(--ls-ink)]">Live ward queue</h3>
                <p className="mt-1 text-[var(--ls-muted)]">
                  {queue.queue_position
                    ? `Position #${queue.queue_position} of ${queue.total_active_in_ward ?? queue.queue_position}`
                    : 'Active in queue'}
                  {queue.estimated_visit_window ? ` · ${queue.estimated_visit_window}` : ''}
                </p>
              </section>
            ) : null}

            {detail.canonical_status === 'RESOLVED' && !feedbackDone ? (
              <section className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs">
                <h3 className="font-medium text-[var(--ls-ink)]">Confirm resolution</h3>
                <div className="flex gap-1">
                  {[1, 2, 3, 4, 5].map((n) => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => setRating(n)}
                      className={`min-h-10 flex-1 rounded-lg border font-mono text-xs ${
                        n === rating
                          ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-white'
                          : 'border-[var(--ls-divider)] bg-white'
                      }`}
                    >
                      {n}
                    </button>
                  ))}
                </div>
                <input
                  type="text"
                  placeholder="Share brief feedback (required)"
                  value={feedbackComment}
                  onChange={(e) => setFeedbackComment(e.target.value)}
                  className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-xs"
                />
                <button
                  type="button"
                  onClick={async () => {
                    const comment = feedbackComment.trim()
                    if (!comment) {
                      setDetailError('Please enter brief feedback before submitting your rating.')
                      return
                    }
                    setDetailError(null)
                    try {
                      await submitResolutionFeedback(detail.tracking_ref, {
                        rating,
                        resolution_confirmed: rating >= 3,
                        feedback_comment: comment,
                      })
                      setFeedbackDone(true)
                    } catch (err) {
                      setDetailError(err instanceof Error ? err.message : 'Unable to submit feedback.')
                    }
                  }}
                  className="min-h-10 w-full rounded-lg bg-[var(--ls-brand)] text-xs font-medium text-white"
                >
                  Submit rating
                </button>
              </section>
            ) : null}

            <section className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
              <h3 className="text-xs font-medium text-[var(--ls-ink)]">Communication</h3>
              <div className="space-y-2">
                {messages.length === 0 ? (
                  <p className="text-xs text-[var(--ls-muted)]">No messages yet.</p>
                ) : (
                  messages.map((m) => (
                    <div
                      key={m.id}
                      className={`rounded-lg p-2.5 text-xs ${
                        m.sender_type === 'CITIZEN'
                          ? 'ml-6 bg-[var(--ls-brand)] text-white'
                          : 'mr-6 border border-[var(--ls-divider)] bg-white text-[var(--ls-ink)]'
                      }`}
                    >
                      <p>{m.message_body ?? m.body}</p>
                    </div>
                  ))
                )}
              </div>
              <form onSubmit={(e) => void sendReply(e)} className="flex gap-2 pt-1">
                <input
                  type="text"
                  placeholder="Write a reply"
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                  className="h-10 min-w-0 flex-1 rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-xs"
                />
                <button
                  type="submit"
                  disabled={sending}
                  className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[var(--ls-brand)] text-white disabled:opacity-50"
                >
                  <Send className="h-4 w-4" strokeWidth={1.5} />
                </button>
              </form>
            </section>

            <CivicRightsBlock
              locale={locale}
              report={{
                title: detail.title,
                description: detail.description,
                category_id: detail.category_id,
                category_name: detail.category_name,
                subcategory: detail.subcategory,
                department_name: detail.department_name,
                taluka_name: detail.taluka_name,
                locality: detail.locality,
                sla_days: detail.sla_days,
                tracking_ref: detail.tracking_ref,
              }}
            />
          </>
        ) : null}
      </div>
    )
  }

  const items = (list?.items ?? []).filter((item) => {
    const q = search.trim().toLowerCase()
    if (!q) return true
    return [item.tracking_ref, item.title, item.category_name, item.locality]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
      .includes(q)
  })

  return (
    <div className="space-y-4">
      <h2 className="text-base font-semibold text-[var(--ls-ink)]">{s.casesTitle}</h2>

      <input
        type="search"
        placeholder="Search by ref, title, or locality"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        className="h-11 w-full rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm"
      />

      <div className="flex gap-1.5 overflow-x-auto pb-1">
        {FILTERS.map((f) => (
          <button
            key={f.id}
            type="button"
            onClick={() => onFilterChange(f.id)}
            className={`min-h-9 shrink-0 rounded-lg border px-3 text-xs font-medium ${
              filter === f.id
                ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-white'
                : 'border-[var(--ls-divider)] bg-white text-[var(--ls-ink)]'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {detailError ? (
        <p className="rounded-lg border border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] px-3 py-2 text-xs text-[var(--ls-danger-fg)]">
          {detailError}
        </p>
      ) : null}

      {loading ? (
        <p className="text-xs text-[var(--ls-muted)]">Loading grievances...</p>
      ) : items.length === 0 ? (
        <p className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-center text-xs text-[var(--ls-muted)]">
          No grievances found.
        </p>
      ) : (
        <ul className="space-y-3">
          {items.map((item) => (
            <li
              key={item.id}
              className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4"
            >
              <button
                type="button"
                onClick={() => void openCase(item.tracking_ref)}
                className="w-full space-y-1.5 text-left"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-xs font-medium text-[var(--ls-brand)]">
                    {item.tracking_ref}
                  </span>
                  <StatusBadge canonicalStatus={item.canonical_status} label={item.status_label} />
                </div>
                <div className="text-sm font-medium text-[var(--ls-ink)]">{item.title}</div>
                <div className="text-xs text-[var(--ls-muted)]">
                  {[item.category_name, item.taluka_name].filter(Boolean).join(' · ')}
                </div>
              </button>
              <CivicRightsBlock
                locale={locale}
                compact
                report={{
                  title: item.title,
                  category_id: item.category_id,
                  category_name: item.category_name,
                  subcategory: item.subcategory,
                  department_name: item.department_name,
                  taluka_name: item.taluka_name,
                  locality: item.locality,
                  sla_days: item.sla_days,
                  tracking_ref: item.tracking_ref,
                }}
              />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
