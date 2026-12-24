import { describe, expect, it } from 'vitest'
import { columnLabel, formatCell, toCsv } from '../../src/pages/Assistant/dataFormat'

describe('data formatting', () => {
  it('labels snake_case columns', () => {
    expect(columnLabel('avg_hourly_rate')).toBe('Avg hourly rate')
  })

  it('formats cells for display', () => {
    expect(formatCell(1234.5678)).toBe('1,234.57')
    expect(formatCell(null)).toBe('—')
    expect(formatCell(true)).toBe('Yes')
    expect(formatCell('2013-01-01T00:00:00')).toBe('2013-01-01')
    expect(formatCell('2013-01-01T10:30:00')).toBe('2013-01-01T10:30:00')
  })

  it('shows years and ids plainly and money with two decimals', () => {
    expect(formatCell(2013, 'order_year')).toBe('2013')
    expect(formatCell(1234, 'SalesOrderID')).toBe('1234')
    expect(formatCell(1234, 'order_count')).toBe('1,234')
    expect(formatCell(1234.5, 'total_revenue')).toBe('1,234.50')
  })

  it('neutralizes spreadsheet formulas in CSV text', () => {
    const csv = toCsv(['name', 'delta'], [['=HYPERLINK("x")', -5]])
    expect(csv.startsWith('\uFEFF')).toBe(true)
    expect(csv).toContain(`"'=HYPERLINK(""x"")",-5`)
  })

  it('quotes CSV values that need it', () => {
    expect(
      toCsv(
        ['name', 'value'],
        [
          ['Bikes, Road', 1.5],
          ['Say "hi"', null],
        ],
      ),
    ).toBe('\uFEFFname,value\r\n"Bikes, Road",1.5\r\n"Say ""hi""",')
  })
})
