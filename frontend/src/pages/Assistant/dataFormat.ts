import type { CellValue } from '../../types/assistant'

export const NUMBER = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })

/** "avg_hourly_rate" -> "Avg hourly rate" */
export function columnLabel(column: string): string {
  const words = column.replace(/[_]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function formatCell(value: CellValue): string {
  if (value === null) return '—'
  if (typeof value === 'number') return NUMBER.format(value)
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  // ISO dates from the API: show the date part only when the time is midnight.
  return /^\d{4}-\d{2}-\d{2}T00:00:00$/.test(value) ? value.slice(0, 10) : value
}

export function toCsv(columns: string[], rows: CellValue[][]): string {
  const escape = (value: CellValue) => {
    const text = value === null ? '' : String(value)
    return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  return [columns, ...rows].map((row) => row.map(escape).join(',')).join('\r\n')
}
