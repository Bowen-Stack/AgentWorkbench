import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../lib/api'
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

function renderDetail(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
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

describe('TaskDetail states (AW-14)', () => {
  it('shows a loading state while the task request is pending', async () => {
    vi.spyOn(api, 'getTask').mockReturnValue(new Promise(() => {}))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText('任务加载中…')).toBeInTheDocument()
  })

  it('shows a dedicated not-found state and stops polling on 404', async () => {
    const spy = vi.spyOn(api, 'getTask').mockRejectedValue(new ApiError('task not found', 404))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(screen.getByText('任务不存在')).toBeInTheDocument()
    expect(screen.queryByText('pending')).not.toBeInTheDocument()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('shows an unauthorized state and stops polling on 401', async () => {
    const spy = vi
      .spyOn(api, 'getTask')
      .mockRejectedValue(new ApiError('invalid or missing API key', 401))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(screen.getByText('未授权访问任务')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /输入 API key 并重试/ })).toBeInTheDocument()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(spy).toHaveBeenCalledTimes(1)
  })

  it('surfaces a request failure, stops polling and lets the user retry', async () => {
    const spy = vi
      .spyOn(api, 'getTask')
      .mockRejectedValueOnce(new ApiError('backend boom', 500))
      .mockRejectedValueOnce(new ApiError('backend boom', 500))
      .mockRejectedValueOnce(new ApiError('backend boom', 500))
      .mockResolvedValue(task('pending'))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(screen.getByText('任务加载失败')).toBeInTheDocument()
    expect(screen.getByText('backend boom')).toBeInTheDocument()
    const calls = spy.mock.calls.length
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(spy).toHaveBeenCalledTimes(calls)
    fireEvent.click(screen.getByRole('button', { name: /重试/ }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(screen.getByText('demo mission')).toBeInTheDocument()
  })

  it('shows start failure reasons', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue(task('pending'))
    vi.spyOn(api, 'startTask').mockRejectedValue(new ApiError('sandbox unavailable', 500))
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /开始研究/ }))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText(/启动失败：sandbox unavailable/)).toBeInTheDocument()
  })

  it('shows the detailed 503 message when start fails on launch initialization', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue(task('pending'))
    vi.spyOn(api, 'startTask').mockRejectedValue(
      new ApiError('task launch failed: RuntimeError: docker daemon unavailable', 503),
    )
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /开始研究/ }))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(
      screen.getByText(/启动失败：task launch failed: RuntimeError: docker daemon unavailable/),
    ).toBeInTheDocument()
  })

  it('shows the detailed 503 message when resume fails on launch initialization', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue({ ...task('interrupted'), run: 1 })
    vi.spyOn(api, 'resumeTask').mockRejectedValue(
      new ApiError('task resume failed: OSError: state database is locked', 503),
    )
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /续跑/ }))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(
      screen.getByText(/续跑失败：task resume failed: OSError: state database is locked/),
    ).toBeInTheDocument()
  })

  it('offers a retry entry for retryable failed tasks and calls resume', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue({
      ...task('failed'),
      run: 1,
      error_retryable: true,
    })
    const resumeSpy = vi
      .spyOn(api, 'resumeTask')
      .mockResolvedValue({ ...task('running'), run: 2, error_retryable: false })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    const retry = screen.getByRole('button', { name: /重试/ })
    expect(retry).toBeInTheDocument()
    await act(async () => {
      fireEvent.click(retry)
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(resumeSpy).toHaveBeenCalledWith('t1')
  })

  it('explains the 409 conflict when backend rejects retry for a non-retryable failure', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue({
      ...task('failed'),
      run: 1,
      error_retryable: false,
    })
    vi.spyOn(api, 'resumeTask').mockRejectedValue(
      new ApiError('task failure is not retryable', 409),
    )
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByText('此失败不可重试')).toBeInTheDocument()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /重试/ }))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText(/无法重试：task failure is not retryable/)).toBeInTheDocument()
    expect(screen.getByText(/不可重试的失败/)).toBeInTheDocument()
  })

  it('requires a confirmation before cancelling a running task', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue(task('running'))
    const cancelSpy = vi.spyOn(api, 'cancelTask').mockResolvedValue({ status: 'cancelled' })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    fireEvent.click(screen.getByRole('button', { name: '中止' }))
    expect(cancelSpy).not.toHaveBeenCalled()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '确认中止' }))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(cancelSpy).toHaveBeenCalledWith('t1')
  })
})

describe('TaskDetail approvals (AW-15)', () => {
  it('shows a top-level approval banner with remaining time and jumps to the card', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue(task('running'))
    const approval: AgentEvent = {
      id: 'e1',
      task_id: 't1',
      type: 'approval.required',
      agent: 'coder',
      seq: 1,
      ts: new Date().toISOString(),
      payload: {
        approval_id: 'a1',
        tool_call_id: 'c1',
        name: 'sandbox.run_python',
        risk_level: 'high',
        arguments: { code: 'print(1)' },
        timeout_s: 300,
      },
    }
    useStreamStore.setState({ events: [approval] })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    const banner = screen.getByTestId('approval-banner')
    expect(banner).toHaveTextContent('等待审批')
    expect(banner).toHaveTextContent(/最早剩余时间 0[45]:\d\d|最早剩余时间 05:00/)
    fireEvent.click(screen.getByRole('button', { name: '前往审批' }))
    const card = document.getElementById('approval-a1')
    expect(card).not.toBeNull()
    expect(document.activeElement).toBe(card)
  })

  it('hides the notice once the approval is decided', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue(task('running'))
    useStreamStore.setState({
      events: [
        {
          id: 'e1',
          task_id: 't1',
          type: 'approval.required',
          agent: 'coder',
          seq: 1,
          ts: new Date().toISOString(),
          payload: { approval_id: 'a1', tool_call_id: 'c1', name: 'builtin.write_report' },
        },
        {
          id: 'e2',
          task_id: 't1',
          type: 'approval.decided',
          agent: 'coder',
          seq: 2,
          ts: new Date().toISOString(),
          payload: { approval_id: 'a1', decision: 'approved', operator: 'user' },
        },
      ],
    })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.queryByTestId('approval-banner')).not.toBeInTheDocument()
  })

  it('uses timeout_s from the approval event for the countdown', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue(task('running'))
    useStreamStore.setState({
      events: [
        {
          id: 'e1',
          task_id: 't1',
          type: 'approval.required',
          agent: 'coder',
          seq: 1,
          ts: new Date().toISOString(),
          payload: {
            approval_id: 'a1',
            tool_call_id: 'c1',
            name: 'builtin.write_report',
            timeout_s: 120,
          },
        },
      ],
    })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByTestId('approval-banner')).toHaveTextContent('最早剩余时间 02:00')
  })

  it('falls back to stats approval_timeout_s when the event omits timeout_s', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(['stats'], { approval_timeout_s: 180 })
    vi.spyOn(api, 'getTask').mockResolvedValue(task('running'))
    useStreamStore.setState({
      events: [
        {
          id: 'e1',
          task_id: 't1',
          type: 'approval.required',
          agent: 'coder',
          seq: 1,
          ts: new Date().toISOString(),
          payload: { approval_id: 'a1', tool_call_id: 'c1', name: 'builtin.write_report' },
        },
      ],
    })
    renderDetail(client)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByTestId('approval-banner')).toHaveTextContent('最早剩余时间 03:00')
  })
})

describe('TaskDetail mode-aware rendering (AW-19)', () => {
  it('does not show the fixed five research stages in single-agent mode', async () => {
    vi.spyOn(api, 'getTask').mockResolvedValue({ ...task('running'), mode: 'run' })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByRole('img', { name: /单 Agent 行车图/ })).toBeInTheDocument()
    expect(screen.queryByText('采集')).not.toBeInTheDocument()
    expect(screen.queryByText('评审')).not.toBeInTheDocument()
  })
})

describe('TaskDetail custom agent display', () => {
  it('shows the custom agent name and version snapshot in the task header', async () => {
    const snap = {
      definition_id: 'agent-1',
      version_id: 'v3',
      version: 3,
      name: '任务助手',
      description: '',
      icon: 'bot',
      category: 'general',
      builtin: false,
      preset_role: null,
      spec: {
        system_prompt: '提示词',
        model: { provider: 'deployment' as const, model: '', temperature: 0.7, max_tokens: null },
        tools: [],
        memory: { enabled: false, namespace: 'default' },
        max_steps: 20,
        token_budget: 200_000,
      },
    }
    vi.spyOn(api, 'getTask').mockResolvedValue({ ...task('completed'), mode: 'run', agent: snap })
    renderDetail()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50)
    })
    expect(screen.getByTestId('task-agent-usage')).toHaveTextContent('Agent · 任务助手 v3')
  })
})
