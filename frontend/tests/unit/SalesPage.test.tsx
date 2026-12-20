import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SessionContext } from '../../src/auth/session'
import { SalesPage } from '../../src/pages/Sales/SalesPage'
import type { SalesDashboard, SalesFilterOptions } from '../../src/types/dashboards'

// Test fixtures shaped like the API contract; the UI never contains hard-coded data.
const OPTIONS: SalesFilterOptions = {
  territories: [
    { id: 4, name: 'Southwest', territory_group: 'North America' },
    { id: 7, name: 'France', territory_group: 'Europe' },
  ],
  categories: [{ id: 1, name: 'Bikes' }],
  data_start: '2011-05-31',
  data_end: '2014-06-30',
  data_source: 'AdventureWorks2022 (Microsoft sample database, fictional data)',
}

const SUMMARY: SalesDashboard = {
  period: { start: '2013-07-01', end: '2014-06-30' },
  previous_period: { start: '2012-07-01', end: '2013-06-30' },
  filters: { territory_id: null, category_id: null },
  currency: 'USD',
  kpis: [
    {
      id: 'revenue',
      label: 'Revenue',
      value: 45_004_585.48,
      previous_value: 34_969_763.31,
      unit: 'USD',
      definition: 'Sum of order line totals.',
      higher_is_better: true,
    },
    {
      id: 'orders',
      label: 'Orders',
      value: 23_202,
      previous_value: null,
      unit: 'count',
      definition: 'Orders.',
      higher_is_better: true,
    },
  ],
  monthly: [{ month: '2014-06', revenue: 49_005.84, orders: 939 }],
  by_territory: [
    {
      territory_id: 4,
      territory: 'Southwest',
      territory_group: 'North America',
      revenue: 8_928_959.48,
      orders: 4_658,
    },
  ],
  by_category: [{ category_id: 1, category: 'Bikes', revenue: 38_462_303.38, units: 37_070 }],
  by_channel: [{ channel: 'Online', revenue: 15_615_345.06, orders: 21_671 }],
  top_products: [
    {
      product_id: 782,
      product: 'Mountain-200 Black, 38',
      category: 'Bikes',
      revenue: 2_230_670.61,
      units: 1_370,
    },
  ],
  data_source: 'AdventureWorks2022 (Microsoft sample database, fictional data)',
  generated_at: '2026-12-19T10:00:00Z',
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function mockApi(summary: () => Response) {
  const fetchMock = vi.fn((input: string, _init?: RequestInit) =>
    Promise.resolve(input.includes('/sales/filters') ? jsonResponse(OPTIONS) : summary()),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function LocationProbe() {
  const location = useLocation()
  return <output aria-label="location">{location.search}</output>
}

function renderPage(path = '/sales') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <SessionContext value={{ mode: 'oidc', accessToken: 'token-123', userKey: 'u1' }}>
        <MemoryRouter initialEntries={[path]}>
          <SalesPage />
          <LocationProbe />
        </MemoryRouter>
      </SessionContext>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('SalesPage', () => {
  it('shows API KPIs with definitions, comparison and the underlying data tables', async () => {
    const fetchMock = mockApi(() => jsonResponse(SUMMARY))
    renderPage()

    const revenue = await screen.findByRole('article', { name: 'Revenue' })
    expect(within(revenue).getByText('$45.0M')).toBeInTheDocument()
    expect(within(revenue).getByText('+28.7%')).toBeInTheDocument()
    expect(within(revenue).getByRole('tooltip')).toHaveTextContent('Sum of order line totals.')
    const orders = screen.getByRole('article', { name: 'Orders' })
    expect(within(orders).getByText('No prior-period comparison')).toBeInTheDocument()

    expect(screen.getByRole('table', { name: 'Revenue by territory' })).toHaveTextContent('$8,928,959')
    expect(screen.getByRole('cell', { name: 'Mountain-200 Black, 38' })).toBeInTheDocument()
    expect(screen.getByText(/Jul 1, 2013 – Jun 30, 2014/)).toBeInTheDocument()

    const [url, init] = fetchMock.mock.calls.find(([u]) => String(u).includes('/summary'))!
    expect(url).toBe('http://api.test/api/v1/dashboards/sales/summary')
    expect(init?.headers).toMatchObject({ Authorization: 'Bearer token-123' })
  })

  it('applies filters server-side through the URL and the API query', async () => {
    const fetchMock = mockApi(() => jsonResponse(SUMMARY))
    renderPage()
    await screen.findByRole('article', { name: 'Revenue' })

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Territory' }), 'Southwest')

    await waitFor(() => expect(screen.getByLabelText('location')).toHaveTextContent('?territory=4'))
    await waitFor(() =>
      expect(fetchMock.mock.calls.map(([u]) => String(u))).toContain(
        'http://api.test/api/v1/dashboards/sales/summary?territory_id=4',
      ),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Remove filter Territory: Southwest' }))
    await waitFor(() => expect(screen.getByLabelText('location')).toHaveTextContent(/^$/))
  })

  it('drills down by category from the chart legend', async () => {
    mockApi(() => jsonResponse(SUMMARY))
    renderPage('/sales?from=2014-01-01&to=2014-06-30')
    await screen.findByRole('article', { name: 'Revenue' })

    await userEvent.click(screen.getByRole('button', { name: /Bikes/ }))

    await waitFor(() =>
      expect(screen.getByLabelText('location')).toHaveTextContent(
        '?from=2014-01-01&to=2014-06-30&category=1',
      ),
    )
  })

  it('ignores impossible dates in the URL instead of sending them to the API', async () => {
    const fetchMock = mockApi(() => jsonResponse(SUMMARY))
    renderPage('/sales?from=2014-02-31&to=2014-06-30&territory=4')
    await screen.findByRole('article', { name: 'Revenue' })
    const urls = fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.includes('/summary'))
    expect(urls).toEqual(['http://api.test/api/v1/dashboards/sales/summary?territory_id=4'])
  })

  it('offers to reset filters when the API rejects them', async () => {
    mockApi(() =>
      jsonResponse(
        { error: { code: 'http_422', message: 'Date range is too long', request_id: 'req-422abcd' } },
        422,
      ),
    )
    renderPage('/sales?territory=4')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The selected filters are not valid')
    await userEvent.click(within(alert).getByRole('button', { name: 'Reset filters' }))
    await waitFor(() => expect(screen.getByLabelText('location')).toHaveTextContent(/^$/))
  })

  it('shows the request reference when the data source is unavailable', async () => {
    mockApi(() =>
      jsonResponse(
        { error: { code: 'http_503', message: 'Data source is unavailable', request_id: 'req-abc12345' } },
        503,
      ),
    )
    renderPage()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Sales data source is unavailable')
    expect(alert).toHaveTextContent('req-abc12345')
    expect(within(alert).getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('shows an access message without retry when the API forbids access', async () => {
    mockApi(() =>
      jsonResponse({ error: { code: 'http_403', message: 'Forbidden', request_id: 'req-forbid1' } }, 403),
    )
    renderPage()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Access restricted')
    expect(within(alert).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByRole('article', { name: 'Revenue' })).not.toBeInTheDocument()
  })
})
