import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../src/services/apiClient'
import { askAssistant, newConversationId, SseParser } from '../../src/services/assistantClient'
import type { AssistantEvent } from '../../src/types/assistant'
import { sseResponse } from './testUtils'

afterEach(() => vi.unstubAllGlobals())

describe('SseParser', () => {
  it('parses events split across chunks and ignores unknown or malformed blocks', () => {
    const parser = new SseParser()
    const first = parser.push('event: token\ndata: {"text":"Hel')
    const second = parser.push('lo"}\n\nevent: unknown\ndata: {}\n\nevent: answer\ndata: not json\n\n')
    const third = parser.push(
      'event: progress\r\ndata: {"type":"department_started","department":"HR"}\r\n\r\n',
    )

    expect(first).toEqual([])
    expect(second).toEqual([{ event: 'token', data: { text: 'Hello' } }])
    expect(third).toEqual([{ event: 'progress', data: { type: 'department_started', department: 'HR' } }])
  })
})

describe('askAssistant', () => {
  it('posts the question with the bearer token and streams events', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        sseResponse(['event: token\ndata: {"text":"a"}\n\nevent: tok', 'en\ndata: {"text":"b"}\n\n']),
      )
    vi.stubGlobal('fetch', fetchMock)
    const events: AssistantEvent[] = []

    await askAssistant('conv-12345678', 'Leave?', 'HR', {
      baseUrl: 'http://api.test',
      accessToken: 'tok',
      onEvent: (e) => events.push(e),
    })

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('http://api.test/api/v1/assistant/conversations/conv-12345678/messages')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer tok')
    expect(JSON.parse(init.body)).toEqual({ question: 'Leave?', dashboard_department: 'HR' })
    expect(events.map((e) => e.data)).toEqual([{ text: 'a' }, { text: 'b' }])
  })

  it('maps HTTP errors to ApiError with the request id', async () => {
    const body = { error: { code: 'http_429', message: 'Too many', request_id: 'req-12345678' } }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 429 })))

    const error = await askAssistant('conv-12345678', 'q', null, {
      baseUrl: 'http://api.test',
      accessToken: null,
      onEvent: () => undefined,
    }).catch((e: unknown) => e)

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 429, requestId: 'req-12345678' })
  })

  it('creates conversation ids accepted by the API', () => {
    expect(newConversationId()).toMatch(/^[A-Za-z0-9_-]{8,64}$/)
  })
})
