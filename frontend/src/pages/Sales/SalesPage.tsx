import { DonutChart } from '../../charts/DonutChart'
import { HorizontalBarChart } from '../../charts/HorizontalBarChart'
import { MonthlyTrendChart } from '../../charts/TrendCharts'
import { DashboardHeader, ErrorState, KpiGrid, LoadingState } from '../../components/dashboard/DashboardParts'
import { KpiCard } from '../../components/dashboard/KpiCard'
import { ActiveFilterChips, DateRangeFields, FilterBar, SelectField } from '../../components/filters/Filters'
import { DataTableDisclosure, EmptyChart, Panel } from '../../components/ui/Panel'
import { useSalesFilterOptions, useSalesSummary } from '../../hooks/useDashboardData'
import { SALES_FILTERS, useUrlFilters } from '../../hooks/useUrlFilters'
import {
  formatCurrency,
  formatCurrencyCompact,
  formatCurrencyHeadline,
  formatDay,
  formatInteger,
  formatMonthLong,
  formatShare,
} from '../../lib/format'
import type { SalesDashboard, SalesFilters } from '../../types/dashboards'
import { ChannelMix } from './ChannelMix'
import { TopProductsTable } from './TopProductsTable'

function ShowAll({ visible, onClick }: { visible: boolean; onClick: () => void }) {
  if (!visible) return null
  return (
    <button type="button" onClick={onClick} className="text-xs font-medium text-blue-700 hover:underline">
      Show all
    </button>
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
      <KpiGrid count={data.kpis.length}>
        {data.kpis.map((kpi, index) => (
          <KpiCard
            key={kpi.id}
            kpi={kpi}
            accent={kpi.id === 'revenue'}
            infoAlign={index === data.kpis.length - 1 ? 'end' : 'center'}
          />
        ))}
      </KpiGrid>

      <div className="grid gap-6 xl:grid-cols-3">
        <Panel
          title="Revenue trend"
          subtitle="Monthly revenue (area) and order count (dashed line)"
          className="xl:col-span-2"
        >
          {hasData ? (
            <MonthlyTrendChart
              data={data.monthly.map((m) => ({ period: m.month, amount: m.revenue, count: m.orders }))}
              ariaLabel="Monthly revenue and order count"
              amountName="Revenue"
              countName="Orders"
              formatAmount={formatCurrency}
              formatAmountAxis={formatCurrencyCompact}
              formatCount={formatInteger}
            />
          ) : (
            <EmptyChart />
          )}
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
            <ShowAll visible={filters.territoryId !== null} onClick={() => onFilter({ territoryId: null })} />
          }
        >
          {hasData ? (
            <HorizontalBarChart
              ariaLabel="Revenue by sales territory"
              data={data.by_territory.map((t) => ({
                id: t.territory_id,
                label: t.territory,
                value: t.revenue,
                details: [t.territory_group, `${formatInteger(t.orders)} orders`],
              }))}
              formatAxis={formatCurrencyCompact}
              formatValue={formatCurrency}
              selectedId={filters.territoryId}
              onSelect={(id) => onFilter({ territoryId: Number(id) })}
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
            <ShowAll visible={filters.categoryId !== null} onClick={() => onFilter({ categoryId: null })} />
          }
        >
          {hasData ? (
            <DonutChart
              ariaLabel="Revenue share by product category"
              legendLabel="Filter by category"
              data={data.by_category.map((c) => ({ id: c.category_id, label: c.category, value: c.revenue }))}
              formatValue={formatCurrencyHeadline}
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
  const { filters, update, reset } = useUrlFilters(SALES_FILTERS)
  const options = useSalesFilterOptions()
  const summary = useSalesSummary(filters)
  const data = summary.data
  const refreshing = summary.isFetching && summary.isPlaceholderData
  const territory = options.data?.territories.find((t) => t.id === filters.territoryId)
  const category = options.data?.categories.find((c) => c.id === filters.categoryId)

  return (
    <div className="mx-auto max-w-[1440px] space-y-6">
      <DashboardHeader
        eyebrow="Sales department"
        title="Sales Performance"
        subtitle={
          data ? (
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
          )
        }
        dataSource={data?.data_source ?? options.data?.data_source}
        generatedAt={data?.generated_at}
        refreshing={refreshing}
      />

      <FilterBar fields={4} hasFilters={Object.values(filters).some((v) => v !== null)} onReset={reset}>
        <DateRangeFields
          start={filters.startDate ?? data?.period.start ?? ''}
          end={filters.endDate ?? data?.period.end ?? ''}
          dataStart={options.data?.data_start}
          dataEnd={options.data?.data_end}
          onChange={update}
        />
        <SelectField
          label="Territory"
          allLabel="All territories"
          value={filters.territoryId}
          options={options.data?.territories.map((t) => ({
            id: t.id,
            name: t.name,
            group: t.territory_group,
          }))}
          onChange={(territoryId) => update({ territoryId })}
        />
        <SelectField
          label="Product category"
          allLabel="All categories"
          value={filters.categoryId}
          options={options.data?.categories}
          onChange={(categoryId) => update({ categoryId })}
        />
      </FilterBar>
      <ActiveFilterChips
        chips={[
          ...(filters.territoryId !== null
            ? [
                {
                  label: `Territory: ${territory?.name ?? filters.territoryId}`,
                  onClear: () => update({ territoryId: null }),
                },
              ]
            : []),
          ...(filters.categoryId !== null
            ? [
                {
                  label: `Category: ${category?.name ?? filters.categoryId}`,
                  onClear: () => update({ categoryId: null }),
                },
              ]
            : []),
        ]}
      />

      {summary.isPending ? (
        <LoadingState label="Loading sales dashboard" />
      ) : summary.isError ? (
        <ErrorState
          error={summary.error}
          subject="Sales"
          onRetry={() => void summary.refetch()}
          onReset={reset}
        />
      ) : data ? (
        <div className={`space-y-6 transition-opacity ${refreshing ? 'opacity-60' : ''}`}>
          <DashboardBody data={data} filters={filters} onFilter={update} />
        </div>
      ) : null}
    </div>
  )
}
