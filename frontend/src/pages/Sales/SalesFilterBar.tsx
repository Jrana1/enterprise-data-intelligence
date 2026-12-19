import { isIsoDate } from '../../hooks/useSalesFilterParams'
import type { SalesFilterOptions, SalesFilters } from '../../types/dashboards'

/** Mirrors the API's maximum period length (MAX_PERIOD_DAYS). */
const MAX_PERIOD_DAYS = 3660
const DAY_MS = 86_400_000

interface Props {
  filters: SalesFilters
  /** Period actually applied by the server (used when the URL has no explicit dates). */
  effectiveStart: string | null
  effectiveEnd: string | null
  options: SalesFilterOptions | undefined
  onChange: (patch: Partial<SalesFilters>) => void
  onReset: () => void
}

const fieldClass =
  'mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 shadow-sm focus:border-blue-600 focus:ring-2 focus:ring-blue-600/20 focus:outline-none disabled:bg-slate-50 disabled:text-slate-400'
const labelClass = 'text-xs font-medium text-slate-600'

export function SalesFilterBar({ filters, effectiveStart, effectiveEnd, options, onChange, onReset }: Props) {
  const territoryGroups = new Map<string, SalesFilterOptions['territories']>()
  for (const territory of options?.territories ?? []) {
    territoryGroups.set(territory.territory_group, [
      ...(territoryGroups.get(territory.territory_group) ?? []),
      territory,
    ])
  }
  const start = filters.startDate ?? effectiveStart ?? ''
  const end = filters.endDate ?? effectiveEnd ?? ''
  const hasFilters = Object.values(filters).some((value) => value !== null)

  function changeDate(field: 'startDate' | 'endDate', value: string) {
    // Typed input passes through partial values such as "0002-06-30"; only commit complete,
    // plausible ranges so the URL and the API only ever see valid periods.
    if (!isIsoDate(value)) return
    const next = { startDate: start, endDate: end, [field]: value }
    if (!isIsoDate(next.startDate) || !isIsoDate(next.endDate) || next.startDate > next.endDate) return
    if (options && (next.startDate < options.data_start || next.endDate > options.data_end)) return
    const days = (Date.parse(next.endDate) - Date.parse(next.startDate)) / DAY_MS
    if (days > MAX_PERIOD_DAYS) return
    onChange({ startDate: next.startDate, endDate: next.endDate })
  }

  return (
    <form
      aria-label="Dashboard filters"
      onSubmit={(event) => event.preventDefault()}
      className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:grid-cols-2 lg:grid-cols-[repeat(4,minmax(0,1fr))_auto]"
    >
      <label className={labelClass}>
        From
        <input
          key={`from-${start}`}
          type="date"
          className={fieldClass}
          defaultValue={start}
          min={options?.data_start}
          max={end || options?.data_end}
          onChange={(event) => changeDate('startDate', event.target.value)}
        />
      </label>
      <label className={labelClass}>
        To
        <input
          key={`to-${end}`}
          type="date"
          className={fieldClass}
          defaultValue={end}
          min={start || options?.data_start}
          max={options?.data_end}
          onChange={(event) => changeDate('endDate', event.target.value)}
        />
      </label>
      <label className={labelClass}>
        Territory
        <select
          className={fieldClass}
          disabled={!options}
          value={filters.territoryId ?? ''}
          onChange={(event) =>
            onChange({ territoryId: event.target.value ? Number(event.target.value) : null })
          }
        >
          <option value="">All territories</option>
          {[...territoryGroups].map(([group, territories]) => (
            <optgroup key={group} label={group}>
              {territories.map((territory) => (
                <option key={territory.id} value={territory.id}>
                  {territory.name}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </label>
      <label className={labelClass}>
        Product category
        <select
          className={fieldClass}
          disabled={!options}
          value={filters.categoryId ?? ''}
          onChange={(event) =>
            onChange({ categoryId: event.target.value ? Number(event.target.value) : null })
          }
        >
          <option value="">All categories</option>
          {options?.categories.map((category) => (
            <option key={category.id} value={category.id}>
              {category.name}
            </option>
          ))}
        </select>
      </label>
      <div className="flex items-end">
        <button
          type="button"
          onClick={onReset}
          disabled={!hasFilters}
          className="w-full rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
        >
          Reset filters
        </button>
      </div>
    </form>
  )
}
