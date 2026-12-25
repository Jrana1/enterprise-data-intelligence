import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useCurrentUser } from '../../hooks/useCurrentUser'
import { useAssistantChat, type Turn } from '../../hooks/useAssistantChat'
import { useAssistantUsage } from '../../hooks/useAssistantUsage'
import type { Department } from '../../types/api'
import type { AnswerStatus, ClarificationRequest, ProgressEvent } from '../../types/assistant'
import { AnswerMarkdown } from './AnswerMarkdown'
import { DataResult } from './DataResult'
import { DEPARTMENT_LABELS } from './labels'

const MAX_QUESTION_CHARS = 2000

const EXAMPLES: Record<Department, string[]> = {
  SALES: [
    "What were Nike's revenues in fiscal 2026?",
    'How should sales reps qualify a deal with MEDDPPICC?',
    'Which 5 territories had the highest revenue in 2013?',
  ],
  HR: [
    'How long is the probation period for new team members?',
    'What does the relocation policy say?',
    'How many current employees does each department have?',
  ],
  PURCHASING: [
    'What are the bicycle reflector requirements?',
    'How do we engage consultants?',
    'Which 10 vendors received the most spend?',
  ],
}

const STATUS_STYLES: Record<AnswerStatus, { label: string; className: string }> = {
  answered: { label: 'Answered', className: 'bg-emerald-50 text-emerald-800 border-emerald-200' },
  partial: { label: 'Partial answer', className: 'bg-amber-50 text-amber-800 border-amber-200' },
  insufficient_evidence: {
    label: 'Limited evidence',
    className: 'bg-amber-50 text-amber-800 border-amber-200',
  },
  clarification: { label: 'Needs detail', className: 'bg-slate-50 text-slate-700 border-slate-200' },
  refused: { label: 'No access', className: 'bg-rose-50 text-rose-800 border-rose-200' },
  error: { label: 'Error', className: 'bg-rose-50 text-rose-800 border-rose-200' },
}

const TOKENS = new Intl.NumberFormat('en-US')
const USD = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 4 })

/** Today's token (and cost) usage against the daily limits; hidden until the API reports it. */
function UsageLine({ refresh }: { refresh: number }) {
  const usage = useAssistantUsage(refresh).data
  if (!usage || usage.date === undefined) return null
  const tokens = usage.daily_tokens
    ? `${TOKENS.format(usage.tokens)} of ${TOKENS.format(usage.daily_tokens)} tokens`
    : `${TOKENS.format(usage.tokens)} tokens`
  const cost = usage.daily_cost_usd
    ? ` · ${USD.format(usage.cost_usd)} of ${USD.format(usage.daily_cost_usd)}`
    : ''
  return (
    <p className="mt-1 text-xs text-slate-500">
      Usage today: {tokens}
      {cost}
    </p>
  )
}

export function AssistantPage() {
  const me = useCurrentUser()
  const departments = me.data?.departments ?? []
  const { turns, busy, ask, clarify, stop, reset } = useAssistantChat()
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' })
  }, [turns])

  return (
    <section aria-labelledby="page-title" className="mx-auto flex max-w-5xl flex-col gap-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-[0.16em] text-blue-700 uppercase">Intelligence</p>
          <h1 id="page-title" className="mt-1 text-2xl font-semibold tracking-tight text-slate-900">
            AI Assistant
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Answers from department documents and databases you are allowed to read, with sources and result
            tables.
          </p>
          <UsageLine refresh={turns.filter((t) => !t.pending).length} />
        </div>
        {turns.length > 0 && (
          <button
            type="button"
            onClick={reset}
            disabled={busy}
            className="self-start rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 sm:self-auto"
          >
            New conversation
          </button>
        )}
      </header>

      {turns.length === 0 ? (
        <Welcome departments={departments} onPick={(q) => void ask(q)} disabled={busy} />
      ) : (
        <ol aria-label="Conversation" className="space-y-6">
          {turns.map((turn) => (
            <TurnView key={turn.id} turn={turn} onClarify={(r) => void clarify(turn.id, r)} />
          ))}
        </ol>
      )}

      <Composer departments={departments} busy={busy} onSubmit={(q, d) => void ask(q, d)} onStop={stop} />
      {/* Below the sticky composer, so scrolling here never hides the newest content behind it. */}
      <div ref={endRef} />
    </section>
  )
}

function Welcome({
  departments,
  onPick,
  disabled,
}: {
  departments: Department[]
  onPick: (question: string) => void
  disabled: boolean
}) {
  const examples = departments.flatMap((d) => EXAMPLES[d]).slice(0, 4)
  return (
    <div className="rounded-xl border border-dashed border-slate-300 bg-white p-6">
      <p className="text-sm text-slate-700">
        Ask about policies, contracts and regulations, or about figures such as revenue, headcount and
        purchase orders. Questions are routed to the right department automatically; you only see data your
        role allows.
      </p>
      {examples.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-2">
          {examples.map((example) => (
            <button
              key={example}
              type="button"
              disabled={disabled}
              onClick={() => onPick(example)}
              className="rounded-full border border-blue-200 bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 hover:bg-blue-100 disabled:opacity-50"
            >
              {example}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function TurnView({
  turn,
  onClarify,
}: {
  turn: Turn
  onClarify: (r: { departments?: Department[]; question?: string }) => void
}) {
  const streaming = turn.pending && !turn.answer && turn.streamingText.length > 0
  return (
    <li className="space-y-3">
      <div className="flex justify-end">
        <p className="max-w-[80%] rounded-2xl rounded-br-sm bg-slate-900 px-4 py-2.5 text-sm whitespace-pre-wrap text-white">
          {turn.question}
        </p>
      </div>
      <article
        aria-label="Assistant answer"
        aria-busy={turn.pending}
        className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
      >
        <Progress events={turn.progress} pending={turn.pending} writing={streaming} />
        {turn.error && (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-900"
          >
            {turn.error.message}
            {turn.error.requestId && (
              <span className="mt-1 block text-xs text-rose-700">
                Reference: <code>{turn.error.requestId}</code>
              </span>
            )}
          </div>
        )}
        {turn.clarification && <Clarification request={turn.clarification} onSubmit={onClarify} />}
        {!turn.answer && turn.streamingText && (
          <div aria-live="polite" className="mt-3">
            <AnswerMarkdown
              text={turn.streamingText}
              citationPrefix={turn.citationPrefix ?? undefined}
              streaming={turn.pending}
            />
          </div>
        )}
        {turn.stopped && !turn.answer && (
          <p className="mt-3 text-xs text-slate-500">Stopped. The answer above may be incomplete.</p>
        )}
        {turn.answer && (
          <div className="mt-3 space-y-4">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span
                className={`rounded-full border px-2.5 py-0.5 font-medium ${STATUS_STYLES[turn.answer.status].className}`}
              >
                {STATUS_STYLES[turn.answer.status].label}
              </span>
              {turn.answer.grounded === false && (
                <span className="rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 font-medium text-amber-800">
                  Not fully verified
                </span>
              )}
              {turn.answer.departments.map((d) => (
                <span key={d} className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-700">
                  {DEPARTMENT_LABELS[d]}
                </span>
              ))}
            </div>
            <AnswerMarkdown text={turn.answer.answer} citations={turn.answer.citations} />
            {turn.answer.data?.map((data) => (
              <DataResult key={data.ref} data={data} />
            ))}
            {turn.answer.notes.length > 0 && (
              <ul aria-label="Notes" className="space-y-1 rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
                {turn.answer.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            )}
            {(turn.answer.citations.length > 0 || turn.answer.router_source) && (
              <p className="text-[11px] text-slate-400">
                {turn.answer.citations.length > 0 &&
                  `${turn.answer.citations.length} source${turn.answer.citations.length === 1 ? '' : 's'} · select a marker for details`}
                {turn.answer.citations.length > 0 && turn.answer.router_source && ' · '}
                {turn.answer.router_source && `routed by ${turn.answer.router_source}`}
              </p>
            )}
          </div>
        )}
      </article>
    </li>
  )
}

function describe(event: ProgressEvent): string {
  switch (event.type) {
    case 'routing':
      return event.departments.length
        ? `Routing to ${event.departments.map((d) => DEPARTMENT_LABELS[d]).join(' and ')}`
        : 'Working out which department this concerns'
    case 'authorized': {
      const names = event.departments.map((d) => DEPARTMENT_LABELS[d]).join(', ')
      const using = describeSources(event.sources)
      return event.denied.length
        ? `Checked access — using ${names}${using}, no access to ${event.denied.map((d) => DEPARTMENT_LABELS[d]).join(', ')}`
        : `Checked access for ${names}${using}`
    }
    case 'department_started':
      return event.capability === 'SQL'
        ? `Querying the ${DEPARTMENT_LABELS[event.department]} database`
        : `Searching ${DEPARTMENT_LABELS[event.department]} documents`
    case 'sql_context':
      return `${DEPARTMENT_LABELS[event.department]}: found ${event.examples} similar verified queries and ${event.tables} relevant tables`
    case 'sql_attempt':
      if (event.status === 'ok')
        return `${DEPARTMENT_LABELS[event.department]}: query returned ${event.rows ?? 0} row${event.rows === 1 ? '' : 's'}`
      return event.status === 'rejected'
        ? `${DEPARTMENT_LABELS[event.department]}: query rejected by the SQL safety check — correcting`
        : `${DEPARTMENT_LABELS[event.department]}: database error — correcting the query`
    case 'retrieval':
      return `${DEPARTMENT_LABELS[event.department]}: found ${event.results} relevant passages${event.attempt > 1 ? ` (search ${event.attempt})` : ''}`
    case 'query_rewritten':
      return `${DEPARTMENT_LABELS[event.department]}: refining the search`
    case 'query_expanded': {
      const parts = [
        event.queries > 1 ? `searching ${event.queries} phrasings of the question` : 'searching',
        event.since_year ? `documents from ${event.since_year} on` : '',
      ].filter(Boolean)
      return `${DEPARTMENT_LABELS[event.department]}: ${parts.join(', ')}`
    }
    case 'department_finished':
      return event.capability === 'SQL'
        ? `${DEPARTMENT_LABELS[event.department]}: data answer drafted`
        : `${DEPARTMENT_LABELS[event.department]}: answer drafted`
    case 'guardrail':
      if (event.action === 'blocked') return 'Safety check: the question was blocked'
      if (event.action === 'redacted') return 'Safety check: personal data removed from the question'
      if (event.action === 'checked')
        return event.grounded
          ? 'Fact check: the answer is supported by its sources'
          : 'Fact check: some statements could not be verified'
      if (event.action === 'masked') return 'Safety check: personal data masked in the answer'
      return `${event.department ? DEPARTMENT_LABELS[event.department] : 'Documents'}: ${event.count ?? 0} passage${event.count === 1 ? '' : 's'} withheld by the safety check`
  }
}

function describeSources(sources: ('documents' | 'database')[] | undefined): string {
  if (!sources || (sources.length === 1 && sources[0] === 'documents')) return ''
  return sources.length > 1 ? ' (documents and database)' : ' (database)'
}

function Spinner() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4 shrink-0 animate-spin text-blue-600">
      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeOpacity="0.2" strokeWidth="2" />
      <path d="M14 8a6 6 0 0 0-6-6" fill="none" stroke="currentColor" strokeLinecap="round" strokeWidth="2" />
    </svg>
  )
}

function Check() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0 text-emerald-600">
      <path
        d="M3.5 8.5l3 3 6-7"
        fill="none"
        stroke="currentColor"
        strokeLinecap="round"
        strokeLinejoin="round"
        strokeWidth="2"
      />
    </svg>
  )
}

/** Copilot-style activity: the current step with a spinner, completed steps with checks. */
function Progress({
  events,
  pending,
  writing,
}: {
  events: ProgressEvent[]
  pending: boolean
  writing: boolean
}) {
  const [expanded, setExpanded] = useState(false)
  if (!pending && events.length === 0) return null
  const steps = events.map(describe)
  const current = writing ? 'Writing the answer' : (steps.at(-1) ?? 'Thinking')
  const done = pending ? steps.slice(0, writing ? steps.length : -1) : steps
  return (
    <div className="text-xs text-slate-600">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
        className="inline-flex items-center gap-2 rounded-md py-0.5 hover:text-slate-900"
      >
        {pending ? (
          <span role="status" className="inline-flex items-center gap-2 font-medium text-slate-800">
            <Spinner />
            <span className="shimmer">{current}…</span>
          </span>
        ) : (
          <span className="inline-flex items-center gap-2 text-slate-500">
            <Check />
            {`Worked through ${steps.length} step${steps.length === 1 ? '' : 's'}`}
          </span>
        )}
        <svg
          aria-hidden="true"
          viewBox="0 0 16 16"
          className={`h-3 w-3 text-slate-400 transition-transform ${expanded ? 'rotate-90' : ''}`}
        >
          <path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="2" />
        </svg>
      </button>
      {expanded && done.length > 0 && (
        <ol aria-label="Steps" className="mt-2 space-y-1.5 border-l border-slate-200 pl-3">
          {done.map((step, index) => (
            <li key={index} className="flex items-center gap-2">
              <Check />
              {step}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

function Clarification({
  request,
  onSubmit,
}: {
  request: ClarificationRequest
  onSubmit: (r: { departments?: Department[]; question?: string }) => void
}) {
  const [selected, setSelected] = useState<Department[]>(request.suggested)
  const [rephrased, setRephrased] = useState('')
  const toggle = (d: Department) =>
    setSelected((current) => (current.includes(d) ? current.filter((x) => x !== d) : [...current, d]))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (rephrased.trim()) onSubmit({ question: rephrased.trim() })
    else if (selected.length) onSubmit({ departments: selected })
  }
  return (
    <form
      onSubmit={submit}
      aria-label="Clarification"
      className="mt-3 space-y-3 rounded-lg border border-blue-200 bg-blue-50/50 p-4"
    >
      <p className="text-sm text-slate-800">{request.message}</p>
      <fieldset className="flex flex-wrap gap-2">
        <legend className="sr-only">Departments</legend>
        {request.options.map((option) => (
          <label
            key={option.value}
            className={`cursor-pointer rounded-full border px-3 py-1 text-xs font-medium ${selected.includes(option.value) ? 'border-blue-600 bg-blue-600 text-white' : 'border-slate-300 bg-white text-slate-700'}`}
          >
            <input
              type="checkbox"
              className="sr-only"
              checked={selected.includes(option.value)}
              onChange={() => toggle(option.value)}
            />
            {option.label}
          </label>
        ))}
      </fieldset>
      <label className="block text-xs text-slate-600">
        Or rephrase the question
        <input
          value={rephrased}
          maxLength={MAX_QUESTION_CHARS}
          onChange={(e) => setRephrased(e.target.value)}
          className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
        />
      </label>
      <button
        type="submit"
        disabled={!rephrased.trim() && selected.length === 0}
        className="rounded-lg bg-blue-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
      >
        Continue
      </button>
    </form>
  )
}

function Composer({
  departments,
  busy,
  onSubmit,
  onStop,
}: {
  departments: Department[]
  busy: boolean
  onSubmit: (question: string, department: Department | null) => void
  onStop: () => void
}) {
  const [question, setQuestion] = useState('')
  const [context, setContext] = useState<Department | ''>('')
  const trimmed = question.trim()
  const send = () => {
    if (!trimmed || busy) return
    onSubmit(trimmed, context || null)
    setQuestion('')
  }
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      send()
    }
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        send()
      }}
      className="sticky bottom-4 rounded-xl border border-slate-200 bg-white p-3 shadow-md"
    >
      <label htmlFor="assistant-question" className="sr-only">
        Your question
      </label>
      <textarea
        id="assistant-question"
        rows={2}
        value={question}
        maxLength={MAX_QUESTION_CHARS}
        onChange={(e) => setQuestion(e.target.value)}
        onKeyDown={onKeyDown}
        placeholder="Ask about policies, contracts or figures…"
        className="block w-full resize-none border-0 text-sm text-slate-900 focus:ring-0 focus:outline-none"
      />
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <label className="flex items-center gap-2 text-xs text-slate-500">
          Context
          <select
            value={context}
            onChange={(e) => setContext(e.target.value as Department | '')}
            className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700"
          >
            <option value="">Any department</option>
            {departments.map((d) => (
              <option key={d} value={d}>
                {DEPARTMENT_LABELS[d]}
              </option>
            ))}
          </select>
        </label>
        <div className="flex items-center gap-3">
          <span className="text-[11px] text-slate-400 tabular-nums">
            {question.length}/{MAX_QUESTION_CHARS}
          </span>
          {busy ? (
            <button
              type="button"
              onClick={onStop}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm bg-slate-700" />
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={!trimmed}
              className="rounded-lg bg-blue-700 px-4 py-1.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
            >
              Ask
            </button>
          )}
        </div>
      </div>
    </form>
  )
}
