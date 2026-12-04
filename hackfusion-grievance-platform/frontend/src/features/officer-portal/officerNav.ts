import React from 'react'
import {
  NavIconAudit,
  NavIconCalendar,
  NavIconEdit,
  NavIconInbox,
  NavIconMapPin,
  NavIconPerformance,
  NavIconPivot,
  NavIconPriority,
  NavIconScorecard,
  NavIconSettings,
  NavIconTrends,
  NavIconUser,
  NavIconWorkload,
} from '../../components/NavIcons'
import type { WorkspaceNavItem } from '../../components/WorkspaceShell'

export function getOfficerNavItems(activePath: string): WorkspaceNavItem[] {
  return [
    {
      id: 'officer_queue',
      label: 'Work Queue',
      href: '/officer',
      active: activePath === '/officer' || activePath === '/officer/grievances',
      icon: React.createElement(NavIconInbox),
    },
    {
      id: 'officer_priority',
      label: 'Priority & SLA Queue',
      href: '/officer/priority',
      active: activePath === '/officer/priority' || activePath === '/officer/sla',
      icon: React.createElement(NavIconPriority),
    },
    {
      id: 'officer_workload',
      label: 'Workload',
      href: '/officer/workload',
      active: activePath === '/officer/workload',
      icon: React.createElement(NavIconWorkload),
    },
    {
      id: 'officer_calendar',
      label: 'Calendar',
      href: '/officer/calendar',
      active: activePath === '/officer/calendar',
      icon: React.createElement(NavIconCalendar),
    },
    {
      id: 'officer_performance',
      label: 'Performance',
      href: '/officer/performance',
      active: activePath === '/officer/performance',
      icon: React.createElement(NavIconPerformance),
    },
    {
      id: 'officer_pivot',
      label: 'Pivot Reports',
      href: '/officer/pivot',
      active: activePath === '/officer/pivot',
      icon: React.createElement(NavIconPivot),
    },
    {
      id: 'officer_scorecards',
      label: 'Scorecards',
      href: '/officer/scorecards',
      active: activePath === '/officer/scorecards',
      icon: React.createElement(NavIconScorecard),
    },
    {
      id: 'officer_trends',
      label: 'Trends',
      href: '/officer/trends',
      active: activePath === '/officer/trends',
      icon: React.createElement(NavIconTrends),
    },
    {
      id: 'officer_corrections',
      label: 'Corrections',
      href: '/officer/corrections',
      active: activePath === '/officer/corrections',
      icon: React.createElement(NavIconEdit),
    },
    {
      id: 'officer_audit',
      label: 'Audit Trail',
      href: '/officer/audit',
      active: activePath === '/officer/audit',
      icon: React.createElement(NavIconAudit),
    },
    {
      id: 'officer_map',
      label: 'Map Operations',
      href: '/officer/map',
      active: activePath === '/officer/map',
      icon: React.createElement(NavIconMapPin),
    },
    {
      id: 'officer_ai_workbench',
      label: 'AI Case Workbench',
      href: '/officer/ai-workbench',
      active: activePath === '/officer/ai-workbench',
      icon: React.createElement(NavIconScorecard),
    },
    {
      id: 'officer_escalations',
      label: 'Escalations & Review',
      href: '/officer/escalations',
      active: activePath === '/officer/escalations',
      icon: React.createElement(NavIconPriority),
    },
    {
      id: 'officer_field_capture',
      label: 'Field Capture',
      href: '/officer/field-capture',
      active: activePath === '/officer/field-capture',
      icon: React.createElement(NavIconMapPin),
    },
    {
      id: 'officer_ai_capabilities',
      label: 'AI Capabilities',
      href: '/officer/ai-capabilities',
      active: activePath === '/officer/ai-capabilities',
      icon: React.createElement(NavIconScorecard),
    },
    {
      id: 'officer_ai_supervisor',
      label: 'Supervisor AI & Approvals',
      href: '/officer/ai-supervisor',
      active: activePath === '/officer/ai-supervisor',
      icon: React.createElement(NavIconPriority),
    },
    {
      id: 'officer_governance',
      label: 'Governance & Integrations',
      href: '/officer/governance',
      active: activePath === '/officer/governance',
      icon: React.createElement(NavIconAudit),
    },
  ]
}

export function getOfficerUserMenuItems(): WorkspaceNavItem[] {
  return [
    {
      id: 'officer_profile',
      label: 'Profile',
      href: '/officer/profile',
      icon: React.createElement(NavIconUser),
    },
    {
      id: 'officer_settings',
      label: 'Settings',
      href: '/officer/settings',
      icon: React.createElement(NavIconSettings),
    },
  ]
}
