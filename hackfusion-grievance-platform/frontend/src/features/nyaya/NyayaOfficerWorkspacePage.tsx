import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { getOfficerNavItems } from '../officer-portal/officerNav'
import { signOutAndRedirectToLogin } from '../../services/authService'
import {
  type NyayaAssignedCaseSummary,
  type NyayaPartnerSummary,
  type NyayaPrivateNote,
  type NyayaRecommendation,
  type NyayaReferralView,
  authorizeNyayaAdminClosure,
  createCasePrivateNote,
  createSimulatedReferral,
  decideNyayaRecommendation,
  declareNyayaConflict,
  dispatchReferralSimulated,
  fetchCasePrivateNotes,
  fetchCaseRecommendations,
  fetchCaseReferrals,
  fetchMyAssignedNyayaCases,
  fetchNyayaHealth,
  fetchNyayaPartners,
  generateNyayaRecommendation,
  recordOfficialOutcome,
  requestNyayaReassignment,
  verifyOfficialOutcome,
} from './nyayaApi'

export type { NyayaAssignedCaseSummary, NyayaPartnerSummary }

export interface NyayaOfficerWorkspaceProps {
  cases?: NyayaAssignedCaseSummary[]
  partners?: NyayaPartnerSummary[]
  moduleEnabled?: boolean
  onDeclareConflict?: (caseId: string, reason: string) => void
  onRequestReassignment?: (caseId: string, reason: string) => void
  onAddPrivateNote?: (caseId: string, note: string) => void
}

/**
 * Restricted Sensitive-Case Officer Workspace (Nyaya Modules 2–5).
 * Live-wired to backend APIs. Backend & Supabase RLS enforce real authorization;
 * UI visibility is never a security boundary.
 */
export const NyayaOfficerWorkspacePage: React.FC<NyayaOfficerWorkspaceProps> = (props) => {
  const isPropDriven = props.cases !== undefined || props.partners !== undefined

  const [tab, setTab] = useState<'cases' | 'directory'>('cases')
  const [moduleEnabled, setModuleEnabled] = useState<boolean>(props.moduleEnabled ?? false)
  const [cases, setCases] = useState<NyayaAssignedCaseSummary[]>(props.cases ?? [])
  const [partners, setPartners] = useState<NyayaPartnerSummary[]>(props.partners ?? [])
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(props.cases?.[0]?.protected_case_id ?? null)

  const [notes, setNotes] = useState<NyayaPrivateNote[]>([])
  const [recommendations, setRecommendations] = useState<NyayaRecommendation[]>([])
  const [referrals, setReferrals] = useState<NyayaReferralView[]>([])

  const [noteDraft, setNoteDraft] = useState('')
  const [conflictReason, setConflictReason] = useState('')
  const [outcomeSummary, setOutcomeSummary] = useState('')
  const [closureBasis, setClosureBasis] = useState('')
  const [partnerFilter, setPartnerFilter] = useState<'ALL' | 'STATUTORY_AUTHORITY' | 'SUPPORT_PARTNER'>('ALL')

  const [loading, setLoading] = useState(!isPropDriven)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const loadWorkspace = useCallback(async () => {
    if (isPropDriven) return
    setLoading(true)
    setError(null)
    try {
      const h = await fetchNyayaHealth()
      setModuleEnabled(Boolean(h.module2_enabled ?? h.intake_enabled ?? h.module1_enabled))
      const [caseList, partnerList] = await Promise.all([
        fetchMyAssignedNyayaCases(),
        fetchNyayaPartners(true),
      ])
      setCases(caseList)
      setPartners(partnerList)
      setSelectedCaseId((prev) => prev ?? caseList[0]?.protected_case_id ?? null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Access denied or unable to load Nyaya workspace.')
    } finally {
      setLoading(false)
    }
  }, [isPropDriven])

  useEffect(() => {
    void loadWorkspace()
  }, [loadWorkspace])

  const loadSelectedCaseDetails = useCallback(
    async (caseId: string) => {
      if (isPropDriven) return
      const [nRes, rRes, refRes] = await Promise.allSettled([
        fetchCasePrivateNotes(caseId),
        fetchCaseRecommendations(caseId),
        fetchCaseReferrals(caseId),
      ])
      setNotes(nRes.status === 'fulfilled' ? nRes.value : [])
      setRecommendations(rRes.status === 'fulfilled' ? rRes.value : [])
      setReferrals(refRes.status === 'fulfilled' ? refRes.value : [])
    },
    [isPropDriven],
  )

  useEffect(() => {
    if (!selectedCaseId || isPropDriven) return
    void loadSelectedCaseDetails(selectedCaseId)
  }, [selectedCaseId, isPropDriven, loadSelectedCaseDetails])

  const selectedCase = cases.find((c) => c.protected_case_id === selectedCaseId) ?? null
  const filteredPartners = partners.filter((p) => partnerFilter === 'ALL' || p.partner_class === partnerFilter)

  const handleSaveNote = async () => {
    if (!selectedCase || !noteDraft.trim()) return
    if (props.onAddPrivateNote) {
      props.onAddPrivateNote(selectedCase.protected_case_id, noteDraft.trim())
      setNoteDraft('')
      return
    }
    setError(null)
    try {
      await createCasePrivateNote(selectedCase.protected_case_id, noteDraft.trim())
      setNoteDraft('')
      setNotice('Private note saved confidentially.')
      await loadSelectedCaseDetails(selectedCase.protected_case_id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save note.')
    }
  }

  const handleConflict = async () => {
    if (!selectedCase || !conflictReason.trim()) return
    if (props.onDeclareConflict) {
      props.onDeclareConflict(selectedCase.protected_case_id, conflictReason.trim())
      setConflictReason('')
      return
    }
    setError(null)
    try {
      await declareNyayaConflict({
        protected_case_id: selectedCase.protected_case_id,
        officer_user_id: selectedCase.assignment_id,
        conflict_type: 'SELF_DECLARED',
        reason_redacted: conflictReason.trim(),
      })
      setConflictReason('')
      setNotice('Conflict declared and logged for independent review.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not declare conflict.')
    }
  }

  const handleReassign = async () => {
    if (!selectedCase || !conflictReason.trim()) return
    if (props.onRequestReassignment) {
      props.onRequestReassignment(selectedCase.protected_case_id, conflictReason.trim())
      setConflictReason('')
      return
    }
    setError(null)
    try {
      await requestNyayaReassignment({
        protected_case_id: selectedCase.protected_case_id,
        reason_code: conflictReason.trim(),
      })
      setConflictReason('')
      setNotice('Reassignment requested.')
      await loadWorkspace()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not request reassignment.')
    }
  }

  const handleGenerateRec = async () => {
    if (!selectedCase) return
    setError(null)
    try {
      await generateNyayaRecommendation(selectedCase.protected_case_id, 'Nanded District')
      setNotice('AI legal recommendation generated for officer review.')
      await loadSelectedCaseDetails(selectedCase.protected_case_id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not generate recommendation.')
    }
  }

  const handleDecideRec = async (recId: string, decision: 'APPROVE' | 'REJECT') => {
    if (!selectedCase) return
    setError(null)
    try {
      await decideNyayaRecommendation(recId, decision, `${decision} via Nyaya Officer Workspace`)
      setNotice(`Recommendation ${decision === 'APPROVE' ? 'approved' : 'rejected'}.`)
      await loadSelectedCaseDetails(selectedCase.protected_case_id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not record decision.')
    }
  }

  const handleCreateAndDispatchReferral = async (rec: NyayaRecommendation) => {
    if (!selectedCase) return
    const firstPartner = rec.recommended_partners[0]
    if (!firstPartner) {
      setError('No eligible referral partner found on this recommendation.')
      return
    }
    const partnerObj = partners.find((p) => p.partner_code === firstPartner.partner_code)
    setError(null)
    try {
      const ref = await createSimulatedReferral({
        protected_case_id: selectedCase.protected_case_id,
        recommendation_id: rec.recommendation_id,
        partner_code: firstPartner.partner_code,
        approved_channel: partnerObj?.authorized_referral_channels?.[0] ?? 'formal_written',
        draft_text: rec.draft_referral_text,
        consent_confirmed: true,
        idempotency_key: `ui-ref-${rec.recommendation_id}-${Date.now()}`,
      })
      await dispatchReferralSimulated(ref.referral_id)
      setNotice('Simulated referral created and dispatched (live external dispatch disabled).')
      await loadSelectedCaseDetails(selectedCase.protected_case_id)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not dispatch simulated referral.')
    }
  }

  const handleRecordAndVerifyOutcome = async (ref: NyayaReferralView) => {
    if (!selectedCase || outcomeSummary.trim().length < 5) {
      setError('Enter an outcome summary (min 5 characters).')
      return
    }
    setError(null)
    try {
      const out = await recordOfficialOutcome({
        protected_case_id: selectedCase.protected_case_id,
        referral_id: ref.referral_id,
        partner_code: ref.partner_code,
        external_reference: ref.external_reference ?? undefined,
        issuing_authority: ref.partner_name,
        outcome_summary: outcomeSummary.trim(),
      })
      await verifyOfficialOutcome(out.outcome_id, true, 'Verified in Nyaya Officer Workspace')
      setOutcomeSummary('')
      setNotice('Official outcome recorded and verified.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not record/verify outcome.')
    }
  }

  const handleClosure = async () => {
    if (!selectedCase || closureBasis.trim().length < 5) {
      setError('Provide a documented closure basis (min 5 characters).')
      return
    }
    setError(null)
    try {
      await authorizeNyayaAdminClosure(
        selectedCase.protected_case_id,
        closureBasis.trim(),
        'External statutory proceedings remain independent of LokSuno.',
      )
      setClosureBasis('')
      setNotice('Administrative closure authorized and audited.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not authorize closure.')
    }
  }

  return (
    <WorkspaceShell
      workspaceLabel="NYAYA UNIT"
      title="Protected Case Workspace"
      subtitle="Confidential review queue for authorized sensitive-case officers. External live referrals remain disabled."
      navItems={getOfficerNavItems('/officer/nyaya', { isAdmin: false })}
      onSignOut={() => void signOutAndRedirectToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {!moduleEnabled && (
          <InlineNotice
            tone="warning"
            title="Live intake disabled"
            description="Nyaya modules are in controlled verification mode. External referrals remain disabled."
          />
        )}
        {error && <InlineNotice tone="danger" title="Error" description={error} />}
        {notice && <InlineNotice tone="success" title="Updated" description={notice} />}

        <div role="tablist" aria-label="Nyaya workspace tabs" className="flex gap-1 border-b border-[var(--ls-divider)]">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'cases'}
            onClick={() => setTab('cases')}
            className={`border-b-2 px-4 py-2 text-sm font-medium ${
              tab === 'cases' ? 'border-[var(--ls-brand)] text-[var(--ls-brand)]' : 'border-transparent text-[var(--ls-muted)]'
            }`}
          >
            Assigned Cases ({cases.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'directory'}
            onClick={() => setTab('directory')}
            className={`border-b-2 px-4 py-2 text-sm font-medium ${
              tab === 'directory' ? 'border-[var(--ls-brand)] text-[var(--ls-brand)]' : 'border-transparent text-[var(--ls-muted)]'
            }`}
          >
            Referral Partner Directory ({partners.length})
          </button>
        </div>

        {tab === 'cases' ? (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="space-y-2 lg:col-span-4">
              {loading ? (
                <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-sm text-[var(--ls-muted)]">
                  Loading assigned protected cases…
                </div>
              ) : cases.length === 0 ? (
                <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-sm text-[var(--ls-muted)]">
                  No protected cases currently assigned to you.
                </div>
              ) : (
                cases.map((c) => (
                  <button
                    key={c.protected_case_id}
                    type="button"
                    onClick={() => setSelectedCaseId(c.protected_case_id)}
                    className={`w-full rounded-lg border p-3 text-left transition-colors ${
                      c.protected_case_id === selectedCaseId
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)]'
                        : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] hover:bg-[var(--ls-hover)]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-[var(--ls-brand)]">{c.tracking_ref}</span>
                      <StatusBadge
                        label={c.safety_level.replace(/_/g, ' ')}
                        tone={c.urgent_escalation_required ? 'danger' : c.safety_level === 'ELEVATED' ? 'warning' : 'info'}
                      />
                    </div>
                    <p className="mt-1 text-sm font-medium text-[var(--ls-ink)]">{c.redacted_summary}</p>
                    <p className="mt-1 text-xs text-[var(--ls-muted)]">{c.lifecycle_state.replace(/_/g, ' ')}</p>
                  </button>
                ))
              )}
            </div>

            <div className="space-y-4 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-8">
              {!selectedCase ? (
                <p className="text-sm text-[var(--ls-muted)]">Select an assigned protected case to review.</p>
              ) : (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
                    <div>
                      <p className="font-mono text-xs text-[var(--ls-brand)]">{selectedCase.tracking_ref}</p>
                      <h2 className="text-base font-semibold text-[var(--ls-ink)]">Confidential Case Review</h2>
                    </div>
                    <StatusBadge
                      label={selectedCase.safety_level.replace(/_/g, ' ')}
                      tone={selectedCase.urgent_escalation_required ? 'danger' : 'warning'}
                    />
                  </div>
                  <p className="text-sm text-[var(--ls-ink-secondary)]">{selectedCase.redacted_summary}</p>

                  {/* Private Notes */}
                  <div className="space-y-2 border-t border-[var(--ls-divider)] pt-3">
                    <label className="block text-xs font-medium text-[var(--ls-ink)]" htmlFor="nyaya-private-note">
                      Private internal note ({notes.length})
                    </label>
                    <textarea
                      id="nyaya-private-note"
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      rows={2}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-white p-2 text-sm"
                      placeholder="Add confidential assessment note..."
                    />
                    <Button size="sm" variant="primary" onClick={() => void handleSaveNote()}>
                      Save Private Note
                    </Button>
                  </div>

                  {/* Legal AI Recommendation */}
                  {!isPropDriven && (
                    <div className="space-y-2 border-t border-[var(--ls-divider)] pt-3">
                      <div className="flex items-center justify-between gap-2">
                        <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                          Legal AI Recommendations ({recommendations.length})
                        </h3>
                        <Button size="sm" variant="secondary" onClick={() => void handleGenerateRec()}>
                          Run Legal Assistant
                        </Button>
                      </div>
                      {recommendations.map((rec) => (
                        <div key={rec.recommendation_id} className="space-y-2 rounded border border-[var(--ls-divider)] bg-white p-3 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-[var(--ls-ink)]">{rec.legal_frameworks.join(', ') || 'Human Review'}</span>
                            <StatusBadge label={rec.approval_status} tone={rec.approval_status === 'APPROVED' ? 'success' : 'warning'} />
                          </div>
                          <p className="text-[var(--ls-ink-secondary)]">{rec.justification}</p>
                          <div className="flex flex-wrap gap-2">
                            {rec.approval_status === 'PENDING_OFFICER_APPROVAL' && (
                              <>
                                <Button size="sm" variant="primary" onClick={() => void handleDecideRec(rec.recommendation_id, 'APPROVE')}>
                                  Approve
                                </Button>
                                <Button size="sm" variant="secondary" onClick={() => void handleDecideRec(rec.recommendation_id, 'REJECT')}>
                                  Reject
                                </Button>
                              </>
                            )}
                            {rec.approval_status === 'APPROVED' && (
                              <Button size="sm" variant="primary" onClick={() => void handleCreateAndDispatchReferral(rec)}>
                                Create & Dispatch Simulated Referral
                              </Button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Referrals & Outcomes */}
                  {!isPropDriven && referrals.length > 0 && (
                    <div className="space-y-2 border-t border-[var(--ls-divider)] pt-3">
                      <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Referrals & Outcomes ({referrals.length})</h3>
                      <input
                        value={outcomeSummary}
                        onChange={(e) => setOutcomeSummary(e.target.value)}
                        className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs"
                        placeholder="Official outcome summary to record & verify…"
                      />
                      {referrals.map((ref) => (
                        <div key={ref.referral_id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-divider)] bg-white p-2.5 text-xs">
                          <div>
                            <p className="font-medium text-[var(--ls-ink)]">{ref.partner_name}</p>
                            <p className="text-[var(--ls-muted)]">{ref.referral_state.replace(/_/g, ' ')}</p>
                          </div>
                          <Button size="sm" variant="secondary" onClick={() => void handleRecordAndVerifyOutcome(ref)}>
                            Record & Verify Outcome
                          </Button>
                        </div>
                      ))}
                      <div className="flex flex-wrap gap-2 pt-2">
                        <input
                          value={closureBasis}
                          onChange={(e) => setClosureBasis(e.target.value)}
                          className="flex-1 rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs"
                          placeholder="Administrative closure basis…"
                        />
                        <Button size="sm" variant="secondary" onClick={() => void handleClosure()}>
                          Authorize Closure
                        </Button>
                      </div>
                    </div>
                  )}

                  {/* Conflict & Reassignment */}
                  <div className="space-y-2 border-t border-[var(--ls-divider)] pt-3">
                    <label className="block text-xs font-medium text-[var(--ls-ink)]" htmlFor="nyaya-conflict-reason">
                      Conflict-of-interest / Reassignment
                    </label>
                    <input
                      id="nyaya-conflict-reason"
                      value={conflictReason}
                      onChange={(e) => setConflictReason(e.target.value)}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
                      placeholder="Reason (kept confidential)"
                    />
                    <div className="flex flex-wrap gap-2">
                      <Button size="sm" variant="secondary" onClick={() => void handleConflict()}>
                        Declare Conflict
                      </Button>
                      <Button size="sm" variant="secondary" onClick={() => void handleReassign()}>
                        Request Reassignment
                      </Button>
                    </div>
                  </div>
                </>
              )}
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
              {(['ALL', 'STATUTORY_AUTHORITY', 'SUPPORT_PARTNER'] as const).map((cls) => (
                <Button
                  key={cls}
                  size="sm"
                  variant={partnerFilter === cls ? 'primary' : 'secondary'}
                  onClick={() => setPartnerFilter(cls)}
                >
                  {cls === 'ALL' ? 'All Partners' : cls === 'STATUTORY_AUTHORITY' ? 'Statutory Authorities' : 'Support Partners'}
                </Button>
              ))}
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              {filteredPartners.map((p) => (
                <div key={p.partner_id} className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-[var(--ls-ink)]">{p.organization_name}</span>
                    <StatusBadge
                      label={p.data_origin === 'SYNTHETIC_DEMO' ? 'Synthetic Demo' : 'Verified Real'}
                      tone={p.data_origin === 'SYNTHETIC_DEMO' ? 'warning' : 'success'}
                    />
                  </div>
                  <p className="mt-1 text-xs text-[var(--ls-muted)]">
                    {p.authority_type} · {p.legal_jurisdiction}
                  </p>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </WorkspaceShell>
  )
}
