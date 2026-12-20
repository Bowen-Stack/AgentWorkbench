import { SSEParser } from './sse'
import type {
  AdminUserCreateBody,
  AdminUserUpdateBody,
  AgentContent,
  AgentCreateBody,
  AgentDetail,
  AgentEvent,
  AgentExport,
  AgentImportBody,
  AgentListResponse,
  AgentRuntimeInfo,
  AgentToolInfo,
  ApprovalDecision,
  AuthConfig,
  AuthResponse,
  DryRunBody,
  MemoryItem,
  MemoryNamespaceInfo,
  ReplayExport,
  Stats,
  Task,
  TaskCreate,
  TaskResult,
  UserPublic,
} from './types'

/** FastAPI `detail` may be a string, a 422 validation array, or an object . */
export function parseErrorDetail(detail: unknown, fallback: string): string {
  if (typeof detail === 'string' && detail.length > 0) return detail
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown }
    if (typeof first?.msg === 'string') return first.msg
    return JSON.stringify(first)
  }
  if (detail != null && typeof detail === 'object') return JSON.stringify(detail)
  return fallback
}

/**
 * Typed error with the HTTP status, so callers can tell an auth failure (401)
 * apart from a network/backend-down error, and React Query can skip retrying it.
 */
export class ApiError extends Error {
  readonly status: number | undefined
  constructor(message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/**
 * H5: API key management. When the server is configured with AW_API_KEY, every
 * request needs an `x-api-key` header. The key is kept in sessionStorage and
 * prompted for at most once per page load.
 *
 * Why the guard matters: the dashboard fires several requests on mount and then
 * refetches every 2–5s. Without a guard, a wrong key (or a cancelled prompt)
 * would make every 401 re-open `window.prompt`, so the dialog stacks up and
 * loops forever. Instead, an invalid key is discarded with a clear error, and
 * recovery is explicit via `resetApiKeyPrompt()` (wired to the "重试" button).
 */
const API_KEY_STORAGE = 'aw-api-key'

export function getApiKey(): string {
  return sessionStorage.getItem(API_KEY_STORAGE) ?? ''
}

export function setApiKey(key: string): void {
  if (key) sessionStorage.setItem(API_KEY_STORAGE, key)
  else sessionStorage.removeItem(API_KEY_STORAGE)
}

function apiKeyHeaders(): Record<string, string> {
  const key = getApiKey()
  return key ? { 'x-api-key': key } : {}
}

/**
 * User session token (auth-enabled deployments). Stored in localStorage so a
 * page refresh keeps the login; the backend only keeps a SHA-256 digest.
 */
const AUTH_TOKEN_STORAGE = 'aw-auth-token'

/** True once /api/v1/auth/config reported an auth-enabled backend. */
let authModeEnabled = false

export function setAuthModeEnabled(enabled: boolean): void {
  authModeEnabled = enabled
}

export function isAuthModeEnabled(): boolean {
  return authModeEnabled
}

export function getAuthToken(): string {
  try {
    return localStorage.getItem(AUTH_TOKEN_STORAGE) ?? ''
  } catch {
    return ''
  }
}

export function setAuthToken(token: string): void {
  try {
    if (token) localStorage.setItem(AUTH_TOKEN_STORAGE, token)
    else localStorage.removeItem(AUTH_TOKEN_STORAGE)
  } catch {
    /* private mode / disabled storage — token stays in memory only */
  }
}

export function clearAuthToken(): void {
  setAuthToken('')
}

function authTokenHeaders(): Record<string, string> {
  const token = getAuthToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export function authHeaders(): Record<string, string> {
  return { ...apiKeyHeaders(), ...authTokenHeaders() }
}

function notifyAuthExpired(): void {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new Event('aw-auth-expired'))
  }
}

/** 401 handling shared by JSON / text / streaming requests. */
function handleUnauthorized(): ApiError {
  if (authModeEnabled || getAuthToken()) {
    clearAuthToken()
    notifyAuthExpired()
    return new ApiError('登录已过期，请重新登录', 401)
  }
  return new ApiError('需要 API key（未提供）', 401)
}

/** At most one prompt per page load; reset via `resetApiKeyPrompt()`. */
let prompted = false

/** Prompt the user for an API key (H5); returns null if cancelled or already asked. */
export function promptForApiKey(): string | null {
  if (prompted) return null
  prompted = true
  const key = window.prompt(
    '此服务需要 API key（AW_API_KEY，即启动脚本打印的 awb- 开头密钥）。请输入：',
  )
  if (key === null) return null
  const trimmed = key.trim()
  if (!trimmed) return null
  setApiKey(trimmed)
  return trimmed
}

/** Re-arm the prompt without discarding a stored key; used by the "重试" button. */
export function resetApiKeyPrompt(): void {
  prompted = false
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    ...init,
  })
  if (response.status === 401) {
    if (authModeEnabled || getAuthToken()) throw handleUnauthorized()
    return retryWithKey<T>(path, init)
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown }
    throw new ApiError(
      parseErrorDetail(body.detail, `${response.status} ${response.statusText}`),
      response.status,
    )
  }
  return response.json() as Promise<T>
}

/**
 * H5: on 401, reuse an already-stored key or prompt once, then retry exactly
 * once. A key that still fails is discarded (not re-prompted) so refetch
 * intervals don't loop the prompt dialog on a bad key.
 */
async function retryWithKey<T>(path: string, init?: RequestInit): Promise<T> {
  const key = getApiKey() || promptForApiKey()
  if (!key) throw new ApiError('需要 API key（未提供）', 401)
  const retry = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    ...init,
  })
  if (retry.ok) return retry.json() as Promise<T>
  if (retry.status === 401) {
    setApiKey('') // the stored key is wrong — drop it instead of looping
    throw new ApiError('API key 错误：请核对启动脚本打印的 AW_API_KEY（awb- 开头）', 401)
  }
  const body = (await retry.json().catch(() => ({}))) as { detail?: unknown }
  throw new ApiError(
    parseErrorDetail(body.detail, `${retry.status} ${retry.statusText}`),
    retry.status,
  )
}

async function requestText(path: string): Promise<string> {
  const load = () => fetch(path, { headers: { ...authHeaders() } })
  let response = await load()
  if (response.status === 401) {
    if (authModeEnabled || getAuthToken()) throw handleUnauthorized()
    const key = getApiKey() || promptForApiKey()
    if (!key) throw new ApiError('需要 API key（未提供）', 401)
    response = await load()
    if (response.status === 401) {
      setApiKey('')
      throw new ApiError('API key 错误：请核对启动脚本打印的 AW_API_KEY（awb- 开头）', 401)
    }
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown }
    throw new ApiError(
      parseErrorDetail(body.detail, `${response.status} ${response.statusText}`),
      response.status,
    )
  }
  return response.text()
}

/** POST SSE used by dry-run; EventSource only supports GET, so parse fetch stream. */
async function streamDryRun(
  id: string,
  body: DryRunBody,
  onEvent: (event: AgentEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const path = `/api/v1/agents/${id}/dry-run`
  const init: RequestInit = { method: 'POST', body: JSON.stringify(body), signal }
  const load = () =>
    fetch(path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
    })
  let response = await load()
  if (response.status === 401) {
    if (authModeEnabled || getAuthToken()) throw handleUnauthorized()
    const key = getApiKey() || promptForApiKey()
    if (!key) throw new ApiError('需要 API key（未提供）', 401)
    response = await load()
    if (response.status === 401) {
      setApiKey('')
      throw new ApiError('API key 错误：请核对启动脚本打印的 AW_API_KEY（awb- 开头）', 401)
    }
  }
  if (!response.ok) {
    const failure = (await response.json().catch(() => ({}))) as { detail?: unknown }
    throw new ApiError(
      parseErrorDetail(failure.detail, `${response.status} ${response.statusText}`),
      response.status,
    )
  }
  if (!response.body) throw new ApiError('浏览器不支持流式读取', 500)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const parser = new SSEParser((message) => {
    if (message.event === 'ping' || !message.data) return
    try {
      onEvent(JSON.parse(message.data) as AgentEvent)
    } catch {
      // Ignore a malformed frame; the stream may still deliver later events.
    }
  })
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      parser.feed(decoder.decode(value, { stream: true }))
    }
    parser.feed(decoder.decode())
    parser.finish()
  } finally {
    reader.releaseLock()
  }
}

/** Unauthenticated JSON request used only by login/register (never prompts for an API key). */
async function publicRequest<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    const failure = (await response.json().catch(() => ({}))) as { detail?: unknown }
    throw new ApiError(
      parseErrorDetail(failure.detail, `${response.status} ${response.statusText}`),
      response.status,
    )
  }
  return response.json() as Promise<T>
}

export const api = {
  // ---- Users & authentication ----
  getAuthConfig: () => request<AuthConfig>('/api/v1/auth/config'),
  login: (identifier: string, password: string) =>
    publicRequest<AuthResponse>('/api/v1/auth/login', { identifier, password }),
  register: (username: string, password: string, email?: string) =>
    publicRequest<AuthResponse>('/api/v1/auth/register', {
      username,
      password,
      ...(email ? { email } : {}),
    }),
  me: () => request<UserPublic>('/api/v1/auth/me'),
  logout: () => request<{ status: string }>('/api/v1/auth/logout', { method: 'POST' }),
  listUsers: () => request<UserPublic[]>('/api/v1/admin/users'),
  createUser: (body: AdminUserCreateBody) =>
    request<UserPublic>('/api/v1/admin/users', { method: 'POST', body: JSON.stringify(body) }),
  updateUser: (id: string, body: AdminUserUpdateBody) =>
    request<UserPublic>(`/api/v1/admin/users/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),

  // L30：列表支持 limit/offset 分页；筛选与排序由服务端处理。
  listTasks: (params?: {
    limit?: number
    offset?: number
    status?: string
    mode?: string
    sort?: 'created_asc' | 'created_desc'
  }) => {
    const qs = new URLSearchParams()
    if (params?.limit != null) qs.set('limit', String(params.limit))
    if (params?.offset != null) qs.set('offset', String(params.offset))
    if (params?.status) qs.set('status', params.status)
    if (params?.mode) qs.set('mode', params.mode)
    if (params?.sort) qs.set('sort', params.sort)
    const query = qs.toString()
    return request<Task[]>(`/api/v1/tasks${query ? `?${query}` : ''}`)
  },
  getStats: () => request<Stats>('/api/v1/stats'),
  getTask: (id: string) => request<Task>(`/api/v1/tasks/${id}`),
  createTask: (input: TaskCreate) =>
    request<Task>('/api/v1/tasks', { method: 'POST', body: JSON.stringify(input) }),
  startTask: (id: string) => request<Task>(`/api/v1/tasks/${id}/start`, { method: 'POST' }),
  resumeTask: (id: string) => request<Task>(`/api/v1/tasks/${id}/resume`, { method: 'POST' }),
  deleteTask: (id: string) =>
    request<{ status: string }>(`/api/v1/tasks/${id}`, { method: 'DELETE' }),
  cancelTask: (id: string) =>
    request<{ status: string }>(`/api/v1/tasks/${id}/cancel`, { method: 'POST' }),
  approve: (id: string, approvalId: string, decision: ApprovalDecision['decision']) =>
    request<{ status: string }>(`/api/v1/tasks/${id}/approve`, {
      method: 'POST',
      body: JSON.stringify({ approvalId, decision } satisfies ApprovalDecision),
    }),
  getReport: (id: string) =>
    request<{ task_id: string; markdown: string }>(`/api/v1/tasks/${id}/report`),
  getResult: (id: string) => request<TaskResult>(`/api/v1/tasks/${id}/result`),
  getTraceText: (id: string) => requestText(`/api/v1/tasks/${id}/trace`),
  getReplay: (id: string) => request<ReplayExport>(`/api/v1/tasks/${id}/replay`),
  listMemoryNamespaces: () => request<MemoryNamespaceInfo[]>('/api/v1/memories/namespaces'),
  listMemories: (namespace?: string) =>
    request<MemoryItem[]>(
      namespace
        ? `/api/v1/memories?namespace=${encodeURIComponent(namespace)}`
        : '/api/v1/memories',
    ),
  deleteMemory: (id: string, namespace?: string) =>
    request<{ status: string; memory_id: string }>(
      namespace
        ? `/api/v1/memories/${id}?namespace=${encodeURIComponent(namespace)}`
        : `/api/v1/memories/${id}`,
      { method: 'DELETE' },
    ),
  clearMemories: (namespace?: string) =>
    request<{ status: string; deleted: number }>(
      namespace
        ? `/api/v1/memories?namespace=${encodeURIComponent(namespace)}`
        : '/api/v1/memories',
      { method: 'DELETE' },
    ),

  // ---- Custom agent definitions ----
  listAgents: () => request<AgentListResponse>('/api/v1/agents'),
  getAgent: (id: string) => request<AgentDetail>(`/api/v1/agents/${id}`),
  listAgentTools: () => request<AgentToolInfo[]>('/api/v1/agents/tools'),
  getAgentRuntime: () => request<AgentRuntimeInfo>('/api/v1/agents/runtime'),
  createAgent: (body: AgentCreateBody) =>
    request<AgentDetail>('/api/v1/agents', { method: 'POST', body: JSON.stringify(body) }),
  updateAgent: (id: string, body: AgentContent) =>
    request<AgentDetail>(`/api/v1/agents/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  publishAgent: (id: string, versionId?: string) =>
    request<AgentDetail>(`/api/v1/agents/${id}/publish`, {
      method: 'POST',
      body: JSON.stringify(versionId ? { version_id: versionId } : {}),
    }),
  rollbackAgent: (id: string, version: number) =>
    request<AgentDetail>(`/api/v1/agents/${id}/rollback`, {
      method: 'POST',
      body: JSON.stringify({ version }),
    }),
  copyAgent: (id: string, name?: string) =>
    request<AgentDetail>(`/api/v1/agents/${id}/copy`, {
      method: 'POST',
      body: JSON.stringify(name ? { name } : {}),
    }),
  deleteAgent: (id: string) =>
    request<{ status: string; agent_id: string }>(`/api/v1/agents/${id}`, { method: 'DELETE' }),
  exportAgent: (id: string) => request<AgentExport>(`/api/v1/agents/${id}/export`),
  importAgent: (body: AgentImportBody) =>
    request<AgentDetail>('/api/v1/agents/import', { method: 'POST', body: JSON.stringify(body) }),
  dryRunAgent: (
    id: string,
    body: DryRunBody,
    onEvent: (event: AgentEvent) => void,
    signal?: AbortSignal,
  ) => streamDryRun(id, body, onEvent, signal),
  approveDryRun: (
    id: string,
    runId: string,
    approvalId: string,
    decision: ApprovalDecision['decision'],
  ) =>
    request<{ status: string }>(
      `/api/v1/agents/${id}/dry-run/${encodeURIComponent(runId)}/approve`,
      {
        method: 'POST',
        body: JSON.stringify({ approvalId, decision }),
      },
    ),
}
