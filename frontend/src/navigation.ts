import type { Permission } from './types/api'

export type NavGroup = 'Dashboards' | 'Intelligence' | 'Administration'
export type NavIconName =
  'overview' | 'sales' | 'people' | 'purchasing' | 'assistant' | 'history' | 'knowledge' | 'monitoring'

export interface NavItem {
  path: string
  label: string
  group: NavGroup
  icon: NavIconName
  /** Visible when the user holds at least one of these permissions. UI only; the API enforces access. */
  anyOf: Permission[]
}

const ANY_DEPARTMENT: Permission[] = ['sales:read', 'hr:read', 'purchasing:read']

export const NAV_GROUPS: NavGroup[] = ['Dashboards', 'Intelligence', 'Administration']

export const NAV_ITEMS: NavItem[] = [
  { path: '/', label: 'Overview', group: 'Dashboards', icon: 'overview', anyOf: ANY_DEPARTMENT },
  { path: '/sales', label: 'Sales', group: 'Dashboards', icon: 'sales', anyOf: ['sales:read'] },
  { path: '/hr', label: 'Human Resources', group: 'Dashboards', icon: 'people', anyOf: ['hr:read'] },
  {
    path: '/purchasing',
    label: 'Purchasing',
    group: 'Dashboards',
    icon: 'purchasing',
    anyOf: ['purchasing:read'],
  },
  {
    path: '/assistant',
    label: 'AI Assistant',
    group: 'Intelligence',
    icon: 'assistant',
    anyOf: ANY_DEPARTMENT,
  },
  { path: '/history', label: 'Query History', group: 'Intelligence', icon: 'history', anyOf: ANY_DEPARTMENT },
  {
    path: '/knowledge',
    label: 'Knowledge Management',
    group: 'Administration',
    icon: 'knowledge',
    anyOf: ['knowledge:manage'],
  },
  {
    path: '/monitoring',
    label: 'Agent Monitoring',
    group: 'Administration',
    icon: 'monitoring',
    anyOf: ['monitoring:read'],
  },
]

export function hasAny(granted: readonly Permission[], required: readonly Permission[]): boolean {
  return required.some((p) => granted.includes(p))
}

export function visibleNavItems(granted: readonly Permission[]): NavItem[] {
  return NAV_ITEMS.filter((item) => hasAny(granted, item.anyOf))
}
