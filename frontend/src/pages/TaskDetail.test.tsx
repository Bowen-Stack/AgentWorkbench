import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import type { AgentEvent, Task } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'
import { TaskDetail } from './TaskDetail'

vi.mock('../hooks/useSSE', () => ({ useSSE: () => {} }))
vi.mock('../components/CostPanel', () => ({ default: () => null }))
vi.mock('../components/charts', () => ({
  StepsByAgent: () => null,
  EventMix: () => null,
  LatencyBars: () => null,
}))

function task(status: Task['status'], quality: Task['quality_status'] = 'not_evaluated'): Task {
  return {
    id: 't1',
    title: 'demo mission',
    goal: 'research something',
    mode: 'research',
    status,
    quality_status: quality,
    created_at: '2026-11-26T00:00:00Z',
    updated_at: '2026-11-26T00:00:00Z',
  }
}

const terminalEvent: AgentEvent = {
  id: 'e9',
  task_id: 't1',
  type: 'task.completed',
  agent: null,
  seq: 9,
  ts: '2026-11-26T00:01:00Z',
  payload: {},
}

function renderDetail() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/task/t1']}>
        <Routes>
          <Route path="/task/:id" element={<TaskDetail />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.useFakeTimers()
  useStreamStore.getState().reset()
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  useStreamStore.getState().reset()
})

describe('TaskDetail polling (FE-05)', () => {
  it('stops refetching once the task status is terminal', async () => {
    const spy = vi.spyOn(api, 'getTask').mockResolvedValue(task('completed'))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByText('completed')).toBeInTheDocument()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000)
    })
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('refreshes stale task state after a terminal SSE event, then stops', async () => {
    const spy = vi
      .spyOn(api, 'getTask')
      .mockResolvedValueOnce(task('running'))
      .mockResolvedValue(task('completed'))
    useStreamStore.setState({ events: [terminalEvent], lastSeq: 9, terminal: true })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByText('任务完成')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /查看报告/ })).not.toBeInTheDocument()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100)
    })
    expect(screen.getByRole('link', { name: /查看报告/ })).toBeInTheDocument()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000)
    })
    expect(spy).toHaveBeenCalledTimes(2)
  })

  it('keeps polling while the task is still running', async () => {
    const spy = vi.spyOn(api, 'getTask').mockResolvedValue(task('running'))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByText('demo mission')).toBeInTheDocument()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4100)
    })
    expect(spy.mock.calls.length).toBeGreaterThanOrEqual(3)
  })
})

describe('TaskDetail 质量轴展示 (P0-1)', () => {
  it('completed + 评审未通过时显式标注质量失败，不让人误读为成功', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue(task('completed', 'failed'))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    const mark = screen.getByText(/评审未通过/)
    expect(mark).toBeInTheDocument()
    expect(mark.closest('[data-quality]')).toHaveAttribute('data-quality', 'failed')
  })
})
