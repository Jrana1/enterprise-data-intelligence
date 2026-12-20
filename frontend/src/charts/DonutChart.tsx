import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { formatShare } from '../lib/format'
import { PALETTE } from './palette'

export interface DonutDatum {
  /** Null for slices that cannot be used as a filter (e.g. "Uncategorized"). */
  id: number | null
  label: string
  value: number
}

interface Props {
  data: DonutDatum[]
  ariaLabel: string
  legendLabel: string
  formatValue: (value: number) => string
  centerLabel?: string
  selectedId?: number | null
  /** When set, legend entries become filter buttons. */
  onSelect?: (id: number) => void
  colors?: readonly string[]
}

interface TooltipEntry {
  payload?: DonutDatum
}

function DonutTooltip({
  total,
  formatValue,
  active,
  payload,
}: {
  total: number
  formatValue: (value: number) => string
  active?: boolean
  payload?: readonly TooltipEntry[]
}) {
  const row = payload?.[0]?.payload
  if (!active || !row) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-900">{row.label}</p>
      <p className="mt-1 text-slate-600">
        {formatValue(row.value)} · {formatShare(total ? row.value / total : 0)}
      </p>
    </div>
  )
}

export function DonutChart({
  data,
  ariaLabel,
  legendLabel,
  formatValue,
  centerLabel = 'Total',
  selectedId = null,
  onSelect,
  colors = PALETTE,
}: Props) {
  const total = data.reduce((sum, row) => sum + row.value, 0)
  const color = (index: number) => colors[index % colors.length]

  return (
    <div className="grid items-center gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div role="img" aria-label={ariaLabel} className="relative h-56">
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Tooltip content={<DonutTooltip total={total} formatValue={formatValue} />} />
            <Pie
              data={data}
              dataKey="value"
              nameKey="label"
              innerRadius="62%"
              outerRadius="92%"
              paddingAngle={1.5}
              stroke="#ffffff"
              strokeWidth={2}
              cursor={onSelect ? 'pointer' : undefined}
              onClick={(_, index) => {
                const id = data[index]?.id
                if (onSelect && id) onSelect(id)
              }}
            >
              {data.map((row, index) => (
                <Cell
                  key={row.label}
                  fill={color(index)}
                  opacity={selectedId === null || selectedId === row.id ? 1 : 0.3}
                />
              ))}
            </Pie>
          </PieChart>
        </ResponsiveContainer>
        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-[11px] tracking-wide text-slate-500 uppercase">{centerLabel}</span>
          <span className="text-lg font-semibold text-slate-900">{formatValue(total)}</span>
        </div>
      </div>
      <ul className="space-y-1" aria-label={legendLabel}>
        {data.map((row, index) => {
          const swatch = (
            <span
              aria-hidden="true"
              className="h-2.5 w-2.5 shrink-0 rounded-sm"
              style={{ background: color(index) }}
            />
          )
          const content = (
            <>
              {swatch}
              <span className="flex-1 text-slate-700">{row.label}</span>
              <span className="text-xs text-slate-500 tabular-nums">
                {formatShare(total ? row.value / total : 0)}
              </span>
            </>
          )
          const base = 'flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm'
          return (
            <li key={row.label}>
              {onSelect && row.id !== null ? (
                <button
                  type="button"
                  aria-pressed={selectedId === row.id}
                  onClick={() => row.id !== null && onSelect(row.id)}
                  className={`${base} transition-colors hover:bg-slate-50 ${
                    selectedId === row.id ? 'bg-blue-50 ring-1 ring-blue-200' : ''
                  }`}
                >
                  {content}
                </button>
              ) : (
                <div className={base}>{content}</div>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
