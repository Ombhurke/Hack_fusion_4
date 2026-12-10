import React from 'react'
import {
  NavIconCalendar,
  NavIconInbox,
  NavIconPerformance,
  NavIconPriority,
  NavIconScorecard,
  NavIconSettings,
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
      id: 'officer_analytics',
      label: 'Analytics & Reports',
      href: '/officer/analytics',
      active:
        activePath === '/officer/analytics' ||
        activePath === '/officer/performance' ||
        activePath === '/officer/pivot' ||
        activePath === '/officer/scorecards' ||
        activePath === '/officer/trends' ||
        activePath === '/officer/map',
      icon: React.createElement(NavIconPerformance),
    },
    {
      id: 'officer_escalations',
      label: 'Reviews & Escalations',
      href: '/officer/escalations',
      active:
        activePath === '/officer/escalations' || activePath === '/officer/corrections',
      icon: React.createElement(NavIconPriority),
    },
    {
      id: 'officer_ai_capabilities',
      label: 'Department AI & Mail',
      href: '/officer/ai-capabilities',
      active:
        activePath === '/officer/ai-capabilities' || activePath === '/officer/ai-supervisor',
      icon: React.createElement(NavIconScorecard),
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
