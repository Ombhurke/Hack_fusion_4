import React, { useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { getOfficerNavItems } from '../officer-portal/officerNav'
import { signOutAndRedirectToLogin } from '../../services/authService'

export interface NyayaAssignedCaseSummary {
  protected_case_id: string
  tracking_ref: string
  routing_track: string
  concern_labels: string[]
  safety_level: 'STANDARD' | 'ELEVATED' | 'URGENT_ESCALATION'
  urgent_escalation_required: boolean
  lifecycle_state: string
  redacted_summary: string
  assignment_id: string
  case_version: number
  created_at: string
}

export interface NyayaPartnerSummary {
  partner_id: string
  partner_code: string
  organization_name: string
  partner_class: 'STATUTORY_AUTHORITY' | 'SUPPORT_PARTNER'
  authority_type: string
  can_determine_legal_outcome: boolean
  legal_jurisdiction: string
  complaint_types_handled: string[]
  verification_status: string
  data_origin: 'SYNTHETIC_DEMO' | 'VERIFIED_REAL'
  eligible_for_live_referral: boolean
}

export interface NyayaOfficerWorkspaceProps {
  cases?: NyayaAssignedCaseSummary[]
  partners?: NyayaPartnerSummary[]
  moduleEnabled?: boolean
  onDeclareConflict?: (caseId: string, reason: string) => void
  onRequestReassignment?: (caseId: string, reason: string) => void
  onAddPrivateNote?: (caseId: string, note: string) => void
}

/**
 * Restricted Sensitive-Case Officer Workspace (Nyaya Module 2).
 * Backend & Supabase RLS enforce real authorization; UI never acts as a security boundary.
 */
export const NyayaOfficerWorkspacePage: React.FC<NyayaOfficerWorkspaceProps> = ({
  cases = [],
  partners = [],
  moduleEnabled = false,
  onDeclareConflict,
  onRequestReassignment,
  onAddPrivateNote,
}) => {
  const [tab, setTab] = useState<'cases' | 'directory'>('cases')
  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(cases[0]?.protected_case_id ?? null)
  const [noteDraft, setNoteDraft] = useState('')
  const [conflictReason, setConflictReason] = useState('')
  const [partnerFilter, setPartnerFilter] = useState<'ALL' | 'STATUTORY_AUTHORITY' | 'SUPPORT_PARTNER'>('ALL')

  const selectedCase = cases.find((c) => c.protected_case_id === selectedCaseId) ?? null
  const filteredPartners = partners.filter((p) => partnerFilter === 'ALL' || p.partner_class === partnerFilter)

  return (
    <WorkspaceShell
      workspaceLabel="NYAYA UNIT"
      title="Protected Case Workspace"
      subtitle="Confidential review queue for authorized sensitive-case officers. External live referrals are disabled."
      navItems={getOfficerNavItems('/officer/nyaya', { isAdmin: false })}
      onSignOut={() => void signOutAndRedirectToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {!moduleEnabled && (
          <InlineNotice
            tone="warning"
            title="Live intake disabled"
            description="Nyaya Modules 1–2 are in controlled verification mode. External referrals remain disabled."
          />
        )}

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
            <div className="space-y-2 lg:col-span-5">
              {cases.length === 0 ? (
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

            <div className="space-y-4 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-7">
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

                  <div className="space-y-2 border-t border-[var(--ls-divider)] pt-3">
                    <label className="block text-xs font-medium text-[var(--ls-ink)]" htmlFor="nyaya-private-note">
                      Private internal note (visible only to assigned officer)
                    </label>
                    <textarea
                      id="nyaya-private-note"
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      rows={3}
                      className="w-full rounded border border-[var(--ls-border-strong)] bg-white p-2 text-sm"
                      placeholder="Add confidential assessment note..."
                    />
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => {
                        if (!noteDraft.trim()) return
                        onAddPrivateNote?.(selectedCase.protected_case_id, noteDraft.trim())
                        setNoteDraft('')
                      }}
                    >
                      Save Private Note
                    </Button>
                  </div>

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
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          if (!conflictReason.trim()) return
                          onDeclareConflict?.(selectedCase.protected_case_id, conflictReason.trim())
                          setConflictReason('')
                        }}
                      >
                        Declare Conflict
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          if (!conflictReason.trim()) return
                          onRequestReassignment?.(selectedCase.protected_case_id, conflictReason.trim())
                          setConflictReason('')
                        }}
                      >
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
                  {cls === 'ALL'
                    ? 'All Partners'
                    : cls === 'STATUTORY_AUTHORITY'
                      ? 'Statutory Authorities'
                      : 'Support Partners'}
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
                  <p className="mt-1 text-xs text-[var(--ls-ink-secondary)]">
                    {p.partner_class === 'SUPPORT_PARTNER'
                      ? 'Support partner (does not determine legal outcomes)'
                      : 'Statutory authority'}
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
