import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../lib/api'
import type { MemoryItem } from '../lib/types'
import { Memories } from './Memories'

function renderMemories() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Memories />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const ITEMS: MemoryItem[] = [
  {
    id: 'm1',
    content: '多 Agent 框架结论',
    task_id: 't1',
    agent: 'supervisor',
    tags: ['task_conclusion'],
    created_at: '2026-12-20T00:00:00Z',
  },
  {
    id: 'm2',
    content: '第二条记忆',
    task_id: null,
    agent: 'supervisor',
    tags: [],
    created_at: '2026-12-19T00:00:00Z',
  },
]

beforeEach(() => {
  vi.spyOn(api, 'listMemoryNamespaces').mockResolvedValue([])
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('Memories page', () => {
  it('lists memories and deletes a single entry', async () => {
    vi.spyOn(api, 'listMemories').mockResolvedValue(ITEMS)
    const deleteSpy = vi
      .spyOn(api, 'deleteMemory')
      .mockResolvedValue({ status: 'deleted', memory_id: 'm1' })
    renderMemories()
    expect(await screen.findByRole('heading', { name: '长期记忆' })).toBeInTheDocument()
    expect(await screen.findByText('多 Agent 框架结论')).toBeInTheDocument()
    expect(screen.getByText('第二条记忆')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /删除记忆 m1/ }))
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('m1'))
  })

  it('requires confirmation before clearing all memories', async () => {
    vi.spyOn(api, 'listMemories').mockResolvedValue(ITEMS)
    const clearSpy = vi
      .spyOn(api, 'clearMemories')
      .mockResolvedValue({ status: 'cleared', deleted: 2 })
    renderMemories()
    await screen.findByText('多 Agent 框架结论')
    fireEvent.click(screen.getByRole('button', { name: '清空全部记忆' }))
    expect(clearSpy).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认清空全部' }))
    await waitFor(() => expect(clearSpy).toHaveBeenCalledTimes(1))
  })

  it('shows an empty state when no memories exist', async () => {
    vi.spyOn(api, 'listMemories').mockResolvedValue([])
    renderMemories()
    expect(await screen.findByText('暂无长期记忆')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '清空全部记忆' })).not.toBeInTheDocument()
  })

  it('switches to an agent memory namespace and deletes or clears within it', async () => {
    vi.spyOn(api, 'listMemoryNamespaces').mockResolvedValue([
      { namespace: 'notes', agents: [{ id: 'a1', name: '笔记助手' }] },
    ])
    const listSpy = vi.spyOn(api, 'listMemories').mockImplementation(async (namespace?: string) =>
      namespace === 'notes'
        ? [
            {
              id: 'n1',
              content: '笔记命名空间记忆',
              task_id: 't2',
              agent: '笔记助手',
              tags: ['agent_conclusion'],
              created_at: '2026-12-20T00:00:00Z',
            },
          ]
        : ITEMS,
    )
    const deleteSpy = vi
      .spyOn(api, 'deleteMemory')
      .mockResolvedValue({ status: 'deleted', memory_id: 'n1' })
    const clearSpy = vi
      .spyOn(api, 'clearMemories')
      .mockResolvedValue({ status: 'cleared', deleted: 1 })
    renderMemories()
    expect(await screen.findByText('多 Agent 框架结论')).toBeInTheDocument()
    const select = screen.getByLabelText('记忆命名空间')
    expect(within(select).getByRole('option', { name: '笔记助手（notes）' })).toBeInTheDocument()
    fireEvent.change(select, { target: { value: 'notes' } })
    expect(await screen.findByText('笔记命名空间记忆')).toBeInTheDocument()
    expect(listSpy).toHaveBeenLastCalledWith('notes')
    fireEvent.click(screen.getByRole('button', { name: /删除记忆 n1/ }))
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('n1', 'notes'))
    fireEvent.click(screen.getByRole('button', { name: '清空全部记忆' }))
    fireEvent.click(screen.getByRole('button', { name: '确认清空全部' }))
    await waitFor(() => expect(clearSpy).toHaveBeenCalledWith('notes'))
  })

  it('explains default and custom-agent memory write timing separately', async () => {
    vi.spyOn(api, 'listMemoryNamespaces').mockResolvedValue([
      { namespace: 'notes', agents: [{ id: 'a1', name: '笔记助手' }] },
    ])
    vi.spyOn(api, 'listMemories').mockResolvedValue([])
    renderMemories()
    expect(await screen.findByRole('heading', { name: '长期记忆' })).toBeInTheDocument()
    expect(screen.queryByText(/只有通过评审的结论摘要才会进入这里/)).not.toBeInTheDocument()
    expect(
      screen.getByText(/默认命名空间由研究模式 Supervisor 在评审通过后写入任务结论摘要/),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        /单 Agent 完成、工作角色子任务完成以及评审时都会向其命名空间写入摘要（并不都经过评审通过）/,
      ),
    ).toBeInTheDocument()
    expect(await screen.findByText(/完成一个通过评审的研究任务后/)).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('记忆命名空间'), { target: { value: 'notes' } })
    expect(
      await screen.findByText(/对应 Agent 完成单 Agent 任务、工作角色子任务或评审后会写入这里/),
    ).toBeInTheDocument()
  })

  it('shows an auth prompt on 401', async () => {
    vi.spyOn(api, 'listMemories').mockRejectedValue(new ApiError('unauthorized', 401))
    renderMemories()
    expect(await screen.findByText('需要 API key')).toBeInTheDocument()
  })
})
