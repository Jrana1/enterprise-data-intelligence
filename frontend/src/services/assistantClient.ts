import type { AssistantEvent, ClarificationResponse } from '../types/assistant'
import type { Department } from '../types/api'
import { toApiError } from './apiClient'

const KNOWN_EVENTS = new Set(['progress', 'token', 'clarification', 'answer', 'error'])

/** Incremental parser for `text/event-stream` bodies (event/data lines, blank-line separated). */
export class SseParser {
  private buffer = ''

  push(chunk: string): AssistantEvent[] {
    this.buffer += chunk.replace(/\r\n/g, '\n')
    const events: AssistantEvent[] = []
    let boundary = this.buffer.indexOf('\n\n')
    while (boundary !== -1) {
      const block = this.buffer.slice(0, boundary)
      this.buffer = this.buffer.slice(boundary + 2)
      const parsed = parseBlock(block)
      if (parsed) events.push(parsed)
      boundary = this.buffer.indexOf('\n\n')
    }
    return events
  }
}

function parseBlock(block: string): AssistantEvent | null {
  let name = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) name = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  if (!KNOWN_EVENTS.has(name) || data.length === 0) return null
  try {
    return { event: name, data: JSON.parse(data.join('\n')) } as AssistantEvent
  } catch {
    return null
  }
}

interface StreamOptions {
  baseUrl: string
  accessToken: string | null
  signal?: AbortSignal
  onEvent: (event: AssistantEvent) => void
}

async function postStream(path: string, body: unknown, options: StreamOptions): Promise<void> {
  const headers: Record<string, string> = {
    Accept: 'text/event-stream',
    'Content-Type': 'application/json',
  }
  if (options.accessToken) headers.Authorization = `Bearer ${options.accessToken}`
  const response = await fetch(`${options.baseUrl}${path}`, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
    signal: options.signal,
  })
  if (!response.ok) throw await toApiError(response)
  if (!response.body) throw new Error('The response has no body')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const parser = new SseParser()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    for (const event of parser.push(decoder.decode(value, { stream: true }))) options.onEvent(event)
  }
  for (const event of parser.push(`${decoder.decode()}\n\n`)) options.onEvent(event)
}

const conversationPath = (conversationId: string) =>
  `/api/v1/assistant/conversations/${encodeURIComponent(conversationId)}`

export function askAssistant(
  conversationId: string,
  question: string,
  dashboardDepartment: Department | null,
  options: StreamOptions,
): Promise<void> {
  return postStream(
    `${conversationPath(conversationId)}/messages`,
    { question, dashboard_department: dashboardDepartment },
    options,
  )
}

export function answerClarification(
  conversationId: string,
  response: ClarificationResponse,
  options: StreamOptions,
): Promise<void> {
  return postStream(`${conversationPath(conversationId)}/clarification`, response, options)
}

/** Conversation IDs must match the API pattern [A-Za-z0-9_-]{8,64}. */
export function newConversationId(): string {
  return `conv-${crypto.randomUUID()}`
}
