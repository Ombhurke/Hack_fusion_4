import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { getAdminNavItems } from '../admin/adminNav'
import { signOutAndRedirectToLogin } from '../../services/authService'
import {
  type NyayaOfficerProfile,
  type NyayaPartnerSummary,
  fetchNyayaHealth,
  fetchNyayaOfficers,
  fetchNyayaPartners,
  upsertNyayaOfficer,
  upsertNyayaPartner,
} from './nyayaApi'

/**
 * Authorized Admin Configuration for LokSuno Nyaya (Officers, Permissions & Referral Partners).
 * Strictly NO access to confidential complaint text, notes, or evidence.
 */
export const NyayaAdminPage: React.FC = () => {
  const [officers, setOfficers] = useState<NyayaOfficerProfile[]>([])
  const [partners, setPartners] = useState<NyayaPartnerSummary[]>([])
  const [liveReferralsEnabled, setLiveReferralsEnabled] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [newOfficerId, setNewOfficerId] = useState('')
  const [newOfficerName, setNewOfficerName] = useState('')
  const [canSensitive, setCanSensitive] = useState(true)
  const [canDirectory, setCanDirectory] = useState(true)

  const [partnerCode, setPartnerCode] = useState('')
  const [partnerName, setPartnerName] = useState('')
  const [partnerClass, setPartnerClass] = useState<'STATUTORY_AUTHORITY' | 'SUPPORT_PARTNER'>('STATUTORY_AUTHORITY')
  const [partnerJurisdiction, setPartnerJurisdiction] = useState('Nanded District')

  const loadData = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const h = await fetchNyayaHealth()
      setLiveReferralsEnabled(Boolean(h.live_referrals_enabled))
      const [offs, parts] = await Promise.all([fetchNyayaOfficers(), fetchNyayaPartners(false)])
      setOfficers(offs)
      setPartners(parts)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load Nyaya administration data.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadData()
  }, [loadData])

  const handleSaveOfficer = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setNotice(null)
    try {
      await upsertNyayaOfficer({
        officer_user_id: newOfficerId.trim(),
        display_name: newOfficerName.trim(),
        is_active: true,
        can_handle_sensitive_cases: canSensitive,
        can_manage_directory: canDirectory,
        jurisdiction_scope: 'Nanded District',
        specializations: ['sexual_harassment', 'workplace_harassment'],
      })
      setNewOfficerId('')
      setNewOfficerName('')
      setNotice('Officer permissions updated. Admin access to confidential complaint text remains denied.')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save officer profile.')
    }
  }

  const handleSavePartner = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setNotice(null)
    try {
      await upsertNyayaPartner({
        partner_code: partnerCode.trim().toUpperCase(),
        organization_name: partnerName.trim(),
        partner_class: partnerClass,
        authority_type: partnerClass === 'STATUTORY_AUTHORITY' ? 'INTERNAL_COMMITTEE' : 'DLSA',
        legal_jurisdiction: partnerJurisdiction.trim(),
        geographic_coverage: [partnerJurisdiction.trim()],
        complaint_types_handled: ['sexual_harassment', 'workplace_harassment'],
        authorized_referral_channels: ['formal_written'],
        verification_status: 'PENDING_REVIEW',
        is_active: false,
        data_origin: 'SYNTHETIC_DEMO',
      })
      setPartnerCode('')
      setPartnerName('')
      setNotice('Partner saved as PENDING_REVIEW and inactive (requires authorized verification before activation; ineligible for live dispatch).')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save referral partner.')
    }
  }

  return (
    <WorkspaceShell
      workspaceLabel="ADMIN CONSOLE"
      title="Nyaya Coordination & Directory"
      subtitle="Manage sensitive-case officer permissions and referral partners without accessing confidential complaints."
      navItems={getAdminNavItems('/admin/nyaya')}
      onSignOut={() => void signOutAndRedirectToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        <InlineNotice
          tone="info"
          title="Privacy-safe administrative scope"
          description={`Administrators cannot read protected complaints or private notes. Live external referrals: ${liveReferralsEnabled ? 'ENABLED' : 'DISABLED'}.`}
        />
        {error && <InlineNotice tone="danger" title="Error" description={error} />}
        {notice && <InlineNotice tone="success" title="Updated" description={notice} />}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <p className="text-xs text-[var(--ls-muted)]">Authorized Officers</p>
            <p className="mt-1 text-2xl font-semibold text-[var(--ls-ink)]">{officers.length}</p>
          </div>
          <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <p className="text-xs text-[var(--ls-muted)]">Referral Partners</p>
            <p className="mt-1 text-2xl font-semibold text-[var(--ls-ink)]">{partners.length}</p>
          </div>
          <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <p className="text-xs text-[var(--ls-muted)]">Live-Eligible Real Partners</p>
            <p className="mt-1 text-2xl font-semibold text-[var(--ls-ink)]">
              {partners.filter((p) => p.eligible_for_live_referral).length}
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <form onSubmit={(e) => void handleSaveOfficer(e)} className="space-y-3 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <h2 className="text-base font-semibold text-[var(--ls-ink)]">Officer Profiles & Permissions</h2>
            <input
              value={newOfficerId}
              onChange={(e) => setNewOfficerId(e.target.value)}
              placeholder="Officer user UUID"
              className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
            />
            <input
              value={newOfficerName}
              onChange={(e) => setNewOfficerName(e.target.value)}
              placeholder="Display name"
              className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
            />
            <div className="flex flex-wrap gap-4 text-xs">
              <label className="flex items-center gap-1.5">
                <input type="checkbox" checked={canSensitive} onChange={(e) => setCanSensitive(e.target.checked)} />
                Can handle sensitive cases
              </label>
              <label className="flex items-center gap-1.5">
                <input type="checkbox" checked={canDirectory} onChange={(e) => setCanDirectory(e.target.checked)} />
                Can manage directory
              </label>
            </div>
            <Button type="submit" size="sm" variant="primary">Save Officer Profile</Button>
            <div className="space-y-1 border-t border-[var(--ls-divider)] pt-2">
              {loading ? (
                <p className="text-xs text-[var(--ls-muted)]">Loading officers…</p>
              ) : (
                officers.map((o) => (
                  <div key={o.officer_user_id} className="flex items-center justify-between text-xs">
                    <span className="font-medium text-[var(--ls-ink)]">{o.display_name}</span>
                    <StatusBadge label={o.can_handle_sensitive_cases ? 'Sensitive-Case Authorized' : 'Directory Only'} tone={o.can_handle_sensitive_cases ? 'success' : 'info'} />
                  </div>
                ))
              )}
            </div>
          </form>

          <form onSubmit={(e) => void handleSavePartner(e)} className="space-y-3 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
            <h2 className="text-base font-semibold text-[var(--ls-ink)]">Referral Partner Directory</h2>
            <input
              value={partnerCode}
              onChange={(e) => setPartnerCode(e.target.value)}
              placeholder="Partner code (e.g. SYNTH-IC-NANDED)"
              className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
            />
            <input
              value={partnerName}
              onChange={(e) => setPartnerName(e.target.value)}
              placeholder="Organization name"
              className="w-full rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
            />
            <div className="grid grid-cols-2 gap-2">
              <select
                value={partnerClass}
                onChange={(e) => setPartnerClass(e.target.value as 'STATUTORY_AUTHORITY' | 'SUPPORT_PARTNER')}
                className="rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
              >
                <option value="STATUTORY_AUTHORITY">Statutory Authority</option>
                <option value="SUPPORT_PARTNER">Support Partner</option>
              </select>
              <input
                value={partnerJurisdiction}
                onChange={(e) => setPartnerJurisdiction(e.target.value)}
                placeholder="Jurisdiction"
                className="rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-sm"
              />
            </div>
            <Button type="submit" size="sm" variant="primary">Save Partner (Pending Review)</Button>
            <div className="space-y-1 border-t border-[var(--ls-divider)] pt-2">
              {loading ? (
                <p className="text-xs text-[var(--ls-muted)]">Loading partners…</p>
              ) : (
                partners.map((p) => (
                  <div key={p.partner_id} className="flex items-center justify-between text-xs">
                    <span className="font-medium text-[var(--ls-ink)]">{p.organization_name}</span>
                    <StatusBadge label={p.data_origin === 'SYNTHETIC_DEMO' ? 'Synthetic' : 'Verified Real'} tone={p.data_origin === 'SYNTHETIC_DEMO' ? 'warning' : 'success'} />
                  </div>
                ))
              )}
            </div>
          </form>
        </div>
      </div>
    </WorkspaceShell>
  )
}
