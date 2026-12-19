import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { AXIS, GRID, MUTED, PRIMARY } from './palette'

export interface BarDatum {
  id: number | string
  label: string
  value: number
  /** Extra tooltip lines, already formatted. */
  details?: string[]
}

interface Props {
  data: BarDatum[]
  ariaLabel: string
  formatAxis: (value: number) => string
  formatValue: (value: number) => string
  selectedId?: number | string | null
  onSelect?: (id: number | string) => void
  labelWidth?: number
}

interface TooltipEntry {
  payload?: BarDatum
}

function BarTooltip({
  active,
  payload,
  formatValue,
  clickable,
}: {
  active?: boolean
  payload?: readonly TooltipEntry[]
  formatValue: (value: number) => string
  clickable: boolean
}) {
  const row = payload?.[0]?.payload
  if (!active || !row) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-900">{row.label}</p>
      <p className="mt-1 text-slate-600">{formatValue(row.value)}</p>
      {row.details?.map((line) => (
        <p key={line} className="text-slate-600">
          {line}
        </p>
      ))}
      {clickable && <p className="mt-1 text-blue-700">Click to filter</p>}
    </div>
  )
}

const truncate = (label: string) => (label.length > 24 ? `${label.slice(0, 23)}…` : label)

export function HorizontalBarChart({
  data,
  ariaLabel,
  formatAxis,
  formatValue,
  selectedId = null,
  onSelect,
  labelWidth = 120,
}: Props) {
  const height = Math.max(160, data.length * 30 + 40)
  return (
    <div role="img" aria-label={ariaLabel} style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 0, right: 16, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={GRID} horizontal={false} />
          <XAxis
            type="number"
            tickFormatter={formatAxis}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
          />
          <YAxis
            type="category"
            dataKey="label"
            width={labelWidth}
            tickFormatter={truncate}
            tick={{ fill: '#334155', fontSize: 12 }}
            tickLine={false}
            axisLine={false}
          />
          <Tooltip
            content={<BarTooltip formatValue={formatValue} clickable={Boolean(onSelect)} />}
            cursor={{ fill: '#f1f5f9' }}
          />
          <Bar
            dataKey="value"
            radius={[0, 4, 4, 0]}
            barSize={18}
            cursor={onSelect ? 'pointer' : undefined}
            onClick={(_, index) => {
              const row = data[index]
              if (row && onSelect) onSelect(row.id)
            }}
          >
            {data.map((row) => (
              <Cell key={row.id} fill={selectedId === null || selectedId === row.id ? PRIMARY : MUTED} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
