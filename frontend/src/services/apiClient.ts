import type { ApiErrorBody } from '../types/api'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null

  constructor(status: number, code: string, message: string, requestId: string | null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}

function isApiErrorBody(value: unknown): value is ApiErrorBody {
  return (
    typeof value === 'object' &&
    value !== null &&
    'error' in value &&
    typeof (value as ApiErrorBody).error?.code === 'string'
  )
}

export type QueryParams = Record<string, string | number | null | undefined>

export function buildUrl(baseUrl: string, path: string, params?: QueryParams): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== null && value !== undefined && value !== '') search.set(key, String(value))
  }
  const query = search.toString()
  return `${baseUrl}${path}${query ? `?${query}` : ''}`
}

/** Maps a non-OK response to ApiError, using the backend error envelope when present. */
export async function toApiError(response: Response): Promise<ApiError> {
  const body: unknown = await response.json().catch(() => null)
  if (isApiErrorBody(body)) {
    return new ApiError(response.status, body.error.code, body.error.message, body.error.request_id)
  }
  return new ApiError(response.status, `http_${response.status}`, response.statusText, null)
}

/** GET JSON from the API. `accessToken` is null only in local development sign-in mode. */
export async function apiGet<T>(
  baseUrl: string,
  path: string,
  accessToken: string | null,
  signal?: AbortSignal,
  params?: QueryParams,
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`
  const response = await fetch(buildUrl(baseUrl, path, params), { headers, signal })
  if (!response.ok) throw await toApiError(response)
  return (await response.json()) as T
}
