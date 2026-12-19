import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { formatCurrency, formatCurrencyHeadline, formatShare } from '../lib/format'
import type { CategorySales } from '../types/dashboards'
import { PALETTE } from './palette'

interface Props {
  data: CategorySales[]
  selectedId: number | null
  onSelect: (categoryId: number) => void
}

interface TooltipEntry {
  payload?: CategorySales
}

interface CategoryTooltipProps {
  total: number
  active?: boolean
  payload?: readonly TooltipEntry[]
}

function CategoryTooltip({ total, active, payload }: CategoryTooltipProps) {
  const row = payload?.[0]?.payload
  if (!active || !row) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-900">{row.category}</p>
      <p className="mt-1 text-slate-600">
        {formatCurrency(row.revenue)} · {formatShare(total ? row.revenue / total : 0)}
      </p>
    </div>
  )
}

export function CategoryRevenueChart({ data, selectedId, onSelect }: Props) {
  const total = data.reduce((sum, row) => sum + row.revenue, 0)

  return (
    <div className="grid items-center gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div role="img" aria-label="Revenue share by product category" className="relative h-60">
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Tooltip content={<CategoryTooltip total={total} />} />
            <Pie
              data={data}
              dataKey="revenue"
              nameKey="category"
              innerRadius="62%"
              outerRadius="92%"
              paddingAngle={1.5}
              stroke="#ffffff"
              strokeWidth={2}
              cursor="pointer"
              onClick={(_, index) => {
                const row = data[index]
                if (row?.category_id) onSelect(row.category_id)
              }}
            >
              {data.map((row, index) => (
                <Cell
                  key={row.category}
                  fill={PALETTE[index % PALETTE.length]}
                  opacity={selectedId === null || selectedId === row.category_id ? 1 : 0.3}
                />
              ))}
            </Pie>
          </PieChart>
        </ResponsiveContainer>
        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-[11px] tracking-wide text-slate-500 uppercase">Total</span>
          <span className="text-lg font-semibold text-slate-900">{formatCurrencyHeadline(total)}</span>
        </div>
      </div>
      <ul className="space-y-1" aria-label="Filter by category">
        {data.map((row, index) => {
          const active = selectedId === row.category_id
          return (
            <li key={row.category}>
              <button
                type="button"
                disabled={row.category_id === null}
                aria-pressed={active}
                onClick={() => row.category_id && onSelect(row.category_id)}
                className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm transition-colors hover:bg-slate-50 ${
                  active ? 'bg-blue-50 ring-1 ring-blue-200' : ''
                }`}
              >
                <span
                  aria-hidden="true"
                  className="h-2.5 w-2.5 shrink-0 rounded-sm"
                  style={{ background: PALETTE[index % PALETTE.length] }}
                />
                <span className="flex-1 text-slate-700">{row.category}</span>
                <span className="text-xs text-slate-500 tabular-nums">
                  {formatShare(total ? row.revenue / total : 0)}
                </span>
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
