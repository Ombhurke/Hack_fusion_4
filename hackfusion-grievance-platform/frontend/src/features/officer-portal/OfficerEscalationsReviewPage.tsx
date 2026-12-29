import React, { useContext, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { mapOfficerReviewTab } from '../../routes/routeRegistry'
import { StaffScopeContext } from '../../services/staffScopeContext'
import { navigateSpa } from '../ai-support/tourEngine'
import { RelatedIncidentsReviewPanel } from '../department-ai/components/RelatedIncidentsReviewPanel'
import { StaffTriageQueueSection } from '../department-ai/components/StaffTriageQueueSection'
import { SlaEscalationPanel } from '../sla-escalation'
import { OfficerCorrectionQueueSection } from './OfficerCorrectionQueuePage'
import { getOfficerNavItems } from './officerNav'

export type ReviewTab =
  | 'triage'
  | 'escalations'
  | 'corrections'
  | 'related_incidents'

const REVIEW_TABS: Array<[ReviewTab, string]> = [
  ['triage', 'Triage & Routing'],
  ['escalations', 'SLA Escalations'],
  ['corrections', 'Citizen Corrections'],
  ['related_incidents', 'Related Incidents'],
]

export interface OfficerEscalationsReviewPageProps {
  initialTab?: ReviewTab
}

const OfficerEscalationsReviewContent: React.FC<OfficerEscalationsReviewPageProps> = ({
  initialTab = 'triage',
}) => {
  const staffScope = useContext(StaffScopeContext)
  const navItems = getOfficerNavItems('/officer/escalations', {
    isAdmin: Boolean(staffScope?.isAdmin),
  })
  const [activeTab, setActiveTab] = useState<ReviewTab>(() => {
    if (typeof window === 'undefined') return initialTab
    const params = new URLSearchParams(window.location.search)
    const tabParam = params.get('tab') ?? params.get('view')
    const mapped = tabParam ? mapOfficerReviewTab(tabParam) : initialTab
    return mapped
  })

  const openGrievance = (ref: string) => {
    navigateSpa(`/officer/grievances/${encodeURIComponent(ref)}`)
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / REVIEWS & ESCALATIONS"
      title="Reviews & SLA Escalations"
      subtitle="Unified queue for classification triage, SLA breach escalations, citizen record corrections, and related incident links."
      navItems={navItems}
      showEmergencyCall={false}
    >
      <div className="space-y-5">
        <div
          className="flex flex-wrap gap-2 border-b border-[var(--ls-border)] pb-3"
          role="tablist"
          aria-label="Review queue sections"
        >
          {REVIEW_TABS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={activeTab === key}
              onClick={() => setActiveTab(key)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                activeTab === key
                  ? 'bg-[#14213d] text-white'
                  : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === 'triage' && <StaffTriageQueueSection />}
        {activeTab === 'escalations' && <SlaEscalationPanel />}
        {activeTab === 'corrections' && <OfficerCorrectionQueueSection />}
        {activeTab === 'related_incidents' && (
          <RelatedIncidentsReviewPanel onOpenGrievance={openGrievance} />
        )}
      </div>
    </WorkspaceShell>
  )
}

export const OfficerEscalationsReviewPage: React.FC<OfficerEscalationsReviewPageProps> = ({
  initialTab,
}) => {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerEscalationsReviewContent initialTab={initialTab} />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
