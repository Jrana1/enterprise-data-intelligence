import type { CellValue } from '../../types/assistant'

export const NUMBER = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })

/** "avg_hourly_rate" -> "Avg hourly rate" */
export function columnLabel(column: string): string {
  const words = column.replace(/[_]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const MONEY = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
// Years, ids and codes are shown as plain integers ("2013", not "2,013").
const PLAIN_COLUMN = /(^|_)(year|yr|id|month|quarter|week|day|code|number|no)$/i
const ID_SUFFIX = /[a-z]ID$/
const MONEY_COLUMN = /revenue|amount|sales|cost|price|rate|total|due|freight|tax|pay|value|spend/i

export function formatCell(value: CellValue, column = ''): string {
  if (value === null) return '—'
  if (typeof value === 'number') {
    if (Number.isInteger(value) && (PLAIN_COLUMN.test(column) || ID_SUFFIX.test(column))) {
      return String(value)
    }
    if (MONEY_COLUMN.test(column) && !/count|qty|quantity/i.test(column)) return MONEY.format(value)
    return NUMBER.format(value)
  }
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  // ISO dates from the API: show the date part only when the time is midnight.
  return /^\d{4}-\d{2}-\d{2}T00:00:00$/.test(value) ? value.slice(0, 10) : value
}

/** CSV for spreadsheets: UTF-8 BOM, and text that a spreadsheet would run as a formula is
 * prefixed with an apostrophe (CSV injection). */
export function toCsv(columns: string[], rows: CellValue[][]): string {
  const escape = (value: CellValue) => {
    let text = value === null ? '' : String(value)
    if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`
    return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  return '\uFEFF' + [columns, ...rows].map((row) => row.map(escape).join(',')).join('\r\n')
}
