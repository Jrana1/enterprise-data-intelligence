const LOCALE = 'en-US'

const currencyFull = new Intl.NumberFormat(LOCALE, {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 0,
})
const currencyPrecise = new Intl.NumberFormat(LOCALE, { style: 'currency', currency: 'USD' })
const currencyCompact = new Intl.NumberFormat(LOCALE, {
  style: 'currency',
  currency: 'USD',
  notation: 'compact',
  maximumFractionDigits: 1,
})
const currencyHeadline = new Intl.NumberFormat(LOCALE, {
  style: 'currency',
  currency: 'USD',
  notation: 'compact',
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
})
const integer = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 })
const compact = new Intl.NumberFormat(LOCALE, { notation: 'compact', maximumFractionDigits: 1 })
const percent = new Intl.NumberFormat(LOCALE, {
  style: 'percent',
  maximumFractionDigits: 1,
  signDisplay: 'exceptZero',
})
const share = new Intl.NumberFormat(LOCALE, { style: 'percent', maximumFractionDigits: 1 })
const sharePrecise = new Intl.NumberFormat(LOCALE, {
  style: 'percent',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})
const oneDecimal = new Intl.NumberFormat(LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const monthShort = new Intl.DateTimeFormat(LOCALE, { month: 'short', year: '2-digit', timeZone: 'UTC' })
const monthLong = new Intl.DateTimeFormat(LOCALE, { month: 'long', year: 'numeric', timeZone: 'UTC' })
const dayFormat = new Intl.DateTimeFormat(LOCALE, { dateStyle: 'medium', timeZone: 'UTC' })
const timeFormat = new Intl.DateTimeFormat(LOCALE, { dateStyle: 'medium', timeStyle: 'short' })

export const formatCurrency = (value: number) => currencyFull.format(value)
export const formatCurrencyPrecise = (value: number) => currencyPrecise.format(value)
export const formatCurrencyCompact = (value: number) => currencyCompact.format(value)
/** Large amounts for headline figures, always with one decimal: "$45.0M". */
export const formatCurrencyHeadline = (value: number) => currencyHeadline.format(value)
export const formatInteger = (value: number) => integer.format(value)
export const formatCompact = (value: number) => compact.format(value)
export const formatShare = (value: number) => share.format(value)
/** Small ratios such as rejection rates: always two decimals ("1.09%"). */
export const formatRate = (value: number) => sharePrecise.format(value)
export const formatYears = (value: number) => `${oneDecimal.format(value)} yrs`
export const formatHourly = (value: number) => `${currencyPrecise.format(value)}/h`

/** Formats a KPI-style value by unit; large currency amounts are abbreviated ("$45.0M"). */
export function formatByUnit(unit: 'USD' | 'count' | 'years' | 'percent', value: number): string {
  switch (unit) {
    case 'count':
      return formatInteger(value)
    case 'years':
      return formatYears(value)
    case 'percent':
      return value < 0.1 ? formatRate(value) : formatShare(value)
    case 'USD':
      if (Math.abs(value) >= 1_000_000) return currencyHeadline.format(value)
      return Math.abs(value) < 10_000 ? currencyPrecise.format(value) : currencyFull.format(value)
  }
}

/** Formats an ISO "YYYY-MM" month or a "YYYY" year label for chart axes. */
export function formatPeriodShort(period: string): string {
  return /^\d{4}-\d{2}$/.test(period) ? formatMonthShort(period) : period
}

export function formatPeriodLong(period: string): string {
  return /^\d{4}-\d{2}$/.test(period) ? formatMonthLong(period) : period
}

/** Relative change, or null when there is no meaningful baseline. */
export function relativeChange(value: number, previous: number | null): number | null {
  if (previous === null || previous === 0) return null
  return (value - previous) / previous
}

export const formatChange = (change: number) => percent.format(change)

const points = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 2, signDisplay: 'exceptZero' })
/** Difference between two ratios in percentage points: 0.0109 - 0.013 -> "-0.21 pp". */
export const formatPointChange = (delta: number) => `${points.format(delta * 100)} pp`

/** "2014-06" -> Date at UTC midnight on the first of the month. */
function monthDate(isoMonth: string): Date {
  const [year, month] = isoMonth.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, 1))
}

export const formatMonthShort = (isoMonth: string) => monthShort.format(monthDate(isoMonth))
export const formatMonthLong = (isoMonth: string) => monthLong.format(monthDate(isoMonth))

/** "2014-06-30" -> "Jun 30, 2014" (date-only values are not shifted by the local time zone). */
export function formatDay(isoDate: string): string {
  const [year, month, day] = isoDate.split('-').map(Number)
  return dayFormat.format(new Date(Date.UTC(year, month - 1, day)))
}

export const formatTimestamp = (iso: string) => timeFormat.format(new Date(iso))
