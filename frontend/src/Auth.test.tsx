import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import {
  api,
  ApiError,
  clearAuthToken,
  getAuthToken,
  setAuthModeEnabled,
  setAuthToken,
} from './lib/api'
import type { AuthConfig, AuthResponse, Stats, UserPublic } from './lib/types'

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

function user(overrides: Partial<UserPublic> = {}): UserPublic {
  return {
    id: 'u1',
    username: 'alice',
    email: 'alice@example.com',
    is_admin: false,
    is_active: true,
    created_at: '2026-12-20T00:00:00Z',
    updated_at: '2026-12-20T00:00:00Z',
    ...overrides,
  }
}

function authResponse(current: UserPublic, token = 'tok-1'): AuthResponse {
  return { token, expires_at: '2030-01-01T00:00:00Z', user: current }
}

function mockBase() {
  vi.spyOn(api, 'listTasks').mockResolvedValue([])
  vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  clearAuthToken()
  setAuthModeEnabled(false)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('authentication flow', () => {
  it('redirects unauthenticated visitors to the login page when auth is enabled', async () => {
    const config: AuthConfig = { auth_enabled: true, registration_open: true }
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue(config)
    const meSpy = vi.spyOn(api, 'me')
    mockBase()
    window.history.pushState({}, '', '/agents')
    render(<App />)

    expect(await screen.findByRole('heading', { name: '登录' })).toBeInTheDocument()
    await waitFor(() => expect(window.location.pathname).toBe('/login'))
    expect(meSpy).not.toHaveBeenCalled()
    expect(screen.queryByRole('link', { name: '新建任务' })).not.toBeInTheDocument()
  })

  it('logs in, shows the current user, stores the token, and logs out', async () => {
    const alice = user({ id: 'u-alice', username: 'alice' })
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'me').mockResolvedValue(alice)
    const loginSpy = vi.spyOn(api, 'login').mockResolvedValue(authResponse(alice, 'tok-alice'))
    const logoutSpy = vi.spyOn(api, 'logout').mockResolvedValue({ status: 'logged_out' })
    mockBase()
    window.history.pushState({}, '', '/')
    render(<App />)

    await screen.findByRole('heading', { name: '登录' })
    fireEvent.change(screen.getByLabelText('用户名或邮箱'), { target: { value: 'alice' } })
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'pw-123456' } })
    fireEvent.click(screen.getByRole('button', { name: '登录账号' }))

    expect(await screen.findByTestId('current-user')).toHaveTextContent('alice')
    expect(loginSpy).toHaveBeenCalledWith('alice', 'pw-123456')
    expect(getAuthToken()).toBe('tok-alice')
    expect(window.location.pathname).toBe('/')
    await waitFor(() =>
      expect(screen.queryByRole('heading', { name: '登录' })).not.toBeInTheDocument(),
    )

    fireEvent.click(screen.getByRole('button', { name: '退出登录' }))
    expect(await screen.findByRole('heading', { name: '登录' })).toBeInTheDocument()
    expect(logoutSpy).toHaveBeenCalledTimes(1)
    expect(getAuthToken()).toBe('')
  })

  it('supports registering a new account and returns to the original route', async () => {
    const newbie = user({ id: 'u-new', username: 'newbie', email: 'new@example.com' })
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'listMemories').mockResolvedValue([])
    vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
    const registerSpy = vi
      .spyOn(api, 'register')
      .mockResolvedValue(authResponse(newbie, 'tok-newbie'))
    window.history.pushState({}, '', '/memories')
    render(<App />)

    await screen.findByRole('heading', { name: '登录' })
    fireEvent.click(screen.getByRole('tab', { name: '注册' }))
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'newbie' } })
    fireEvent.change(screen.getByLabelText('邮箱（可选）'), {
      target: { value: 'new@example.com' },
    })
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'pw-123456' } })
    fireEvent.click(screen.getByRole('button', { name: '注册并登录' }))

    expect(await screen.findByTestId('current-user')).toHaveTextContent('newbie')
    expect(registerSpy).toHaveBeenCalledWith('newbie', 'pw-123456', 'new@example.com')
    expect(window.location.pathname).toBe('/memories')
    expect(getAuthToken()).toBe('tok-newbie')
  })

  it('shows a server error when login fails', async () => {
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'login').mockRejectedValue(new ApiError('invalid username or password', 401))
    mockBase()
    window.history.pushState({}, '', '/')
    render(<App />)

    await screen.findByRole('heading', { name: '登录' })
    fireEvent.change(screen.getByLabelText('用户名或邮箱'), { target: { value: 'alice' } })
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'bad-password' } })
    fireEvent.click(screen.getByRole('button', { name: '登录账号' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('invalid username or password')
    expect(getAuthToken()).toBe('')
  })

  it('hides the register tab when self-registration is disabled', async () => {
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: false,
    })
    mockBase()
    window.history.pushState({}, '', '/')
    render(<App />)
    await screen.findByRole('heading', { name: '登录' })
    expect(screen.queryByRole('tab', { name: '注册' })).not.toBeInTheDocument()
  })

  it('restores a session from a stored token on page load', async () => {
    setAuthToken('stored-token')
    const bob = user({ id: 'u-bob', username: 'bob' })
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    const meSpy = vi.spyOn(api, 'me').mockResolvedValue(bob)
    mockBase()
    window.history.pushState({}, '', '/')
    render(<App />)
    expect(await screen.findByTestId('current-user')).toHaveTextContent('bob')
    expect(meSpy).toHaveBeenCalledTimes(1)
  })

  it('does not gate the app when the backend reports auth disabled', async () => {
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: false,
      registration_open: false,
    })
    mockBase()
    window.history.pushState({}, '', '/')
    render(<App />)
    expect(await screen.findByRole('heading', { name: /四个 Agent/ })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '登录' })).not.toBeInTheDocument()
  })
})

describe('admin user management', () => {
  it('lists users, creates a user and toggles active state', async () => {
    const admin = user({ id: 'u-admin', username: 'admin', is_admin: true })
    const bob = user({ id: 'u-bob', username: 'bob', email: null, is_admin: false })
    setAuthToken('admin-token')
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'me').mockResolvedValue(admin)
    vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
    const usersSpy = vi.spyOn(api, 'listUsers').mockResolvedValue([admin, bob])
    const createSpy = vi
      .spyOn(api, 'createUser')
      .mockResolvedValue(user({ id: 'u-carol', username: 'carol' }))
    const updateSpy = vi.spyOn(api, 'updateUser').mockResolvedValue({ ...bob, is_active: false })
    window.history.pushState({}, '', '/admin/users')
    render(<App />)

    expect(await screen.findByRole('heading', { name: '用户管理' })).toBeInTheDocument()
    expect(await screen.findByText(/未设置邮箱/)).toBeInTheDocument()
    expect(usersSpy).toHaveBeenCalled()
    expect(screen.getByTestId('current-user')).toHaveTextContent('admin')

    // create a user
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'carol' } })
    fireEvent.change(screen.getByLabelText('初始密码'), { target: { value: 'pw-123456' } })
    fireEvent.click(screen.getByRole('checkbox', { name: '设为管理员' }))
    fireEvent.click(screen.getByRole('button', { name: '创建用户' }))
    await waitFor(() =>
      expect(createSpy).toHaveBeenCalledWith({
        username: 'carol',
        password: 'pw-123456',
        is_admin: true,
      }),
    )

    // deactivate bob (self actions are disabled)
    const list = screen.getByRole('list')
    const stopButtons = within(list).getAllByRole('button', { name: '停用' })
    const enabled = stopButtons.find((button) => !(button as HTMLButtonElement).disabled)
    const selfButton = stopButtons.find((button) => (button as HTMLButtonElement).disabled)
    expect(selfButton).toBeDisabled()
    expect(enabled).toBeDefined()
    fireEvent.click(enabled!)
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('u-bob', { is_active: false }))
  })

  it('resets a user password from the user list with confirmation', async () => {
    const admin = user({ id: 'u-admin', username: 'admin', is_admin: true })
    const bob = user({ id: 'u-bob', username: 'bob', email: null, is_admin: false })
    setAuthToken('admin-token')
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'me').mockResolvedValue(admin)
    vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
    vi.spyOn(api, 'listUsers').mockResolvedValue([admin, bob])
    const updateSpy = vi.spyOn(api, 'updateUser').mockResolvedValue(bob)
    window.history.pushState({}, '', '/admin/users')
    render(<App />)

    expect(await screen.findByText(/未设置邮箱/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重置密码 admin' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: '重置密码 bob' }))
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'new-secret-123' } })
    fireEvent.change(screen.getByLabelText('确认新密码'), {
      target: { value: 'new-secret-123' },
    })
    fireEvent.click(screen.getByRole('button', { name: '确认重置' }))

    await waitFor(() =>
      expect(updateSpy).toHaveBeenCalledWith('u-bob', { password: 'new-secret-123' }),
    )
    const status = await screen.findByText('已重置用户「bob」的密码')
    expect(status).toHaveAttribute('role', 'status')
    expect(status.textContent).not.toContain('new-secret-123')
    expect(screen.queryByLabelText('新密码')).not.toBeInTheDocument()
  })

  it('validates reset password length and confirmation before calling the API', async () => {
    const admin = user({ id: 'u-admin', username: 'admin', is_admin: true })
    const bob = user({ id: 'u-bob', username: 'bob', email: null, is_admin: false })
    setAuthToken('admin-token')
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'me').mockResolvedValue(admin)
    vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
    vi.spyOn(api, 'listUsers').mockResolvedValue([admin, bob])
    const updateSpy = vi.spyOn(api, 'updateUser').mockResolvedValue(bob)
    window.history.pushState({}, '', '/admin/users')
    render(<App />)

    await screen.findByText(/未设置邮箱/)
    fireEvent.click(screen.getByRole('button', { name: '重置密码 bob' }))
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'short12' } })
    fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'short12' } })
    fireEvent.click(screen.getByRole('button', { name: '确认重置' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('密码至少需要 8 个字符')

    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'new-secret-123' } })
    fireEvent.change(screen.getByLabelText('确认新密码'), {
      target: { value: 'different-123' },
    })
    fireEvent.click(screen.getByRole('button', { name: '确认重置' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('两次输入的密码不一致')
    expect(updateSpy).not.toHaveBeenCalled()
  })

  it('shows backend reset password errors without echoing the password', async () => {
    const admin = user({ id: 'u-admin', username: 'admin', is_admin: true })
    const bob = user({ id: 'u-bob', username: 'bob', email: null, is_admin: false })
    setAuthToken('admin-token')
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'me').mockResolvedValue(admin)
    vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
    vi.spyOn(api, 'listUsers').mockResolvedValue([admin, bob])
    vi.spyOn(api, 'updateUser').mockRejectedValue(
      new ApiError('password must be at least 12 characters', 422),
    )
    window.history.pushState({}, '', '/admin/users')
    render(<App />)

    await screen.findByText(/未设置邮箱/)
    fireEvent.click(screen.getByRole('button', { name: '重置密码 bob' }))
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'twelvechars1' } })
    fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'twelvechars1' } })
    fireEvent.click(screen.getByRole('button', { name: '确认重置' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('重置密码失败：password must be at least 12 characters')
    expect(alert.textContent).not.toContain('twelvechars1')
  })

  it('shows a forbidden message for non-admin users', async () => {
    const alice = user({ id: 'u-alice', username: 'alice', is_admin: false })
    setAuthToken('alice-token')
    vi.spyOn(api, 'getAuthConfig').mockResolvedValue({
      auth_enabled: true,
      registration_open: true,
    })
    vi.spyOn(api, 'me').mockResolvedValue(alice)
    vi.spyOn(api, 'getStats').mockResolvedValue(STATS)
    window.history.pushState({}, '', '/admin/users')
    render(<App />)
    expect(await screen.findByRole('heading', { name: '需要管理员权限' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '用户管理' })).not.toBeInTheDocument()
  })
})
