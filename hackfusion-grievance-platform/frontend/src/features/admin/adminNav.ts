import type { WorkspaceNavItem } from '../../components/WorkspaceShell'

export function getAdminNavItems(activePath: string): WorkspaceNavItem[] {
  return [
    {
      id: 'admin_users',
      label: 'User & Officer Management',
      href: '/admin',
      active: activePath === '/admin',
    },
    {
      id: 'admin_ai_employees',
      label: 'AI Employees',
      href: '/admin/ai-employees',
      active: activePath.startsWith('/admin/ai-employees'),
    },
    {
      id: 'admin_operations',
      label: 'Compliance & System Ops',
      href: '/admin/operations',
      active: activePath.startsWith('/admin/operations'),
    },
  ]
}
