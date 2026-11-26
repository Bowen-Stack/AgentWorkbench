import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import type { Stats } from '../lib/types'
import { TaskList } from './TaskList'

vi.mock('../components/Prism3D', () => ({ Prism3D: () => null }))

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
  approvals: 0,
  per_agent: {},
  latencies: [],
  recent: [],
  uptime_s: 0,
  budget_tokens: 200_000,
  max_steps: 20,
  concurrency: 2,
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

describe('TaskList empty state (FUNC-09)', () => {
  it('never renders hardcoded telemetry when the backend has no data', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    const { container } = renderTaskList()
    await waitFor(() => expect(screen.getByText(/no telemetry yet/)).toBeInTheDocument())

    const text = container.textContent ?? ''
    expect(text).not.toContain('96.4')
    expect(text).not.toContain('injection.blocked INJ-03')
    expect(text).not.toContain('sandbox.exec.ok')
    expect(text).not.toContain('plan.composed')
    expect(text).not.toContain('verdict.accept')
    expect(text).not.toContain('2150')
    expect(text).not.toContain('★★★★★')
    expect(text).not.toContain('app.agentworkbench.dev')
    expect(text).not.toContain('Token consumption')

    expect(screen.getAllByText(/no missions yet/).length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText(/awaiting telemetry/).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByText(/no latency samples yet/)).toBeInTheDocument()
    vi.restoreAllMocks()
  })
})
