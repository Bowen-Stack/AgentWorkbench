import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import App from './App'

describe('App routing (FE-06)', () => {
  it('renders the 404 catch-all page for unknown routes', () => {
    window.history.pushState({}, '', '/no-such-page')
    render(<App />)
    expect(screen.getByText('页面不存在')).toBeInTheDocument()
    expect(screen.getByText(/404/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /返回控制台/ })).toHaveAttribute('href', '/')
  })
})
