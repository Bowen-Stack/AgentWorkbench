import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import App from './App'
import { api } from './lib/api'

vi.mock('./components/Prism3D', () => ({ Prism3D: () => null }))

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
    expect(screen.getByRole('link', { name: '作品集' })).toHaveAttribute('href', '#gallery')
    expect(screen.getByRole('link', { name: '启动研究 ↗' })).toHaveAttribute('href', '#console')
    vi.restoreAllMocks()
  })

  it('rewrites anchors to home-route links on subpages', () => {
    window.history.pushState({}, '', '/no-such-page')
    render(<App />)
    expect(screen.getByRole('link', { name: '作品集' })).toHaveAttribute('href', '/#gallery')
    expect(screen.getByRole('link', { name: '能力矩阵' })).toHaveAttribute('href', '/#caps')
    expect(screen.getByRole('link', { name: '实时看板' })).toHaveAttribute('href', '/#live')
    expect(screen.getByRole('link', { name: '关于' })).toHaveAttribute('href', '/#about')
    expect(screen.getByRole('link', { name: '启动研究 ↗' })).toHaveAttribute('href', '/#console')
    expect(screen.getByRole('link', { name: '查看看板' })).toHaveAttribute('href', '/#live')
  })
})
