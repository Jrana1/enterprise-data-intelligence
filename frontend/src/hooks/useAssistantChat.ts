import { useCallback, useEffect, useRef, useState } from 'react'
import { useSession } from '../auth/session'
import { appConfig } from '../config'
import { ApiError } from '../services/apiClient'
import { answerClarification, askAssistant, newConversationId } from '../services/assistantClient'
import type {
  AssistantEvent,
  ClarificationRequest,
  ClarificationResponse,
  FinalAnswer,
  ProgressEvent,
} from '../types/assistant'
import type { Department } from '../types/api'

export interface TurnError {
  message: string
  status: number | null
  requestId: string | null
}

export interface Turn {
  id: string
  question: string
  progress: ProgressEvent[]
  /** Answer text streamed before the final answer arrives. */
  streamingText: string
  /** Department citation prefix for a streamed single-department answer ([1] -> [H1]). */
  citationPrefix: string | null
  stopped: boolean
  answer: FinalAnswer | null
  clarification: ClarificationRequest | null
  error: TurnError | null
  pending: boolean
}

function errorFrom(error: unknown): TurnError {
  if (error instanceof ApiError) {
    const messages: Record<number, string> = {
      401: 'Your session has expired. Please sign in again.',
      403: 'Your account cannot use the assistant.',
      409: 'This conversation is no longer waiting for a clarification.',
      422: 'The question could not be accepted. Please shorten or rephrase it.',
      429: 'Too many questions in a short time. Please wait a moment and try again.',
      503: 'The assistant is not available right now.',
    }
    return {
      message: messages[error.status] ?? 'The assistant could not answer this question.',
      status: error.status,
      requestId: error.requestId,
    }
  }
  return { message: 'The assistant could not be reached.', status: null, requestId: null }
}

export function useAssistantChat() {
  const { accessToken } = useSession()
  const [conversationId, setConversationId] = useState(newConversationId)
  const [turns, setTurns] = useState<Turn[]>([])
  const controller = useRef<AbortController | null>(null)

  useEffect(() => () => controller.current?.abort(), [])

  const updateTurn = useCallback((id: string, patch: (turn: Turn) => Partial<Turn>) => {
    setTurns((current) => current.map((turn) => (turn.id === id ? { ...turn, ...patch(turn) } : turn)))
  }, [])

  const run = useCallback(
    async (turnId: string, start: (options: Parameters<typeof askAssistant>[3]) => Promise<void>) => {
      controller.current?.abort()
      const abort = new AbortController()
      controller.current = abort
      const onEvent = (event: AssistantEvent) => {
        switch (event.event) {
          case 'progress':
            updateTurn(turnId, (t) => ({ progress: [...t.progress, event.data] }))
            break
          case 'token':
            updateTurn(turnId, (t) => ({
              streamingText: t.streamingText + event.data.text,
              citationPrefix: event.data.citation_prefix ?? null,
            }))
            break
          case 'clarification':
            updateTurn(turnId, () => ({ clarification: event.data }))
            break
          case 'answer':
            updateTurn(turnId, () => ({ answer: event.data, clarification: null }))
            break
          case 'error':
            updateTurn(turnId, () => ({
              error: { message: event.data.message, status: null, requestId: event.data.request_id },
            }))
            break
        }
      }
      try {
        await start({ baseUrl: appConfig.apiBaseUrl, accessToken, signal: abort.signal, onEvent })
      } catch (error) {
        if (abort.signal.aborted) return
        updateTurn(turnId, () => ({ error: errorFrom(error) }))
      } finally {
        if (!abort.signal.aborted) updateTurn(turnId, () => ({ pending: false }))
      }
    },
    [accessToken, updateTurn],
  )

  const ask = useCallback(
    (question: string, dashboardDepartment: Department | null = null) => {
      const id = crypto.randomUUID()
      setTurns((current) => [
        ...current,
        {
          id,
          question,
          progress: [],
          streamingText: '',
          citationPrefix: null,
          stopped: false,
          answer: null,
          clarification: null,
          error: null,
          pending: true,
        },
      ])
      return run(id, (options) => askAssistant(conversationId, question, dashboardDepartment, options))
    },
    [conversationId, run],
  )

  const clarify = useCallback(
    (turnId: string, response: ClarificationResponse) => {
      updateTurn(turnId, () => ({
        clarification: null,
        pending: true,
        streamingText: '',
        citationPrefix: null,
      }))
      return run(turnId, (options) => answerClarification(conversationId, response, options))
    },
    [conversationId, run, updateTurn],
  )

  /** Stops the running answer; the partial streamed text stays visible. */
  const stop = useCallback(() => {
    controller.current?.abort()
    setTurns((current) =>
      current.map((turn) => (turn.pending ? { ...turn, pending: false, stopped: true } : turn)),
    )
  }, [])

  const reset = useCallback(() => {
    controller.current?.abort()
    setTurns([])
    setConversationId(newConversationId())
  }, [])

  const busy = turns.some((turn) => turn.pending)
  return { conversationId, turns, busy, ask, clarify, stop, reset }
}
