import { InfoTip } from '../../components/ui/Panel'
import {
  formatChange,
  formatCurrency,
  formatCurrencyHeadline,
  formatCurrencyPrecise,
  formatInteger,
  relativeChange,
} from '../../lib/format'
import type { Kpi } from '../../types/dashboards'

function formatKpiAmount(kpi: Kpi, value: number): string {
  if (kpi.unit === 'count') return formatInteger(value)
  if (kpi.id === 'average_order_value') return formatCurrencyPrecise(value)
  return value >= 1_000_000 ? formatCurrencyHeadline(value) : formatCurrency(value)
}

interface Props {
  kpi: Kpi
  accent?: boolean
  infoAlign?: 'center' | 'end'
}

export function KpiCard({ kpi, accent = false, infoAlign = 'center' }: Props) {
  const change = relativeChange(kpi.value, kpi.previous_value)
  const positive = change !== null && change >= 0
  const fullValue = kpi.unit === 'USD' ? formatCurrencyPrecise(kpi.value) : formatInteger(kpi.value)

  return (
    <article
      aria-label={kpi.label}
      className={`relative rounded-xl border bg-white p-5 shadow-sm ${accent ? 'border-blue-200' : 'border-slate-200'}`}
    >
      {accent && (
        <span aria-hidden="true" className="absolute inset-x-0 top-0 h-1 rounded-t-xl bg-blue-700" />
      )}
      <div className="flex items-center gap-2">
        <h3 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">{kpi.label}</h3>
        <InfoTip label={`How ${kpi.label} is calculated`} align={infoAlign}>
          {kpi.definition}
        </InfoTip>
      </div>
      <p className="mt-3 text-2xl font-semibold tracking-tight text-slate-900 tabular-nums" title={fullValue}>
        {formatKpiAmount(kpi, kpi.value)}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        {change === null ? (
          <span className="text-slate-400">No prior-period data</span>
        ) : (
          <>
            <span
              className={`inline-flex items-center gap-0.5 rounded-full px-2 py-0.5 font-semibold ${
                positive ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
              }`}
            >
              <span aria-hidden="true">{positive ? '▲' : '▼'}</span>
              {formatChange(change)}
            </span>
            <span className="text-slate-500">vs {formatKpiAmount(kpi, kpi.previous_value ?? 0)} prior</span>
          </>
        )}
      </div>
    </article>
  )
}
