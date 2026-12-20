import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  api,
  clearAuthToken,
  getAuthToken,
  resetApiKeyPrompt,
  setAuthModeEnabled,
  setAuthToken,
} from './api'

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

beforeEach(() => {
  sessionStorage.clear()
  clearAuthToken()
  setAuthModeEnabled(false)
  resetApiKeyPrompt()
})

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

  it('extracts the first msg from a FastAPI 422 validation array', async () => {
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

  it('serializes object detail instead of showing [object Object]', async () => {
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

  it('passes server-side filter and sort parameters for listTasks', async () => {
    const fetchMock = stubFetch(jsonResponse([]))
    await api.listTasks({
      limit: 50,
      offset: 100,
      mode: 'research',
      status: 'completed',
      sort: 'created_desc',
    })
    expect(fetchMock.mock.calls[0][0]).toBe(
      '/api/v1/tasks?limit=50&offset=100&status=completed&mode=research&sort=created_desc',
    )
  })

  it('calls memory management and replay endpoints', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({}))
    vi.stubGlobal('fetch', fetchMock)
    await api.getReplay('t1')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/tasks/t1/replay')
    await api.listMemories()
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/memories')
    await api.deleteMemory('m1')
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v1/memories/m1')
    expect(fetchMock.mock.calls[2][1]).toMatchObject({ method: 'DELETE' })
    await api.clearMemories()
    expect(fetchMock.mock.calls[3][0]).toBe('/api/v1/memories')
    expect(fetchMock.mock.calls[3][1]).toMatchObject({ method: 'DELETE' })
  })

  it('supports agent memory namespaces and dry-run approvals', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({}))
    vi.stubGlobal('fetch', fetchMock)
    await api.listMemoryNamespaces()
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/memories/namespaces')
    await api.listMemories('notes')
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/memories?namespace=notes')
    await api.deleteMemory('m1', 'notes')
    expect(fetchMock.mock.calls[2][0]).toBe('/api/v1/memories/m1?namespace=notes')
    expect(fetchMock.mock.calls[2][1]).toMatchObject({ method: 'DELETE' })
    await api.clearMemories('notes')
    expect(fetchMock.mock.calls[3][0]).toBe('/api/v1/memories?namespace=notes')
    expect(fetchMock.mock.calls[3][1]).toMatchObject({ method: 'DELETE' })
    await api.approveDryRun('a1', 'dryrun-1', 'appr-1', 'approve')
    expect(fetchMock.mock.calls[4][0]).toBe('/api/v1/agents/a1/dry-run/dryrun-1/approve')
    expect(fetchMock.mock.calls[4][1]).toMatchObject({
      method: 'POST',
      body: JSON.stringify({ approvalId: 'appr-1', decision: 'approve' }),
    })
  })

  it('GETs the structured result payload', async () => {
    const result = {
      task_id: 't1',
      status: 'completed',
      quality_status: 'passed',
      markdown: '# Report',
      review: null,
      results: [],
      artifacts: [],
    }
    const fetchMock = stubFetch(jsonResponse(result))
    await expect(api.getResult('t1')).resolves.toEqual(result)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/tasks/t1/result')
  })

  it('fetches the trace as text with auth headers', async () => {
    sessionStorage.setItem('aw-api-key', 'secret-key')
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => '{"seq":1}\n',
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(api.getTraceText('t1')).resolves.toBe('{"seq":1}\n')
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/tasks/t1/trace', {
      headers: { 'x-api-key': 'secret-key' },
    })
  })
})

describe('api key auth (401)', () => {
  it('prompts once and retries with the entered key', async () => {
    let calls = 0
    const fetchMock = vi.fn().mockImplementation(() => {
      calls += 1
      return Promise.resolve(
        sessionStorage.getItem('aw-api-key') === 'secret-key'
          ? jsonResponse({ ok: true })
          : jsonResponse({ detail: 'invalid or missing API key' }, 401, 'Unauthorized'),
      )
    })
    vi.stubGlobal('fetch', fetchMock)
    const promptMock = vi.fn().mockReturnValue('secret-key')
    vi.stubGlobal('prompt', promptMock)

    await expect(api.getStats()).resolves.toEqual({ ok: true })
    expect(promptMock).toHaveBeenCalledTimes(1)
    expect(calls).toBe(2) // initial 401, then the retry with the key
  })

  it('discards a wrong key and does not loop the prompt on later requests', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        jsonResponse({ detail: 'invalid or missing API key' }, 401, 'Unauthorized'),
      )
    vi.stubGlobal('fetch', fetchMock)
    const promptMock = vi.fn().mockReturnValue('wrong-key')
    vi.stubGlobal('prompt', promptMock)

    await expect(api.getStats()).rejects.toThrow('API key 错误')
    expect(promptMock).toHaveBeenCalledTimes(1)
    expect(sessionStorage.getItem('aw-api-key')).toBeNull()

    // A refetch (e.g. refetchInterval) must fail fast without re-opening the prompt.
    await expect(api.getStats()).rejects.toThrow('需要 API key')
    expect(promptMock).toHaveBeenCalledTimes(1)
  })

  it('reuses the stored key for concurrent requests without re-prompting', async () => {
    const fetchMock = vi
      .fn()
      .mockImplementation(() =>
        Promise.resolve(
          sessionStorage.getItem('aw-api-key') === 'secret-key'
            ? jsonResponse({ ok: true })
            : jsonResponse({ detail: 'invalid or missing API key' }, 401, 'Unauthorized'),
        ),
      )
    vi.stubGlobal('fetch', fetchMock)
    const promptMock = vi.fn().mockReturnValue('secret-key')
    vi.stubGlobal('prompt', promptMock)

    await Promise.all([api.getStats(), api.listTasks()])
    expect(promptMock).toHaveBeenCalledTimes(1)
  })

  it('lets the retry button re-prompt after resetApiKeyPrompt()', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        jsonResponse({ detail: 'invalid or missing API key' }, 401, 'Unauthorized'),
      )
    vi.stubGlobal('fetch', fetchMock)
    const promptMock = vi.fn().mockReturnValue('still-wrong')
    vi.stubGlobal('prompt', promptMock)

    await expect(api.getStats()).rejects.toThrow('API key 错误')
    expect(promptMock).toHaveBeenCalledTimes(1)

    resetApiKeyPrompt()
    await expect(api.getStats()).rejects.toThrow('API key 错误')
    expect(promptMock).toHaveBeenCalledTimes(2)
  })
})

describe('session token auth', () => {
  it('sends Authorization: Bearer when a session token is stored', async () => {
    setAuthToken('session-token-1')
    const fetchMock = stubFetch(jsonResponse([]))
    await api.listTasks()
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/tasks',
      expect.objectContaining({
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer session-token-1' },
      }),
    )
  })

  it('does not prompt for an API key on 401 in auth mode and clears the token', async () => {
    setAuthModeEnabled(true)
    setAuthToken('expired-token')
    stubFetch(jsonResponse({ detail: 'authentication required' }, 401, 'Unauthorized'))
    const promptMock = vi.fn()
    vi.stubGlobal('prompt', promptMock)
    const expired = vi.fn()
    window.addEventListener('aw-auth-expired', expired)

    const failure = api.getStats()
    await expect(failure).rejects.toMatchObject({ status: 401 })
    await expect(failure).rejects.toThrow('登录已过期')
    expect(promptMock).not.toHaveBeenCalled()
    expect(getAuthToken()).toBe('')
    expect(expired).toHaveBeenCalledTimes(1)
    window.removeEventListener('aw-auth-expired', expired)
  })

  it('sends the bearer token for text and streaming requests', async () => {
    setAuthToken('tok-text')
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      statusText: 'OK',
      text: async () => 'trace-line',
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(api.getTraceText('t1')).resolves.toBe('trace-line')
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/tasks/t1/trace', {
      headers: { Authorization: 'Bearer tok-text' },
    })
  })

  it('supports auth config, login, register, me and logout endpoints', async () => {
    const fetchMock = stubFetch(jsonResponse({ auth_enabled: true, registration_open: true }))
    await expect(api.getAuthConfig()).resolves.toEqual({
      auth_enabled: true,
      registration_open: true,
    })
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/auth/config',
      expect.objectContaining({ headers: { 'Content-Type': 'application/json' } }),
    )

    fetchMock.mockResolvedValueOnce(
      jsonResponse({ token: 't', expires_at: '2030-01-01T00:00:00Z', user: { id: 'u1' } }),
    )
    await api.login('alice', 'pw')
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/auth/login',
      expect.objectContaining({
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ identifier: 'alice', password: 'pw' }),
      }),
    )

    fetchMock.mockResolvedValueOnce(
      jsonResponse({ token: 't2', expires_at: '2030-01-01T00:00:00Z', user: { id: 'u2' } }),
    )
    await api.register('bob', 'pw2', 'bob@example.com')
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/auth/register',
      expect.objectContaining({
        body: JSON.stringify({
          username: 'bob',
          password: 'pw2',
          email: 'bob@example.com',
        }),
      }),
    )

    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'invalid username or password' }, 401))
    await expect(api.login('bob', 'bad')).rejects.toThrow('invalid username or password')
  })

  it('calls admin user management endpoints', async () => {
    const fetchMock = stubFetch(jsonResponse([]))
    await expect(api.listUsers()).resolves.toEqual([])
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/admin/users',
      expect.objectContaining({ headers: { 'Content-Type': 'application/json' } }),
    )

    fetchMock.mockResolvedValueOnce(jsonResponse({ id: 'u1' }))
    await api.createUser({ username: 'bob', password: 'pw-123456', is_admin: true })
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/admin/users',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ username: 'bob', password: 'pw-123456', is_admin: true }),
      }),
    )

    fetchMock.mockResolvedValueOnce(jsonResponse({ id: 'u1', is_active: false }))
    await api.updateUser('u1', { is_active: false })
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/admin/users/u1',
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ is_active: false }),
      }),
    )
  })
})
