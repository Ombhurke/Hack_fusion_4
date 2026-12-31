import React from 'react'
import {
  NavIconActivity,
  NavIconAssistant,
  NavIconCalendar,
  NavIconDashboard,
  NavIconInbox,
  NavIconNetwork,
  NavIconPerformance,
  NavIconPriority,
  NavIconSettings,
  NavIconUser,
  NavIconWorkOrder,
} from '../../components/NavIcons'
import type { WorkspaceNavItem } from '../../components/WorkspaceShell'
import type { Translator } from '../../i18n/i18n'

export interface OfficerNavOptions {
  isAdmin?: boolean
  t?: Translator['tDynamic']
}

function defaultLabel(
  t: Translator['tDynamic'] | undefined,
  key: string,
  fallback: string,
): string {
  return t ? t(key, undefined, fallback) : fallback
}

export function getOfficerNavItems(
  activePath: string,
  options: OfficerNavOptions = {},
): WorkspaceNavItem[] {
  const tr = options.t
  const isGrievances =
    activePath.startsWith('/officer/grievances') ||
    activePath === '/officer/priority' ||
    activePath === '/officer/sla' ||
    activePath === '/officer/calendar' ||
    activePath.startsWith('/officer/audit')

  const isAgentOps = activePath.startsWith('/officer/ai/operations')

  const isInsights =
    activePath.startsWith('/officer/insights') ||
    activePath === '/officer/analytics' ||
    activePath === '/officer/performance' ||
    activePath === '/officer/pivot' ||
    activePath === '/officer/scorecards' ||
    activePath === '/officer/trends' ||
    activePath === '/officer/map' ||
    activePath === '/officer/workload'

  const isInbox =
    !isGrievances &&
    !isAgentOps &&
    !isInsights &&
    !activePath.startsWith('/officer/work-orders') &&
    (activePath.startsWith('/officer/inbox') ||
      activePath.startsWith('/officer/escalations') ||
      activePath.startsWith('/officer/corrections'))

  const isCommandCenter =
    !isGrievances &&
    !isAgentOps &&
    !isInsights &&
    !isInbox &&
    !activePath.startsWith('/officer/work-orders') &&
    (activePath === '/officer' || activePath.startsWith('/officer/agentic'))

  const items: WorkspaceNavItem[] = [
    {
      id: 'command_center',
      label: defaultLabel(tr, 'officerNav.commandCenter', 'Command Center'),
      href: '/officer',
      active: isCommandCenter,
      icon: React.createElement(NavIconDashboard),
    },
    {
      id: 'inbox',
      label: defaultLabel(tr, 'officerNav.inbox', 'Inbox'),
      href: '/officer/inbox',
      active: isInbox,
      icon: React.createElement(NavIconInbox),
    },
    {
      id: 'grievances',
      label: defaultLabel(tr, 'officerNav.grievances', 'Grievances'),
      href: '/officer/grievances',
      active: isGrievances && activePath !== '/officer/calendar',
      icon: React.createElement(NavIconPriority),
    },
    {
      id: 'scheduling',
      label: defaultLabel(tr, 'officerNav.scheduling', 'Scheduling'),
      href: '/officer/calendar',
      active: activePath === '/officer/calendar',
      icon: React.createElement(NavIconCalendar),
    },
    {
      id: 'work_orders',
      label: defaultLabel(tr, 'officerNav.workOrders', 'Work Orders'),
      href: '/officer/work-orders',
      active: activePath.startsWith('/officer/work-orders'),
      icon: React.createElement(NavIconWorkOrder),
    },
    {
      id: 'insights',
      label: defaultLabel(tr, 'officerNav.insights', 'Insights'),
      href: '/officer/insights',
      active: isInsights,
      icon: React.createElement(NavIconPerformance),
    },
  ]

  if (options.isAdmin) {
    items.push({
      id: 'agent_ops',
      label: defaultLabel(tr, 'officerNav.agentOps', 'Agent Ops'),
      href: '/officer/ai/operations',
      active: isAgentOps,
      icon: React.createElement(NavIconActivity),
    })
  }

  return items
}

export function getAgenticNavItems(
  activePath: string,
  options: OfficerNavOptions = {},
): WorkspaceNavItem[] {
  const tr = options.t
  const isGrievances = activePath.startsWith('/officer/grievances')
  const isAi =
    !activePath.startsWith('/officer/ai/operations') &&
    (activePath === '/officer/ai' || activePath.startsWith('/officer/ai-capabilities'))
  return [
    {
      id: 'agentic_city',
      label: defaultLabel(tr, 'officerNav.cityOperations', 'City operations'),
      href: '/officer/agentic',
      active: !isGrievances && !isAi,
      icon: React.createElement(NavIconNetwork),
    },
    {
      id: 'grievances',
      label: defaultLabel(tr, 'officerNav.grievances', 'Grievances'),
      href: '/officer/grievances?mode=agentic',
      active: isGrievances,
      icon: React.createElement(NavIconPriority),
    },
    {
      id: 'ai',
      label: defaultLabel(tr, 'officerNav.aiCompanion', 'AI Companion'),
      href: '/officer/ai?mode=agentic',
      active: isAi,
      icon: React.createElement(NavIconAssistant),
    },
  ]
}

export function getOfficerUserMenuItems(t?: Translator['tDynamic']): WorkspaceNavItem[] {
  return [
    {
      id: 'officer_profile',
      label: defaultLabel(t, 'officerNav.profile', 'Profile'),
      href: '/officer/settings?section=profile',
      icon: React.createElement(NavIconUser),
    },
    {
      id: 'officer_settings',
      label: defaultLabel(t, 'officerNav.settings', 'Settings'),
      href: '/officer/settings',
      icon: React.createElement(NavIconSettings),
    },
  ]
}
