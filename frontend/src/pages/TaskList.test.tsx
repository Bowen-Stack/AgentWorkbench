import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import type { Stats } from '../lib/types'
import { TaskList } from './TaskList'

const EMPTY_STATS: Stats = {
  tasks: 0,
  completed: 0,
  running: 0,
  failed: 0,
  tokens: 0,
  steps: 0,
  events: 0,
  tool_calls: 0,
  injections: 0,
  egress_blocked: 0,
  approvals: 0,
  per_agent: {},
  latencies: [],
  recent: [],
  uptime_s: 0,
  budget_tokens: 200_000,
  max_steps: 20,
  concurrency: 2,
  llm: { calls: 0, tokens: 0, avg_ms: 0, max_ms: 0, recent: [] },
  cost_per_1k_tokens: 0,
  cost_estimate: 0,
}

function renderTaskList() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TaskList />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('TaskList empty state', () => {
  it('never renders hardcoded telemetry when the backend has no data', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    const { container } = renderTaskList()
    await waitFor(() => expect(screen.getByText(/暂无遥测数据/)).toBeInTheDocument())

    const text = container.textContent ?? ''
    expect(text).not.toContain('96.4')
    expect(text).not.toContain('injection.blocked')
    expect(text).not.toContain('sandbox.exec.ok')
    expect(text).not.toContain('plan.composed')
    expect(text).not.toContain('verdict.accept')
    expect(text).not.toContain('2150')
    expect(text).not.toContain('★★★★★')
    expect(text).not.toContain('app.agentworkbench.dev')
    expect(text).not.toContain('Token consumption')

    expect(screen.getAllByText(/暂无任务/).length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText(/等待遥测/).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/暂无延迟采样/)).toBeInTheDocument()
    vi.restoreAllMocks()
  })
})
