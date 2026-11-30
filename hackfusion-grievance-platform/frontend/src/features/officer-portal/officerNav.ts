import type { WorkspaceNavItem } from '../../components/WorkspaceShell'

export function getOfficerNavItems(activePath: string): WorkspaceNavItem[] {
  return [
    {
      id: 'officer_queue',
      label: 'Assigned Grievances',
      href: '/officer',
      active: activePath === '/officer' || activePath === '/officer/grievances',
    },
    {
      id: 'officer_priority',
      label: 'SLA & Priority Queue',
      href: '/officer/priority',
      active: activePath === '/officer/priority' || activePath === '/officer/sla',
    },
    {
      id: 'officer_map',
      label: 'Map Operations',
      href: '/officer/map',
      active: activePath === '/officer/map',
    },
    {
      id: 'officer_workload',
      label: 'Workload',
      href: '/officer/workload',
      active: activePath === '/officer/workload',
    },
    {
      id: 'officer_calendar',
      label: 'Calendar',
      href: '/officer/calendar',
      active: activePath === '/officer/calendar',
    },
    {
      id: 'officer_performance',
      label: 'Performance & Reports',
      href: '/officer/performance',
      active:
        activePath === '/officer/performance' ||
        activePath === '/officer/pivot' ||
        activePath === '/officer/scorecards' ||
        activePath === '/officer/trends',
    },
    {
      id: 'officer_corrections',
      label: 'Corrections',
      href: '/officer/corrections',
      active: activePath === '/officer/corrections',
    },
    {
      id: 'officer_audit',
      label: 'Audit Trail',
      href: '/officer/audit',
      active: activePath === '/officer/audit',
    },
    {
      id: 'officer_profile',
      label: 'Profile',
      href: '/officer/profile',
      active: activePath === '/officer/profile',
    },
    {
      id: 'officer_settings',
      label: 'Settings',
      href: '/officer/settings',
      active: activePath === '/officer/settings',
    },
  ]
}
