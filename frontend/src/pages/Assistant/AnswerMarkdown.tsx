import { useEffect, useId, useRef, useState } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { Citation } from '../../types/assistant'
import { CITE_HREF, linkCitations } from './citations'

const DEPARTMENT_LABELS = { SALES: 'Sales', HR: 'Human Resources', PURCHASING: 'Purchasing' } as const

interface Props {
  text: string
  citations?: Citation[]
  /** While streaming, department answers cite documents as [n]; this maps them to [H1] etc. */
  citationPrefix?: string
  streaming?: boolean
}

/**
 * Markdown for assistant answers (GFM: lists, tables, emphasis, code). Model output is untrusted:
 * raw HTML is not rendered, images are dropped and links are shown as plain text; only citation
 * markers become interactive (source details come from the API, not from the model).
 */
export function AnswerMarkdown({ text, citations = [], citationPrefix, streaming = false }: Props) {
  const byRef = new Map(citations.map((c) => [c.ref, c]))
  const components: Components = {
    a: ({ href, children }) => {
      if (href?.startsWith(CITE_HREF)) {
        const ref = href.slice(CITE_HREF.length)
        return <CitationChip refId={ref} citation={byRef.get(ref)} />
      }
      return <span>{children}</span>
    },
    table: ({ children }) => (
      <div className="my-2 overflow-x-auto rounded-lg border border-slate-200">
        <table className="w-full text-left text-xs">{children}</table>
      </div>
    ),
    thead: ({ children }) => <thead className="bg-slate-50 text-slate-600">{children}</thead>,
    th: ({ children }) => <th className="px-3 py-2 font-medium">{children}</th>,
    td: ({ children }) => <td className="border-t border-slate-100 px-3 py-1.5 tabular-nums">{children}</td>,
    code: ({ children }) => <code className="rounded bg-slate-100 px-1 text-[0.9em]">{children}</code>,
    h1: ({ children }) => <h3 className="mt-3 font-semibold text-slate-900">{children}</h3>,
    h2: ({ children }) => <h3 className="mt-3 font-semibold text-slate-900">{children}</h3>,
    h3: ({ children }) => <h3 className="mt-3 font-semibold text-slate-900">{children}</h3>,
    h4: ({ children }) => <h4 className="mt-2 font-semibold text-slate-900">{children}</h4>,
    ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
    ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
    hr: () => <hr className="my-3 border-slate-200" />,
  }
  return (
    <div
      className={`answer-markdown space-y-3 text-sm leading-relaxed text-slate-800 ${streaming ? 'streaming' : ''}`}
    >
      <Markdown remarkPlugins={[remarkGfm]} components={components} disallowedElements={['img']} skipHtml>
        {linkCitations(text, citationPrefix)}
      </Markdown>
      {streaming && (
        <span
          aria-hidden="true"
          className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-blue-600 align-middle"
        />
      )}
    </div>
  )
}

function CitationChip({ refId, citation }: { refId: string; citation?: Citation }) {
  const [open, setOpen] = useState(false)
  const popoverId = useId()
  const wrapper = useRef<HTMLSpanElement>(null)

  useEffect(() => {
    if (!open) return
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (
        event instanceof KeyboardEvent
          ? event.key === 'Escape'
          : !wrapper.current?.contains(event.target as Node)
      ) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', close)
    }
  }, [open])

  const chipClass =
    'mx-0.5 inline-flex items-center rounded-md bg-blue-50 px-1.5 align-baseline text-[11px] font-semibold text-blue-700'
  if (!citation) return <span className={chipClass}>{refId}</span>
  return (
    <span ref={wrapper} className="relative inline-block">
      <button
        type="button"
        aria-label={`Source ${refId}: ${citation.title}`}
        aria-expanded={open}
        aria-controls={popoverId}
        onClick={() => setOpen((value) => !value)}
        className={`${chipClass} hover:bg-blue-100 focus-visible:outline-2 focus-visible:outline-blue-600`}
      >
        {refId}
      </button>
      {open && (
        <span
          id={popoverId}
          role="dialog"
          aria-label={`Source ${refId}`}
          className="absolute top-6 left-0 z-30 block w-80 rounded-lg border border-slate-200 bg-white p-3 text-left text-xs font-normal text-slate-700 shadow-lg"
        >
          <span className="block font-semibold text-slate-900">{citation.title}</span>
          <span className="mt-0.5 block text-slate-500">
            {DEPARTMENT_LABELS[citation.department]}
            {citation.section ? ` · ${citation.section}` : ''}
          </span>
          {citation.synthetic && (
            <span className="mt-1 inline-block rounded bg-amber-100 px-1.5 text-amber-800">
              Synthetic demo document
            </span>
          )}
          {citation.snippet && (
            <span className="mt-2 line-clamp-6 block whitespace-pre-wrap text-slate-600">
              {citation.snippet}
            </span>
          )}
          {citation.source_url && /^https:\/\//.test(citation.source_url) && (
            <a
              href={citation.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-2 inline-block font-medium text-blue-700 hover:underline"
            >
              Open original document
            </a>
          )}
        </span>
      )}
    </span>
  )
}
