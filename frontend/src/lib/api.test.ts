import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'

function jsonResponse(data: unknown, status = 200, statusText = 'OK') {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    json: async () => data,
  }
}

function stubFetch(response: unknown) {
  const fetchMock = vi.fn().mockResolvedValue(response)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('api request handling', () => {
  it('parses a successful JSON response', async () => {
    const tasks = [{ id: 't1', title: 'demo' }]
    const fetchMock = stubFetch(jsonResponse(tasks))
    await expect(api.listTasks()).resolves.toEqual(tasks)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/tasks',
      expect.objectContaining({ headers: { 'Content-Type': 'application/json' } }),
    )
  })

  it('extracts FastAPI detail from an error body', async () => {
    stubFetch(jsonResponse({ detail: 'task not found' }, 404, 'Not Found'))
    await expect(api.getTask('missing')).rejects.toThrow('task not found')
  })

  it('falls back to status line when the error body is not JSON', async () => {
    stubFetch({
      ok: false,
      status: 502,
      statusText: 'Bad Gateway',
      json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
    })
    await expect(api.getStats()).rejects.toThrow('502 Bad Gateway')
  })

  it('falls back to status line when the error JSON has no detail', async () => {
    stubFetch(jsonResponse({ message: 'boom' }, 500, 'Internal Server Error'))
    await expect(api.getStats()).rejects.toThrow('500 Internal Server Error')
  })

  it('extracts the first msg from a FastAPI 422 validation array (FE-06)', async () => {
    stubFetch(
      jsonResponse(
        { detail: [{ type: 'missing', loc: ['body', 'goal'], msg: 'Field required' }] },
        422,
        'Unprocessable Entity',
      ),
    )
    const promise = api.createTask({ title: 'x', goal: '', mode: 'run' })
    await expect(promise).rejects.toThrow('Field required')
    await expect(promise).rejects.not.toThrow('[object Object]')
  })

  it('serializes object detail instead of showing [object Object] (FE-06)', async () => {
    stubFetch(jsonResponse({ detail: { reason: 'conflict' } }, 409, 'Conflict'))
    await expect(api.startTask('t1')).rejects.toThrow('{"reason":"conflict"}')
  })
})

describe('api endpoints', () => {
  it('POSTs createTask with a JSON body', async () => {
    const fetchMock = stubFetch(jsonResponse({ id: 't1' }))
    const input = { title: 'demo', goal: 'research something', mode: 'research' as const }
    await api.createTask(input)
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/tasks', {
      headers: { 'Content-Type': 'application/json' },
      method: 'POST',
      body: JSON.stringify(input),
    })
  })

  it('POSTs start and cancel to the task subroutes', async () => {
    const fetchMock = stubFetch(jsonResponse({ status: 'running' }))
    await api.startTask('t1')
    await api.cancelTask('t1')
    expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
      '/api/v1/tasks/t1/start',
      '/api/v1/tasks/t1/cancel',
    ])
    for (const [, init] of fetchMock.mock.calls) {
      expect(init.method).toBe('POST')
    }
  })

  it('POSTs approve with approvalId and decision', async () => {
    const fetchMock = stubFetch(jsonResponse({ status: 'ok' }))
    await api.approve('t1', 'a1', 'reject')
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/tasks/t1/approve', {
      headers: { 'Content-Type': 'application/json' },
      method: 'POST',
      body: JSON.stringify({ approvalId: 'a1', decision: 'reject' }),
    })
  })

  it('GETs the report markdown payload', async () => {
    const report = { task_id: 't1', markdown: '# Report' }
    const fetchMock = stubFetch(jsonResponse(report))
    await expect(api.getReport('t1')).resolves.toEqual(report)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/tasks/t1/report')
  })
})
