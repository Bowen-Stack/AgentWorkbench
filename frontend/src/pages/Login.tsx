import { useState, type FormEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { useAuth } from '../lib/auth'

type Mode = 'login' | 'register'

function errorText(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

export function Login() {
  useDocumentTitle('登录')
  const auth = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const from = (location.state as { from?: string } | null)?.from ?? '/'
  const [mode, setMode] = useState<Mode>('login')
  const [identifier, setIdentifier] = useState('')
  const [username, setUsername] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  async function onSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      if (mode === 'login') {
        await auth.login(identifier.trim(), password)
      } else {
        await auth.register(username.trim(), password, email.trim() || undefined)
      }
      navigate(from, { replace: true })
    } catch (exc) {
      setError(errorText(exc))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="hud-panel w-full max-w-md p-6 sm:p-8">
        <p className="micro">AgentWorkbench</p>
        <h1 className="display mt-2 text-2xl font-extrabold tracking-tight">
          {mode === 'login' ? '登录' : '注册账号'}
        </h1>
        <p className="mt-2 text-sm text-ink-soft">
          {mode === 'login'
            ? '此实例已开启用户体系，请登录后访问任务、Agent 与长期记忆。'
            : '创建账号后即可使用，任务与自定义 Agent 仅对你自己可见。'}
        </p>

        <div className="mt-5 flex gap-2" role="tablist" aria-label="登录或注册">
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'login'}
            className={`btn flex-1 text-[13px] ${mode === 'login' ? '' : 'ghost'}`}
            onClick={() => {
              setMode('login')
              setError(null)
            }}
          >
            登录
          </button>
          {auth.registrationOpen && (
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'register'}
              className={`btn flex-1 text-[13px] ${mode === 'register' ? '' : 'ghost'}`}
              onClick={() => {
                setMode('register')
                setError(null)
              }}
            >
              注册
            </button>
          )}
        </div>

        <form className="mt-5 flex flex-col gap-3" onSubmit={(event) => void onSubmit(event)}>
          {mode === 'login' ? (
            <label className="flex flex-col gap-1 text-sm font-semibold text-ink-soft">
              用户名或邮箱
              <input
                className="w-full rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink focus:border-brand/60"
                name="identifier"
                autoComplete="username"
                required
                value={identifier}
                onChange={(event) => setIdentifier(event.target.value)}
              />
            </label>
          ) : (
            <>
              <label className="flex flex-col gap-1 text-sm font-semibold text-ink-soft">
                用户名
                <input
                  className="w-full rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink focus:border-brand/60"
                  name="username"
                  autoComplete="username"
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
                  className="w-full rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink focus:border-brand/60"
                  name="email"
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
              </label>
            </>
          )}
          <label className="flex flex-col gap-1 text-sm font-semibold text-ink-soft">
            密码
            <input
              className="w-full rounded-md border border-hud bg-paper/60 px-3 py-2 text-sm text-ink focus:border-brand/60"
              name="password"
              type="password"
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </label>
          {error && (
            <p role="alert" className="text-sm font-semibold text-danger">
              {error}
            </p>
          )}
          <button type="submit" className="btn mt-1 justify-center" disabled={submitting}>
            {submitting ? '请稍候…' : mode === 'login' ? '登录账号' : '注册并登录'}
          </button>
        </form>

        {mode === 'register' && !auth.registrationOpen && (
          <p className="mt-4 text-xs text-muted">当前实例已关闭自助注册，请联系管理员创建账号。</p>
        )}
      </div>
    </div>
  )
}
