import { Link } from 'react-router'
import { ComparisonChart, Sparkline } from '../../charts/TrendCharts'
import { DashboardHeader, ErrorState, LoadingState } from '../../components/dashboard/DashboardParts'
import { KpiCard } from '../../components/dashboard/KpiCard'
import { DataTableDisclosure, Panel } from '../../components/ui/Panel'
import { useOverview } from '../../hooks/useDashboardData'
import {
  formatByUnit,
  formatCurrency,
  formatCurrencyCompact,
  formatDay,
  formatMonthLong,
  formatPeriodLong,
} from '../../lib/format'
import type { DepartmentCode, DepartmentOverview, OverviewDashboard } from '../../types/dashboards'

const DASHBOARD_PATHS: Record<DepartmentCode, string> = {
  SALES: '/sales',
  PURCHASING: '/purchasing',
  HR: '/hr',
}

function DepartmentSection({ section }: { section: DepartmentOverview }) {
  const period = section.period
    ? `${formatDay(section.period.start)} – ${formatDay(section.period.end)}`
    : 'Current workforce'
  return (
    <section
      aria-label={section.title}
      className="flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm"
    >
      <header className="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <div>
          <h2 className="text-base font-semibold text-slate-900">{section.title}</h2>
          <p className="mt-0.5 text-xs text-slate-500">{period}</p>
        </div>
        <Link
          to={DASHBOARD_PATHS[section.department]}
          className="shrink-0 rounded-md px-2 py-1 text-xs font-semibold text-blue-700 hover:bg-blue-50"
        >
          Open dashboard <span aria-hidden="true">→</span>
        </Link>
      </header>
      <div className="flex flex-1 flex-col gap-4 p-5">
        <div className="grid gap-3 sm:grid-cols-3 xl:grid-cols-1 2xl:grid-cols-3">
          {section.kpis.map((kpi) => (
            <KpiCard key={kpi.id} kpi={kpi} compact />
          ))}
        </div>
        <div className="mt-auto">
          <p className="text-xs font-medium text-slate-600">{section.trend_label}</p>
          <Sparkline
            data={section.trend}
            ariaLabel={`${section.title}: ${section.trend_label}`}
            formatValue={(v) => formatByUnit(section.trend_unit, v)}
            variant={section.period ? 'area' : 'bar'}
          />
          <DataTableDisclosure
            caption={`${section.title}: ${section.trend_label}`}
            columns={['Period', section.trend_label]}
            rows={section.trend.map((p) => [
              formatPeriodLong(p.period),
              formatByUnit(section.trend_unit, p.value),
            ])}
          />
        </div>
      </div>
    </section>
  )
}

function Comparison({ data }: { data: OverviewDashboard }) {
  if (data.comparison) {
    const { comparison } = data
    return (
      <Panel
        title="Sales revenue vs purchasing spend"
        subtitle={`${formatDay(comparison.period.start)} – ${formatDay(comparison.period.end)} · cross-department view`}
      >
        <ComparisonChart
          data={comparison.points}
          formatAxis={formatCurrencyCompact}
          formatValue={formatCurrency}
        />
        <p className="mt-2 text-xs text-slate-500">{comparison.note}</p>
        <DataTableDisclosure
          caption="Monthly sales revenue and purchasing spend"
          columns={['Month', 'Sales revenue (USD)', 'Purchasing spend (USD)']}
          rows={comparison.points.map((p) => [
            formatMonthLong(p.month),
            formatCurrency(p.sales_revenue),
            formatCurrency(p.purchasing_spend),
          ])}
        />
      </Panel>
    )
  }
  if (data.comparison_unavailable_reason === 'not_permitted') {
    return (
      <p role="note" className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm text-slate-600">
        Combined cross-department views require the cross-department analytics permission. Each department is
        shown separately.
      </p>
    )
  }
  if (data.comparison_unavailable_reason === 'unavailable') {
    return (
      <p
        role="note"
        className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
      >
        The sales vs purchasing comparison could not be loaded right now.
      </p>
    )
  }
  return null
}

const DEPARTMENT_TITLES: Record<DepartmentCode, string> = {
  SALES: 'Sales',
  PURCHASING: 'Purchasing',
  HR: 'Human Resources',
}

function UnavailableSection({ department }: { department: DepartmentCode }) {
  return (
    <section
      aria-label={DEPARTMENT_TITLES[department]}
      className="flex flex-col justify-center rounded-xl border border-dashed border-amber-300 bg-amber-50/60 p-6"
    >
      <h2 className="text-base font-semibold text-slate-900">{DEPARTMENT_TITLES[department]}</h2>
      <p role="status" className="mt-1 text-sm text-slate-600">
        Data for this department is currently unavailable. The other sections are up to date.
      </p>
      <Link
        to={DASHBOARD_PATHS[department]}
        className="mt-3 text-xs font-semibold text-blue-700 hover:underline"
      >
        Open dashboard <span aria-hidden="true">→</span>
      </Link>
    </section>
  )
}

export function OverviewPage() {
  const overview = useOverview()
  const data = overview.data
  const sections = (data?.departments.length ?? 0) + (data?.unavailable_departments.length ?? 0)
  const columns = sections === 1 ? 'xl:grid-cols-1' : sections === 2 ? 'xl:grid-cols-2' : 'xl:grid-cols-3'

  return (
    <div className="mx-auto max-w-[1440px] space-y-6">
      <DashboardHeader
        eyebrow="Enterprise"
        title="Enterprise Overview"
        subtitle="Headline KPIs for the departments your role can access. Each figure is computed by its department's dashboard."
        dataSource={data?.data_source}
        generatedAt={data?.generated_at}
      />
      {overview.isPending ? (
        <LoadingState label="Loading overview" kpis={3} />
      ) : overview.isError ? (
        <ErrorState error={overview.error} subject="Overview" onRetry={() => void overview.refetch()} />
      ) : data ? (
        <>
          <div className={`grid gap-6 ${columns}`}>
            {data.departments.map((section) => (
              <DepartmentSection key={section.department} section={section} />
            ))}
            {data.unavailable_departments.map((department) => (
              <UnavailableSection key={department} department={department} />
            ))}
          </div>
          <Comparison data={data} />
        </>
      ) : null}
    </div>
  )
}
