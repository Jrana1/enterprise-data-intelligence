import { screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../../src/AppRoutes'
import type { CurrentUser, Permission } from '../../src/types/api'
import { mockApi, renderWithProviders } from './testUtils'

function user(permissions: Permission[]): CurrentUser {
  return { subject: 'u1', username: 'alice', roles: [], permissions, departments: [] }
}

function renderAt(path: string, permissions: Permission[]) {
  // Dashboard pages load data; navigation tests only need the shell, so the API answers 404.
  mockApi({})
  return renderWithProviders(<AppRoutes user={user(permissions)} onSignOut={vi.fn()} />, path)
}

afterEach(() => vi.unstubAllGlobals())

describe('AppRoutes', () => {
  it('shows only navigation entries the user is permitted to see', () => {
    renderAt('/', ['sales:read'])
    const nav = screen.getByRole('navigation', { name: 'Main' })
    const labels = within(nav)
      .getAllByRole('link')
      .map((link) => link.textContent)
    expect(labels).toEqual(['Overview', 'Sales', 'AI Assistant', 'Query History'])
  })

  it('blocks direct navigation to a page without permission', () => {
    renderAt('/hr', ['sales:read'])
    expect(screen.getByRole('alert')).toHaveTextContent('Access restricted')
    expect(screen.queryByRole('heading', { name: 'HR Dashboard' })).not.toBeInTheDocument()
  })

  it('renders a permitted page', () => {
    renderAt('/monitoring', ['monitoring:read'])
    expect(screen.getByRole('heading', { name: 'Agent Monitoring' })).toBeInTheDocument()
  })
})
