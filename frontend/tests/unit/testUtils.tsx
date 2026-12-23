import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter, useLocation } from 'react-router'
import { vi } from 'vitest'
import { SessionContext } from '../../src/auth/session'

export function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

/** A streamed `text/event-stream` response; each chunk is delivered separately. */
export function sseResponse(chunks: string[], status = 200) {
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
  return new Response(stream, { status, headers: { 'Content-Type': 'text/event-stream' } })
}

/** Stubs fetch: the first route whose fragment occurs in the URL answers; unknown URLs return 404. */
export function mockApi(routes: Record<string, () => Response>) {
  const fetchMock = vi.fn((input: string, _init?: RequestInit) => {
    const match = Object.entries(routes).find(([fragment]) => input.includes(fragment))
    return Promise.resolve(match ? match[1]() : jsonResponse({ error: { code: 'http_404' } }, 404))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function LocationProbe() {
  const location = useLocation()
  return <output aria-label="location">{location.search}</output>
}

export function renderWithProviders(ui: ReactNode, path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <SessionContext value={{ mode: 'oidc', accessToken: 'token-123', userKey: 'u1' }}>
        <MemoryRouter initialEntries={[path]}>
          {ui}
          <LocationProbe />
        </MemoryRouter>
      </SessionContext>
    </QueryClientProvider>,
  )
}

export function kpi(id: string, label: string, value: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    label,
    value,
    previous_value: null,
    unit: 'count' as const,
    definition: `${label} definition.`,
    higher_is_better: true,
    ...extra,
  }
}
