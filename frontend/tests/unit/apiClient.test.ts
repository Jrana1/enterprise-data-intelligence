import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiGet } from '../../src/services/apiClient'

afterEach(() => vi.unstubAllGlobals())

describe('apiGet', () => {
  it('sends the bearer token and returns parsed JSON', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{"ok":true}', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(apiGet('http://api.test', '/x', 'tok')).resolves.toEqual({ ok: true })
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Bearer tok')
  })

  it('maps the backend error envelope to ApiError', async () => {
    const body = { error: { code: 'http_403', message: 'Forbidden', request_id: 'req-12345678' } }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 403 })))
    const error = await apiGet('http://api.test', '/x', 'tok').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 403, code: 'http_403', requestId: 'req-12345678' })
  })

  it('omits the Authorization header without a token and drops empty query parameters', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await apiGet('http://api.test', '/x', null, undefined, { a: 1, b: null, c: undefined, d: '', e: 'x y' })
    expect(fetchMock.mock.calls[0][0]).toBe('http://api.test/x?a=1&e=x+y')
    expect(fetchMock.mock.calls[0][1].headers).not.toHaveProperty('Authorization')
  })
})
