import type { ReactNode } from 'react'
import { formatTimestamp } from '../../lib/format'
import { ApiError } from '../../services/apiClient'
import { InfoTip, Skeleton } from '../ui/Panel'

interface HeaderProps {
  eyebrow: string
  title: string
  subtitle: ReactNode
  dataSource?: string
  generatedAt?: string
  refreshing?: boolean
}

export function DashboardHeader({
  eyebrow,
  title,
  subtitle,
  dataSource,
  generatedAt,
  refreshing,
}: HeaderProps) {
  return (
    <header className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
      <div>
        <p className="text-xs font-semibold tracking-[0.16em] text-blue-700 uppercase">{eyebrow}</p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
        <p className="mt-1 text-sm text-slate-600">{subtitle}</p>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500">
        {refreshing && (
          <span role="status" className="inline-flex items-center gap-1.5 text-blue-700">
            <span className="h-2 w-2 animate-pulse rounded-full bg-blue-600" /> Updating…
          </span>
        )}
        {generatedAt && <span>Updated {formatTimestamp(generatedAt)}</span>}
        <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-1 font-medium text-amber-800">
          Sample data
          <InfoTip label="About the data source" align="end">
            {dataSource ?? 'AdventureWorks sample database'}. Figures are computed by the API from the
            database.
          </InfoTip>
        </span>
      </div>
    </header>
  )
}

interface ErrorStateProps {
  error: unknown
  subject: string
  onRetry: () => void
  onReset?: () => void
}

export function ErrorState({ error, subject, onRetry, onReset }: ErrorStateProps) {
  // Acronyms such as HR keep their casing inside sentences.
  const noun = subject === subject.toUpperCase() ? subject : subject.toLowerCase()
  const apiError = error instanceof ApiError ? error : null
  const forbidden = apiError?.status === 403
  const unavailable = apiError?.status === 503
  const invalid = apiError?.status === 422 && onReset !== undefined
  const title = forbidden
    ? 'Access restricted'
    : unavailable
      ? `${subject} data source is unavailable`
      : invalid
        ? 'The selected filters are not valid'
        : `The ${noun} dashboard could not be loaded`
  const message = forbidden
    ? `Your account does not have permission to view ${noun} data.`
    : unavailable
      ? 'The database is not configured or not reachable. Please try again later.'
      : invalid
        ? 'Some filter values are not valid for this dashboard. Adjust or reset the filters to continue.'
        : 'An unexpected error occurred.'
  const buttonClass =
    'mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800'
  return (
    <section
      role="alert"
      className={`rounded-xl border p-6 ${forbidden ? 'border-amber-300 bg-amber-50' : 'border-rose-200 bg-rose-50'}`}
    >
      <h2 className="text-base font-semibold text-slate-900">{title}</h2>
      <p className="mt-1 text-sm text-slate-700">{message}</p>
      {apiError?.requestId && (
        <p className="mt-2 text-xs text-slate-500">
          Reference: <code className="rounded bg-white/70 px-1">{apiError.requestId}</code>
        </p>
      )}
      {invalid ? (
        <button type="button" onClick={onReset} className={buttonClass}>
          Reset filters
        </button>
      ) : (
        !forbidden && (
          <button type="button" onClick={onRetry} className={buttonClass}>
            Try again
          </button>
        )
      )}
    </section>
  )
}

export function LoadingState({ label, kpis = 5 }: { label: string; kpis?: number }) {
  return (
    <div role="status" aria-label={label} className="space-y-6">
      <div className={`grid gap-4 sm:grid-cols-2 ${kpis === 3 ? 'xl:grid-cols-3' : 'xl:grid-cols-5'}`}>
        {Array.from({ length: kpis }, (_, i) => (
          <Skeleton key={i} className="h-32" />
        ))}
      </div>
      <div className="grid gap-6 xl:grid-cols-3">
        <Skeleton className="h-80 xl:col-span-2" />
        <Skeleton className="h-80" />
      </div>
    </div>
  )
}

export function KpiGrid({ children, count }: { children: ReactNode; count: number }) {
  const columns = count >= 5 ? 'xl:grid-cols-5' : count === 4 ? 'xl:grid-cols-4' : 'xl:grid-cols-3'
  return <div className={`grid gap-4 sm:grid-cols-2 ${columns}`}>{children}</div>
}
