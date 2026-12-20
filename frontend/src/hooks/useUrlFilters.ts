import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

/** True for a real calendar date in yyyy-mm-dd form (rejects e.g. 2014-02-31). */
export function isIsoDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false
  const [year, month, day] = value.split('-').map(Number)
  const parsed = new Date(Date.UTC(year, month - 1, day))
  return parsed.getUTCFullYear() === year && parsed.getUTCMonth() === month - 1 && parsed.getUTCDate() === day
}

/** Highest ID the API accepts (OptionalId: le=1_000_000). */
const MAX_ID = 1_000_000

function parseId(value: string | null): number | null {
  if (!value || !/^\d{1,7}$/.test(value)) return null
  const id = Number(value)
  return id > 0 && id <= MAX_ID ? id : null
}

type FieldKind = 'date' | 'id'
export type FilterSchema = Record<string, { param: string; kind: FieldKind }>
export type FilterValues<S extends FilterSchema> = {
  [K in keyof S]: S[K]['kind'] extends 'date' ? string | null : number | null
}

/**
 * Dashboard filters held in the URL, so views are shareable and drill-downs are bookmarkable.
 * Invalid values are ignored. Fields named `startDate`/`endDate` form a period that is only
 * applied when both dates are valid and ordered. Define `schema` at module level (stable identity).
 */
export function useUrlFilters<S extends FilterSchema>(schema: S) {
  const [params, setParams] = useSearchParams()

  const filters = useMemo(() => {
    const values: Record<string, string | number | null> = {}
    for (const [field, { param, kind }] of Object.entries(schema)) {
      const raw = params.get(param)
      values[field] = kind === 'date' ? (raw && isIsoDate(raw) ? raw : null) : parseId(raw)
    }
    if ('startDate' in schema && 'endDate' in schema) {
      const { startDate, endDate } = values
      if (startDate === null || endDate === null || String(startDate) > String(endDate)) {
        values.startDate = null
        values.endDate = null
      }
    }
    return values as FilterValues<S>
  }, [params, schema])

  const update = useCallback(
    (patch: Partial<FilterValues<S>>) => {
      setParams((current) => {
        const next = new URLSearchParams(current)
        for (const [field, value] of Object.entries(patch) as [string, string | number | null][]) {
          const param = schema[field]?.param
          if (!param) continue
          if (value === null || value === '') next.delete(param)
          else next.set(param, String(value))
        }
        return next
      })
    },
    [setParams, schema],
  )

  const reset = useCallback(() => setParams(new URLSearchParams()), [setParams])

  return { filters, update, reset }
}

export const SALES_FILTERS = {
  startDate: { param: 'from', kind: 'date' },
  endDate: { param: 'to', kind: 'date' },
  territoryId: { param: 'territory', kind: 'id' },
  categoryId: { param: 'category', kind: 'id' },
} as const satisfies FilterSchema

export const PURCHASING_FILTERS = {
  startDate: { param: 'from', kind: 'date' },
  endDate: { param: 'to', kind: 'date' },
  vendorId: { param: 'vendor', kind: 'id' },
  categoryId: { param: 'category', kind: 'id' },
} as const satisfies FilterSchema

export const HR_FILTERS = {
  departmentId: { param: 'department', kind: 'id' },
} as const satisfies FilterSchema
