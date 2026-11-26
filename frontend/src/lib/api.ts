import type { Stats, Task, TaskMode } from './types'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new Error(body.detail ?? `${response.status} ${response.statusText}`)
  }
  return response.json() as Promise<T>
}

export const api = {
  listTasks: () => request<Task[]>('/api/v1/tasks'),
  getStats: () => request<Stats>('/api/v1/stats'),
  getTask: (id: string) => request<Task>(`/api/v1/tasks/${id}`),
  createTask: (input: { title: string; goal: string; mode: TaskMode }) =>
    request<Task>('/api/v1/tasks', { method: 'POST', body: JSON.stringify(input) }),
  startTask: (id: string) => request<Task>(`/api/v1/tasks/${id}/start`, { method: 'POST' }),
  cancelTask: (id: string) =>
    request<{ status: string }>(`/api/v1/tasks/${id}/cancel`, { method: 'POST' }),
  approve: (id: string, approvalId: string, decision: 'approve' | 'reject') =>
    request<{ status: string }>(`/api/v1/tasks/${id}/approve`, {
      method: 'POST',
      body: JSON.stringify({ approvalId, decision }),
    }),
  getReport: (id: string) =>
    request<{ task_id: string; markdown: string }>(`/api/v1/tasks/${id}/report`),
}
