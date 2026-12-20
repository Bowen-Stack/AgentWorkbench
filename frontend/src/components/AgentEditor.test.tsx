import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import type {
  AgentContent,
  AgentDetail,
  AgentEvent,
  AgentRuntimeInfo,
  AgentToolInfo,
  AgentVersion,
} from '../lib/types'
import { AgentEditor } from './AgentEditor'

const CONTENT: AgentContent = {
  name: '研究助手',
  description: '测试描述',
  icon: 'bot',
  category: 'general',
  spec: {
    system_prompt: '你是一个简洁的助手。',
    model: { provider: 'deployment', model: '', temperature: 0.2, max_tokens: null },
    tools: ['builtin.list_artifacts'],
    memory: { enabled: false, namespace: 'default' },
    max_steps: 6,
    token_budget: 5000,
  },
}

const TOOLS: AgentToolInfo[] = [
  {
    name: 'builtin.list_artifacts',
    description: '列举产物',
    risk: 'low',
    category: 'builtin',
    custom_accessible: true,
  },
  {
    name: 'sandbox.run_python',
    description: '运行 Python',
    risk: 'high',
    category: 'sandbox',
    custom_accessible: true,
  },
]

const RUNTIME: AgentRuntimeInfo = {
  provider: 'openai',
  model: 'gpt-4o-mini',
  providers: ['openai'],
  mock_mode: true,
}

function version(overrides: Partial<AgentVersion>): AgentVersion {
  return {
    id: 'v1',
    agent_id: 'a1',
    version: 1,
    status: 'published',
    content: CONTENT,
    created_at: '2026-12-20T10:00:00Z',
    published_at: '2026-12-20T10:00:00Z',
    ...overrides,
  }
}

function detail(overrides: Partial<AgentDetail> = {}): AgentDetail {
  const v1 = version({ id: 'v1', version: 1, status: 'published' })
  const v2 = version({ id: 'v2', version: 2, status: 'published' })
  const v3 = version({
    id: 'v3',
    version: 3,
    status: 'draft',
    published_at: null,
    content: {
      ...CONTENT,
      name: '研究助手（草稿）',
      spec: { ...CONTENT.spec, system_prompt: '草稿提示词' },
    },
  })
  return {
    id: 'a1',
    name: v3.content.name,
    description: v3.content.description,
    icon: v3.content.icon,
    category: v3.content.category,
    builtin: false,
    preset_role: null,
    published_version: 2,
    published_version_id: 'v2',
    latest_version: 3,
    draft_version: 3,
    has_unpublished_changes: true,
    created_at: '2026-12-20T10:00:00Z',
    updated_at: '2026-12-20T11:00:00Z',
    published: v2,
    draft: v3,
    versions: [v3, v2, v1],
    ...overrides,
  }
}

function renderEditor(props: Partial<Parameters<typeof AgentEditor>[0]> = {}) {
  const onSaved = vi.fn()
  const onClose = vi.fn()
  const utils = render(
    <AgentEditor
      agent={null}
      tools={TOOLS}
      runtime={RUNTIME}
      onSaved={onSaved}
      onClose={onClose}
      {...props}
    />,
  )
  return { ...utils, onSaved, onClose }
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('AgentEditor', () => {
  it('creates a new agent from a template and warns about suspected secrets', async () => {
    const createSpy = vi.spyOn(api, 'createAgent').mockResolvedValue(
      detail({
        published_version: null,
        published_version_id: null,
        published: null,
        draft: version({ id: 'v1', version: 1, status: 'draft', published_at: null }),
        versions: [version({ id: 'v1', version: 1, status: 'draft', published_at: null })],
        draft_version: 1,
      }),
    )
    const fakeKey = `sk-${'a'.repeat(24)}`
    const { onSaved } = renderEditor({
      template: {
        ...CONTENT,
        name: '预设副本',
        spec: { ...CONTENT.spec, system_prompt: `提示词中包含 ${fakeKey}` },
      },
    })
    expect(screen.getByText(/基于模板新建/)).toBeInTheDocument()
    expect(screen.getByTestId('secret-warning')).toHaveTextContent('疑似包含密钥')
    expect(screen.getByTestId('secret-warning')).not.toHaveTextContent(fakeKey)

    expect(screen.getByLabelText('名称')).toHaveValue('预设副本')
    fireEvent.change(screen.getByLabelText('名称'), { target: { value: '我的助手' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1))
    const payload = createSpy.mock.calls[0][0]
    expect(payload.name).toBe('我的助手')
    expect(payload.spec?.tools).toEqual(['builtin.list_artifacts'])
    expect(payload.spec?.system_prompt).toContain(fakeKey)
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(screen.getByRole('status')).toHaveTextContent('已保存草稿 v1')
  })

  it('creates and publishes a new agent in one flow', async () => {
    const created = detail({
      published_version: null,
      published_version_id: null,
      published: null,
      draft: version({ id: 'v1', version: 1, status: 'draft', published_at: null }),
      draft_version: 1,
      versions: [version({ id: 'v1', version: 1, status: 'draft', published_at: null })],
    })
    const published = detail({ published_version: 1, published_version_id: 'v1' })
    const createSpy = vi.spyOn(api, 'createAgent').mockResolvedValue(created)
    const publishSpy = vi.spyOn(api, 'publishAgent').mockResolvedValue(published)
    renderEditor({
      template: {
        ...CONTENT,
        spec: { ...CONTENT.spec, tools: ['builtin.list_artifacts', 'sandbox.run_python'] },
      },
    })
    fireEvent.click(screen.getByRole('button', { name: '发布草稿' }))
    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(publishSpy).toHaveBeenCalledWith('a1', 'v1'))
    expect(screen.getByRole('status')).toHaveTextContent('已发布版本 v1')
    expect(screen.getByText(/高风险 · 需人工审批/)).toBeInTheDocument()
  })

  it('validates numeric fields before calling the API', async () => {
    const createSpy = vi.spyOn(api, 'createAgent')
    renderEditor({
      template: { ...CONTENT, name: 'A', spec: { ...CONTENT.spec, system_prompt: 'x' } },
    })
    fireEvent.change(screen.getByLabelText('最大步数（1–200）'), { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('最大步数必须是 1–200 之间的整数')
    expect(createSpy).not.toHaveBeenCalled()
  })

  it('edits an existing agent, publishes its draft, publishes a specific version and rolls back', async () => {
    const agent = detail()
    const updateSpy = vi.spyOn(api, 'updateAgent').mockResolvedValue(agent)
    const publishSpy = vi.spyOn(api, 'publishAgent').mockResolvedValue(
      detail({
        published_version: 3,
        published_version_id: 'v3',
        draft: null,
        draft_version: null,
      }),
    )
    const rollbackSpy = vi
      .spyOn(api, 'rollbackAgent')
      .mockResolvedValue(detail({ published_version: 4, published_version_id: 'v4' }))
    const { onSaved } = renderEditor({ agent })
    expect(screen.getByLabelText('系统提示词')).toHaveValue('草稿提示词')

    // 未修改时直接发布现有草稿（不产生额外草稿版本）
    fireEvent.click(screen.getByRole('button', { name: '发布草稿' }))
    await waitFor(() => expect(publishSpy).toHaveBeenCalledWith('a1', 'v3'))
    expect(updateSpy).not.toHaveBeenCalled()

    // 修改后保存草稿
    fireEvent.change(screen.getByLabelText('名称'), { target: { value: '更新名称' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1))
    expect(updateSpy.mock.calls[0][0]).toBe('a1')
    expect(updateSpy.mock.calls[0][1].name).toBe('更新名称')

    // 版本历史：发布草稿版本
    publishSpy.mockClear()
    fireEvent.click(screen.getByRole('button', { name: '发布此草稿' }))
    await waitFor(() => expect(publishSpy).toHaveBeenCalledWith('a1', 'v3'))

    // 历史版本回滚
    fireEvent.click(screen.getByRole('button', { name: '回滚到此版本' }))
    await waitFor(() => expect(rollbackSpy).toHaveBeenCalledWith('a1', 1))
    expect(onSaved).toHaveBeenCalled()
    expect(screen.getByText(/已回滚/)).toBeInTheDocument()
  })

  it('streams a dry-run conversation with tool calls and reports completion', async () => {
    const agent = detail()
    const events: AgentEvent[] = [
      {
        id: 'e1',
        task_id: 'dryrun-1',
        type: 'agent.stream',
        agent: 'supervisor',
        payload: { delta: '你好，' },
        seq: 1,
        ts: '2026-12-20T10:00:00Z',
      },
      {
        id: 'e2',
        task_id: 'dryrun-1',
        type: 'agent.stream',
        agent: 'supervisor',
        payload: { delta: '我是助手。' },
        seq: 2,
        ts: '2026-12-20T10:00:01Z',
      },
      {
        id: 'e3',
        task_id: 'dryrun-1',
        type: 'tool.called',
        agent: 'supervisor',
        payload: { tool_call_id: 'c1', name: 'builtin.list_artifacts', arguments: {} },
        seq: 3,
        ts: '2026-12-20T10:00:02Z',
      },
      {
        id: 'e4',
        task_id: 'dryrun-1',
        type: 'tool.result',
        agent: 'supervisor',
        payload: { tool_call_id: 'c1', name: 'builtin.list_artifacts', result: '(empty)' },
        seq: 4,
        ts: '2026-12-20T10:00:03Z',
      },
      {
        id: 'e4b',
        task_id: 'dryrun-1',
        type: 'tool.called',
        agent: 'supervisor',
        payload: { tool_call_id: 'c2', name: 'sandbox.run_python', arguments: { code: '1' } },
        seq: 45,
        ts: '2026-12-20T10:00:03Z',
      },
      {
        id: 'e5',
        task_id: 'dryrun-1',
        type: 'tool.failed',
        agent: 'supervisor',
        payload: {
          tool_call_id: 'c2',
          name: 'sandbox.run_python',
          error: 'approval timeout: call skipped',
        },
        seq: 5,
        ts: '2026-12-20T10:00:04Z',
      },
      {
        id: 'e6',
        task_id: 'dryrun-1',
        type: 'task.completed',
        agent: null,
        payload: { output: '你好，我是助手。' },
        seq: 6,
        ts: '2026-12-20T10:00:05Z',
      },
    ]
    const drySpy = vi.spyOn(api, 'dryRunAgent').mockImplementation(async (_id, _body, onEvent) => {
      for (const event of events) onEvent(event)
    })
    renderEditor({ agent })
    expect(screen.getByLabelText('试运行版本')).toHaveValue('v3')
    fireEvent.change(screen.getByLabelText('试运行消息'), { target: { value: '你好' } })
    fireEvent.click(screen.getByRole('button', { name: '开始试运行' }))
    await waitFor(() => expect(drySpy).toHaveBeenCalledTimes(1))
    expect(drySpy.mock.calls[0][0]).toBe('a1')
    expect(drySpy.mock.calls[0][1]).toEqual({ message: '你好', version_id: 'v3' })
    expect(await screen.findByLabelText('试运行输出')).toHaveTextContent('你好，我是助手。')
    expect(screen.getByText('状态：已完成')).toBeInTheDocument()
    const toolItems = screen.getAllByTestId('dry-run-tool')
    expect(toolItems[0]).toHaveTextContent('builtin.list_artifacts')
    expect(toolItems[0]).toHaveTextContent('成功')
    expect(toolItems[1]).toHaveTextContent('失败')
    expect(toolItems[1]).toHaveTextContent('approval timeout: call skipped')
  })

  it('shows approve and reject buttons for high-risk tool calls in a dry-run', async () => {
    const agent = detail()
    const controls: { emit?: (event: AgentEvent) => void; finish?: () => void } = {}
    const approvalSpy = vi
      .spyOn(api, 'approveDryRun')
      .mockResolvedValueOnce({ status: 'ok' })
      .mockResolvedValueOnce({ status: 'ok' })
    vi.spyOn(api, 'dryRunAgent').mockImplementation(
      async (_id, _body, onEvent) =>
        new Promise<void>((resolve) => {
          controls.emit = onEvent
          controls.finish = resolve
          onEvent({
            id: 'e1',
            task_id: 'dryrun-9',
            type: 'approval.required',
            agent: 'supervisor',
            payload: {
              approval_id: 'appr-1',
              tool_call_id: 'c1',
              name: 'sandbox.run_python',
              risk_level: 'high',
              arguments: { code: 'print(1)' },
              timeout_s: 30,
            },
            seq: 1,
            ts: '2026-12-20T10:00:00Z',
          })
          onEvent({
            id: 'e2',
            task_id: 'dryrun-9',
            type: 'approval.required',
            agent: 'supervisor',
            payload: {
              approval_id: 'appr-2',
              tool_call_id: 'c2',
              name: 'builtin.write_report',
              risk_level: 'high',
              arguments: { content: 'x' },
              timeout_s: 30,
            },
            seq: 2,
            ts: '2026-12-20T10:00:01Z',
          })
        }),
    )
    renderEditor({ agent })
    fireEvent.change(screen.getByLabelText('试运行消息'), { target: { value: '运行代码' } })
    fireEvent.click(screen.getByRole('button', { name: '开始试运行' }))
    expect(await screen.findByTestId('dry-run-approvals')).toBeInTheDocument()
    const codeGroup = screen.getByRole('group', { name: '试运行审批 sandbox.run_python' })
    expect(codeGroup).toHaveTextContent('print(1)')
    fireEvent.click(within(codeGroup).getByRole('button', { name: '批准' }))
    await waitFor(() =>
      expect(approvalSpy).toHaveBeenCalledWith('a1', 'dryrun-9', 'appr-1', 'approve'),
    )
    await waitFor(() =>
      expect(screen.queryByRole('group', { name: '试运行审批 sandbox.run_python' })).toBeNull(),
    )
    const reportGroup = screen.getByRole('group', { name: '试运行审批 builtin.write_report' })
    fireEvent.click(within(reportGroup).getByRole('button', { name: '拒绝' }))
    await waitFor(() =>
      expect(approvalSpy).toHaveBeenCalledWith('a1', 'dryrun-9', 'appr-2', 'reject'),
    )
    await waitFor(() => expect(screen.queryByTestId('dry-run-approvals')).toBeNull())

    controls.emit?.({
      id: 'e3',
      task_id: 'dryrun-9',
      type: 'task.completed',
      agent: null,
      payload: { output: '完成' },
      seq: 3,
      ts: '2026-12-20T10:00:02Z',
    })
    controls.finish?.()
    await waitFor(() => expect(screen.getByText('状态：已完成')).toBeInTheDocument())
  })

  it('reports dry-run approval submission failures and keeps the approval pending', async () => {
    const agent = detail()
    const controls: { finish?: () => void } = {}
    vi.spyOn(api, 'dryRunAgent').mockImplementation(
      async (_id, _body, onEvent) =>
        new Promise<void>((resolve) => {
          controls.finish = resolve
          onEvent({
            id: 'e1',
            task_id: 'dryrun-10',
            type: 'approval.required',
            agent: 'supervisor',
            payload: {
              approval_id: 'appr-3',
              tool_call_id: 'c1',
              name: 'sandbox.run_python',
              risk_level: 'high',
              arguments: {},
              timeout_s: 30,
            },
            seq: 1,
            ts: '2026-12-20T10:00:00Z',
          })
        }),
    )
    vi.spyOn(api, 'approveDryRun').mockRejectedValueOnce(new Error('approval expired'))
    renderEditor({ agent })
    fireEvent.change(screen.getByLabelText('试运行消息'), { target: { value: '运行代码' } })
    fireEvent.click(screen.getByRole('button', { name: '开始试运行' }))
    const group = await screen.findByRole('group', { name: '试运行审批 sandbox.run_python' })
    fireEvent.click(within(group).getByRole('button', { name: '批准' }))
    expect(await screen.findByText(/审批提交失败：approval expired/)).toBeInTheDocument()
    expect(screen.getByRole('group', { name: '试运行审批 sandbox.run_python' })).toBeInTheDocument()
    expect(within(group).getByRole('button', { name: '批准' })).not.toBeDisabled()
    controls.finish?.()
  })

  it('can stop an in-flight dry-run', async () => {
    const agent = detail()
    vi.spyOn(api, 'dryRunAgent').mockImplementation(
      (_id, _body, _onEvent, signal) =>
        new Promise<void>((_resolve, reject) => {
          signal?.addEventListener('abort', () => {
            reject(new DOMException('Aborted', 'AbortError'))
          })
        }),
    )
    renderEditor({ agent })
    fireEvent.change(screen.getByLabelText('试运行消息'), { target: { value: '长任务' } })
    fireEvent.click(screen.getByRole('button', { name: '开始试运行' }))
    expect(await screen.findByRole('button', { name: '停止' })).toBeInTheDocument()
    expect(screen.getByText('状态：运行中')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '停止' }))
    await waitFor(() => expect(screen.getByText('状态：已停止')).toBeInTheDocument())
  })

  it('shows a hint instead of the dry-run form for an unsaved agent', () => {
    renderEditor({ template: CONTENT })
    expect(screen.getByTestId('dry-run-panel')).toHaveTextContent('保存草稿后即可试运行')
  })
})
