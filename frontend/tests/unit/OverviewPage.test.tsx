import { screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { OverviewPage } from '../../src/pages/Overview/OverviewPage'
import type { DepartmentOverview, OverviewDashboard } from '../../src/types/dashboards'
import { jsonResponse, kpi, mockApi, renderWithProviders } from './testUtils'

const SALES: DepartmentOverview = {
  department: 'SALES',
  title: 'Sales',
  period: { start: '2013-07-01', end: '2014-06-30' },
  kpis: [kpi('revenue', 'Revenue', 45_004_585.48, { unit: 'USD', previous_value: 34_969_763.31 })],
  trend: [{ period: '2014-06', value: 49_005.84 }],
  trend_label: 'Revenue',
  trend_unit: 'USD',
}

const PURCHASING: DepartmentOverview = {
  department: 'PURCHASING',
  title: 'Purchasing',
  period: { start: '2013-10-01', end: '2014-09-22' },
  kpis: [kpi('spend', 'Purchasing spend', 48_415_514.58, { unit: 'USD' })],
  trend: [{ period: '2014-09', value: 1_000 }],
  trend_label: 'Purchasing spend',
  trend_unit: 'USD',
}

const HR: DepartmentOverview = {
  department: 'HR',
  title: 'Human Resources',
  period: null,
  kpis: [kpi('headcount', 'Headcount', 290)],
  trend: [{ period: '2009', value: 148 }],
  trend_label: 'Hires per year',
  trend_unit: 'count',
}

function overview(partial: Partial<OverviewDashboard>): OverviewDashboard {
  return {
    departments: [],
    unavailable_departments: [],
    comparison: null,
    comparison_unavailable_reason: 'not_permitted',
    data_source: 'AdventureWorks2022 (Microsoft sample database, fictional data)',
    generated_at: '2026-12-19T10:00:00Z',
    ...partial,
  }
}

afterEach(() => vi.unstubAllGlobals())

describe('OverviewPage', () => {
  it('shows one section per department returned by the API, with links to the dashboards', async () => {
    mockApi({ '/overview': () => jsonResponse(overview({ departments: [SALES, HR] })) })
    renderWithProviders(<OverviewPage />)

    const sales = await screen.findByRole('region', { name: 'Sales' })
    expect(within(sales).getByRole('article', { name: 'Revenue' })).toHaveTextContent('$45.0M')
    expect(within(sales).getByRole('link', { name: /Open dashboard/ })).toHaveAttribute('href', '/sales')
    const hr = screen.getByRole('region', { name: 'Human Resources' })
    expect(hr).toHaveTextContent('Current workforce')
    expect(within(hr).getByRole('link', { name: /Open dashboard/ })).toHaveAttribute('href', '/hr')
    expect(screen.queryByRole('region', { name: 'Purchasing' })).not.toBeInTheDocument()
  })

  it('explains the missing comparison when the role cannot combine departments', async () => {
    mockApi({ '/overview': () => jsonResponse(overview({ departments: [SALES, PURCHASING] })) })
    renderWithProviders(<OverviewPage />)
    expect(await screen.findByRole('note')).toHaveTextContent(
      'require the cross-department analytics permission',
    )
    expect(
      screen.queryByRole('region', { name: 'Sales revenue vs purchasing spend' }),
    ).not.toBeInTheDocument()
  })

  it('shows the cross-department comparison with its data table when permitted', async () => {
    mockApi({
      '/overview': () =>
        jsonResponse(
          overview({
            departments: [SALES, PURCHASING],
            comparison_unavailable_reason: null,
            comparison: {
              period: { start: '2013-07-01', end: '2014-06-30' },
              points: [{ month: '2014-06', sales_revenue: 49_005.84, purchasing_spend: 1_234 }],
              note: 'Not a margin.',
            },
          }),
        ),
    })
    renderWithProviders(<OverviewPage />)
    const panel = await screen.findByRole('region', { name: 'Sales revenue vs purchasing spend' })
    expect(within(panel).getByText('Not a margin.')).toBeInTheDocument()
    expect(
      within(panel).getByRole('table', { name: 'Monthly sales revenue and purchasing spend' }),
    ).toHaveTextContent('$1,234')
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('keeps working sections when one department is unavailable', async () => {
    mockApi({
      '/overview': () =>
        jsonResponse(
          overview({
            departments: [SALES],
            unavailable_departments: ['HR'],
            comparison_unavailable_reason: 'not_applicable',
          }),
        ),
    })
    renderWithProviders(<OverviewPage />)
    expect(await screen.findByRole('region', { name: 'Sales' })).toBeInTheDocument()
    const hr = screen.getByRole('region', { name: 'Human Resources' })
    expect(hr).toHaveTextContent('currently unavailable')
    // Sales + HR cannot form the sales-vs-purchasing comparison: no permission hint.
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })
})
