import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import App from './App'
import { api } from './lib/api'
import type { Stats } from './lib/types'

const STATS: Stats = {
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

describe('App routing (FE-06)', () => {
  it('renders the 404 catch-all page for unknown routes', () => {
    window.history.pushState({}, '', '/no-such-page')
    render(<App />)
    expect(screen.getByRole('heading', { name: '页面不存在' })).toBeInTheDocument()
    expect(screen.getByText(/404/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /返回控制台/ })).toHaveAttribute('href', '/')
    expect(document.title).toBe('页面不存在 · AgentWorkbench')
  })
})

describe('header navigation (FE-09)', () => {
  it('keeps plain in-page anchors on the home page', () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockRejectedValue(new Error('offline'))
    window.history.pushState({}, '', '/')
    render(<App />)
    expect(screen.getByRole('link', { name: '线网总览' })).toHaveAttribute('href', '#network')
    expect(screen.getByRole('link', { name: '新建任务' })).toHaveAttribute('href', '#console')
    vi.restoreAllMocks()
  })

  it('rewrites anchors to home-route links on subpages', () => {
    window.history.pushState({}, '', '/no-such-page')
    render(<App />)
    expect(screen.getByRole('link', { name: '线网总览' })).toHaveAttribute('href', '/#network')
    expect(screen.getByRole('link', { name: '任务' })).toHaveAttribute('href', '/#tasks')
    expect(screen.getByRole('link', { name: '能力' })).toHaveAttribute('href', '/#caps')
    expect(screen.getByRole('link', { name: '新建任务' })).toHaveAttribute('href', '/#console')
  })
})

describe('mobile navigation (AW3-17)', () => {
  it('opens an expandable navigation menu and closes it after navigating', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
    window.history.pushState({}, '', '/')
    render(<App />)
    await waitFor(() => expect(document.title).toBe('线网总览 · AgentWorkbench'))
    const toggle = screen.getByRole('button', { name: '打开导航菜单' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const nav = screen.getByRole('navigation', { name: '移动导航' })
    const link = within(nav).getByRole('link', { name: '任务' })
    expect(link).toHaveAttribute('href', '#tasks')
    expect(within(nav).getByRole('link', { name: '线网总览' })).toHaveAttribute('href', '#network')
    fireEvent.click(link)
    expect(screen.queryByRole('navigation', { name: '移动导航' })).not.toBeInTheDocument()
    vi.restoreAllMocks()
  })
})

describe('mock mode banner (AW-11)', () => {
  it('shows the demo-data banner when stats reports the mock model', async () => {
    vi.spyOn(api, 'listTasks').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockResolvedValue({
      ...STATS,
      mock_llm: true,
      browser_mode: 'fake',
      sandbox_mode: 'local',
    })
    window.history.pushState({}, '', '/')
    render(<App />)
    expect(await screen.findByTestId('mock-mode-banner')).toHaveTextContent('模拟模式')
    vi.restoreAllMocks()
  })
})
