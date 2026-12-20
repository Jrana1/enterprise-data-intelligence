import type { ReactNode } from 'react'
import { isIsoDate } from '../../hooks/useUrlFilters'

/** Mirrors the API's maximum period length (MAX_PERIOD_DAYS). */
const MAX_PERIOD_DAYS = 3660
const DAY_MS = 86_400_000

const fieldClass =
  'mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 shadow-sm focus:border-blue-600 focus:ring-2 focus:ring-blue-600/20 focus:outline-none disabled:bg-slate-50 disabled:text-slate-400'
const labelClass = 'text-xs font-medium text-slate-600'

interface FilterBarProps {
  children: ReactNode
  hasFilters: boolean
  onReset: () => void
  /** Number of filter fields, used for the grid layout on large screens. */
  fields: number
}

const GRID_COLUMNS: Record<number, string> = {
  1: 'lg:grid-cols-[minmax(0,22rem)_max-content]',
  2: 'lg:grid-cols-[repeat(2,minmax(0,1fr))_max-content]',
  3: 'lg:grid-cols-[repeat(3,minmax(0,1fr))_max-content]',
  4: 'lg:grid-cols-[repeat(4,minmax(0,1fr))_max-content]',
}

export function FilterBar({ children, hasFilters, onReset, fields }: FilterBarProps) {
  return (
    <form
      aria-label="Dashboard filters"
      onSubmit={(event) => event.preventDefault()}
      className={`grid gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:grid-cols-2 ${GRID_COLUMNS[fields] ?? GRID_COLUMNS[4]}`}
    >
      {children}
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

interface DateRangeFieldsProps {
  /** Dates in the URL, or the period the server applied when the URL has none. */
  start: string
  end: string
  dataStart?: string
  dataEnd?: string
  onChange: (range: { startDate: string; endDate: string }) => void
}

export function DateRangeFields({ start, end, dataStart, dataEnd, onChange }: DateRangeFieldsProps) {
  function changeDate(field: 'startDate' | 'endDate', value: string) {
    // Typed input passes through partial values such as "0002-06-30"; only commit complete,
    // plausible ranges so the URL and the API only ever see valid periods.
    if (!isIsoDate(value)) return
    const next = { startDate: start, endDate: end, [field]: value }
    if (!isIsoDate(next.startDate) || !isIsoDate(next.endDate) || next.startDate > next.endDate) return
    if ((dataStart && next.startDate < dataStart) || (dataEnd && next.endDate > dataEnd)) return
    if ((Date.parse(next.endDate) - Date.parse(next.startDate)) / DAY_MS > MAX_PERIOD_DAYS) return
    onChange(next)
  }

  // Uncontrolled inputs keep the user's draft while typing; `key` re-syncs after a commit or reset.
  return (
    <>
      <label className={labelClass}>
        From
        <input
          key={`from-${start}`}
          type="date"
          className={fieldClass}
          defaultValue={start}
          min={dataStart}
          max={end || dataEnd}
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
          min={start || dataStart}
          max={dataEnd}
          onChange={(event) => changeDate('endDate', event.target.value)}
        />
      </label>
    </>
  )
}

export interface SelectOption {
  id: number
  name: string
  group?: string
}

interface SelectFieldProps {
  label: string
  allLabel: string
  value: number | null
  options: SelectOption[] | undefined
  onChange: (id: number | null) => void
}

export function SelectField({ label, allLabel, value, options, onChange }: SelectFieldProps) {
  const grouped = options?.some((option) => option.group)
  const groups = new Map<string, SelectOption[]>()
  for (const option of options ?? []) {
    const key = option.group ?? ''
    groups.set(key, [...(groups.get(key) ?? []), option])
  }
  return (
    <label className={labelClass}>
      {label}
      <select
        className={fieldClass}
        disabled={!options}
        value={value ?? ''}
        onChange={(event) => onChange(event.target.value ? Number(event.target.value) : null)}
      >
        <option value="">{allLabel}</option>
        {grouped
          ? [...groups].map(([group, items]) => (
              <optgroup key={group} label={group}>
                {items.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.name}
                  </option>
                ))}
              </optgroup>
            ))
          : options?.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
      </select>
    </label>
  )
}

export interface FilterChip {
  label: string
  onClear: () => void
}

export function ActiveFilterChips({ chips }: { chips: FilterChip[] }) {
  if (chips.length === 0) return null
  return (
    <ul aria-label="Active filters" className="flex flex-wrap gap-2">
      {chips.map((chip) => (
        <li key={chip.label}>
          <button
            type="button"
            onClick={chip.onClear}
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
