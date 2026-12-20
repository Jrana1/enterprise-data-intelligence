import {
  formatByUnit,
  formatChange,
  formatCurrencyPrecise,
  formatInteger,
  formatPointChange,
  relativeChange,
} from '../../lib/format'
import type { Kpi } from '../../types/dashboards'
import { InfoTip } from '../ui/Panel'

interface Props {
  kpi: Kpi
  accent?: boolean
  infoAlign?: 'center' | 'end'
  compact?: boolean
}

function fullValue(kpi: Kpi): string {
  if (kpi.unit === 'USD') return formatCurrencyPrecise(kpi.value)
  if (kpi.unit === 'count') return formatInteger(kpi.value)
  return formatByUnit(kpi.unit, kpi.value)
}

export function KpiCard({ kpi, accent = false, infoAlign = 'center', compact = false }: Props) {
  // Rates compare in percentage points (also from a 0% baseline); other KPIs relatively.
  const isRate = kpi.unit === 'percent'
  const change =
    kpi.previous_value === null
      ? null
      : isRate
        ? kpi.value - kpi.previous_value
        : relativeChange(kpi.value, kpi.previous_value)
  const changeLabel = change === null ? '' : isRate ? formatPointChange(change) : formatChange(change)
  const increased = change !== null && change >= 0
  const assessment =
    change === null || kpi.higher_is_better === null || change === 0
      ? 'neutral'
      : (kpi.higher_is_better ? change > 0 : change < 0)
        ? 'favourable'
        : 'unfavourable'
  const badgeClass = {
    favourable: 'bg-emerald-50 text-emerald-700',
    unfavourable: 'bg-rose-50 text-rose-700',
    neutral: 'bg-slate-100 text-slate-700',
  }[assessment]

  return (
    <article
      aria-label={kpi.label}
      className={`relative rounded-xl border bg-white shadow-sm ${compact ? 'p-4' : 'p-5'} ${
        accent ? 'border-blue-200' : 'border-slate-200'
      }`}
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
      <p
        className={`mt-3 font-semibold tracking-tight text-slate-900 tabular-nums ${compact ? 'text-xl' : 'text-2xl'}`}
        title={fullValue(kpi)}
      >
        {formatByUnit(kpi.unit, kpi.value)}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        {change === null ? (
          <span className="text-slate-400">No prior-period comparison</span>
        ) : (
          <>
            <span
              className={`inline-flex items-center gap-0.5 rounded-full px-2 py-0.5 font-semibold ${badgeClass}`}
            >
              <span aria-hidden="true">{increased ? '▲' : '▼'}</span>
              {changeLabel}
              {assessment !== 'neutral' && <span className="sr-only">{` (${assessment})`}</span>}
            </span>
            <span className="text-slate-500">vs {formatByUnit(kpi.unit, kpi.previous_value ?? 0)} prior</span>
          </>
        )}
      </div>
    </article>
  )
}
