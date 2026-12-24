import { useState } from 'react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { AXIS, GRID, PALETTE } from '../../charts/palette'
import { DEPARTMENT_LABELS } from './labels'
import type { ChartSpec, SqlData } from '../../types/assistant'
import { columnLabel, formatCell, NUMBER, toCsv } from './dataFormat'

const PREVIEW_ROWS = 25
const CHART_ROWS = 50
const COMPACT = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 })

function downloadCsv(data: SqlData) {
  const blob = new Blob([toCsv(data.columns, data.rows)], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${data.department.toLowerCase()}-result.csv`
  link.click()
  URL.revokeObjectURL(url)
}

type Point = Record<string, string | number | null>

function chartPoints(data: SqlData, chart: ChartSpec): Point[] {
  const index = (column: string) => data.columns.indexOf(column)
  const x = index(chart.x)
  return data.rows.slice(0, CHART_ROWS).map((row) => {
    const raw = row[x] ?? null
    // Scatter plots need numeric x values; other charts use display labels.
    const point: Point = {
      [chart.x]: chart.type === 'scatter' && typeof raw === 'number' ? raw : formatCell(raw, chart.x),
    }
    for (const column of chart.y) {
      const value = row[index(column)]
      point[column] = typeof value === 'number' ? value : null
    }
    return point
  })
}

function ResultChart({ data, chart }: { data: SqlData; chart: ChartSpec }) {
  const points = chartPoints(data, chart)
  const numeric = chart.y.filter((column) => points.some((p) => typeof p[column] === 'number'))
  if (points.length === 0 || numeric.length === 0) return null
  const title = chart.title || `${numeric.map(columnLabel).join(', ')} by ${columnLabel(chart.x)}`
  const tooltip = (
    <Tooltip formatter={(value) => (typeof value === 'number' ? NUMBER.format(value) : String(value))} />
  )
  const height = chart.type === 'bar' ? Math.max(180, points.length * 28 + 40) : 260

  let body
  if (chart.type === 'pie') {
    body = (
      <PieChart>
        <Pie data={points} dataKey={numeric[0]} nameKey={chart.x} outerRadius={90} label={false}>
          {points.map((_, i) => (
            <Cell key={i} fill={PALETTE[i % PALETTE.length]} />
          ))}
        </Pie>
        {tooltip}
        <Legend wrapperStyle={{ fontSize: 12 }} />
      </PieChart>
    )
  } else if (chart.type === 'line') {
    body = (
      <LineChart data={points} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
        <CartesianGrid stroke={GRID} vertical={false} />
        <XAxis dataKey={chart.x} tick={{ fill: AXIS, fontSize: 12 }} tickLine={false} />
        <YAxis
          tickFormatter={(v: number) => COMPACT.format(v)}
          tick={{ fill: AXIS, fontSize: 12 }}
          tickLine={false}
          axisLine={false}
        />
        {tooltip}
        {numeric.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} formatter={columnLabel} />}
        {numeric.map((column, i) => (
          <Line
            key={column}
            type="monotone"
            dataKey={column}
            name={column}
            stroke={PALETTE[i % PALETTE.length]}
            strokeWidth={2}
            dot={false}
          />
        ))}
      </LineChart>
    )
  } else if (chart.type === 'scatter') {
    body = (
      <ScatterChart margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
        <CartesianGrid stroke={GRID} />
        <XAxis
          type="number"
          dataKey={chart.x}
          name={columnLabel(chart.x)}
          tickFormatter={(v: number) => COMPACT.format(v)}
          tick={{ fill: AXIS, fontSize: 12 }}
        />
        <YAxis
          dataKey={numeric[0]}
          name={columnLabel(numeric[0] ?? '')}
          tickFormatter={(v: number) => COMPACT.format(v)}
          tick={{ fill: AXIS, fontSize: 12 }}
        />
        {tooltip}
        <Scatter data={points} fill={PALETTE[0]} />
      </ScatterChart>
    )
  } else {
    body = (
      <BarChart data={points} layout="vertical" margin={{ top: 0, right: 16, bottom: 0, left: 8 }}>
        <CartesianGrid stroke={GRID} horizontal={false} />
        <XAxis
          type="number"
          tickFormatter={(v: number) => COMPACT.format(v)}
          tick={{ fill: AXIS, fontSize: 12 }}
          tickLine={false}
          axisLine={false}
        />
        <YAxis
          type="category"
          dataKey={chart.x}
          width={140}
          tick={{ fill: '#334155', fontSize: 12 }}
          tickLine={false}
          axisLine={false}
        />
        {tooltip}
        {numeric.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} formatter={columnLabel} />}
        {numeric.map((column, i) => (
          <Bar
            key={column}
            dataKey={column}
            name={column}
            fill={PALETTE[i % PALETTE.length]}
            radius={[0, 4, 4, 0]}
            barSize={numeric.length > 1 ? 10 : 18}
          />
        ))}
      </BarChart>
    )
  }
  return (
    <figure className="space-y-1">
      <figcaption className="text-xs font-medium text-slate-700">{title}</figcaption>
      <div role="img" aria-label={`Chart: ${title}`} style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          {body}
        </ResponsiveContainer>
      </div>
    </figure>
  )
}

/** A database result behind an answer: chart, table, CSV download and (for sql:view) the SQL. */
export function DataResult({ data }: { data: SqlData }) {
  const [showAll, setShowAll] = useState(false)
  const rows = showAll ? data.rows : data.rows.slice(0, PREVIEW_ROWS)
  const numericColumns = data.columns.map((_, i) => data.rows.some((row) => typeof row[i] === 'number'))
  const caption = `Database result · ${DEPARTMENT_LABELS[data.department]} · ${NUMBER.format(data.row_count)} row${data.row_count === 1 ? '' : 's'}${data.truncated ? ' (limited)' : ''}`
  return (
    <section
      aria-label={`Database result ${data.ref}`}
      className="space-y-3 rounded-lg border border-slate-200 p-3"
    >
      {data.chart && <ResultChart data={data} chart={data.chart} />}
      <div className="max-h-96 overflow-auto rounded-md border border-slate-100">
        <table className="w-full border-collapse text-xs">
          <caption className="sr-only">{caption}</caption>
          <thead className="sticky top-0 bg-slate-50 text-slate-600">
            <tr>
              {data.columns.map((column, i) => (
                <th
                  key={i}
                  scope="col"
                  className={`px-2.5 py-1.5 font-medium ${numericColumns[i] ? 'text-right' : 'text-left'}`}
                >
                  {columnLabel(column)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={r} className="border-t border-slate-100">
                {row.map((value, i) => (
                  <td
                    key={i}
                    className={`px-2.5 py-1.5 text-slate-800 ${numericColumns[i] ? 'text-right tabular-nums' : ''}`}
                  >
                    {formatCell(value, data.columns[i])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
        <span>{caption}</span>
        {data.rows.length > PREVIEW_ROWS && (
          <button
            type="button"
            onClick={() => setShowAll((v) => !v)}
            className="text-blue-700 hover:underline"
          >
            {showAll ? 'Show fewer rows' : `Show all ${NUMBER.format(data.rows.length)} rows`}
          </button>
        )}
        <button type="button" onClick={() => downloadCsv(data)} className="text-blue-700 hover:underline">
          Download CSV
        </button>
      </div>
      {data.sql && (
        <details className="text-xs">
          <summary className="cursor-pointer text-slate-600 hover:text-slate-900">SQL query</summary>
          <pre className="mt-2 overflow-x-auto rounded-md bg-slate-900 p-3 text-[11px] leading-relaxed text-slate-100">
            <code>{data.sql}</code>
          </pre>
        </details>
      )}
    </section>
  )
}
