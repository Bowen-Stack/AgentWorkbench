import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { api } from '../lib/api'
import { useAuth } from '../lib/auth'
import type { UserPublic } from '../lib/types'

function errorText(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

function formatDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

const INPUT_CLASS =
  'mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink focus:border-brand/60'

export function AdminUsers() {
  useDocumentTitle('用户管理')
  const auth = useAuth()
  const queryClient = useQueryClient()
  const [username, setUsername] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [isAdmin, setIsAdmin] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const users = useQuery({
    queryKey: ['admin-users'],
    queryFn: api.listUsers,
    enabled: Boolean(auth.enabled && auth.user?.is_admin),
  })

  const invalidate = (): void => {
    void queryClient.invalidateQueries({ queryKey: ['admin-users'] })
  }

  const createUser = useMutation({
    mutationFn: () =>
      api.createUser({
        username: username.trim(),
        password,
        ...(email.trim() ? { email: email.trim() } : {}),
        is_admin: isAdmin,
      }),
    onSuccess: (created) => {
      invalidate()
      setUsername('')
      setEmail('')
      setPassword('')
      setIsAdmin(false)
      setActionError(null)
      setNotice(`已创建用户「${created.username}」`)
    },
    onError: (exc) => setActionError(`创建失败：${errorText(exc)}`),
  })

  const updateUser = useMutation({
    mutationFn: (input: { user: UserPublic; patch: { is_active?: boolean; is_admin?: boolean } }) =>
      api.updateUser(input.user.id, input.patch),
    onSuccess: (updated) => {
      invalidate()
      setActionError(null)
      setNotice(`已更新用户「${updated.username}」`)
    },
    onError: (exc) => setActionError(`更新失败：${errorText(exc)}`),
  })

  if (!auth.enabled || !auth.user) return null
  if (!auth.user.is_admin) {
    return (
      <div className="mx-auto max-w-2xl px-5 py-10">
        <h1 className="display text-xl font-bold">需要管理员权限</h1>
        <p className="mt-2 text-sm text-ink-soft">当前账号没有访问用户管理页面的权限。</p>
      </div>
    )
  }

  function onCreate(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    setActionError(null)
    setNotice(null)
    createUser.mutate()
  }

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6 px-5 py-8">
      <header>
        <p className="micro">管理员</p>
        <h1 className="display mt-1 text-2xl font-extrabold tracking-tight">用户管理</h1>
        <p className="mt-2 text-sm text-ink-soft">
          创建或停用账号。停用后该用户的现有会话立即失效且无法登录。
        </p>
      </header>

      {actionError && (
        <p role="alert" className="text-sm font-semibold text-danger">
          {actionError}
        </p>
      )}
      {notice && (
        <p role="status" className="text-sm font-semibold text-ink-soft">
          {notice}
        </p>
      )}

      <section className="hud-panel p-5">
        <h2 className="display text-sm font-bold">新建用户</h2>
        <form className="mt-4 grid gap-3 sm:grid-cols-2" onSubmit={onCreate}>
          <label className="flex flex-col gap-1 text-sm font-semibold text-ink-soft">
            用户名
            <input
              name="new-username"
              className={INPUT_CLASS}
              required
              minLength={3}
              maxLength={32}
              value={username}
              onChange={(event) => setUsername(event.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1 text-sm font-semibold text-ink-soft">
            邮箱（可选）
            <input
              name="new-email"
              type="email"
              className={INPUT_CLASS}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </label>
          <label className="flex flex-col gap-1 text-sm font-semibold text-ink-soft">
            初始密码
            <input
              name="new-password"
              type="password"
              className={INPUT_CLASS}
              required
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          <label className="flex items-center gap-2 self-end pb-2 text-sm font-semibold text-ink-soft">
            <input
              type="checkbox"
              checked={isAdmin}
              onChange={(event) => setIsAdmin(event.target.checked)}
            />
            设为管理员
          </label>
          <div className="sm:col-span-2">
            <button type="submit" className="btn" disabled={createUser.isPending}>
              {createUser.isPending ? '创建中…' : '创建用户'}
            </button>
          </div>
        </form>
      </section>

      <section className="hud-panel p-5">
        <h2 className="display text-sm font-bold">全部用户</h2>
        {users.isLoading && <p className="micro mt-3">加载中…</p>}
        {users.isError && (
          <p role="alert" className="mt-3 text-sm text-danger">
            加载失败：{errorText(users.error)}
          </p>
        )}
        {users.data && (
          <ul className="mt-3 flex flex-col divide-y divide-hud">
            {users.data.map((user) => {
              const isSelf = user.id === auth.user?.id
              return (
                <li key={user.id} className="flex flex-wrap items-center gap-3 py-3">
                  <div className="min-w-0 flex-1">
                    <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                      <span>{user.username}</span>
                      {user.is_admin && <span className="pill on">管理员</span>}
                      {!user.is_active && <span className="pill text-danger">已停用</span>}
                      {isSelf && <span className="pill">当前用户</span>}
                    </p>
                    <p className="mt-1 break-all font-mono text-[11px] text-muted">
                      {user.email ?? '未设置邮箱'} · 创建于 {formatDate(user.created_at)}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      className="pill"
                      disabled={isSelf || updateUser.isPending}
                      onClick={() =>
                        updateUser.mutate({ user, patch: { is_active: !user.is_active } })
                      }
                    >
                      {user.is_active ? '停用' : '启用'}
                    </button>
                    <button
                      type="button"
                      className="pill"
                      disabled={isSelf || updateUser.isPending}
                      onClick={() =>
                        updateUser.mutate({ user, patch: { is_admin: !user.is_admin } })
                      }
                    >
                      {user.is_admin ? '取消管理员' : '设为管理员'}
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </section>
    </div>
  )
}
export default AdminUsers
