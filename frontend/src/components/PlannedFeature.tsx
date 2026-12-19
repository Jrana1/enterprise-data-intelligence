interface Props {
  title: string
  description: string
  phase: number
  planned: string[]
}

/** Placeholder for pages not built yet. Deliberately shows no sample or fabricated data. */
export function PlannedFeature({ title, description, phase, planned }: Props) {
  return (
    <section aria-labelledby="page-title" className="mx-auto max-w-[1440px] space-y-6">
      <header>
        <h1 id="page-title" className="text-2xl font-semibold tracking-tight text-slate-900">
          {title}
        </h1>
        <p className="mt-1 text-sm text-slate-600">{description}</p>
      </header>
      <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <span className="inline-block rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-semibold text-blue-800 ring-1 ring-blue-200">
          Planned for Phase {phase}
        </span>
        <ul className="mt-4 list-disc space-y-1.5 pl-5 text-sm text-slate-700">
          {planned.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
    </section>
  )
}
