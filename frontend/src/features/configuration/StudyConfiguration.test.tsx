import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { StudyConfiguration } from './StudyConfiguration'

describe('StudyConfiguration', () => {
  it('shows the required disconnected-paper limitation', () => {
    render(<StudyConfiguration onCreated={vi.fn()} />)
    expect(screen.getByText(/Relevant publications without a discovered citation path/)).toBeInTheDocument()
    expect(screen.queryByText(/GROBID/)).not.toBeInTheDocument()
    expect(screen.queryByText(/paper PDF/)).not.toBeInTheDocument()
    expect(screen.getByRole('option', { name: /Level 1 \(recommended\)/ })).toHaveProperty('selected', true)
  })

  const validKeywords = { valid: true, error: null, position: null, terms: ['unlearning', 'llm'], explanation: 'Keep papers that mention unlearning AND llm' }

  // Route the mocked fetch by URL so validation, topic search and run creation can coexist.
  function mockApi(routes: Record<string, unknown>) {
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
      const key = Object.keys(routes).find((path) => url.includes(path))
      if (!key) throw new Error(`Unexpected request ${url}`)
      return { ok: true, json: async () => routes[key] }
    })
    vi.stubGlobal('fetch', fetchMock)
    return fetchMock
  }

  it('searches by topic and enables graph creation after paper selection and a valid keyword filter', async () => {
    mockApi({
      '/api/topic-search': {
        query: 'unlearning AND causal',
        papers: [{ id: 'openalex:W1', openalex_id: 'W1', doi: null, title: 'Found paper', authors: ['Ada'], year: 2025, venue: null, abstract: null, url: 'https://openalex.org/W1', citation_count: 4 }],
        coverage: { capped: true, known_total: 9 },
      },
      '/api/keyword-expression/validate': validKeywords,
    })
    render(<StudyConfiguration onCreated={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Search by topic' }))
    fireEvent.change(screen.getByLabelText('Boolean paper search'), { target: { value: 'unlearning AND causal' } })
    fireEvent.click(screen.getByRole('button', { name: 'Find papers' }))
    await waitFor(() => expect(screen.getByText(/Found paper/)).toBeInTheDocument())
    expect(screen.getByText(/Showing the first 1 of 9 matches/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('checkbox', { name: /Found paper/ }))
    expect(screen.getByRole('button', { name: /Build graph from 1 selected/ })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Keyword filter'), { target: { value: 'unlearning AND llm' } })
    await waitFor(() => expect(screen.getByRole('button', { name: /Build graph from 1 selected/ })).toBeEnabled())
    vi.unstubAllGlobals()
  })

  it('shows the plain-English filter and sends keyword_expression when creating a run', async () => {
    const fetchMock = mockApi({
      '/api/keyword-expression/validate': validKeywords,
      '/api/runs': { id: 'run', phase: 'created' },
    })
    const onCreated = vi.fn()
    render(<StudyConfiguration onCreated={onCreated} />)
    expect(screen.queryByText(/Guiding topics/)).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Minimum topic relevance')).not.toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText(/One DOI/), { target: { value: '10.1/abc' } })
    fireEvent.change(screen.getByLabelText('Keyword filter'), { target: { value: 'unlearning AND llm' } })
    await waitFor(() => expect(screen.getByText('Keep papers that mention unlearning AND llm')).toBeInTheDocument())
    expect(screen.getByText('llm')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Begin discovery/ }))
    await waitFor(() => expect(onCreated).toHaveBeenCalled())
    const runCall = fetchMock.mock.calls.find(([url]) => url === '/api/runs')!
    const body = JSON.parse(runCall[1]?.body as string)
    expect(body).toMatchObject({ seeds: ['10.1/abc'], keyword_expression: 'unlearning AND llm', depth: 1 })
    expect(body).not.toHaveProperty('topics')
    expect(body).not.toHaveProperty('topic_filter')
    vi.unstubAllGlobals()
  })

  it('shows the error position and blocks discovery for an invalid keyword filter', async () => {
    mockApi({ '/api/keyword-expression/validate': { valid: false, error: "Missing closing ')'", position: 0, terms: [], explanation: null } })
    render(<StudyConfiguration onCreated={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText(/One DOI/), { target: { value: '10.1/abc' } })
    fireEvent.change(screen.getByLabelText('Keyword filter'), { target: { value: '(unlearning, llm' } })
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent("Missing closing ')' (character 1)"))
    expect(screen.getByRole('button', { name: /Begin discovery/ })).toBeDisabled()
    vi.unstubAllGlobals()
  })
})
