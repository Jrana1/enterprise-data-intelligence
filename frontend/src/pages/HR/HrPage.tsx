import { DonutChart } from '../../charts/DonutChart'
import { HorizontalBarChart } from '../../charts/HorizontalBarChart'
import { ColumnChart } from '../../charts/TrendCharts'
import { DashboardHeader, ErrorState, KpiGrid, LoadingState } from '../../components/dashboard/DashboardParts'
import { KpiCard } from '../../components/dashboard/KpiCard'
import { ActiveFilterChips, FilterBar, SelectField } from '../../components/filters/Filters'
import { DataTableDisclosure, EmptyChart, Panel } from '../../components/ui/Panel'
import { useHrFilterOptions, useHrSummary } from '../../hooks/useDashboardData'
import { HR_FILTERS, useUrlFilters } from '../../hooks/useUrlFilters'
import { formatDay, formatHourly, formatInteger, formatShare, formatYears } from '../../lib/format'
import type { HrDashboard } from '../../types/dashboards'

type Sensitive = NonNullable<HrDashboard['sensitive']>

function RestrictedInsights() {
  return (
    <section
      aria-label="Compensation and diversity"
      className="flex items-start gap-4 rounded-xl border border-dashed border-slate-300 bg-white p-6"
    >
      <span
        aria-hidden="true"
        className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-slate-100 text-slate-500"
      >
        <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.8}>
          <rect x="5" y="11" width="14" height="9" rx="2" />
          <path d="M8 11V8a4 4 0 0 1 8 0v3" />
        </svg>
      </span>
      <div>
        <h2 className="text-sm font-semibold text-slate-900">
          Compensation and diversity insights are restricted
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          Pay and gender data are confidential and only available to roles with sensitive HR access (HR
          managers). They are not loaded for your account.
        </p>
      </div>
    </section>
  )
}

function SensitiveInsights({ sensitive }: { sensitive: Sensitive }) {
  const visiblePay = sensitive.pay_by_department.filter(
    (p) => !p.suppressed && p.average_hourly_rate !== null,
  )
  const suppressed = sensitive.pay_by_department.filter((p) => p.suppressed).length
  return (
    <section aria-label="Compensation and diversity" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold text-slate-900">Compensation and diversity</h2>
        <span className="rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-700 ring-1 ring-rose-200">
          Confidential
        </span>
        <span className="text-xs text-slate-500">
          Aggregates only; groups smaller than {sensitive.min_group_size} employees are suppressed.
        </span>
      </div>
      <div className="grid gap-6 xl:grid-cols-3">
        <Panel
          title="Average hourly rate by department"
          subtitle={`Current pay rate per employee, averaged per department${suppressed ? ` · ${suppressed} suppressed` : ''}`}
          className="xl:col-span-2"
        >
          {visiblePay.length ? (
            <HorizontalBarChart
              ariaLabel="Average hourly pay rate by department"
              data={visiblePay.map((p) => ({
                id: p.department_id,
                label: p.department,
                value: p.average_hourly_rate ?? 0,
                details: [`${formatInteger(p.headcount)} employees`],
              }))}
              formatAxis={(v) => `$${formatInteger(v)}`}
              formatValue={formatHourly}
              labelWidth={170}
            />
          ) : (
            <EmptyChart message="All groups are below the minimum size and suppressed." />
          )}
          <DataTableDisclosure
            caption="Average hourly rate by department"
            columns={['Department', 'Employees', 'Average hourly rate']}
            rows={sensitive.pay_by_department.map((p) => [
              p.department,
              formatInteger(p.headcount),
              p.suppressed || p.average_hourly_rate === null
                ? `Suppressed (< ${sensitive.min_group_size} employees)`
                : formatHourly(p.average_hourly_rate),
            ])}
          />
        </Panel>
        <Panel title="Gender distribution" subtitle="All current employees (company-wide, not filtered)">
          {sensitive.gender_suppressed ? (
            <EmptyChart
              message={`Suppressed: at least one group has fewer than ${sensitive.min_group_size} employees.`}
            />
          ) : (
            <>
              <DonutChart
                ariaLabel="Employees by gender"
                legendLabel="Gender"
                centerLabel="Employees"
                data={sensitive.gender_split.map((g) => ({ id: null, label: g.gender, value: g.headcount }))}
                formatValue={formatInteger}
              />
              <DataTableDisclosure
                caption="Employees by gender"
                columns={['Gender', 'Employees', 'Share']}
                rows={(() => {
                  const total = sensitive.gender_split.reduce((sum, g) => sum + g.headcount, 0)
                  return sensitive.gender_split.map((g) => [
                    g.gender,
                    formatInteger(g.headcount),
                    formatShare(total ? g.headcount / total : 0),
                  ])
                })()}
              />
            </>
          )}
        </Panel>
      </div>
    </section>
  )
}

function DashboardBody({
  data,
  onDepartment,
}: {
  data: HrDashboard
  onDepartment: (id: number | null) => void
}) {
  const headcount = data.kpis.find((k) => k.id === 'headcount')?.value ?? 0
  return (
    <>
      <KpiGrid count={data.kpis.length}>
        {data.kpis.map((kpi, index) => (
          <KpiCard
            key={kpi.id}
            kpi={kpi}
            accent={kpi.id === 'headcount'}
            infoAlign={index === data.kpis.length - 1 ? 'end' : 'center'}
          />
        ))}
      </KpiGrid>

      <div className="grid gap-6 xl:grid-cols-3">
        <Panel
          title="Headcount by department"
          subtitle="Click a bar to focus the dashboard on one department"
          className="xl:col-span-2"
          actions={
            data.department_id !== null ? (
              <button
                type="button"
                onClick={() => onDepartment(null)}
                className="text-xs font-medium text-blue-700 hover:underline"
              >
                Show all
              </button>
            ) : null
          }
        >
          {headcount > 0 ? (
            <HorizontalBarChart
              ariaLabel="Headcount by department"
              data={data.by_department.map((d) => ({
                id: d.department_id,
                label: d.department,
                value: d.headcount,
                details: [d.department_group, `Average tenure ${formatYears(d.average_tenure_years)}`],
              }))}
              formatAxis={formatInteger}
              formatValue={(v) => `${formatInteger(v)} employees`}
              selectedId={data.department_id}
              onSelect={(id) => onDepartment(Number(id))}
              labelWidth={170}
            />
          ) : (
            <EmptyChart message="No employees match the selected filter." />
          )}
          <DataTableDisclosure
            caption="Headcount by department"
            columns={['Department', 'Group', 'Employees', 'Average tenure']}
            rows={data.by_department.map((d) => [
              d.department,
              d.department_group,
              formatInteger(d.headcount),
              formatYears(d.average_tenure_years),
            ])}
          />
        </Panel>
        <Panel title="Department groups" subtitle="Share of headcount">
          {headcount > 0 ? (
            <DonutChart
              ariaLabel="Headcount by department group"
              legendLabel="Department groups"
              centerLabel="Employees"
              data={data.by_group.map((g) => ({ id: null, label: g.department_group, value: g.headcount }))}
              formatValue={formatInteger}
            />
          ) : (
            <EmptyChart message="No employees match the selected filter." />
          )}
          <DataTableDisclosure
            caption="Headcount by department group"
            columns={['Department group', 'Employees', 'Share']}
            rows={data.by_group.map((g) => [
              g.department_group,
              formatInteger(g.headcount),
              formatShare(headcount ? g.headcount / headcount : 0),
            ])}
          />
        </Panel>
      </div>

      <div className="grid gap-6 xl:grid-cols-3">
        <Panel title="Hiring by year" subtitle="Current employees by hire year" className="xl:col-span-2">
          {data.hires_by_year.length ? (
            <ColumnChart
              ariaLabel="Hires per year"
              valueName="Hires"
              data={data.hires_by_year.map((h) => ({ label: String(h.year), value: h.hires }))}
              formatValue={formatInteger}
            />
          ) : (
            <EmptyChart message="No employees match the selected filter." />
          )}
          <DataTableDisclosure
            caption="Hires per year"
            columns={['Year', 'Hires']}
            rows={data.hires_by_year.map((h) => [String(h.year), formatInteger(h.hires)])}
          />
        </Panel>
        <Panel title="Shift coverage" subtitle="Employees by current shift">
          {headcount > 0 ? (
            <DonutChart
              ariaLabel="Employees by shift"
              legendLabel="Shifts"
              centerLabel="Employees"
              data={data.by_shift.map((s) => ({ id: null, label: s.shift, value: s.headcount }))}
              formatValue={formatInteger}
            />
          ) : (
            <EmptyChart message="No employees match the selected filter." />
          )}
          <DataTableDisclosure
            caption="Employees by shift"
            columns={['Shift', 'Employees', 'Share']}
            rows={data.by_shift.map((s) => [
              s.shift,
              formatInteger(s.headcount),
              formatShare(headcount ? s.headcount / headcount : 0),
            ])}
          />
        </Panel>
      </div>

      {data.sensitive ? <SensitiveInsights sensitive={data.sensitive} /> : <RestrictedInsights />}
    </>
  )
}

export function HrPage() {
  const { filters, update, reset } = useUrlFilters(HR_FILTERS)
  const options = useHrFilterOptions()
  const summary = useHrSummary(filters.departmentId)
  const data = summary.data
  const refreshing = summary.isFetching && summary.isPlaceholderData
  const department = options.data?.departments.find((d) => d.id === filters.departmentId)
  const asOf = data?.as_of ?? options.data?.as_of

  return (
    <div className="mx-auto max-w-[1440px] space-y-6">
      <DashboardHeader
        eyebrow="Human Resources"
        title="Workforce Overview"
        subtitle={
          asOf ? (
            <>
              Current workforce as of {formatDay(asOf)}
              <span className="text-slate-400"> · latest HR record in the data</span>
            </>
          ) : (
            'Headcount, tenure and hiring for AdventureWorks Cycles.'
          )
        }
        dataSource={data?.data_source ?? options.data?.data_source}
        generatedAt={data?.generated_at}
        refreshing={refreshing}
      />

      <FilterBar fields={1} hasFilters={filters.departmentId !== null} onReset={reset}>
        <SelectField
          label="Department"
          allLabel="All departments"
          value={filters.departmentId}
          options={options.data?.departments.map((d) => ({
            id: d.id,
            name: d.name,
            group: d.department_group,
          }))}
          onChange={(departmentId) => update({ departmentId })}
        />
      </FilterBar>
      <ActiveFilterChips
        chips={
          filters.departmentId !== null
            ? [
                {
                  label: `Department: ${department?.name ?? filters.departmentId}`,
                  onClear: () => update({ departmentId: null }),
                },
              ]
            : []
        }
      />

      {summary.isPending ? (
        <LoadingState label="Loading HR dashboard" />
      ) : summary.isError ? (
        <ErrorState
          error={summary.error}
          subject="HR"
          onRetry={() => void summary.refetch()}
          onReset={reset}
        />
      ) : data ? (
        <div className={`space-y-6 transition-opacity ${refreshing ? 'opacity-60' : ''}`}>
          <DashboardBody data={data} onDepartment={(departmentId) => update({ departmentId })} />
        </div>
      ) : null}
    </div>
  )
}
