import { CategoryRevenueChart } from '../../charts/CategoryRevenueChart'
import { RevenueTrendChart } from '../../charts/RevenueTrendChart'
import { TerritoryRevenueChart } from '../../charts/TerritoryRevenueChart'
import { DataTableDisclosure, EmptyChart, InfoTip, Panel, Skeleton } from '../../components/ui/Panel'
import { useSalesFilterOptions, useSalesSummary } from '../../hooks/useSalesDashboard'
import { useSalesFilterParams } from '../../hooks/useSalesFilterParams'
import {
  formatCurrency,
  formatDay,
  formatInteger,
  formatMonthLong,
  formatShare,
  formatTimestamp,
} from '../../lib/format'
import { ApiError } from '../../services/apiClient'
import type { SalesDashboard, SalesFilterOptions, SalesFilters } from '../../types/dashboards'
import { ChannelMix } from './ChannelMix'
import { KpiCard } from './KpiCard'
import { SalesFilterBar } from './SalesFilterBar'
import { TopProductsTable } from './TopProductsTable'

function ErrorState({
  error,
  onRetry,
  onReset,
}: {
  error: unknown
  onRetry: () => void
  onReset: () => void
}) {
  const apiError = error instanceof ApiError ? error : null
  const forbidden = apiError?.status === 403
  const unavailable = apiError?.status === 503
  const invalid = apiError?.status === 422
  return (
    <section
      role="alert"
      className={`rounded-xl border p-6 ${forbidden ? 'border-amber-300 bg-amber-50' : 'border-rose-200 bg-rose-50'}`}
    >
      <h2 className="text-base font-semibold text-slate-900">
        {forbidden
          ? 'Access restricted'
          : unavailable
            ? 'Sales data source is unavailable'
            : invalid
              ? 'The selected filters are not valid'
              : 'The sales dashboard could not be loaded'}
      </h2>
      <p className="mt-1 text-sm text-slate-700">
        {forbidden
          ? 'Your account does not have permission to view sales data.'
          : unavailable
            ? 'The database is not configured or not reachable. Please try again later.'
            : invalid
              ? 'Choose a period within the available data (at most ten years) or reset the filters.'
              : 'An unexpected error occurred.'}
      </p>
      {apiError?.requestId && (
        <p className="mt-2 text-xs text-slate-500">
          Reference: <code className="rounded bg-white/70 px-1">{apiError.requestId}</code>
        </p>
      )}
      {invalid ? (
        <button
          type="button"
          onClick={onReset}
          className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
        >
          Reset filters
        </button>
      ) : (
        !forbidden && (
          <button
            type="button"
            onClick={onRetry}
            className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            Try again
          </button>
        )
      )}
    </section>
  )
}

function LoadingState() {
  return (
    <div role="status" aria-label="Loading sales dashboard" className="space-y-6">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {Array.from({ length: 5 }, (_, i) => (
          <Skeleton key={i} className="h-32" />
        ))}
      </div>
      <div className="grid gap-6 xl:grid-cols-3">
        <Skeleton className="h-80 xl:col-span-2" />
        <Skeleton className="h-80" />
      </div>
    </div>
  )
}

function ActiveFilterChips({
  filters,
  options,
  onClear,
}: {
  filters: SalesFilters
  options: SalesFilterOptions | undefined
  onClear: (patch: Partial<SalesFilters>) => void
}) {
  const territory = options?.territories.find((t) => t.id === filters.territoryId)
  const category = options?.categories.find((c) => c.id === filters.categoryId)
  const chips: { label: string; clear: Partial<SalesFilters> }[] = []
  if (filters.territoryId !== null) {
    chips.push({
      label: `Territory: ${territory?.name ?? filters.territoryId}`,
      clear: { territoryId: null },
    })
  }
  if (filters.categoryId !== null) {
    chips.push({ label: `Category: ${category?.name ?? filters.categoryId}`, clear: { categoryId: null } })
  }
  if (chips.length === 0) return null
  return (
    <ul aria-label="Active filters" className="flex flex-wrap gap-2">
      {chips.map((chip) => (
        <li key={chip.label}>
          <button
            type="button"
            onClick={() => onClear(chip.clear)}
            aria-label={`Remove filter ${chip.label}`}
            className="inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-xs font-medium text-blue-800 hover:bg-blue-100"
          >
            {chip.label}
            <span aria-hidden="true">×</span>
          </button>
        </li>
      ))}
    </ul>
  )
}

function DashboardBody({
  data,
  filters,
  onFilter,
}: {
  data: SalesDashboard
  filters: SalesFilters
  onFilter: (patch: Partial<SalesFilters>) => void
}) {
  const revenue = data.kpis.find((k) => k.id === 'revenue')?.value ?? 0
  const orders = data.kpis.find((k) => k.id === 'orders')?.value ?? 0
  const hasData = orders > 0

  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {data.kpis.map((kpi, index) => (
          <KpiCard
            key={kpi.id}
            kpi={kpi}
            accent={kpi.id === 'revenue'}
            infoAlign={index === data.kpis.length - 1 ? 'end' : 'center'}
          />
        ))}
      </div>

      <div className="grid gap-6 xl:grid-cols-3">
        <Panel
          title="Revenue trend"
          subtitle="Monthly revenue (area) and order count (dashed line)"
          className="xl:col-span-2"
        >
          {hasData ? <RevenueTrendChart data={data.monthly} /> : <EmptyChart />}
          <DataTableDisclosure
            caption="Monthly revenue and orders"
            columns={['Month', 'Revenue (USD)', 'Orders']}
            rows={data.monthly.map((m) => [
              formatMonthLong(m.month),
              formatCurrency(m.revenue),
              formatInteger(m.orders),
            ])}
          />
        </Panel>
        <Panel title="Sales channel mix" subtitle="Share of revenue by order channel">
          {hasData ? <ChannelMix data={data.by_channel} /> : <EmptyChart />}
        </Panel>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel
          title="Revenue by territory"
          subtitle="Click a bar to focus the dashboard on one territory"
          actions={
            filters.territoryId !== null ? (
              <button
                type="button"
                onClick={() => onFilter({ territoryId: null })}
                className="text-xs font-medium text-blue-700 hover:underline"
              >
                Show all
              </button>
            ) : null
          }
        >
          {hasData ? (
            <TerritoryRevenueChart
              data={data.by_territory}
              selectedId={filters.territoryId}
              onSelect={(territoryId) => onFilter({ territoryId })}
            />
          ) : (
            <EmptyChart />
          )}
          <DataTableDisclosure
            caption="Revenue by territory"
            columns={['Territory', 'Region', 'Revenue (USD)', 'Orders']}
            rows={data.by_territory.map((t) => [
              t.territory,
              t.territory_group,
              formatCurrency(t.revenue),
              formatInteger(t.orders),
            ])}
          />
        </Panel>
        <Panel
          title="Revenue by product category"
          subtitle="Select a category to drill down"
          actions={
            filters.categoryId !== null ? (
              <button
                type="button"
                onClick={() => onFilter({ categoryId: null })}
                className="text-xs font-medium text-blue-700 hover:underline"
              >
                Show all
              </button>
            ) : null
          }
        >
          {hasData ? (
            <CategoryRevenueChart
              data={data.by_category}
              selectedId={filters.categoryId}
              onSelect={(categoryId) => onFilter({ categoryId })}
            />
          ) : (
            <EmptyChart />
          )}
          <DataTableDisclosure
            caption="Revenue by product category"
            columns={['Category', 'Revenue (USD)', 'Units', 'Share']}
            rows={data.by_category.map((c) => [
              c.category,
              formatCurrency(c.revenue),
              formatInteger(c.units),
              formatShare(revenue ? c.revenue / revenue : 0),
            ])}
          />
        </Panel>
      </div>

      <Panel title="Top 10 products" subtitle="Ranked by revenue in the selected period">
        {hasData ? <TopProductsTable data={data.top_products} totalRevenue={revenue} /> : <EmptyChart />}
      </Panel>
    </>
  )
}

export function SalesPage() {
  const { filters, update, reset } = useSalesFilterParams()
  const options = useSalesFilterOptions()
  const summary = useSalesSummary(filters)
  const data = summary.data
  const refreshing = summary.isFetching && summary.isPlaceholderData

  return (
    <div className="mx-auto max-w-[1440px] space-y-6">
      <header className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-[0.16em] text-blue-700 uppercase">Sales department</p>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">Sales Performance</h1>
          <p className="mt-1 text-sm text-slate-600">
            {data ? (
              <>
                {formatDay(data.period.start)} – {formatDay(data.period.end)}
                <span className="text-slate-400">
                  {' '}
                  · compared with {formatDay(data.previous_period.start)} –{' '}
                  {formatDay(data.previous_period.end)}
                </span>
              </>
            ) : (
              'Revenue, orders and product performance for AdventureWorks Cycles.'
            )}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500">
          {refreshing && (
            <span role="status" className="inline-flex items-center gap-1.5 text-blue-700">
              <span className="h-2 w-2 animate-pulse rounded-full bg-blue-600" /> Updating…
            </span>
          )}
          {data && <span>Updated {formatTimestamp(data.generated_at)}</span>}
          <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-1 font-medium text-amber-800">
            Sample data
            <InfoTip label="About the data source" align="end">
              {data?.data_source ?? options.data?.data_source ?? 'AdventureWorks sample database'}. Figures
              are computed by the API from the database; currency {data?.currency ?? 'USD'}.
            </InfoTip>
          </span>
        </div>
      </header>

      <SalesFilterBar
        filters={filters}
        effectiveStart={data?.period.start ?? null}
        effectiveEnd={data?.period.end ?? null}
        options={options.data}
        onChange={update}
        onReset={reset}
      />
      <ActiveFilterChips filters={filters} options={options.data} onClear={update} />

      {summary.isPending ? (
        <LoadingState />
      ) : summary.isError ? (
        <ErrorState error={summary.error} onRetry={() => void summary.refetch()} onReset={reset} />
      ) : data ? (
        <div className={`space-y-6 transition-opacity ${refreshing ? 'opacity-60' : ''}`}>
          <DashboardBody data={data} filters={filters} onFilter={update} />
        </div>
      ) : null}
    </div>
  )
}
