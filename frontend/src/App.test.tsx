import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import App from './App'
import { api } from './lib/api'

describe('App routing (FE-06)', () => {
  it('renders the 404 catch-all page for unknown routes', () => {
    window.history.pushState({}, '', '/no-such-page')
    render(<App />)
    expect(screen.getByText('页面不存在')).toBeInTheDocument()
    expect(screen.getByText(/404/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /返回控制台/ })).toHaveAttribute('href', '/')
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
