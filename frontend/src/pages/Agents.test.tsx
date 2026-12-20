import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../lib/api'
import type {
  AgentContent,
  AgentDetail,
  AgentListResponse,
  AgentRuntimeInfo,
  AgentSummary,
  AgentToolInfo,
} from '../lib/types'
import { Agents } from './Agents'

const CONTENT: AgentContent = {
  name: '自定义助手',
  description: '回答日常问题',
  icon: 'bot',
  category: 'general',
  spec: {
    system_prompt: '你是一个简洁的助手。',
    model: { provider: 'deployment', model: '', temperature: 0.7, max_tokens: null },
    tools: [],
    memory: { enabled: false, namespace: 'default' },
    max_steps: 20,
    token_budget: 200_000,
  },
}

const PRESET: AgentSummary = {
  id: 'preset-coder',
  name: 'Coder 编码',
  description: '离线分析',
  icon: 'coder',
  category: 'preset',
  builtin: true,
  preset_role: 'coder',
  published_version: 1,
  published_version_id: 'preset-coder-v1',
  latest_version: 1,
  draft_version: null,
  has_unpublished_changes: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const CUSTOM: AgentSummary = {
  id: 'a1',
  name: '研究助手',
  description: '带发布与草稿',
  icon: 'bot',
  category: 'general',
  builtin: false,
  preset_role: null,
  published_version: 1,
  published_version_id: 'v1',
  latest_version: 2,
  draft_version: 2,
  has_unpublished_changes: true,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-20T11:00:00Z',
}

const DRAFT_CUSTOM: AgentSummary = {
  ...CUSTOM,
  id: 'a2',
  name: '草稿助手',
  published_version: null,
  published_version_id: null,
  latest_version: 1,
  draft_version: 1,
  has_unpublished_changes: true,
}

const AGENTS: AgentListResponse = { presets: [PRESET], custom: [CUSTOM, DRAFT_CUSTOM] }

const TOOLS: AgentToolInfo[] = [
  {
    name: 'builtin.list_artifacts',
    description: '列举产物',
    risk: 'low',
    category: 'builtin',
    custom_accessible: true,
  },
]

const RUNTIME: AgentRuntimeInfo = {
  provider: 'openai',
  model: 'gpt-4o-mini',
  providers: ['openai'],
  mock_mode: true,
}

function detail(overrides: Partial<AgentDetail> = {}): AgentDetail {
  const v1 = {
    id: 'v1',
    agent_id: 'a1',
    version: 1,
    status: 'published' as const,
    content: CONTENT,
    created_at: '2026-12-20T10:00:00Z',
    published_at: '2026-12-20T10:00:00Z',
  }
  return {
    id: 'a1',
    name: CONTENT.name,
    description: CONTENT.description,
    icon: CONTENT.icon,
    category: CONTENT.category,
    builtin: false,
    preset_role: null,
    published_version: 1,
    published_version_id: 'v1',
    latest_version: 1,
    draft_version: null,
    has_unpublished_changes: false,
    created_at: '2026-12-20T10:00:00Z',
    updated_at: '2026-12-20T10:00:00Z',
    published: v1,
    draft: null,
    versions: [v1],
    ...overrides,
  }
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Agents />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function mockLoad() {
  const listSpy = vi.spyOn(api, 'listAgents').mockResolvedValue(AGENTS)
  vi.spyOn(api, 'listAgentTools').mockResolvedValue(TOOLS)
  vi.spyOn(api, 'getAgentRuntime').mockResolvedValue(RUNTIME)
  return listSpy
}

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('Agents page', () => {
  it('separates presets and custom agents and shows version status', async () => {
    mockLoad()
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Agent 管理' })).toBeInTheDocument()
    expect(await screen.findByText('Coder 编码')).toBeInTheDocument()
    expect(screen.getByText('研究助手')).toBeInTheDocument()
    expect(screen.getByText('草稿助手')).toBeInTheDocument()
    expect(screen.getByText('已发布 v1 · 草稿 v2')).toBeInTheDocument()
    expect(screen.getByText('草稿 v1（未发布）')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: '内置预设' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: '自定义 Agent' })).toBeInTheDocument()
    expect(screen.getByText('只读 · 发布 v1')).toBeInTheDocument()
  })

  it('creates a new agent from blank via the editor', async () => {
    mockLoad()
    const created = detail({
      id: 'new1',
      name: '新助手',
      description: '',
      published_version: null,
      published_version_id: null,
      published: null,
      draft_version: 1,
      latest_version: 1,
      has_unpublished_changes: true,
      draft: {
        id: 'd1',
        agent_id: 'new1',
        version: 1,
        status: 'draft',
        content: { ...CONTENT, name: '新助手', description: '' },
        created_at: '2026-12-20T12:00:00Z',
        published_at: null,
      },
      versions: [
        {
          id: 'd1',
          agent_id: 'new1',
          version: 1,
          status: 'draft',
          content: { ...CONTENT, name: '新助手', description: '' },
          created_at: '2026-12-20T12:00:00Z',
          published_at: null,
        },
      ],
    })
    const createSpy = vi.spyOn(api, 'createAgent').mockResolvedValue(created)
    renderPage()
    await screen.findByText('Coder 编码')
    fireEvent.click(screen.getByRole('button', { name: '新建 Agent' }))
    expect(screen.getByRole('region', { name: 'Agent 编辑器' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('名称'), { target: { value: '新助手' } })
    fireEvent.change(screen.getByLabelText('系统提示词'), { target: { value: '你是新助手' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1))
    expect(createSpy.mock.calls[0][0].name).toBe('新助手')
    await waitFor(() =>
      expect(screen.getByRole('region', { name: '版本历史' })).toBeInTheDocument(),
    )
  })

  it('copies presets and custom agents', async () => {
    mockLoad()
    const copied = detail({
      id: 'copy1',
      name: 'Coder 编码 副本',
      published_version: null,
      published_version_id: null,
      published: null,
      draft_version: 1,
      latest_version: 1,
      has_unpublished_changes: true,
      draft: {
        id: 'cd1',
        agent_id: 'copy1',
        version: 1,
        status: 'draft',
        content: { ...CONTENT, name: 'Coder 编码 副本' },
        created_at: '2026-12-20T12:00:00Z',
        published_at: null,
      },
      versions: [],
    })
    const copySpy = vi.spyOn(api, 'copyAgent').mockResolvedValue(copied)
    renderPage()
    await screen.findByText('Coder 编码')
    fireEvent.click(screen.getByRole('button', { name: '复制预设 Coder 编码' }))
    await waitFor(() => expect(copySpy).toHaveBeenCalledWith('preset-coder'))
    expect(await screen.findByRole('status')).toHaveTextContent('已基于预设创建自定义 Agent')
    copySpy.mockClear()
    fireEvent.click(screen.getByRole('button', { name: '复制 研究助手' }))
    await waitFor(() => expect(copySpy).toHaveBeenCalledWith('a1'))
  })

  it('opens a preset as an editable template without modifying the preset', async () => {
    mockLoad()
    const presetDetail = detail({
      id: 'preset-coder',
      name: 'Coder 编码',
      builtin: true,
      preset_role: 'coder',
    })
    vi.spyOn(api, 'getAgent').mockResolvedValue(presetDetail)
    renderPage()
    await screen.findByText('Coder 编码')
    fireEvent.click(screen.getByRole('button', { name: '基于 Coder 编码 新建' }))
    expect(await screen.findByText(/基于模板新建/)).toBeInTheDocument()
    expect(screen.getByLabelText('名称')).toHaveValue('Coder 编码 副本')
  })

  it('loads an existing agent for editing and deletes after confirmation', async () => {
    mockLoad()
    vi.spyOn(api, 'getAgent').mockResolvedValue(detail())
    const deleteSpy = vi.spyOn(api, 'deleteAgent').mockResolvedValue({
      status: 'deleted',
      agent_id: 'a1',
    })
    renderPage()
    await screen.findByText('研究助手')
    fireEvent.click(screen.getByRole('button', { name: '编辑 研究助手' }))
    expect(await screen.findByRole('region', { name: '版本历史' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '关闭编辑器' }))
    expect(screen.queryByRole('region', { name: 'Agent 编辑器' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '删除 研究助手' }))
    expect(deleteSpy).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }))
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('a1'))
    expect(await screen.findByText(/已删除 Agent 定义/)).toBeInTheDocument()
  })

  it('surfaces delete conflicts such as a running task using the definition', async () => {
    mockLoad()
    vi.spyOn(api, 'deleteAgent').mockRejectedValue(
      new ApiError('agent definition is used by a running task and cannot be deleted', 409),
    )
    renderPage()
    await screen.findByText('研究助手')
    fireEvent.click(screen.getByRole('button', { name: '删除 研究助手' }))
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('running task')
  })

  it('exports an agent as JSON', async () => {
    mockLoad()
    vi.spyOn(api, 'exportAgent').mockResolvedValue({
      format: 'agent-workbench.agent/v1',
      exported_at: '2026-12-20T12:00:00Z',
      agent: CONTENT,
    })
    const createObjectURL = vi.fn(() => 'blob:agent')
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    renderPage()
    await screen.findByText('研究助手')
    fireEvent.click(screen.getByRole('button', { name: '导出 研究助手' }))
    expect(await screen.findByText('已导出「研究助手」的 JSON 定义。')).toBeInTheDocument()
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:agent')
  })

  it('imports JSON after validating the envelope and field errors', async () => {
    mockLoad()
    const importSpy = vi.spyOn(api, 'importAgent').mockResolvedValue(
      detail({
        id: 'imported1',
        name: '导入助手',
        published_version: null,
        published_version_id: null,
        published: null,
        draft_version: 1,
        draft: {
          id: 'd1',
          agent_id: 'imported1',
          version: 1,
          status: 'draft',
          content: { ...CONTENT, name: '导入助手' },
          created_at: '2026-12-20T12:00:00Z',
          published_at: null,
        },
        versions: [],
      }),
    )
    renderPage()
    await screen.findByText('Coder 编码')
    fireEvent.click(screen.getByRole('button', { name: '导入 JSON' }))
    const textarea = screen.getByLabelText('导入 Agent JSON')
    fireEvent.change(textarea, { target: { value: 'not json' } })
    fireEvent.click(screen.getByRole('button', { name: '确认导入' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('不是合法的 JSON 文本')
    expect(importSpy).not.toHaveBeenCalled()

    fireEvent.change(textarea, {
      target: { value: JSON.stringify({ format: 'wrong', agent: {} }) },
    })
    fireEvent.click(screen.getByRole('button', { name: '确认导入' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('导入格式需为导出文件')

    const payload = { format: 'agent-workbench.agent/v1', agent: CONTENT }
    fireEvent.change(textarea, { target: { value: JSON.stringify(payload) } })
    fireEvent.click(screen.getByRole('button', { name: '确认导入' }))
    await waitFor(() => expect(importSpy).toHaveBeenCalledWith(payload))
    expect(await screen.findByRole('region', { name: 'Agent 编辑器' })).toBeInTheDocument()
    expect(screen.getByText(/已导入 Agent「导入助手」/)).toBeInTheDocument()
  })

  it('shows an auth prompt on 401', async () => {
    vi.spyOn(api, 'listAgents').mockRejectedValue(new ApiError('unauthorized', 401))
    vi.spyOn(api, 'listAgentTools').mockResolvedValue(TOOLS)
    vi.spyOn(api, 'getAgentRuntime').mockResolvedValue(RUNTIME)
    renderPage()
    expect(await screen.findByText('需要 API key')).toBeInTheDocument()
  })
})
