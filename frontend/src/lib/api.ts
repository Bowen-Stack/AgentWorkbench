import type { ApprovalDecision, Stats, Task, TaskCreate } from './types'

/** FastAPI `detail` may be a string, a 422 validation array, or an object (FE-06). */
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
 * H5: API key management. When the server is configured with AW_API_KEY, every
 * request needs an `x-api-key` header. The key is kept in sessionStorage and
 * prompted for on the first 401.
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

export function authHeaders(): Record<string, string> {
  return apiKeyHeaders()
}

/** Prompt the user for an API key (H5); returns null if cancelled. */
export function promptForApiKey(): string | null {
  const key = window.prompt('此服务需要 API key（AW_API_KEY）。请输入：')
  if (key === null) return null
  const trimmed = key.trim()
  if (!trimmed) return null
  setApiKey(trimmed)
  return trimmed
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...apiKeyHeaders() },
    ...init,
  })
  if (response.status === 401) {
    // H5: first 401 prompts for the key and retries once
    if (promptForApiKey() !== null) {
      const retry = await fetch(path, {
        headers: { 'Content-Type': 'application/json', ...apiKeyHeaders() },
        ...init,
      })
      if (retry.ok) return retry.json() as Promise<T>
      const body = (await retry.json().catch(() => ({}))) as { detail?: unknown }
      throw new Error(parseErrorDetail(body.detail, `${retry.status} ${retry.statusText}`))
    }
    throw new Error('需要 API key（未提供）')
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown }
    throw new Error(parseErrorDetail(body.detail, `${response.status} ${response.statusText}`))
  }
  return response.json() as Promise<T>
}

export const api = {
  // L30：列表支持 limit/offset 分页，避免一次性拉全量
  listTasks: (params?: { limit?: number; offset?: number }) => {
    const qs = new URLSearchParams()
    if (params?.limit != null) qs.set('limit', String(params.limit))
    if (params?.offset != null) qs.set('offset', String(params.offset))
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
}

