import React from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { StaffTriageQueueSection } from '../department-ai/components/StaffTriageQueueSection'
import { SlaEscalationPanel } from '../sla-escalation'
import { SupervisorDisputesPanel, SupervisorReviewQueue } from '../supervisor-review'
import { getOfficerNavItems } from './officerNav'

const OfficerEscalationsReviewContent: React.FC = () => {
  const navItems = getOfficerNavItems('/officer/escalations')

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER & SUPERVISOR WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / ESCALATIONS & REVIEW"
      title="SLA Escalations & Supervisor Review"
      subtitle="Monitor automatic SLA escalations (O10) and execute supervisor resolution/reopen reviews (O14)."
      navItems={navItems}
      showEmergencyCall={false}
    >
      <div className="space-y-6">
        <StaffTriageQueueSection />
        <SlaEscalationPanel />
        <SupervisorReviewQueue />
        <SupervisorDisputesPanel />
      </div>
    </WorkspaceShell>
  )
}

export const OfficerEscalationsReviewPage: React.FC = () => {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerEscalationsReviewContent />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
