import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import type { Stats, Task } from '../lib/types'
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

function makeTask(overrides: Partial<Task>): Task {
  return {
    id: 't1',
    title: '调研任务',
    goal: '调研',
    mode: 'research',
    status: 'completed',
    quality_status: 'not_evaluated',
    created_at: '2026-11-26T00:00:00Z',
    updated_at: '2026-11-26T00:00:00Z',
    ...overrides,
  }
}

describe('TaskList task flow (AW-17)', () => {
  it('starts a newly created task automatically and matches copy to the selected mode', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    const task = makeTask({ status: 'pending' })
    const createSpy = vi.spyOn(api, 'createTask').mockResolvedValue(task)
    const startSpy = vi.spyOn(api, 'startTask').mockResolvedValue({ ...task, status: 'running' })
    renderTaskList()
    fireEvent.change(screen.getByLabelText('任务模式'), { target: { value: 'run' } })
    expect(screen.getByRole('button', { name: '创建并开始单 Agent 任务' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /开始研究任务/ })).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('研究目标'), { target: { value: '分析一份数据' } })
    fireEvent.click(screen.getByRole('button', { name: '创建并开始单 Agent 任务' }))
    await waitFor(() =>
      expect(createSpy).toHaveBeenCalledWith({
        title: '分析一份数据',
        goal: '分析一份数据',
        mode: 'run',
      }),
    )
    await waitFor(() => expect(startSpy).toHaveBeenCalledWith('t1'))
    vi.restoreAllMocks()
  })

  it('deletes a finished task only after a second confirmation', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([makeTask({ id: 'done1', title: '已结束任务' })])
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    const deleteSpy = vi.spyOn(api, 'deleteTask').mockResolvedValue({ status: 'deleted' })
    renderTaskList()
    await waitFor(() => expect(screen.getByText('已结束任务')).toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: '删除任务 已结束任务' }))
    expect(deleteSpy).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('done1'))
    vi.restoreAllMocks()
  })

  it('offers delete for interrupted and pending tasks, but not running ones', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([
      makeTask({ id: 'int1', title: '已中断任务', status: 'interrupted' }),
      makeTask({ id: 'pend1', title: '待启动任务', status: 'pending' }),
      makeTask({ id: 'run1', title: '运行中任务', status: 'running' }),
    ])
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    const deleteSpy = vi.spyOn(api, 'deleteTask').mockResolvedValue({ status: 'deleted' })
    renderTaskList()
    await waitFor(() => expect(screen.getByText('已中断任务')).toBeInTheDocument())
    expect(screen.getByRole('button', { name: '删除任务 已中断任务' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '删除任务 待启动任务' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '删除任务 运行中任务' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '删除任务 已中断任务' }))
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('int1'))
    vi.restoreAllMocks()
  })

  it('sends filter and sort parameters to the server instead of filtering locally', async () => {
    const research = makeTask({
      id: 'r1',
      title: '多 Agent 调研',
      mode: 'research',
      created_at: '2026-11-26T02:00:00Z',
    })
    const single = makeTask({
      id: 's1',
      title: '单 Agent 执行',
      mode: 'run',
      created_at: '2026-11-26T01:00:00Z',
    })
    const listSpy = vi.spyOn(api, 'listTasks').mockImplementation(async (params) => {
      if (params?.mode === 'run') return [single]
      if (params?.status === 'completed') return [single]
      return [research, single]
    })
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    renderTaskList()
    await waitFor(() => expect(screen.getByText('多 Agent 调研')).toBeInTheDocument())
    expect(listSpy).toHaveBeenCalledWith({
      limit: 50,
      offset: 0,
      sort: 'created_desc',
    })
    expect(screen.getByTestId('filter-scope-note')).toHaveTextContent('由服务端处理')
    expect(screen.getByRole('columnheader', { name: '操作' })).toHaveAttribute('scope', 'col')

    fireEvent.click(screen.getByRole('button', { name: '单 Agent (run)' }))
    await waitFor(() =>
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({ mode: 'run', sort: 'created_desc' }),
      ),
    )
    await waitFor(() => expect(screen.getByText('单 Agent 执行')).toBeInTheDocument())
    expect(screen.queryByText('多 Agent 调研')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '已完成' }))
    await waitFor(() =>
      expect(listSpy).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'completed', sort: 'created_desc' }),
      ),
    )

    fireEvent.click(screen.getByRole('button', { name: /创建时间/ }))
    await waitFor(() =>
      expect(listSpy).toHaveBeenCalledWith(expect.objectContaining({ sort: 'created_asc' })),
    )
    vi.restoreAllMocks()
  })
})

describe('TaskList custom agent selection', () => {
  it('sends agent_id for single-agent mode and role_agents for research mode', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'listAgents').mockResolvedValue({
      presets: [],
      custom: [
        {
          id: 'pub1',
          name: '已发布助手',
          description: '测试',
          icon: 'bot',
          category: 'general',
          builtin: false,
          preset_role: null,
          published_version: 1,
          published_version_id: 'v1',
          latest_version: 1,
          draft_version: null,
          has_unpublished_changes: false,
          created_at: '2026-12-20T00:00:00Z',
          updated_at: '2026-12-20T00:00:00Z',
        },
        {
          id: 'draft1',
          name: '未发布草稿',
          description: '不应出现在选择列表',
          icon: 'bot',
          category: 'general',
          builtin: false,
          preset_role: null,
          published_version: null,
          published_version_id: null,
          latest_version: 1,
          draft_version: 1,
          has_unpublished_changes: true,
          created_at: '2026-12-20T00:00:00Z',
          updated_at: '2026-12-20T00:00:00Z',
        },
      ],
    })
    const task = makeTask({ id: 'agent-task', status: 'pending', mode: 'run' })
    const createSpy = vi.spyOn(api, 'createTask').mockResolvedValue(task)
    vi.spyOn(api, 'startTask').mockResolvedValue({ ...task, status: 'running' })
    renderTaskList()
    fireEvent.change(screen.getByLabelText('任务模式'), { target: { value: 'run' } })
    await waitFor(() =>
      expect(screen.getByLabelText('Agent 定义').querySelectorAll('option')).toHaveLength(2),
    )
    expect(screen.queryByText(/未发布草稿/)).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Agent 定义'), { target: { value: 'pub1' } })
    fireEvent.change(screen.getByLabelText('研究目标'), { target: { value: '用自定义助手回答' } })
    fireEvent.click(screen.getByRole('button', { name: '创建并开始单 Agent 任务' }))
    await waitFor(() =>
      expect(createSpy).toHaveBeenCalledWith({
        title: '用自定义助手回答',
        goal: '用自定义助手回答',
        mode: 'run',
        agent_id: 'pub1',
      }),
    )

    createSpy.mockClear()
    fireEvent.change(screen.getByLabelText('任务模式'), { target: { value: 'research' } })
    fireEvent.change(screen.getByLabelText('调研 Researcher Agent'), { target: { value: 'pub1' } })
    fireEvent.change(screen.getByLabelText('评审 Reviewer Agent'), { target: { value: 'pub1' } })
    fireEvent.change(screen.getByLabelText('研究目标'), { target: { value: '多 Agent 研究' } })
    fireEvent.click(screen.getByRole('button', { name: '创建并开始研究任务' }))
    await waitFor(() =>
      expect(createSpy).toHaveBeenCalledWith({
        title: '多 Agent 研究',
        goal: '多 Agent 研究',
        mode: 'research',
        role_agents: {
          researcher: { agent_id: 'pub1' },
          reviewer: { agent_id: 'pub1' },
        },
      }),
    )
    vi.restoreAllMocks()
  })
})
