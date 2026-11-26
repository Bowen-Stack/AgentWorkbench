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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: unknown }
    throw new Error(parseErrorDetail(body.detail, `${response.status} ${response.statusText}`))
  }
  return response.json() as Promise<T>
}

export const api = {
  listTasks: () => request<Task[]>('/api/v1/tasks'),
  getStats: () => request<Stats>('/api/v1/stats'),
  getTask: (id: string) => request<Task>(`/api/v1/tasks/${id}`),
  createTask: (input: TaskCreate) =>
    request<Task>('/api/v1/tasks', { method: 'POST', body: JSON.stringify(input) }),
  startTask: (id: string) => request<Task>(`/api/v1/tasks/${id}/start`, { method: 'POST' }),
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
