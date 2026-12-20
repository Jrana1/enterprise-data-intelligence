import { DonutChart } from '../../charts/DonutChart'
import { HorizontalBarChart } from '../../charts/HorizontalBarChart'
import { MonthlyTrendChart } from '../../charts/TrendCharts'
import { DashboardHeader, ErrorState, KpiGrid, LoadingState } from '../../components/dashboard/DashboardParts'
import { KpiCard } from '../../components/dashboard/KpiCard'
import { ActiveFilterChips, DateRangeFields, FilterBar, SelectField } from '../../components/filters/Filters'
import { DataTableDisclosure, EmptyChart, InfoTip, Panel } from '../../components/ui/Panel'
import { usePurchasingFilterOptions, usePurchasingSummary } from '../../hooks/useDashboardData'
import { PURCHASING_FILTERS, useUrlFilters } from '../../hooks/useUrlFilters'
import {
  formatCurrency,
  formatCurrencyCompact,
  formatCurrencyHeadline,
  formatDay,
  formatInteger,
  formatMonthLong,
  formatShare,
} from '../../lib/format'
import type { PurchasingDashboard, PurchasingFilters } from '../../types/dashboards'

const STATUS_COLORS: Record<PurchasingDashboard['by_status'][number]['status'], string> = {
  Complete: '#0f766e',
  Approved: '#1d4ed8',
  Pending: '#ca8a04',
  Rejected: '#be123c',
  Unknown: '#64748b',
}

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
  data: PurchasingDashboard
  filters: PurchasingFilters
  onFilter: (patch: Partial<PurchasingFilters>) => void
}) {
  const spend = data.kpis.find((k) => k.id === 'spend')?.value ?? 0
  const orders = data.kpis.find((k) => k.id === 'purchase_orders')?.value ?? 0
  const hasData = orders > 0
  const statuses = data.by_status

  return (
    <>
      <KpiGrid count={data.kpis.length}>
        {data.kpis.map((kpi, index) => (
          <KpiCard
            key={kpi.id}
            kpi={kpi}
            accent={kpi.id === 'spend'}
            infoAlign={index === data.kpis.length - 1 ? 'end' : 'center'}
          />
        ))}
      </KpiGrid>

      <div className="grid gap-6 xl:grid-cols-3">
        <Panel
          title="Spend trend"
          subtitle="Monthly purchasing spend (area) and purchase orders (dashed line)"
          className="xl:col-span-2"
        >
          {hasData ? (
            <MonthlyTrendChart
              data={data.monthly.map((m) => ({ period: m.month, amount: m.spend, count: m.orders }))}
              ariaLabel="Monthly purchasing spend and purchase orders"
              amountName="Spend"
              countName="Purchase orders"
              formatAmount={formatCurrency}
              formatAmountAxis={formatCurrencyCompact}
              formatCount={formatInteger}
            />
          ) : (
            <EmptyChart message="No purchase orders in the selected period." />
          )}
          <DataTableDisclosure
            caption="Monthly purchasing spend"
            columns={['Month', 'Spend (USD)', 'Purchase orders']}
            rows={data.monthly.map((m) => [
              formatMonthLong(m.month),
              formatCurrency(m.spend),
              formatInteger(m.orders),
            ])}
          />
        </Panel>
        <Panel title="Order status" subtitle="Purchase orders by approval status, including rejected">
          {statuses.length ? (
            <DonutChart
              ariaLabel="Purchase orders by status"
              legendLabel="Order status"
              centerLabel="Orders"
              data={statuses.map((s) => ({ id: null, label: s.status, value: s.orders }))}
              formatValue={formatInteger}
              colors={statuses.map((s) => STATUS_COLORS[s.status])}
            />
          ) : (
            <EmptyChart message="No purchase orders in the selected period." />
          )}
          <DataTableDisclosure
            caption="Purchase orders by status"
            columns={['Status', 'Orders', 'Value (USD)']}
            rows={statuses.map((s) => [s.status, formatInteger(s.orders), formatCurrency(s.value)])}
          />
        </Panel>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Panel
          title="Top 10 vendors"
          subtitle="By spend; click a bar to focus on one vendor"
          actions={
            <ShowAll visible={filters.vendorId !== null} onClick={() => onFilter({ vendorId: null })} />
          }
        >
          {hasData ? (
            <HorizontalBarChart
              ariaLabel="Purchasing spend by vendor"
              data={data.top_vendors.map((v) => ({
                id: v.vendor_id,
                label: v.vendor,
                value: v.spend,
                details: [`${formatInteger(v.orders)} purchase orders`],
              }))}
              formatAxis={formatCurrencyCompact}
              formatValue={formatCurrency}
              selectedId={filters.vendorId}
              onSelect={(id) => onFilter({ vendorId: Number(id) })}
              labelWidth={170}
            />
          ) : (
            <EmptyChart message="No purchase orders in the selected period." />
          )}
          <DataTableDisclosure
            caption="Purchasing spend by vendor"
            columns={['Vendor', 'Spend (USD)', 'Purchase orders', 'Share']}
            rows={data.top_vendors.map((v) => [
              v.vendor,
              formatCurrency(v.spend),
              formatInteger(v.orders),
              formatShare(spend ? v.spend / spend : 0),
            ])}
          />
        </Panel>
        <Panel
          title="Spend by product category"
          subtitle="Select a category to drill down"
          actions={
            <div className="flex items-center gap-3">
              <ShowAll visible={filters.categoryId !== null} onClick={() => onFilter({ categoryId: null })} />
              <InfoTip label="About Uncategorized spend" align="end">
                Uncategorized covers purchased parts and raw materials that have no product subcategory in
                AdventureWorks. It cannot be selected as a filter.
              </InfoTip>
            </div>
          }
        >
          {hasData ? (
            <DonutChart
              ariaLabel="Purchasing spend by product category"
              legendLabel="Filter by category"
              data={data.by_category.map((c) => ({ id: c.category_id, label: c.category, value: c.spend }))}
              formatValue={formatCurrencyHeadline}
              selectedId={filters.categoryId}
              onSelect={(categoryId) => onFilter({ categoryId })}
            />
          ) : (
            <EmptyChart message="No purchase orders in the selected period." />
          )}
          <DataTableDisclosure
            caption="Purchasing spend by product category"
            columns={['Category', 'Spend (USD)', 'Units', 'Share']}
            rows={data.by_category.map((c) => [
              c.category,
              formatCurrency(c.spend),
              formatInteger(c.units),
              formatShare(spend ? c.spend / spend : 0),
            ])}
          />
        </Panel>
      </div>

      <Panel title="Spend by ship method" subtitle="How purchased goods are shipped to AdventureWorks">
        {hasData ? (
          <HorizontalBarChart
            ariaLabel="Purchasing spend by ship method"
            data={data.by_ship_method.map((s) => ({
              id: s.ship_method,
              label: s.ship_method,
              value: s.spend,
              details: [`${formatInteger(s.orders)} purchase orders`],
            }))}
            formatAxis={formatCurrencyCompact}
            formatValue={formatCurrency}
            labelWidth={150}
          />
        ) : (
          <EmptyChart message="No purchase orders in the selected period." />
        )}
        <DataTableDisclosure
          caption="Purchasing spend by ship method"
          columns={['Ship method', 'Spend (USD)', 'Purchase orders']}
          rows={data.by_ship_method.map((s) => [
            s.ship_method,
            formatCurrency(s.spend),
            formatInteger(s.orders),
          ])}
        />
      </Panel>
    </>
  )
}

export function PurchasingPage() {
  const { filters, update, reset } = useUrlFilters(PURCHASING_FILTERS)
  const options = usePurchasingFilterOptions()
  const summary = usePurchasingSummary(filters)
  const data = summary.data
  const refreshing = summary.isFetching && summary.isPlaceholderData
  const vendor = options.data?.vendors.find((v) => v.id === filters.vendorId)
  const category = options.data?.categories.find((c) => c.id === filters.categoryId)

  return (
    <div className="mx-auto max-w-[1440px] space-y-6">
      <DashboardHeader
        eyebrow="Purchasing department"
        title="Procurement Performance"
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
            'Spend, vendors and order quality for AdventureWorks Cycles.'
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
          label="Vendor"
          allLabel="All vendors"
          value={filters.vendorId}
          options={options.data?.vendors}
          onChange={(vendorId) => update({ vendorId })}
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
          ...(filters.vendorId !== null
            ? [
                {
                  label: `Vendor: ${vendor?.name ?? filters.vendorId}`,
                  onClear: () => update({ vendorId: null }),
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
        <LoadingState label="Loading purchasing dashboard" />
      ) : summary.isError ? (
        <ErrorState
          error={summary.error}
          subject="Purchasing"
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
