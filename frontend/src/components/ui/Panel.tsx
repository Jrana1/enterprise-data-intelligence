import type { ReactNode } from 'react'

interface PanelProps {
  title: string
  subtitle?: string
  actions?: ReactNode
  children: ReactNode
  className?: string
}

export function Panel({ title, subtitle, actions, children, className = '' }: PanelProps) {
  return (
    <section
      aria-label={title}
      className={`flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm ${className}`}
    >
      <header className="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
          {subtitle && <p className="mt-0.5 text-xs text-slate-500">{subtitle}</p>}
        </div>
        {actions}
      </header>
      <div className="flex-1 px-5 py-4">{children}</div>
    </section>
  )
}

export function Skeleton({ className = '' }: { className?: string }) {
  return <div aria-hidden="true" className={`animate-pulse rounded-md bg-slate-200/70 ${className}`} />
}

interface InfoTipProps {
  label: string
  children: ReactNode
  /** 'end' anchors the popover to the right edge, for triggers near the right of the viewport. */
  align?: 'center' | 'end'
}

/** Keyboard- and screen-reader-accessible definition popover. */
export function InfoTip({ label, children, align = 'center' }: InfoTipProps) {
  const position = align === 'end' ? 'right-0' : 'left-1/2 -translate-x-1/2'
  return (
    <span className="group relative inline-flex">
      <button
        type="button"
        aria-label={label}
        className="flex h-4 w-4 items-center justify-center rounded-full border border-slate-300 text-[10px] font-semibold text-slate-500 hover:border-blue-500 hover:text-blue-700 focus-visible:outline-2 focus-visible:outline-blue-600"
      >
        i
      </button>
      <span
        role="tooltip"
        className={`pointer-events-none absolute top-6 z-20 hidden w-64 rounded-lg bg-slate-900 px-3 py-2 text-xs leading-relaxed font-normal tracking-normal text-slate-100 normal-case shadow-lg group-focus-within:block group-hover:block ${position}`}
      >
        {children}
      </span>
    </span>
  )
}

interface DataTableProps {
  caption: string
  columns: string[]
  rows: (string | number)[][]
}

/** Every chart offers its underlying numbers as a table (accessibility and verifiability). */
export function DataTableDisclosure({ caption, columns, rows }: DataTableProps) {
  return (
    <details className="group mt-3 text-xs">
      <summary className="cursor-pointer text-blue-700 select-none hover:underline">View data table</summary>
      <div className="mt-2 max-h-64 overflow-auto rounded-lg border border-slate-200">
        <table className="w-full text-left">
          <caption className="sr-only">{caption}</caption>
          <thead className="sticky top-0 bg-slate-50 text-slate-600">
            <tr>
              {columns.map((column, index) => (
                <th
                  key={column}
                  scope="col"
                  className={`px-3 py-2 font-medium ${index > 0 ? 'text-right' : ''}`}
                >
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-slate-700">
            {rows.map((row) => (
              <tr key={String(row[0])}>
                {row.map((cell, index) => (
                  <td key={index} className={`px-3 py-1.5 ${index > 0 ? 'text-right tabular-nums' : ''}`}>
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

export function EmptyChart({ message = 'No sales in the selected period.' }: { message?: string }) {
  return (
    <div className="flex h-full min-h-40 items-center justify-center rounded-lg border border-dashed border-slate-200 text-sm text-slate-500">
      {message}
    </div>
  )
}
