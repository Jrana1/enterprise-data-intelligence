export const CITE_HREF = '#cite-'

/**
 * Turns citation markers into in-document links that the Markdown renderer replaces with chips.
 * While a single-department answer streams, its [n] markers are mapped to [H1] etc. first.
 */
export function linkCitations(text: string, citationPrefix?: string): string {
  const prefixed = citationPrefix ? text.replace(/\[(\d{1,3})\](?!\()/g, `[${citationPrefix}$1]`) : text
  return prefixed.replace(/\[([SHP]\d{1,3})\](?!\()/g, `[$1](${CITE_HREF}$1)`)
}
