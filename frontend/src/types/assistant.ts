import type { Department } from './api'

/** Mirrors backend `app.agents.shared.schemas.Citation`. */
export interface Citation {
  ref: string
  chunk_id: string
  document_id: string
  title: string
  section: string
  department: Department
  source_url: string | null
  synthetic: boolean
  snippet: string
}

export type AnswerStatus =
  'answered' | 'partial' | 'insufficient_evidence' | 'clarification' | 'refused' | 'error'

/** Mirrors backend `app.orchestration.state.FinalAnswer`. */
export interface FinalAnswer {
  status: AnswerStatus
  answer: string
  citations: Citation[]
  departments: Department[]
  notes: string[]
  router_source: string | null
}

export interface ClarificationRequest {
  type: 'clarification'
  message: string
  options: { value: Department; label: string }[]
  suggested: Department[]
}

export type ProgressEvent =
  | {
      type: 'routing'
      departments: Department[]
      capability: string
      router_source: string
      department_confidence: number
      capability_confidence: number
    }
  | { type: 'authorized'; departments: Department[]; denied: Department[] }
  | { type: 'department_started'; department: Department }
  | { type: 'retrieval'; department: Department; attempt: number; results: number }
  | { type: 'query_rewritten'; department: Department }
  | { type: 'department_finished'; department: Department; status: string }

export interface StreamErrorEvent {
  code: string
  message: string
  request_id: string | null
}

/** Server-Sent Events emitted by POST /api/v1/assistant/conversations/{id}/... */
export type AssistantEvent =
  | { event: 'progress'; data: ProgressEvent }
  | { event: 'token'; data: { text: string; citation_prefix?: string } }
  | { event: 'clarification'; data: ClarificationRequest }
  | { event: 'answer'; data: FinalAnswer }
  | { event: 'error'; data: StreamErrorEvent }

export interface ClarificationResponse {
  departments?: Department[]
  question?: string
}
