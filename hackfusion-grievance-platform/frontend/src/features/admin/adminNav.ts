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
  const isOperations =
    !isPeople &&
    !isAiStudio &&
    !isDepartments &&
    !isGovernance &&
    !isSettings &&
    (activePath === '/admin' ||
      activePath === '/admin/' ||
      activePath.startsWith('/admin/operations'))

  return [
    {
      id: 'people',
      label: 'People',
      href: '/admin/people',
      active: isPeople,
      icon: React.createElement(NavIconUsers),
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
      id: 'operations',
      label: 'Operations',
      href: '/admin/operations',
      active: isOperations,
      icon: React.createElement(NavIconActivity),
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
