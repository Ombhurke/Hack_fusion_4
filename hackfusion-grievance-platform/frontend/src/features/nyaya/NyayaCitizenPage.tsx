import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { signOutAndRedirectToLogin } from '../../services/authService'
import {
  type NyayaCitizenOutcomeView,
  type NyayaCitizenReferralStatus,
  type NyayaHealthResponse,
  type NyayaProtectedCaseCitizenView,
  fetchCitizenOutcomes,
  fetchCitizenReferralStatuses,
  fetchMyProtectedCases,
  fetchNyayaHealth,
  submitCitizenOutcomeResponse,
  submitProtectedIntake,
} from './nyayaApi'

/**
 * Discreet Citizen Protected Grievance Portal (LokSuno Nyaya).
 * No mandatory photo or GPS. Protected cases never appear in public feeds, maps, or voting.
 */
export const NyayaCitizenPage: React.FC = () => {
  const [health, setHealth] = useState<NyayaHealthResponse | null>(null)
  const [cases, setCases] = useState<NyayaProtectedCaseCitizenView[]>([])
  const [selectedRef, setSelectedRef] = useState<string | null>(null)
  const [referrals, setReferrals] = useState<NyayaCitizenReferralStatus[]>([])
  const [outcomes, setOutcomes] = useState<NyayaCitizenOutcomeView[]>([])
  const [complaintText, setComplaintText] = useState('')
  const [language, setLanguage] = useState<'en' | 'hi' | 'mr'>('en')
  const [responseMessage, setResponseMessage] = useState('')
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const loadCases = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const h = await fetchNyayaHealth()
      setHealth(h)
      const isEnabled = Boolean(h.intake_enabled ?? h.module1_enabled)
      if (!isEnabled) {
        setCases([])
        return
      }
      const list = await fetchMyProtectedCases()
      setCases(list)
      setSelectedRef((prev) => prev ?? list[0]?.tracking_ref ?? null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load protected cases.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadCases()
  }, [loadCases])

  useEffect(() => {
    if (!selectedRef) {
      setReferrals([])
      setOutcomes([])
      return
    }
    let active = true
    void Promise.allSettled([
      fetchCitizenReferralStatuses(selectedRef),
      fetchCitizenOutcomes(selectedRef),
    ]).then(([refRes, outRes]) => {
      if (!active) return
      setReferrals(refRes.status === 'fulfilled' ? refRes.value : [])
      setOutcomes(outRes.status === 'fulfilled' ? outRes.value : [])
    })
    return () => {
      active = false
    }
  }, [selectedRef])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (complaintText.trim().length < 10) {
      setError('Please describe your concern in at least 10 characters.')
      return
    }
    setSubmitting(true)
    setError(null)
    setNotice(null)
    try {
      const created = await submitProtectedIntake({
        complaint_text: complaintText.trim(),
        preferred_language: language,
        idempotency_key: `ui-${Date.now()}`,
      })
      setComplaintText('')
      setNotice(`Protected report registered privately under reference ${created.tracking_ref}.`)
      setSelectedRef(created.tracking_ref)
      await loadCases()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Submission failed.')
    } finally {
      setSubmitting(false)
    }
  }

  const handleRespond = async (
    outcomeId: string,
    kind: 'ACKNOWLEDGED_RECEIPT' | 'EXPRESS_DISSATISFACTION' | 'REQUEST_APPEAL_ASSISTANCE',
  ) => {
    if (!selectedRef) return
    setError(null)
    setNotice(null)
    try {
      await submitCitizenOutcomeResponse(selectedRef, {
        outcome_id: outcomeId,
        response_kind: kind,
        message: responseMessage.trim(),
      })
      setResponseMessage('')
      setNotice('Your confidential response has been recorded. Acknowledgement does not mean agreement.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not record response.')
    }
  }

  const selectedCase = cases.find((c) => c.tracking_ref === selectedRef) ?? null

  return (
    <WorkspaceShell
      workspaceLabel="PROTECTED SUPPORT"
      title="Confidential Support & Reporting"
      subtitle="A private space for sensitive concerns. No photo or GPS location is required, and reports never appear on public maps or feeds."
      navItems={[
        { id: 'citizen_home', label: 'Citizen Portal', href: '/', active: false },
        { id: 'nyaya_citizen', label: 'Confidential Support', href: '/nyaya', active: true },
      ]}
      onSignOut={() => void signOutAndRedirectToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {health && !(health.intake_enabled ?? health.module1_enabled) && (
          <InlineNotice
            tone="warning"
            title="Confidential intake is currently disabled"
            description="Nyaya is in controlled verification mode. Live intake and external referrals remain disabled until authorized review."
          />
        )}
        {error && <InlineNotice tone="danger" title="Request could not be completed" description={error} />}
        {notice && <InlineNotice tone="success" title="Saved privately" description={notice} />}

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <form
            onSubmit={(e) => void handleSubmit(e)}
            className="space-y-3 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-5"
          >
            <h2 className="text-base font-semibold text-[var(--ls-ink)]">Submit a Confidential Report</h2>
            <p className="text-xs text-[var(--ls-muted)]">
              You may write in English, Hindi, or Marathi. Photographs and precise GPS coordinates are not required.
            </p>
            <label className="block text-xs font-medium text-[var(--ls-ink)]" htmlFor="nyaya-lang">
              Preferred language
            </label>
            <select
              id="nyaya-lang"
              value={language}
              onChange={(e) => setLanguage(e.target.value as 'en' | 'hi' | 'mr')}
              className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
            >
              <option value="en">English</option>
              <option value="hi">हिंदी (Hindi)</option>
              <option value="mr">मराठी (Marathi)</option>
            </select>
            <label className="block text-xs font-medium text-[var(--ls-ink)]" htmlFor="nyaya-text">
              Describe what happened (kept strictly confidential)
            </label>
            <textarea
              id="nyaya-text"
              value={complaintText}
              onChange={(e) => setComplaintText(e.target.value)}
              rows={5}
              className="w-full rounded border border-[var(--ls-border-strong)] bg-white p-2.5 text-sm"
              placeholder="Share only what you feel safe sharing..."
            />
            <Button type="submit" variant="primary" disabled={submitting || !(health?.intake_enabled ?? health?.module1_enabled)}>
              {submitting ? 'Submitting privately…' : 'Submit Confidentially'}
            </Button>
          </form>

          <div className="space-y-3 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-7">
            <h2 className="text-base font-semibold text-[var(--ls-ink)]">My Protected Reports ({cases.length})</h2>
            {loading ? (
              <p className="text-sm text-[var(--ls-muted)]">Loading protected reports…</p>
            ) : cases.length === 0 ? (
              <p className="text-sm text-[var(--ls-muted)]">No protected reports submitted yet.</p>
            ) : (
              <div className="space-y-2">
                {cases.map((c) => (
                  <button
                    key={c.case_id}
                    type="button"
                    onClick={() => setSelectedRef(c.tracking_ref)}
                    className={`w-full rounded-lg border p-3 text-left ${
                      c.tracking_ref === selectedRef
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)]'
                        : 'border-[var(--ls-divider)] bg-white hover:bg-[var(--ls-hover)]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-[var(--ls-brand)]">{c.tracking_ref}</span>
                      <StatusBadge label={c.lifecycle_state.replace(/_/g, ' ')} tone="info" />
                    </div>
                  </button>
                ))}
              </div>
            )}

            {selectedCase && (
              <div className="space-y-3 border-t border-[var(--ls-divider)] pt-3">
                <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                  Referral Progress ({selectedCase.tracking_ref})
                </h3>
                {referrals.length === 0 ? (
                  <p className="text-xs text-[var(--ls-muted)]">No external referrals created yet.</p>
                ) : (
                  referrals.map((r, idx) => (
                    <div key={`${r.tracking_ref}-${idx}`} className="rounded border border-[var(--ls-divider)] p-2.5 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-[var(--ls-ink)]">{r.partner_class.replace(/_/g, ' ')}</span>
                        <StatusBadge label={r.referral_state.replace(/_/g, ' ')} tone={r.is_simulated ? 'warning' : 'info'} />
                      </div>
                      <p className="mt-1 text-[var(--ls-muted)]">{r.redacted_status_message}</p>
                    </div>
                  ))
                )}

                <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Verified Outcomes & Appeal Help</h3>
                {outcomes.length === 0 ? (
                  <p className="text-xs text-[var(--ls-muted)]">No verified official outcomes available yet.</p>
                ) : (
                  outcomes.map((o) => (
                    <div key={o.outcome_id} className="space-y-2 rounded border border-[var(--ls-divider)] p-3 text-xs">
                      <p className="font-medium text-[var(--ls-ink)]">{o.redacted_outcome_summary}</p>
                      <p className="text-[var(--ls-muted)]">Acknowledgement does not indicate agreement with the outcome.</p>
                      <input
                        value={responseMessage}
                        onChange={(e) => setResponseMessage(e.target.value)}
                        className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs"
                        placeholder="Optional message for your response or appeal request…"
                      />
                      <div className="flex flex-wrap gap-2">
                        <Button size="sm" variant="secondary" onClick={() => void handleRespond(o.outcome_id, 'ACKNOWLEDGED_RECEIPT')}>
                          Acknowledge Receipt
                        </Button>
                        <Button size="sm" variant="secondary" onClick={() => void handleRespond(o.outcome_id, 'EXPRESS_DISSATISFACTION')}>
                          Express Dissatisfaction
                        </Button>
                        <Button size="sm" variant="primary" onClick={() => void handleRespond(o.outcome_id, 'REQUEST_APPEAL_ASSISTANCE')}>
                          Request Appeal Assistance
                        </Button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </WorkspaceShell>
  )
}
