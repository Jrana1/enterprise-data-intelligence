import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  formatCurrency,
  formatCurrencyCompact,
  formatInteger,
  formatMonthLong,
  formatMonthShort,
} from '../lib/format'
import type { MonthlySales } from '../types/dashboards'
import { AXIS, GRID, PRIMARY, SECONDARY } from './palette'

interface Props {
  data: MonthlySales[]
}

interface TooltipEntry {
  payload?: MonthlySales
}

function TrendTooltip({ active, payload }: { active?: boolean; payload?: readonly TooltipEntry[] }) {
  const point = payload?.[0]?.payload
  if (!active || !point) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-900">{formatMonthLong(point.month)}</p>
      <p className="mt-1 text-slate-600">
        <span className="mr-1.5 inline-block h-2 w-2 rounded-full" style={{ background: PRIMARY }} />
        Revenue <span className="font-medium text-slate-900">{formatCurrency(point.revenue)}</span>
      </p>
      <p className="text-slate-600">
        <span className="mr-1.5 inline-block h-2 w-2 rounded-full" style={{ background: SECONDARY }} />
        Orders <span className="font-medium text-slate-900">{formatInteger(point.orders)}</span>
      </p>
    </div>
  )
}

export function RevenueTrendChart({ data }: Props) {
  return (
    <div role="img" aria-label="Monthly revenue and order count" className="h-72">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}>
          <defs>
            <linearGradient id="revenueFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={PRIMARY} stopOpacity={0.28} />
              <stop offset="100%" stopColor={PRIMARY} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis
            dataKey="month"
            tickFormatter={formatMonthShort}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={{ stroke: GRID }}
          />
          <YAxis
            yAxisId="revenue"
            tickFormatter={formatCurrencyCompact}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={64}
          />
          <YAxis
            yAxisId="orders"
            orientation="right"
            tickFormatter={formatInteger}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={48}
          />
          <Tooltip content={<TrendTooltip />} />
          <Area
            yAxisId="revenue"
            type="monotone"
            dataKey="revenue"
            name="Revenue (USD)"
            stroke={PRIMARY}
            strokeWidth={2}
            fill="url(#revenueFill)"
          />
          <Line
            yAxisId="orders"
            type="monotone"
            dataKey="orders"
            name="Orders"
            stroke={SECONDARY}
            strokeWidth={2}
            strokeDasharray="5 4"
            dot={false}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}
