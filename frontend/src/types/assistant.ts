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

/** Mirrors backend `app.agents.shared.schemas.ChartSpec`. */
export interface ChartSpec {
  type: 'bar' | 'line' | 'pie' | 'scatter'
  x: string
  y: string[]
  title: string
}

export type CellValue = string | number | boolean | null

/** Mirrors backend `app.agents.shared.schemas.SqlData`: database values behind an answer. */
export interface SqlData {
  ref: string
  department: Department
  columns: string[]
  rows: CellValue[][]
  row_count: number
  truncated: boolean
  tables: string[]
  chart: ChartSpec | null
  /** Only sent to users with the `sql:view` permission. */
  sql: string | null
}

export type AnswerStatus =
  'answered' | 'partial' | 'insufficient_evidence' | 'clarification' | 'refused' | 'error'

/** Mirrors backend `app.orchestration.state.FinalAnswer`. */
export interface FinalAnswer {
  status: AnswerStatus
  answer: string
  citations: Citation[]
  /** Result tables of database answers (absent in answers without database queries). */
  data?: SqlData[]
  departments: Department[]
  notes: string[]
  router_source: string | null
  /** Groundedness check: true/false when checked, null/absent when not checked. */
  grounded?: boolean | null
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
  | {
      type: 'authorized'
      departments: Department[]
      denied: Department[]
      sources?: ('documents' | 'database')[]
    }
  | { type: 'department_started'; department: Department; capability?: 'SQL' }
  | { type: 'sql_context'; department: Department; examples: number; tables: number }
  | {
      type: 'sql_attempt'
      department: Department
      attempt: number
      status: 'ok' | 'rejected' | 'error'
      rows?: number
      code?: string
    }
  | { type: 'retrieval'; department: Department; attempt: number; results: number }
  | { type: 'query_rewritten'; department: Department }
  | { type: 'query_expanded'; department: Department; queries: number; since_year: number | null }
  | { type: 'department_finished'; department: Department; status: string; capability?: 'SQL' }
  | {
      type: 'guardrail'
      stage: 'input' | 'clarification' | 'documents' | 'output'
      action: 'blocked' | 'redacted' | 'removed' | 'checked' | 'masked'
      types?: string[]
      department?: Department
      count?: number
      grounded?: boolean
    }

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

/** GET /api/v1/assistant/usage: today's (UTC) usage and the configured limits (null = none). */
export interface AssistantUsage {
  date: string
  tokens: number
  cost_usd: number
  daily_tokens: number | null
  daily_cost_usd: number | null
  question_tokens: number | null
  /** False when some model has no configured price, so cost_usd is incomplete. */
  cost_complete: boolean
}
