interface Props {
  title: string
  description: string
  phase: number
  planned: string[]
}

/** Placeholder for pages not built yet. Deliberately shows no sample or fabricated data. */
export function PlannedFeature({ title, description, phase, planned }: Props) {
  return (
    <section aria-labelledby="page-title" className="space-y-4">
      <header>
        <h1 id="page-title" className="text-2xl font-semibold text-slate-900">
          {title}
        </h1>
        <p className="mt-1 text-slate-600">{description}</p>
      </header>
      <div className="rounded-lg border border-dashed border-slate-300 bg-white p-6">
        <span className="inline-block rounded bg-indigo-100 px-2 py-0.5 text-xs font-medium text-indigo-800">
          Planned for Phase {phase}
        </span>
        <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-slate-700">
          {planned.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
    </section>
  )
}
