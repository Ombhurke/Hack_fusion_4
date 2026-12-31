import React, { useEffect, useState } from 'react'
import { API_V1_BASE } from '../sharedAuthFetch'

interface ReceiptData {
  tracking_ref: string
  title: string
  status: string
  department_name: string
  category_name: string
  area: string
  sla_due_at: string | null
  resolved_at: string | null
  updated_at: string | null
  protected: boolean
  requires_officer_final: boolean
  evidence: {
    evidence_id: string
    filename: string
    gps_source: string
    gps_available: boolean
    verification_status: string
    review_reason: string | null
    after_image_url: string | null
    image_redacted_for_privacy: boolean
  } | null
}

/**
 * Citizen completion receipt, explicit YES/NO resolution confirmation,
 * and separate optional 1–5 star rating page.
 * Silence or a star rating alone never closes a grievance.
 */
export const CitizenReceiptPage: React.FC = () => {
  const params =
    typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : new URLSearchParams()
  const ref = params.get('ref') || ''
  const token = params.get('token') || ''

  const [data, setData] = useState<ReceiptData | null>(null)
  const [imgExpired, setImgExpired] = useState(false)
  const [loading, setLoading] = useState(Boolean(ref && token))
  const [error, setError] = useState<string | null>(null)
  const [isResolved, setIsResolved] = useState<'yes' | 'no' | 'unsure' | 'none'>('none')
  const [rating, setRating] = useState<number | null>(null)
  const [comment, setComment] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [result, setResult] = useState<{
    next_action: string
    reason_code: string
    trigger_escalation: boolean
  } | null>(null)

  useEffect(() => {
    if (!ref || !token) return
    let active = true
    setLoading(true)
    setError(null)
    fetch(
      `${API_V1_BASE}/citizen-receipt/${encodeURIComponent(ref)}?token=${encodeURIComponent(token)}`,
    )
      .then(async (res) => {
        if (!res.ok) {
          const body = await res.json().catch(() => null)
          throw new Error(body?.detail || 'Could not load completion receipt.')
        }
        return (await res.json()) as ReceiptData
      })
      .then((json) => {
        if (active) {
          setData(json)
          setImgExpired(false)
        }
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : 'Unable to load receipt.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [ref, token])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ref || !token) return
    setSubmitting(true)
    setError(null)
    try {
      const res = await fetch(`${API_V1_BASE}/citizen-receipt/${encodeURIComponent(ref)}/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          token,
          is_resolved: isResolved,
          rating,
          comment: comment.trim(),
        }),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => null)
        throw new Error(body?.detail || 'Could not submit your confirmation.')
      }
      setResult(await res.json())
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not submit your confirmation.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="min-h-screen bg-[var(--ls-canvas)] px-4 py-8 text-[var(--ls-ink)]">
      <div className="mx-auto max-w-xl space-y-6 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 shadow-sm">
        <header className="border-b border-[var(--ls-divider)] pb-4">
          <p className="text-sm font-medium text-[var(--ls-brand)]">LokSuno completion receipt</p>
          <h1 className="mt-1 text-2xl font-semibold text-[var(--ls-ink)]">
            Confirm resolution and rate the work
          </h1>
        </header>

        {!ref || !token ? (
          <p role="alert" className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-4 text-sm text-[var(--ls-state-warning-fg)]">
            Open the signed receipt link sent to your WhatsApp or email.
          </p>
        ) : loading ? (
          <p className="py-6 text-sm text-[var(--ls-muted)]">Loading completion receipt…</p>
        ) : error ? (
          <p role="alert" className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-sm text-[var(--ls-state-danger-fg)]">
            {error}
          </p>
        ) : data ? (
          <div className="space-y-6 text-sm">
            <section className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-sm font-medium text-[var(--ls-brand)]">
                  {data.tracking_ref}
                </span>
                <span className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-0.5 text-xs font-medium text-[var(--ls-ink)]">
                  {data.status}
                </span>
              </div>
              <h2 className="text-base font-semibold text-[var(--ls-ink)]">{data.title}</h2>
              <p className="text-sm text-[var(--ls-muted)]">
                {data.department_name} · {data.area}
              </p>
              <dl className="grid grid-cols-1 gap-2 border-t border-[var(--ls-divider)] pt-2 text-xs sm:grid-cols-2">
                {data.resolved_at ? (
                  <div>
                    <dt className="text-[var(--ls-muted)]">Resolved at</dt>
                    <dd className="font-mono tabular-nums text-[var(--ls-ink)]">
                      {new Date(data.resolved_at).toLocaleString()}
                    </dd>
                  </div>
                ) : null}
                {data.updated_at ? (
                  <div>
                    <dt className="text-[var(--ls-muted)]">Last updated</dt>
                    <dd className="font-mono tabular-nums text-[var(--ls-ink)]">
                      {new Date(data.updated_at).toLocaleString()}
                    </dd>
                  </div>
                ) : null}
              </dl>
              <a
                href="/portal/grievances"
                className="inline-block text-xs font-medium text-[var(--ls-brand)] underline"
              >
                Open grievance tracking portal
              </a>
            </section>

            {data.evidence ? (
              <section className="space-y-2">
                <h3 className="text-sm font-medium text-[var(--ls-ink)]">
                  Verified AFTER completion photograph
                </h3>
                {data.evidence.image_redacted_for_privacy ? (
                  <p className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs text-[var(--ls-muted)]">
                    Photo hidden to protect privacy on this sensitive grievance.
                  </p>
                ) : data.evidence.after_image_url && !imgExpired ? (
                  <img
                    src={data.evidence.after_image_url}
                    alt="Verified AFTER completion photograph"
                    onError={() => setImgExpired(true)}
                    className="max-h-72 w-full rounded-xl border border-[var(--ls-divider)] object-cover"
                  />
                ) : (
                  <div className="space-y-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs text-[var(--ls-muted)]">
                    <p>
                      {imgExpired
                        ? 'This temporary photo preview link expired.'
                        : `Completion record: ${data.evidence.filename} (${data.evidence.verification_status})`}
                    </p>
                    {imgExpired ? (
                      <button
                        type="button"
                        onClick={() => window.location.reload()}
                        className="font-medium text-[var(--ls-brand)] underline"
                      >
                        Reload receipt to view photo
                      </button>
                    ) : null}
                  </div>
                )}
                <p className="text-xs text-[var(--ls-muted)]">
                  Location source: {data.evidence.gps_source}
                  {data.evidence.review_reason ? ` · Officer note: ${data.evidence.review_reason}` : ''}
                </p>
              </section>
            ) : null}

            {result ? (
              <div role="status" className="rounded-xl border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] p-4 text-sm text-[var(--ls-state-success-fg)]">
                <p className="font-medium">Response recorded</p>
                <p className="mt-1 text-xs text-[var(--ls-state-success-fg)]">
                  {result.trigger_escalation
                    ? 'Your dispute has been escalated for supervisor review without resetting your original SLA.'
                    : 'Thank you. A star rating alone never closes a case; resolution follows verified policy gates.'}
                </p>
              </div>
            ) : (
              <form onSubmit={(e) => void handleSubmit(e)} className="space-y-5">
                <fieldset className="space-y-2">
                  <legend className="text-sm font-medium text-[var(--ls-ink)]">
                    Has your issue been resolved?
                  </legend>
                  <div className="grid grid-cols-3 gap-2">
                    {(
                      [
                        ['yes', 'Yes, resolved'],
                        ['no', 'No, still open'],
                        ['unsure', 'Unsure'],
                      ] as const
                    ).map(([val, label]) => (
                      <button
                        key={val}
                        type="button"
                        onClick={() => setIsResolved(val)}
                        aria-pressed={isResolved === val}
                        className={`min-h-[44px] rounded-lg border px-3 text-sm font-medium transition-colors ${
                          isResolved === val
                            ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                            : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                        }`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </fieldset>

                <fieldset className="space-y-2">
                  <legend className="text-sm font-medium text-[var(--ls-ink)]">
                    Rate the work quality (optional, separate from resolution)
                  </legend>
                  <div className="flex gap-2">
                    {[1, 2, 3, 4, 5].map((star) => (
                      <button
                        key={star}
                        type="button"
                        onClick={() => setRating(rating === star ? null : star)}
                        aria-pressed={rating === star}
                        className={`min-h-[44px] w-11 rounded-lg border text-sm font-medium tabular-nums transition-colors ${
                          rating === star
                            ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                            : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                        }`}
                      >
                        {star}
                      </button>
                    ))}
                  </div>
                </fieldset>

                <div>
                  <label htmlFor="receipt-comment" className="block text-sm font-medium text-[var(--ls-ink)]">
                    Remarks (optional)
                  </label>
                  <textarea
                    id="receipt-comment"
                    rows={2}
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                    placeholder="Share any details if work is incomplete or needs attention"
                    className="mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-sm"
                  />
                </div>

                <button
                  type="submit"
                  disabled={submitting || (isResolved === 'none' && rating === null)}
                  className="min-h-[44px] w-full rounded-lg bg-[var(--ls-brand)] px-4 text-sm font-medium text-[var(--ls-on-brand)] transition-opacity hover:opacity-90 disabled:opacity-45"
                >
                  {submitting ? 'Submitting…' : 'Submit response'}
                </button>
              </form>
            )}
          </div>
        ) : null}
      </div>
    </main>
  )
}
