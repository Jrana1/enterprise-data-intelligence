import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PurchasingPage } from '../../src/pages/Purchasing/PurchasingPage'
import type { PurchasingDashboard } from '../../src/types/dashboards'
import { jsonResponse, kpi, mockApi, renderWithProviders } from './testUtils'

const OPTIONS = {
  vendors: [{ id: 1492, name: 'Superior Bicycles' }],
  categories: [{ id: 2, name: 'Components' }],
  data_start: '2011-04-16',
  data_end: '2014-09-22',
  data_source: 'AdventureWorks2022 (Microsoft sample database, fictional data)',
}

const SUMMARY: PurchasingDashboard = {
  period: { start: '2013-10-01', end: '2014-09-22' },
  previous_period: { start: '2012-10-10', end: '2013-09-30' },
  filters: { vendor_id: null, category_id: null },
  currency: 'USD',
  kpis: [
    kpi('spend', 'Purchasing spend', 48_415_514.58, {
      unit: 'USD',
      previous_value: 10_443_598.68,
      higher_is_better: null,
    }),
    kpi('purchase_orders', 'Purchase orders', 2987, { previous_value: 705 }),
    kpi('rejection_rate', 'Rejection rate', 0.0109, {
      unit: 'percent',
      previous_value: 0.013,
      higher_is_better: false,
    }),
  ],
  monthly: [{ month: '2014-09', spend: 1_000, orders: 3 }],
  top_vendors: [{ vendor_id: 1492, vendor: 'Superior Bicycles', spend: 3_462_482.1, orders: 40 }],
  by_category: [
    { category_id: 2, category: 'Components', spend: 19_926_802.14, units: 10 },
    { category_id: null, category: 'Uncategorized', spend: 16_583_138.18, units: 5 },
  ],
  by_ship_method: [{ ship_method: 'CARGO TRANSPORT 5', spend: 22_044_475.92, orders: 900 }],
  by_status: [
    { status: 'Complete', orders: 2751, value: 1 },
    { status: 'Rejected', orders: 29, value: 1 },
  ],
  data_source: OPTIONS.data_source,
  generated_at: '2026-12-19T10:00:00Z',
}

afterEach(() => vi.unstubAllGlobals())

describe('PurchasingPage', () => {
  it('judges KPI trends by business meaning and leaves neutral KPIs unjudged', async () => {
    mockApi({
      '/purchasing/filters': () => jsonResponse(OPTIONS),
      '/purchasing/summary': () => jsonResponse(SUMMARY),
    })
    renderWithProviders(<PurchasingPage />, '/purchasing')

    const spend = await screen.findByRole('article', { name: 'Purchasing spend' })
    expect(spend).toHaveTextContent('$48.4M')
    expect(spend).toHaveTextContent('+363.6%')
    expect(spend).not.toHaveTextContent(/favourable/)
    const rejection = screen.getByRole('article', { name: 'Rejection rate' })
    expect(rejection).toHaveTextContent('1.09%')
    expect(rejection).toHaveTextContent('-0.21 pp')
    // The rate fell, which is good for a lower-is-better KPI.
    expect(rejection).toHaveTextContent('▼')
    expect(rejection).toHaveTextContent('(favourable)')
  })

  it('only offers real categories as filters and explains Uncategorized spend', async () => {
    mockApi({
      '/purchasing/filters': () => jsonResponse(OPTIONS),
      '/purchasing/summary': () => jsonResponse(SUMMARY),
    })
    renderWithProviders(<PurchasingPage />, '/purchasing')
    await screen.findByRole('article', { name: 'Purchasing spend' })

    const legend = screen.getByRole('list', { name: 'Filter by category' })
    expect(within(legend).getByRole('button', { name: /Components/ })).toBeInTheDocument()
    expect(within(legend).queryByRole('button', { name: /Uncategorized/ })).not.toBeInTheDocument()
    expect(within(legend).getByText('Uncategorized')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'About Uncategorized spend' })).toBeInTheDocument()
  })

  it('applies vendor and category filters server-side via the URL', async () => {
    const fetchMock = mockApi({
      '/purchasing/filters': () => jsonResponse(OPTIONS),
      '/purchasing/summary': () => jsonResponse(SUMMARY),
    })
    renderWithProviders(<PurchasingPage />, '/purchasing?category=2')
    await screen.findByRole('article', { name: 'Purchasing spend' })

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Vendor' }), 'Superior Bicycles')

    await waitFor(() =>
      expect(screen.getByLabelText('location')).toHaveTextContent('?category=2&vendor=1492'),
    )
    await waitFor(() =>
      expect(fetchMock.mock.calls.map(([u]) => String(u))).toContain(
        'http://api.test/api/v1/dashboards/purchasing/summary?vendor_id=1492&category_id=2',
      ),
    )
  })

  it('compares rates in percentage points, also against a 0% baseline', async () => {
    const summary = {
      ...SUMMARY,
      kpis: [
        kpi('rejection_rate', 'Rejection rate', 0.03, {
          unit: 'percent',
          previous_value: 0,
          higher_is_better: false,
        }),
      ],
    }
    mockApi({
      '/purchasing/filters': () => jsonResponse(OPTIONS),
      '/purchasing/summary': () => jsonResponse(summary),
    })
    renderWithProviders(<PurchasingPage />, '/purchasing')
    const rejection = await screen.findByRole('article', { name: 'Rejection rate' })
    expect(rejection).toHaveTextContent('+3 pp')
    expect(rejection).toHaveTextContent('(unfavourable)')
  })
})
