import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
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

  it('shows an auth prompt on 401', async () => {
    vi.spyOn(api, 'listMemories').mockRejectedValue(new ApiError('unauthorized', 401))
    renderMemories()
    expect(await screen.findByText('需要 API key')).toBeInTheDocument()
  })
})
