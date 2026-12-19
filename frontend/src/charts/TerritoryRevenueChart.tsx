import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { formatCurrency, formatCurrencyCompact, formatInteger } from '../lib/format'
import type { TerritorySales } from '../types/dashboards'
import { AXIS, GRID, MUTED, PRIMARY } from './palette'

interface Props {
  data: TerritorySales[]
  selectedId: number | null
  onSelect: (territoryId: number) => void
}

interface TooltipEntry {
  payload?: TerritorySales
}

function TerritoryTooltip({ active, payload }: { active?: boolean; payload?: readonly TooltipEntry[] }) {
  const row = payload?.[0]?.payload
  if (!active || !row) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-900">
        {row.territory} <span className="font-normal text-slate-500">· {row.territory_group}</span>
      </p>
      <p className="mt-1 text-slate-600">Revenue {formatCurrency(row.revenue)}</p>
      <p className="text-slate-600">Orders {formatInteger(row.orders)}</p>
      <p className="mt-1 text-blue-700">Click to filter</p>
    </div>
  )
}

export function TerritoryRevenueChart({ data, selectedId, onSelect }: Props) {
  return (
    <div role="img" aria-label="Revenue by sales territory" className="h-72">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 0, right: 16, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={GRID} horizontal={false} />
          <XAxis
            type="number"
            tickFormatter={formatCurrencyCompact}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            axisLine={false}
          />
          <YAxis
            type="category"
            dataKey="territory"
            width={104}
            tick={{ fill: '#334155', fontSize: 12 }}
            tickLine={false}
            axisLine={false}
          />
          <Tooltip content={<TerritoryTooltip />} cursor={{ fill: '#f1f5f9' }} />
          <Bar
            dataKey="revenue"
            name="Revenue (USD)"
            radius={[0, 4, 4, 0]}
            barSize={18}
            cursor="pointer"
            onClick={(_, index) => {
              const row = data[index]
              if (row) onSelect(row.territory_id)
            }}
          >
            {data.map((row) => (
              <Cell
                key={row.territory_id}
                fill={selectedId === null || selectedId === row.territory_id ? PRIMARY : MUTED}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}
