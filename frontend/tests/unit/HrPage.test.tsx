import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { HrPage } from '../../src/pages/HR/HrPage'
import type { HrDashboard } from '../../src/types/dashboards'
import { jsonResponse, kpi, mockApi, renderWithProviders } from './testUtils'

const OPTIONS = {
  departments: [
    { id: 7, name: 'Production', department_group: 'Manufacturing' },
    { id: 16, name: 'Executive', department_group: 'Executive General and Administration' },
  ],
  as_of: '2013-11-14',
  data_source: 'AdventureWorks2022 (Microsoft sample database, fictional data)',
}

const BASE: HrDashboard = {
  as_of: '2013-11-14',
  department_id: null,
  kpis: [
    kpi('headcount', 'Headcount', 290),
    kpi('average_tenure', 'Average tenure', 4.5, { unit: 'years' }),
    kpi('salaried_share', 'Salaried share', 0.1793, { unit: 'percent' }),
  ],
  by_department: [
    {
      department_id: 7,
      department: 'Production',
      department_group: 'Manufacturing',
      headcount: 179,
      average_tenure_years: 4.7,
    },
  ],
  by_group: [{ department_group: 'Manufacturing', headcount: 185 }],
  hires_by_year: [{ year: 2009, hires: 148 }],
  by_shift: [{ shift: 'Day', headcount: 176 }],
  sensitive: null,
  sensitive_access: false,
  data_source: OPTIONS.data_source,
  generated_at: '2026-12-19T10:00:00Z',
}

const MANAGER: HrDashboard = {
  ...BASE,
  sensitive_access: true,
  sensitive: {
    min_group_size: 5,
    pay_by_department: [
      {
        department_id: 7,
        department: 'Production',
        headcount: 179,
        average_hourly_rate: 14.15,
        suppressed: false,
      },
      {
        department_id: 16,
        department: 'Executive',
        headcount: 2,
        average_hourly_rate: null,
        suppressed: true,
      },
    ],
    gender_split: [],
    gender_suppressed: true,
  },
}

afterEach(() => vi.unstubAllGlobals())

describe('HrPage', () => {
  it('shows workforce KPIs with units and keeps compensation restricted for HR analysts', async () => {
    mockApi({ '/hr/filters': () => jsonResponse(OPTIONS), '/hr/summary': () => jsonResponse(BASE) })
    renderWithProviders(<HrPage />, '/hr')

    expect(await screen.findByRole('article', { name: 'Headcount' })).toHaveTextContent('290')
    expect(screen.getByRole('article', { name: 'Average tenure' })).toHaveTextContent('4.5 yrs')
    expect(screen.getByRole('article', { name: 'Salaried share' })).toHaveTextContent('17.9%')
    expect(screen.getByText(/as of Nov 14, 2013/)).toBeInTheDocument()

    const restricted = screen.getByRole('region', { name: 'Compensation and diversity' })
    expect(restricted).toHaveTextContent('restricted')
    expect(screen.queryByText(/hourly rate/i)).not.toBeInTheDocument()
  })

  it('shows confidential aggregates to HR managers and marks suppressed groups', async () => {
    mockApi({ '/hr/filters': () => jsonResponse(OPTIONS), '/hr/summary': () => jsonResponse(MANAGER) })
    renderWithProviders(<HrPage />, '/hr')

    const section = await screen.findByRole('region', { name: 'Compensation and diversity' })
    expect(within(section).getByText('Confidential')).toBeInTheDocument()
    const table = within(section).getByRole('table', { name: 'Average hourly rate by department' })
    expect(table).toHaveTextContent('$14.15/h')
    expect(table).toHaveTextContent('Suppressed (< 5 employees)')
    expect(within(section).getByText(/at least one group has fewer than 5 employees/)).toBeInTheDocument()
  })

  it('filters by department through the URL and the API', async () => {
    const fetchMock = mockApi({
      '/hr/filters': () => jsonResponse(OPTIONS),
      '/hr/summary': () => jsonResponse(BASE),
    })
    renderWithProviders(<HrPage />, '/hr')
    await screen.findByRole('article', { name: 'Headcount' })

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Department' }), 'Executive')

    await waitFor(() => expect(screen.getByLabelText('location')).toHaveTextContent('?department=16'))
    await waitFor(() =>
      expect(fetchMock.mock.calls.map(([u]) => String(u))).toContain(
        'http://api.test/api/v1/dashboards/hr/summary?department_id=16',
      ),
    )
    expect(screen.getByRole('button', { name: 'Remove filter Department: Executive' })).toBeInTheDocument()
  })

  it('shows an access message when the API forbids HR data', async () => {
    mockApi({
      '/hr/filters': () =>
        jsonResponse({ error: { code: 'http_403', message: 'Forbidden', request_id: null } }, 403),
      '/hr/summary': () =>
        jsonResponse({ error: { code: 'http_403', message: 'Forbidden', request_id: 'req-hr403' } }, 403),
    })
    renderWithProviders(<HrPage />, '/hr')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Access restricted')
    expect(alert).toHaveTextContent('view HR data')
  })

  it('ignores department IDs in the URL that the API would reject', async () => {
    const fetchMock = mockApi({
      '/hr/filters': () => jsonResponse(OPTIONS),
      '/hr/summary': () => jsonResponse(BASE),
    })
    renderWithProviders(<HrPage />, '/hr?department=2000000')
    await screen.findByRole('article', { name: 'Headcount' })
    const urls = fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.includes('/hr/summary'))
    expect(urls).toEqual(['http://api.test/api/v1/dashboards/hr/summary'])
  })
})
