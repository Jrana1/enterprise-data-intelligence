import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import type { SalesFilters } from '../types/dashboards'

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/
const KEYS = { startDate: 'from', endDate: 'to', territoryId: 'territory', categoryId: 'category' } as const

/** True for a real calendar date in yyyy-mm-dd form (rejects e.g. 2014-02-31). */
export function isIsoDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false
  const [year, month, day] = value.split('-').map(Number)
  const parsed = new Date(Date.UTC(year, month - 1, day))
  return parsed.getUTCFullYear() === year && parsed.getUTCMonth() === month - 1 && parsed.getUTCDate() === day
}

function parseDate(value: string | null): string | null {
  return value && isIsoDate(value) ? value : null
}

function parseId(value: string | null): number | null {
  if (!value || !/^\d{1,7}$/.test(value)) return null
  const id = Number(value)
  return id > 0 ? id : null
}

/** Reads/writes dashboard filters in the URL so views are shareable and drill-downs are bookmarkable. */
export function useSalesFilterParams() {
  const [params, setParams] = useSearchParams()

  const filters = useMemo<SalesFilters>(() => {
    const startDate = parseDate(params.get(KEYS.startDate))
    const endDate = parseDate(params.get(KEYS.endDate))
    const hasRange = startDate !== null && endDate !== null && startDate <= endDate
    return {
      startDate: hasRange ? startDate : null,
      endDate: hasRange ? endDate : null,
      territoryId: parseId(params.get(KEYS.territoryId)),
      categoryId: parseId(params.get(KEYS.categoryId)),
    }
  }, [params])

  const update = useCallback(
    (patch: Partial<SalesFilters>) => {
      setParams((current) => {
        const next = new URLSearchParams(current)
        for (const [field, value] of Object.entries(patch) as [
          keyof SalesFilters,
          string | number | null,
        ][]) {
          if (value === null || value === '') next.delete(KEYS[field])
          else next.set(KEYS[field], String(value))
        }
        return next
      })
    },
    [setParams],
  )

  const reset = useCallback(() => setParams(new URLSearchParams()), [setParams])

  return { filters, update, reset }
}
