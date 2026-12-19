import { PRIMARY, SECONDARY } from '../../charts/palette'
import { formatCurrency, formatInteger, formatShare } from '../../lib/format'
import type { ChannelSales } from '../../types/dashboards'

const COLORS: Record<ChannelSales['channel'], string> = { Reseller: PRIMARY, Online: SECONDARY }
const DESCRIPTIONS: Record<ChannelSales['channel'], string> = {
  Reseller: 'Orders placed by sales people for reseller stores',
  Online: 'Orders placed by individual customers online',
}

export function ChannelMix({ data }: { data: ChannelSales[] }) {
  const total = data.reduce((sum, row) => sum + row.revenue, 0)
  const rows = [...data].sort((a, b) => b.revenue - a.revenue)

  return (
    <div className="space-y-5">
      <div
        role="img"
        aria-label={`Revenue split: ${rows.map((r) => `${r.channel} ${formatShare(total ? r.revenue / total : 0)}`).join(', ')}`}
        className="flex h-3 overflow-hidden rounded-full bg-slate-100"
      >
        {rows.map((row) => (
          <div
            key={row.channel}
            style={{ width: `${total ? (row.revenue / total) * 100 : 0}%`, background: COLORS[row.channel] }}
          />
        ))}
      </div>
      <dl className="space-y-4">
        {rows.map((row) => (
          <div key={row.channel} className="flex items-start gap-3">
            <span
              aria-hidden="true"
              className="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-sm"
              style={{ background: COLORS[row.channel] }}
            />
            <div className="flex-1">
              <dt className="flex items-baseline justify-between text-sm font-medium text-slate-800">
                {row.channel}
                <span className="text-xs font-semibold text-slate-500 tabular-nums">
                  {formatShare(total ? row.revenue / total : 0)}
                </span>
              </dt>
              <dd className="mt-0.5 text-lg font-semibold text-slate-900 tabular-nums">
                {formatCurrency(row.revenue)}
              </dd>
              <dd className="text-xs text-slate-500">
                {formatInteger(row.orders)} orders · {DESCRIPTIONS[row.channel]}
              </dd>
            </div>
          </div>
        ))}
      </dl>
    </div>
  )
}
