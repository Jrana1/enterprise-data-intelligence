import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { formatPeriodLong, formatPeriodShort } from '../lib/format'
import { AXIS, GRID, PRIMARY, SECONDARY } from './palette'

export interface TrendDatum {
  period: string
  amount: number
  count: number
}

interface TooltipEntry<T> {
  payload?: T
}

function TrendTooltip({
  active,
  payload,
  amountName,
  countName,
  formatAmount,
  formatCount,
}: {
  active?: boolean
  payload?: readonly TooltipEntry<TrendDatum>[]
  amountName: string
  countName: string
  formatAmount: (v: number) => string
  formatCount: (v: number) => string
}) {
  const point = payload?.[0]?.payload
  if (!active || !point) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-900">{formatPeriodLong(point.period)}</p>
      <p className="mt-1 text-slate-600">
        <span className="mr-1.5 inline-block h-2 w-2 rounded-full" style={{ background: PRIMARY }} />
        {amountName} <span className="font-medium text-slate-900">{formatAmount(point.amount)}</span>
      </p>
      <p className="text-slate-600">
        <span className="mr-1.5 inline-block h-2 w-2 rounded-full" style={{ background: SECONDARY }} />
        {countName} <span className="font-medium text-slate-900">{formatCount(point.count)}</span>
      </p>
    </div>
  )
}

interface MonthlyTrendProps {
  data: TrendDatum[]
  ariaLabel: string
  amountName: string
  countName: string
  formatAmount: (v: number) => string
  formatAmountAxis: (v: number) => string
  formatCount: (v: number) => string
}

/** Amount as an area (left axis) and a count as a dashed line (right axis). */
export function MonthlyTrendChart({
  data,
  ariaLabel,
  amountName,
  countName,
  formatAmount,
  formatAmountAxis,
  formatCount,
}: MonthlyTrendProps) {
  return (
    <div role="img" aria-label={ariaLabel} className="h-72">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}>
          <defs>
            <linearGradient id="trendFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={PRIMARY} stopOpacity={0.28} />
              <stop offset="100%" stopColor={PRIMARY} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis
            dataKey="period"
            tickFormatter={formatPeriodShort}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={{ stroke: GRID }}
          />
          <YAxis
            yAxisId="amount"
            tickFormatter={formatAmountAxis}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={64}
          />
          <YAxis
            yAxisId="count"
            orientation="right"
            tickFormatter={formatCount}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={48}
          />
          <Tooltip
            content={
              <TrendTooltip
                amountName={amountName}
                countName={countName}
                formatAmount={formatAmount}
                formatCount={formatCount}
              />
            }
          />
          <Area
            yAxisId="amount"
            type="monotone"
            dataKey="amount"
            name={amountName}
            stroke={PRIMARY}
            strokeWidth={2}
            fill="url(#trendFill)"
          />
          <Line
            yAxisId="count"
            type="monotone"
            dataKey="count"
            name={countName}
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

interface ColumnProps {
  data: { label: string; value: number }[]
  ariaLabel: string
  valueName: string
  formatValue: (v: number) => string
}

export function ColumnChart({ data, ariaLabel, valueName, formatValue }: ColumnProps) {
  return (
    <div role="img" aria-label={ariaLabel} className="h-64">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis
            dataKey="label"
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={{ stroke: GRID }}
          />
          <YAxis
            tickFormatter={formatValue}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={40}
          />
          <Tooltip
            formatter={(value) => [formatValue(Number(value)), valueName]}
            cursor={{ fill: '#f1f5f9' }}
          />
          <Bar dataKey="value" name={valueName} fill={PRIMARY} radius={[4, 4, 0, 0]} maxBarSize={44} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

interface SparklineProps {
  data: { period: string; value: number }[]
  ariaLabel: string
  formatValue: (v: number) => string
  variant?: 'area' | 'bar'
}

export function Sparkline({ data, ariaLabel, formatValue, variant = 'area' }: SparklineProps) {
  const tooltip = (
    <Tooltip
      formatter={(value) => [formatValue(Number(value)), '']}
      labelFormatter={(label) => formatPeriodLong(String(label))}
      separator=""
    />
  )
  return (
    <div role="img" aria-label={ariaLabel} className="h-20">
      <ResponsiveContainer width="100%" height="100%">
        {variant === 'bar' ? (
          <BarChart data={data} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
            <XAxis dataKey="period" hide />
            {tooltip}
            <Bar dataKey="value" fill={PRIMARY} radius={[2, 2, 0, 0]} />
          </BarChart>
        ) : (
          <ComposedChart data={data} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
            <XAxis dataKey="period" hide />
            {tooltip}
            <Area
              type="monotone"
              dataKey="value"
              stroke={PRIMARY}
              strokeWidth={2}
              fill={PRIMARY}
              fillOpacity={0.12}
            />
          </ComposedChart>
        )}
      </ResponsiveContainer>
    </div>
  )
}

interface ComparisonProps {
  data: { month: string; sales_revenue: number; purchasing_spend: number }[]
  formatAxis: (v: number) => string
  formatValue: (v: number) => string
}

export function ComparisonChart({ data, formatAxis, formatValue }: ComparisonProps) {
  return (
    <div role="img" aria-label="Monthly sales revenue and purchasing spend" className="h-72">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis
            dataKey="month"
            tickFormatter={formatPeriodShort}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={{ stroke: GRID }}
          />
          <YAxis
            tickFormatter={formatAxis}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
            width={64}
          />
          <Tooltip
            formatter={(value, name) => [formatValue(Number(value)), name]}
            labelFormatter={(label) => formatPeriodLong(String(label))}
          />
          <Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
          <Line
            type="monotone"
            dataKey="sales_revenue"
            name="Sales revenue"
            stroke={PRIMARY}
            strokeWidth={2}
            dot={false}
          />
          <Line
            type="monotone"
            dataKey="purchasing_spend"
            name="Purchasing spend"
            stroke={SECONDARY}
            strokeWidth={2}
            strokeDasharray="5 4"
            dot={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}
