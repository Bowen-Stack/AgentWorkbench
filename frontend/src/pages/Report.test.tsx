import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../lib/api'
import type { Stats, Task, TaskResult } from '../lib/types'
import { Report } from './Report'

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

function task(overrides: Partial<Task> = {}): Task {
  return {
    id: 't1',
    title: '调研任务',
    goal: '完成某个调研目标',
    mode: 'research',
    status: 'completed',
    quality_status: 'not_evaluated',
    created_at: '2026-11-26T00:00:00Z',
    updated_at: '2026-11-26T00:00:00Z',
    ...overrides,
  }
}

function result(overrides: Partial<TaskResult> = {}): TaskResult {
  return {
    task_id: 't1',
    status: 'completed',
    quality_status: 'passed',
    markdown: '# 报告标题',
    review: null,
    results: [],
    artifacts: [],
    ...overrides,
  }
}

function renderReport() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/task/t1/report']}>
        <Routes>
          <Route path="/task/:id/report" element={<Report />} />
          <Route path="/task/:id" element={<p>task detail route</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('Report states (AW-16)', () => {
  it('shows a loading state while the report is pending', async () => {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockResolvedValue(task())
    vi.spyOn(api, 'getReport').mockReturnValue(new Promise(() => {}))
    renderReport()
    expect(await screen.findByText('报告加载中…')).toBeInTheDocument()
  })

  it('shows a not-found state when the task does not exist', async () => {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockRejectedValue(new ApiError('task not found', 404))
    vi.spyOn(api, 'getReport').mockRejectedValue(new ApiError('task not found', 404))
    renderReport()
    expect(await screen.findByText('任务不存在')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /返回任务列表/ })).toHaveAttribute('href', '/')
  })

  it('shows a not-ready state when the task exists but the report is 404', async () => {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockResolvedValue(task({ status: 'running' }))
    vi.spyOn(api, 'getReport').mockRejectedValue(new ApiError('report not found', 404))
    renderReport()
    expect(await screen.findByText('报告尚未生成')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /返回任务/ })).toHaveAttribute('href', '/task/t1')
  })

  it('shows a failure state with a retry button that reloads the report', async () => {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockResolvedValue(task())
    vi.spyOn(api, 'getReport')
      .mockRejectedValueOnce(new ApiError('gateway down', 502))
      .mockResolvedValue({ task_id: 't1', markdown: '# 报告标题\n\n正文内容' })
    vi.spyOn(api, 'getResult').mockResolvedValue(result())
    renderReport()
    expect(await screen.findByText('报告加载失败')).toBeInTheDocument()
    expect(screen.getByText('gateway down')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /重试/ }))
    expect(await screen.findByText('报告标题')).toBeInTheDocument()
  })
})

describe('Report content and actions (AW-16 / AW3-16)', () => {
  function mockFullReport() {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockResolvedValue(task({ goal: '完成某个调研目标' }))
    vi.spyOn(api, 'getReport').mockResolvedValue({
      task_id: 't1',
      markdown: '# 报告标题\n\n正文内容',
    })
    vi.spyOn(api, 'getResult').mockResolvedValue(
      result({
        quality_status: 'failed',
        review: { rounds: 2, approved: false, comments: '引用不足需要补充' },
        results: [
          {
            subtask_id: 's1',
            agent: 'researcher',
            summary: '摘要',
            content: '内容',
            citations: [
              {
                url: 'https://example.com/a',
                excerpt: '原文摘录',
                verified: true,
              },
            ],
          },
        ],
        artifacts: ['report/v1.md'],
      }),
    )
  }

  it('renders goal, quality verdict, review comments, citations and artifacts', async () => {
    mockFullReport()
    renderReport()
    expect(await screen.findByText('报告标题')).toBeInTheDocument()
    expect(screen.getByText('完成某个调研目标')).toBeInTheDocument()
    expect(await screen.findByText('质量结论')).toBeInTheDocument()
    expect(await screen.findByText('评审未通过')).toBeInTheDocument()
    expect(screen.getByText('评审意见')).toBeInTheDocument()
    expect(screen.getByText(/引用不足需要补充/)).toBeInTheDocument()
    expect(screen.getByText(/引用列表（1）/)).toBeInTheDocument()
    const citationLink = screen.getByRole('link', { name: 'https://example.com/a' })
    expect(citationLink).toHaveAttribute('href', 'https://example.com/a')
    expect(citationLink).toHaveAttribute('target', '_blank')
    expect(citationLink).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.getByText('原文摘录')).toBeInTheDocument()
    expect(screen.getByText(/引用已验证/)).toBeInTheDocument()
    expect(screen.getByText('report/v1.md')).toBeInTheDocument()
  })

  it('copies the markdown to the clipboard', async () => {
    mockFullReport()
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })
    renderReport()
    await screen.findByText('报告标题')
    await screen.findByText('评审未通过')
    fireEvent.click(screen.getByRole('button', { name: '复制 Markdown' }))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('# 报告标题\n\n正文内容'))
    expect(await screen.findByText('已复制到剪贴板')).toBeInTheDocument()
  })

  it('downloads the markdown and the trace', async () => {
    mockFullReport()
    vi.spyOn(api, 'getTraceText').mockResolvedValue('{"seq":1}\n')
    const createObjectURL = vi.fn(() => 'blob:mock')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', {
      value: createObjectURL,
      configurable: true,
    })
    Object.defineProperty(URL, 'revokeObjectURL', {
      value: revokeObjectURL,
      configurable: true,
    })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    renderReport()
    await screen.findByText('报告标题')
    await screen.findByText('评审未通过')
    fireEvent.click(screen.getByRole('button', { name: '下载 Markdown' }))
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(click).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: '下载轨迹' }))
    await waitFor(() => expect(createObjectURL).toHaveBeenCalledTimes(2))
    expect(api.getTraceText).toHaveBeenCalledWith('t1')
    expect(revokeObjectURL).toHaveBeenCalledTimes(2)
  })

  it('renders a single-agent flow review instead of the five research stages', async () => {
    mockFullReport()
    vi.spyOn(api, 'getTask').mockResolvedValue(task({ mode: 'run' }))
    renderReport()
    expect(await screen.findByText(/流程回顾 · 单 Agent 循环/)).toBeInTheDocument()
    expect(screen.getByRole('img', { name: /单 Agent 行车图/ })).toBeInTheDocument()
    expect(screen.getByText(/流程回顾 · 单 Agent 循环/)).toBeInTheDocument()
    expect(screen.queryByText(/规划 → 采集 → 执行 → 评审 → 定稿/)).not.toBeInTheDocument()
    expect(screen.queryByText('采集')).not.toBeInTheDocument()
  })

  it('sanitizes external markdown images and never leaks react-markdown props to the DOM', async () => {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockResolvedValue(task())
    vi.spyOn(api, 'getReport').mockResolvedValue({
      task_id: 't1',
      markdown:
        '![外链](https://evil.example/p.png)\n\n![同源](/local.png)\n\n![内联](data:image/png;base64,AAAA)',
    })
    vi.spyOn(api, 'getResult').mockResolvedValue(result())
    renderReport()
    const external = await screen.findByAltText('外链')
    expect(external.getAttribute('src')).toBe('')
    const local = screen.getByAltText('同源')
    expect(local).toHaveAttribute('src', '/local.png')
    expect(screen.getByAltText('内联')).toHaveAttribute('src', 'data:image/png;base64,AAAA')
    for (const img of [external, local]) {
      expect(img.hasAttribute('node')).toBe(false)
    }
  })

  it('aligns image whitelist with CSP: rejects blob: and protocol-relative sources', async () => {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockResolvedValue(task())
    vi.spyOn(api, 'getReport').mockResolvedValue({
      task_id: 't1',
      markdown:
        '![blob](blob:https://example.com/1)\n\n![协议相对](//evil.example/p.png)\n\n![相对](images/p.png)',
    })
    vi.spyOn(api, 'getResult').mockResolvedValue(result())
    renderReport()
    expect((await screen.findByAltText('blob')).getAttribute('src')).toBe('')
    expect(screen.getByAltText('协议相对').getAttribute('src')).toBe('')
    expect(screen.getByAltText('相对')).toHaveAttribute('src', 'images/p.png')
  })

  it('opens external markdown links in a new tab with safe rel attributes', async () => {
    vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
    vi.spyOn(api, 'getTask').mockResolvedValue(task())
    vi.spyOn(api, 'getReport').mockResolvedValue({
      task_id: 't1',
      markdown: '[来源](https://example.com/source)',
    })
    vi.spyOn(api, 'getResult').mockResolvedValue(result())
    renderReport()
    const link = await screen.findByRole('link', { name: '来源' })
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it('exports auditable replay steps for the task', async () => {
    mockFullReport()
    const replay = {
      task_id: 't1',
      exported_at: '2026-12-20T00:00:00Z',
      task: task(),
      steps: [],
      summary: { model_calls: 0, tool_calls: 0, tokens: 0 },
    }
    const replaySpy = vi.spyOn(api, 'getReplay').mockResolvedValue(replay)
    const createObjectURL = vi.fn(() => 'blob:mock')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    renderReport()
    await screen.findByText('报告标题')
    await screen.findByText('评审未通过')
    fireEvent.click(screen.getByRole('button', { name: '导出执行步骤' }))
    await waitFor(() => expect(replaySpy).toHaveBeenCalledWith('t1'))
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).toHaveBeenCalledTimes(1)
  })
})

it('shows the same mock-mode warning banner on the report page', async () => {
  vi.spyOn(api, 'getStats').mockResolvedValue({ ...EMPTY_STATS, mock_llm: true })
  vi.spyOn(api, 'getTask').mockResolvedValue(task())
  vi.spyOn(api, 'getReport').mockResolvedValue({ task_id: 't1', markdown: '# 报告标题' })
  vi.spyOn(api, 'getResult').mockResolvedValue(result())
  renderReport()
  expect(await screen.findByTestId('mock-mode-banner')).toHaveTextContent('演示数据')
})

it('shows the snapshotted custom agent name and version on the report page', async () => {
  const snap = {
    definition_id: 'agent-1',
    version_id: 'v2',
    version: 2,
    name: '报告助手',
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
  vi.spyOn(api, 'getStats').mockResolvedValue(EMPTY_STATS)
  vi.spyOn(api, 'getTask').mockResolvedValue(task({ agent: snap }))
  vi.spyOn(api, 'getReport').mockResolvedValue({ task_id: 't1', markdown: '# 报告标题' })
  vi.spyOn(api, 'getResult').mockResolvedValue(result())
  renderReport()
  expect(await screen.findByTestId('task-agent-usage')).toHaveTextContent('Agent · 报告助手 v2')
})
