import React from 'react'
import {
  NavIconActivity,
  NavIconHome,
  NavIconInbox,
  NavIconPerformance,
  NavIconPriority,
  NavIconScorecard,
  NavIconSettings,
  NavIconUser,
} from '../../components/NavIcons'
import type { WorkspaceNavItem } from '../../components/WorkspaceShell'

export interface OfficerNavOptions {
  isAdmin?: boolean
}

export function getOfficerNavItems(
  activePath: string,
  options: OfficerNavOptions = {},
): WorkspaceNavItem[] {
  const isGrievances =
    activePath.startsWith('/officer/grievances') ||
    activePath === '/officer/priority' ||
    activePath === '/officer/sla' ||
    activePath === '/officer/calendar' ||
    activePath.startsWith('/officer/audit')

  const isAgentOps = activePath.startsWith('/officer/ai/operations')

  const isAi =
    !isAgentOps &&
    (activePath === '/officer/ai' || activePath.startsWith('/officer/ai-capabilities'))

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
    !isAi &&
    !isInsights &&
    !activePath.startsWith('/officer/work-orders') &&
    (activePath.startsWith('/officer/inbox') ||
      activePath.startsWith('/officer/escalations') ||
      activePath.startsWith('/officer/corrections'))

  const isCommandCenter =
    !isGrievances &&
    !isAgentOps &&
    !isAi &&
    !isInsights &&
    !isInbox &&
    !activePath.startsWith('/officer/work-orders') &&
    (activePath === '/officer' || activePath.startsWith('/officer/agentic'))

  const items: WorkspaceNavItem[] = [
    {
      id: 'command_center',
      label: 'Command Center',
      href: '/officer',
      active: isCommandCenter,
      icon: React.createElement(NavIconHome),
    },
    {
      id: 'inbox',
      label: 'Inbox',
      href: '/officer/inbox',
      active: isInbox,
      icon: React.createElement(NavIconInbox),
    },
    {
      id: 'grievances',
      label: 'Grievances',
      href: '/officer/grievances',
      active: isGrievances && activePath !== '/officer/calendar',
      icon: React.createElement(NavIconPriority),
    },
    {
      id: 'scheduling',
      label: 'Scheduling',
      href: '/officer/calendar',
      active: activePath === '/officer/calendar',
      icon: React.createElement(NavIconScorecard),
    },
    {
      id: 'work_orders',
      label: 'Work Orders',
      href: '/officer/work-orders',
      active: activePath.startsWith('/officer/work-orders'),
      icon: React.createElement(NavIconActivity),
    },
    {
      id: 'ai',
      label: 'AI Companion',
      href: '/officer/ai',
      active: isAi,
      icon: React.createElement(NavIconScorecard),
    },
    {
      id: 'insights',
      label: 'Insights',
      href: '/officer/insights',
      active: isInsights,
      icon: React.createElement(NavIconPerformance),
    },
  ]

  if (options.isAdmin) {
    items.push({
      id: 'agent_ops',
      label: 'Agent Ops',
      href: '/officer/ai/operations',
      active: isAgentOps,
      icon: React.createElement(NavIconActivity),
    })
  }

  return items
}

export function getOfficerUserMenuItems(): WorkspaceNavItem[] {
  return [
    {
      id: 'officer_profile',
      label: 'Profile',
      href: '/officer/settings?section=profile',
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
