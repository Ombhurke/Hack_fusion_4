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
import type { Translator } from '../../i18n/i18n'

function navLabel(
  t: Translator['tDynamic'] | undefined,
  key: string,
  fallback: string,
): string {
  return t ? t(key, undefined, fallback) : fallback
}

export function getAdminNavItems(
  activePath: string,
  t?: Translator['tDynamic'],
): WorkspaceNavItem[] {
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
      label: navLabel(t, 'adminNav.operations', 'Operations'),
      href: '/admin/operations',
      active: isOperations,
      icon: React.createElement(NavIconActivity),
    },
    {
      id: 'live_office',
      label: navLabel(t, 'adminNav.liveOffice', 'Live Office'),
      href: '/admin/live-office',
      active: isLiveOffice,
      icon: React.createElement(NavIconBuilding),
    },
    {
      id: 'executions',
      label: navLabel(t, 'adminNav.executionExplorer', 'Execution Explorer'),
      href: '/admin/executions',
      active: isExecutions,
      icon: React.createElement(NavIconActivity),
    },
    {
      id: 'departments',
      label: navLabel(t, 'adminNav.departments', 'Departments'),
      href: '/admin/departments',
      active: isDepartments,
      icon: React.createElement(NavIconBuilding),
    },
    {
      id: 'ai_studio',
      label: navLabel(t, 'adminNav.aiStudio', 'AI Studio'),
      href: '/admin/ai-employees',
      active: isAiStudio,
      icon: React.createElement(NavIconScorecard),
    },
    {
      id: 'people',
      label: navLabel(t, 'adminNav.people', 'People'),
      href: '/admin/people',
      active: isPeople,
      icon: React.createElement(NavIconUsers),
    },
    {
      id: 'governance',
      label: navLabel(t, 'adminNav.governance', 'Governance'),
      href: '/admin/governance',
      active: isGovernance,
      icon: React.createElement(NavIconShieldCheck),
    },
    {
      id: 'nyaya_admin',
      label: navLabel(t, 'adminNav.nyayaUnit', 'Nyaya Unit'),
      href: '/admin/nyaya',
      active: activePath.startsWith('/admin/nyaya'),
      icon: React.createElement(NavIconShieldCheck),
    },
    {
      id: 'settings',
      label: navLabel(t, 'adminNav.settings', 'Settings'),
      href: '/admin/settings',
      active: isSettings,
      icon: React.createElement(NavIconSettings),
    },
  ]
}
