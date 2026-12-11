import type { WorkspaceNavItem } from '../../components/WorkspaceShell'

export function getAdminNavItems(activePath: string): WorkspaceNavItem[] {
  const isDepartments =
    activePath.startsWith('/admin/departments') || activePath.startsWith('/admin/ai-employees')
  const isOperations = activePath.startsWith('/admin/operations')
  const isGovernance = activePath.startsWith('/admin/governance')
  const isPeople =
    !isDepartments &&
    !isOperations &&
    !isGovernance &&
    (activePath === '/admin' ||
      activePath.startsWith('/admin/people') ||
      activePath.startsWith('/admin/settings'))

  return [
    {
      id: 'people',
      label: 'People',
      href: '/admin/people',
      active: isPeople,
    },
    {
      id: 'departments',
      label: 'Departments',
      href: '/admin/departments',
      active: isDepartments,
    },
    {
      id: 'operations',
      label: 'Operations',
      href: '/admin/operations',
      active: isOperations,
    },
    {
      id: 'governance',
      label: 'Governance',
      href: '/admin/governance',
      active: isGovernance,
    },
  ]
}
