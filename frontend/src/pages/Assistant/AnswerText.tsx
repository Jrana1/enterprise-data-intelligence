import { Fragment, type ReactNode } from 'react'

const CITATION = /\[([SHP]\d{1,3})\]/g
const INLINE = /(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`|\[[SHP]\d{1,3}\])/g

interface Props {
  text: string
  onCitation?: (ref: string) => void
}

/**
 * Minimal Markdown for assistant answers: paragraphs, bullet/numbered lists, headings, **bold**
 * and citation markers. Rendered as React text only - no HTML, links or images from model output
 * (prevents injection and data exfiltration through crafted Markdown).
 */
export function AnswerText({ text, onCitation }: Props) {
  const blocks = text.split(/\n{2,}/).filter((block) => block.trim())
  return (
    <div className="space-y-3 text-sm leading-relaxed text-slate-800">
      {blocks.map((block, index) => (
        <Block key={index} block={block} onCitation={onCitation} />
      ))}
    </div>
  )
}

function Block({ block, onCitation }: { block: string; onCitation?: (ref: string) => void }) {
  const lines = block.split('\n').filter((line) => line.trim())
  const heading = /^(#{1,6})\s+(.*)$/.exec(lines[0] ?? '')
  if (lines.length === 1 && heading) {
    return <h3 className="font-semibold text-slate-900">{inline(heading[2], onCitation)}</h3>
  }
  const bullet = /^\s*(?:[-*•▪]|\d+[.)])\s+/
  if (lines.every((line) => bullet.test(line))) {
    const ordered = /^\s*\d+[.)]/.test(lines[0])
    const items = lines.map((line, index) => (
      <li key={index}>{inline(line.replace(bullet, ''), onCitation)}</li>
    ))
    return ordered ? (
      <ol className="list-decimal space-y-1 pl-5">{items}</ol>
    ) : (
      <ul className="list-disc space-y-1 pl-5">{items}</ul>
    )
  }
  return (
    <p>
      {lines.map((line, index) => (
        <Fragment key={index}>
          {index > 0 && <br />}
          {inline(line.replace(/^#{1,6}\s+/, ''), onCitation)}
        </Fragment>
      ))}
    </p>
  )
}

function inline(text: string, onCitation?: (ref: string) => void): ReactNode[] {
  return text.split(INLINE).map((part, index) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return <strong key={index}>{part.slice(2, -2)}</strong>
    }
    if (part.startsWith('*') && part.endsWith('*') && part.length > 2) {
      return <em key={index}>{part.slice(1, -1)}</em>
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <code key={index} className="rounded bg-slate-100 px-1 text-[0.9em]">
          {part.slice(1, -1)}
        </code>
      )
    }
    const citation = new RegExp(`^${CITATION.source}$`).exec(part)
    if (citation) {
      const ref = citation[1]
      return (
        <button
          key={index}
          type="button"
          onClick={() => onCitation?.(ref)}
          aria-label={`Source ${ref}`}
          className="mx-0.5 rounded bg-blue-50 px-1 align-baseline text-[11px] font-semibold text-blue-700 hover:bg-blue-100"
        >
          {ref}
        </button>
      )
    }
    return <Fragment key={index}>{part}</Fragment>
  })
}
