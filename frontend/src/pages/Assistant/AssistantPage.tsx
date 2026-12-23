import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useCurrentUser } from '../../hooks/useCurrentUser'
import { useAssistantChat, type Turn } from '../../hooks/useAssistantChat'
import type { Department } from '../../types/api'
import type { AnswerStatus, Citation, ClarificationRequest, ProgressEvent } from '../../types/assistant'
import { AnswerText } from './AnswerText'

const MAX_QUESTION_CHARS = 2000

const DEPARTMENT_LABELS: Record<Department, string> = {
  SALES: 'Sales',
  HR: 'Human Resources',
  PURCHASING: 'Purchasing',
}

const EXAMPLES: Record<Department, string[]> = {
  SALES: [
    "What were Nike's revenues in fiscal 2026?",
    'How should sales reps qualify a deal with MEDDPPICC?',
  ],
  HR: ['How long is the probation period for new team members?', 'What does the relocation policy say?'],
  PURCHASING: ['What are the bicycle reflector requirements?', 'How do we engage consultants?'],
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

export function AssistantPage() {
  const me = useCurrentUser()
  const departments = me.data?.departments ?? []
  const { turns, busy, ask, clarify, reset } = useAssistantChat()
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
            Answers from department documents you are allowed to read, with sources. Database questions follow
            in a later release.
          </p>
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
      <div ref={endRef} />

      <Composer departments={departments} busy={busy} onSubmit={(q, d) => void ask(q, d)} />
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
        Ask about policies, reports, contracts and regulations. Questions are routed to the right department
        automatically; you only see documents your role allows.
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
  const citationsId = useId()
  const focusCitation = (ref: string) => {
    const element = document.getElementById(`${citationsId}-${ref}`)
    element?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
    element?.focus()
  }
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
        <Progress events={turn.progress} pending={turn.pending} />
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
          <div className="mt-3">
            <AnswerText text={turn.streamingText} />
          </div>
        )}
        {turn.answer && (
          <div className="mt-3 space-y-4">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span
                className={`rounded-full border px-2.5 py-0.5 font-medium ${STATUS_STYLES[turn.answer.status].className}`}
              >
                {STATUS_STYLES[turn.answer.status].label}
              </span>
              {turn.answer.departments.map((d) => (
                <span key={d} className="rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-700">
                  {DEPARTMENT_LABELS[d]}
                </span>
              ))}
            </div>
            <AnswerText text={turn.answer.answer} onCitation={focusCitation} />
            {turn.answer.notes.length > 0 && (
              <ul aria-label="Notes" className="space-y-1 rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
                {turn.answer.notes.map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            )}
            {turn.answer.citations.length > 0 && (
              <Sources citations={turn.answer.citations} idPrefix={citationsId} />
            )}
            {turn.answer.router_source && (
              <p className="text-[11px] text-slate-400">Routed by {turn.answer.router_source}</p>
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
        ? `Routed to ${event.departments.map((d) => DEPARTMENT_LABELS[d]).join(' and ')}`
        : 'Could not tell which department this concerns'
    case 'authorized':
      return event.denied.length
        ? `Searching ${event.departments.map((d) => DEPARTMENT_LABELS[d]).join(', ')}; no access to ${event.denied.map((d) => DEPARTMENT_LABELS[d]).join(', ')}`
        : `Access checked for ${event.departments.map((d) => DEPARTMENT_LABELS[d]).join(', ')}`
    case 'department_started':
      return `${DEPARTMENT_LABELS[event.department]} agent started`
    case 'retrieval':
      return `${DEPARTMENT_LABELS[event.department]}: ${event.results} passages found (search ${event.attempt})`
    case 'query_rewritten':
      return `${DEPARTMENT_LABELS[event.department]}: refining the search`
    case 'department_finished':
      return `${DEPARTMENT_LABELS[event.department]} agent finished`
  }
}

function Progress({ events, pending }: { events: ProgressEvent[]; pending: boolean }) {
  if (!pending && events.length === 0) return null
  const steps = events.map(describe)
  return (
    <details open={pending} className="text-xs text-slate-500">
      <summary className="cursor-pointer select-none">
        {pending ? (
          <span role="status" className="inline-flex items-center gap-2 text-blue-700">
            <span className="h-2 w-2 animate-pulse rounded-full bg-blue-600" />
            {steps.at(-1) ?? 'Thinking…'}
          </span>
        ) : (
          `How this was answered (${steps.length} steps)`
        )}
      </summary>
      <ol className="mt-2 space-y-1 border-l border-slate-200 pl-3">
        {steps.map((step, index) => (
          <li key={index}>{step}</li>
        ))}
      </ol>
    </details>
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

function Sources({ citations, idPrefix }: { citations: Citation[]; idPrefix: string }) {
  return (
    <section aria-label="Sources">
      <h3 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">Sources</h3>
      <ol className="mt-2 space-y-2">
        {citations.map((citation) => (
          <li
            key={citation.ref}
            id={`${idPrefix}-${citation.ref}`}
            tabIndex={-1}
            className="rounded-lg border border-slate-200 p-3 text-xs focus:outline-2 focus:outline-blue-600"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded bg-blue-50 px-1.5 font-semibold text-blue-700">{citation.ref}</span>
              <span className="font-medium text-slate-900">{citation.title}</span>
              <span className="text-slate-500">{DEPARTMENT_LABELS[citation.department]}</span>
              {citation.synthetic && (
                <span className="rounded bg-amber-100 px-1.5 text-amber-800">Synthetic demo document</span>
              )}
            </div>
            {citation.section && <p className="mt-1 text-slate-500">{citation.section}</p>}
            <details className="mt-1">
              <summary className="cursor-pointer text-blue-700 select-none">Show excerpt</summary>
              <p className="mt-1 whitespace-pre-wrap text-slate-700">{citation.snippet}</p>
            </details>
            {citation.source_url && /^https:\/\//.test(citation.source_url) && (
              <a
                href={citation.source_url}
                target="_blank"
                rel="noopener noreferrer"
                className="mt-1 inline-block text-blue-700 hover:underline"
              >
                Original document
              </a>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
}

function Composer({
  departments,
  busy,
  onSubmit,
}: {
  departments: Department[]
  busy: boolean
  onSubmit: (question: string, department: Department | null) => void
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
        placeholder="Ask a question about policies, reports or contracts…"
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
          <button
            type="submit"
            disabled={!trimmed || busy}
            className="rounded-lg bg-blue-700 px-4 py-1.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
          >
            {busy ? 'Answering…' : 'Ask'}
          </button>
        </div>
      </div>
    </form>
  )
}
