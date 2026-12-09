import type { Permission } from './types/api'

export interface NavItem {
  path: string
  label: string
  /** Visible when the user holds at least one of these permissions. UI only; the API enforces access. */
  anyOf: Permission[]
}

const ANY_DEPARTMENT: Permission[] = ['sales:read', 'hr:read', 'purchasing:read']

export const NAV_ITEMS: NavItem[] = [
  { path: '/', label: 'Overview', anyOf: ANY_DEPARTMENT },
  { path: '/sales', label: 'Sales', anyOf: ['sales:read'] },
  { path: '/hr', label: 'Human Resources', anyOf: ['hr:read'] },
  { path: '/purchasing', label: 'Purchasing', anyOf: ['purchasing:read'] },
  { path: '/assistant', label: 'AI Assistant', anyOf: ANY_DEPARTMENT },
  { path: '/knowledge', label: 'Knowledge Management', anyOf: ['knowledge:manage'] },
  { path: '/history', label: 'Query History', anyOf: ANY_DEPARTMENT },
  { path: '/monitoring', label: 'Agent Monitoring', anyOf: ['monitoring:read'] },
]

export function hasAny(granted: readonly Permission[], required: readonly Permission[]): boolean {
  return required.some((p) => granted.includes(p))
}

export function visibleNavItems(granted: readonly Permission[]): NavItem[] {
  return NAV_ITEMS.filter((item) => hasAny(granted, item.anyOf))
}
