import React from 'react'
import {
  NavIconActivity,
  NavIconBuilding,
  NavIconScorecard,
  NavIconSettings,
  NavIconShieldCheck,
  NavIconUsers,
} from '../../components/NavIcons'
import type { WorkspaceNavItem } from '../../components/WorkspaceShell'

export function getAdminNavItems(activePath: string): WorkspaceNavItem[] {
  const isPeople = activePath.startsWith('/admin/people')
  const isAiStudio = activePath.startsWith('/admin/ai-employees')
  const isDepartments = activePath.startsWith('/admin/departments')
  const isGovernance = activePath.startsWith('/admin/governance')
  const isSettings = activePath.startsWith('/admin/settings')
  const isExecutions = activePath.startsWith('/admin/executions')
  const isLiveOffice = activePath.startsWith('/admin/live-office')
  const isOperations =
    !isPeople &&
    !isAiStudio &&
    !isDepartments &&
    !isGovernance &&
    !isSettings &&
    !isExecutions &&
    !isLiveOffice &&
    (activePath === '/admin' ||
      activePath === '/admin/' ||
      activePath.startsWith('/admin/operations'))

  return [
    {
      id: 'operations',
      label: 'Operations',
      href: '/admin/operations',
      active: isOperations,
      icon: React.createElement(NavIconActivity),
    },
    {
      id: 'live_office',
      label: 'Live Office',
      href: '/admin/live-office',
      active: isLiveOffice,
      icon: React.createElement(NavIconBuilding),
    },
    {
      id: 'executions',
      label: 'Execution Explorer',
      href: '/admin/executions',
      active: isExecutions,
      icon: React.createElement(NavIconActivity),
    },
    {
      id: 'departments',
      label: 'Departments',
      href: '/admin/departments',
      active: isDepartments,
      icon: React.createElement(NavIconBuilding),
    },
    {
      id: 'ai_studio',
      label: 'AI Studio',
      href: '/admin/ai-employees',
      active: isAiStudio,
      icon: React.createElement(NavIconScorecard),
    },
    {
      id: 'people',
      label: 'People',
      href: '/admin/people',
      active: isPeople,
      icon: React.createElement(NavIconUsers),
    },
    {
      id: 'governance',
      label: 'Governance',
      href: '/admin/governance',
      active: isGovernance,
      icon: React.createElement(NavIconShieldCheck),
    },
    {
      id: 'settings',
      label: 'Settings',
      href: '/admin/settings',
      active: isSettings,
      icon: React.createElement(NavIconSettings),
    },
  ]
}
