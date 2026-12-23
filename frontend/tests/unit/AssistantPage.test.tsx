import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AssistantPage } from '../../src/pages/Assistant/AssistantPage'
import { jsonResponse, mockApi, renderWithProviders, sseResponse } from './testUtils'

afterEach(() => vi.unstubAllGlobals())

const ME = {
  subject: 'u1',
  username: 'henry',
  roles: ['hr_analyst'],
  permissions: ['hr:read'],
  departments: ['HR'],
}

const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`

const ANSWER = {
  status: 'answered',
  answer: 'Probation is **1 to 9 months** [H1].\n\n- Location-dependent [H1]',
  citations: [
    {
      ref: 'H1',
      chunk_id: 'c1',
      document_id: 'gitlab-hb-contracts-probation',
      title: 'GitLab Handbook - Contracts and Probation Periods',
      section: 'Probation Period',
      department: 'HR',
      source_url: 'https://gitlab.com/handbook/probation.md',
      synthetic: false,
      snippet: 'Some team members have a probationary period between 1 and 9 months.',
    },
  ],
  departments: ['HR'],
  notes: [],
  router_source: 'jev:jev-1.14.0',
}

async function askQuestion(text: string) {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Your question'), text)
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  return user
}

describe('AssistantPage', () => {
  it('streams progress and shows the answer with formatted text and sources', async () => {
    const fetchMock = mockApi({
      '/api/v1/me': () => jsonResponse(ME),
      '/messages': () =>
        sseResponse([
          sse('progress', {
            type: 'routing',
            departments: ['HR'],
            capability: 'RAG',
            router_source: 'jev:jev-1.14.0',
            department_confidence: 0.95,
            capability_confidence: 0.9,
          }),
          sse('progress', { type: 'retrieval', department: 'HR', attempt: 1, results: 6 }),
          sse('answer', ANSWER),
        ]),
    })
    renderWithProviders(<AssistantPage />, '/assistant')

    await askQuestion('How long is probation?')

    const answer = await screen.findByRole('article', { name: 'Assistant answer' })
    await within(answer).findByText('Answered')
    expect(within(answer).getByText('1 to 9 months').tagName).toBe('STRONG')
    expect(within(answer).getAllByRole('button', { name: 'Source H1' })).toHaveLength(2)
    expect(within(answer).getByText('Location-dependent').closest('li')).not.toBeNull()
    const sources = within(answer).getByRole('region', { name: 'Sources' })
    expect(within(sources).getByText('GitLab Handbook - Contracts and Probation Periods')).toBeInTheDocument()
    expect(within(sources).getByRole('link', { name: 'Original document' })).toHaveAttribute(
      'rel',
      'noopener noreferrer',
    )
    expect(within(answer).getByText('How this was answered (2 steps)')).toBeInTheDocument()
    expect(screen.getByText('How long is probation?')).toBeInTheDocument()

    const request = fetchMock.mock.calls.find(([url]) => String(url).includes('/messages'))
    expect(JSON.parse(String(request?.[1]?.body))).toEqual({
      question: 'How long is probation?',
      dashboard_department: null,
    })
  })

  it('never renders HTML or links from the model answer', async () => {
    mockApi({
      '/api/v1/me': () => jsonResponse(ME),
      '/messages': () =>
        sseResponse([
          sse('answer', {
            ...ANSWER,
            answer:
              'See <img src=x onerror=alert(1)> and [click](https://evil.test) ![x](https://evil.test/a.png)\n\n*Note:* select `Submit`',
            citations: [],
          }),
        ]),
    })
    renderWithProviders(<AssistantPage />, '/assistant')

    await askQuestion('q')

    const answer = await screen.findByRole('article', { name: 'Assistant answer' })
    await within(answer).findByText(/See <img/)
    expect(answer.querySelector('img')).toBeNull()
    expect(within(answer).queryByRole('link')).toBeNull()
    expect(within(answer).getByText('Note:').tagName).toBe('EM')
    expect(within(answer).getByText('Submit').tagName).toBe('CODE')
  })

  it('handles a clarification and resumes the same turn', async () => {
    const fetchMock = mockApi({
      '/api/v1/me': () => jsonResponse(ME),
      '/messages': () =>
        sseResponse([
          sse('clarification', {
            type: 'clarification',
            message: 'Which department?',
            options: [{ value: 'HR', label: 'Human Resources' }],
            suggested: [],
          }),
        ]),
      '/clarification': () => sseResponse([sse('answer', ANSWER)]),
    })
    renderWithProviders(<AssistantPage />, '/assistant')

    const user = await askQuestion('What about it?')
    const form = await screen.findByRole('form', { name: 'Clarification' })
    await user.click(within(form).getByRole('checkbox', { name: 'Human Resources' }))
    await user.click(within(form).getByRole('button', { name: 'Continue' }))

    await screen.findByText('Answered')
    expect(screen.queryByRole('form', { name: 'Clarification' })).toBeNull()
    expect(screen.getAllByRole('article', { name: 'Assistant answer' })).toHaveLength(1)
    const call = fetchMock.mock.calls.find(([url]) => String(url).includes('/clarification'))
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ departments: ['HR'] })
  })

  it('shows rate-limit and stream errors with the request reference', async () => {
    let calls = 0
    mockApi({
      '/api/v1/me': () => jsonResponse(ME),
      '/messages': () => {
        calls += 1
        return calls === 1
          ? jsonResponse({ error: { code: 'http_429', message: 'x', request_id: 'req-11111111' } }, 429)
          : sseResponse([
              sse('error', {
                code: 'assistant_error',
                message: 'The assistant could not complete this answer',
                request_id: 'req-22222222',
              }),
            ])
      },
    })
    renderWithProviders(<AssistantPage />, '/assistant')

    const user = await askQuestion('first')
    const first = await screen.findByRole('alert')
    expect(first).toHaveTextContent('Too many questions')
    expect(first).toHaveTextContent('req-11111111')

    await user.type(screen.getByLabelText('Your question'), 'second')
    await user.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2))
    expect(screen.getAllByRole('alert')[1]).toHaveTextContent('req-22222222')
  })

  it('offers example questions only for departments the user can read', async () => {
    mockApi({ '/api/v1/me': () => jsonResponse(ME) })
    renderWithProviders(<AssistantPage />, '/assistant')

    expect(await screen.findByRole('button', { name: /probation period/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Nike/ })).toBeNull()
    expect(screen.getByRole('option', { name: 'Human Resources' })).toBeInTheDocument()
  })
})
