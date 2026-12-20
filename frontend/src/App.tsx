import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { MotionConfig } from 'framer-motion'
import { Suspense, lazy, useEffect, useState } from 'react'
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { ErrorBoundary } from './components/ErrorBoundary'
import { RunModeBanner } from './components/RunModeBanner'
import { AGENT_COLORS, AGENT_LABELS, AGENT_ORDER } from './lib/agents'
import { api, ApiError } from './lib/api'
import { AuthProvider, useAuth } from './lib/auth'
import { Login } from './pages/Login'
import { Memories } from './pages/Memories'
import { NotFound } from './pages/NotFound'
import { TaskList } from './pages/TaskList'

const TaskDetail = lazy(() => import('./pages/TaskDetail'))
const Report = lazy(() => import('./pages/Report'))
const Agents = lazy(() => import('./pages/Agents'))
const AdminUsers = lazy(() => import('./pages/AdminUsers'))

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Auth failures (401) are terminal: retrying just re-throws the same error
      // and, combined with the prompt-on-401 logic, could re-open the key dialog.
      retry: (_failureCount, error) => !(error instanceof ApiError && error.status === 401),
      refetchOnWindowFocus: false,
    },
  },
})

const NAV = [
  { href: '#network', label: '线网总览' },
  { href: '#tasks', label: '任务' },
  { href: '#caps', label: '能力' },
]

/** Transit roundel: four line inks inside a porcelain ring. */
function Roundel() {
  return (
    <svg width="28" height="28" viewBox="0 0 28 28" aria-hidden="true">
      <circle cx="14" cy="14" r="12.5" fill="#0f1c33" stroke="#f4f6fa" strokeWidth="1.5" />
      {AGENT_ORDER.map((agent, i) => (
        <rect
          key={agent}
          x="6"
          y={7.5 + i * 3.4}
          width="16"
          height="2.2"
          rx="1.1"
          fill={AGENT_COLORS[agent]}
        />
      ))}
    </svg>
  )
}

function LineLegend() {
  return (
    <div className="hidden items-center gap-4 lg:flex" aria-label="Agent 线路图例">
      {AGENT_ORDER.map((agent) => (
        <span key={agent} className="line-chip">
          <i style={{ background: AGENT_COLORS[agent] }} />
          {AGENT_LABELS[agent]}
        </span>
      ))}
    </div>
  )
}

/** Real backend signal, derived from the stats query — never a hardcoded claim. */
function SignalStatus() {
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.getStats, refetchInterval: 5000 })
  const state = stats.isError ? 'down' : stats.isSuccess ? 'live' : 'connecting'
  const color = state === 'live' ? '#3FA66A' : state === 'down' ? '#FF6B5A' : '#E8A33D'
  const label = state === 'live' ? '遥测实时' : state === 'down' ? '后端未连接' : '连接中'
  return (
    <span className="line-chip" role="status">
      <i style={{ background: color, width: 8, height: 8, borderRadius: 999 }} />
      <span className="hidden sm:inline">{label}</span>
      <span className="sr-only">{label}</span>
    </span>
  )
}

/** FE-09: scroll to the target section after a cross-route hash navigation. */
function ScrollToHash() {
  const { hash, pathname } = useLocation()
  useEffect(() => {
    if (!hash) return
    const id = hash.slice(1)
    const frame = requestAnimationFrame(() => {
      document.getElementById(id)?.scrollIntoView()
    })
    return () => cancelAnimationFrame(frame)
  }, [hash, pathname])
  return null
}

/**
 * FE-09: in-page anchors only exist on the home page; on subpages they become
 * router links to `/#section` so they always lead somewhere real.
 */
function Header() {
  const { pathname } = useLocation()
  const auth = useAuth()
  const [menuOpen, setMenuOpen] = useState(false)
  const onHome = pathname === '/'

  return (
    <header
      className="sticky top-0 z-30 border-b border-hud bg-paper/90 backdrop-blur-xl"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && menuOpen) setMenuOpen(false)
      }}
    >
      <div className="mx-auto flex max-w-[1280px] items-center gap-3 px-4 py-3 sm:gap-5 sm:px-5 lg:gap-6 lg:px-8">
        <Link
          to="/"
          className="flex items-center gap-2.5"
          aria-label="AgentWorkbench 首页"
          onClick={() => setMenuOpen(false)}
        >
          <Roundel />
          <b className="display text-base font-extrabold tracking-tight">
            agent<span className="text-brand">workbench</span>
          </b>
        </Link>
        <LineLegend />
        <div className="ml-auto flex items-center gap-2 sm:gap-3">
          {auth.enabled && auth.user && (
            <span
              className="line-chip"
              aria-label={`当前用户 ${auth.user.username}`}
              data-testid="current-user"
            >
              <i style={{ background: '#0f1c33', width: 8, height: 8, borderRadius: 999 }} />
              <span className="hidden sm:inline">{auth.user.username}</span>
            </span>
          )}
          <SignalStatus />
          <a
            href="https://github.com/Bowen-Stack"
            target="_blank"
            rel="noreferrer"
            className="micro hidden transition-colors hover:text-ink sm:inline"
          >
            GitHub ↗
          </a>
          {onHome ? (
            <a
              href="#console"
              className="btn text-[12px] sm:text-[13px]"
              onClick={() => setMenuOpen(false)}
            >
              新建任务
            </a>
          ) : (
            <Link
              to="/#console"
              className="btn text-[12px] sm:text-[13px]"
              onClick={() => setMenuOpen(false)}
            >
              新建任务
            </Link>
          )}
          {auth.enabled && auth.user && (
            <button
              type="button"
              className="btn ghost text-[12px]"
              onClick={() => void auth.logout()}
            >
              退出登录
            </button>
          )}
          <button
            type="button"
            className="btn ghost px-2.5 py-1.5 lg:hidden"
            aria-expanded={menuOpen}
            aria-controls="mobile-nav"
            aria-label={menuOpen ? '关闭导航菜单' : '打开导航菜单'}
            onClick={() => setMenuOpen((open) => !open)}
          >
            <span aria-hidden="true">{menuOpen ? '✕' : '☰'}</span>
          </button>
        </div>
      </div>
      {/* AW3-17: narrow screens get an expandable navigation entry. */}
      {menuOpen && (
        <nav
          id="mobile-nav"
          aria-label="移动导航"
          className="border-t border-hud px-4 py-2 lg:hidden"
        >
          <ul className="flex flex-col">
            {NAV.map((item) => (
              <li key={item.href}>
                {onHome ? (
                  <a
                    href={item.href}
                    onClick={() => setMenuOpen(false)}
                    className="block rounded-md px-3 py-2.5 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
                  >
                    {item.label}
                  </a>
                ) : (
                  <Link
                    to={`/${item.href}`}
                    onClick={() => setMenuOpen(false)}
                    className="block rounded-md px-3 py-2.5 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
                  >
                    {item.label}
                  </Link>
                )}
              </li>
            ))}
            <li>
              <Link
                to="/agents"
                onClick={() => setMenuOpen(false)}
                className="block rounded-md px-3 py-2.5 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
              >
                Agent 管理
              </Link>
            </li>
            <li>
              <Link
                to="/memories"
                onClick={() => setMenuOpen(false)}
                className="block rounded-md px-3 py-2.5 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
              >
                长期记忆
              </Link>
            </li>
            {auth.enabled && auth.user?.is_admin && (
              <li>
                <Link
                  to="/admin/users"
                  onClick={() => setMenuOpen(false)}
                  className="block rounded-md px-3 py-2.5 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
                >
                  用户管理
                </Link>
              </li>
            )}
          </ul>
        </nav>
      )}
    </header>
  )
}

function Rail() {
  const { pathname } = useLocation()
  const auth = useAuth()
  const onHome = pathname === '/'
  return (
    <nav
      aria-label="主导航"
      className="shell-rail sticky top-[57px] hidden h-[calc(100vh-57px)] w-[210px] shrink-0 flex-col gap-1 border-r border-hud px-4 py-6 lg:flex"
    >
      {NAV.map((item) =>
        onHome ? (
          <a
            key={item.href}
            href={item.href}
            className="rounded-md px-3 py-2 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
          >
            {item.label}
          </a>
        ) : (
          <Link
            key={item.href}
            to={`/${item.href}`}
            className="rounded-md px-3 py-2 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
          >
            {item.label}
          </Link>
        ),
      )}
      <Link
        to="/agents"
        className="rounded-md px-3 py-2 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
      >
        Agent 管理
      </Link>
      <Link
        to="/memories"
        className="rounded-md px-3 py-2 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
      >
        长期记忆
      </Link>
      {auth.enabled && auth.user?.is_admin && (
        <Link
          to="/admin/users"
          className="rounded-md px-3 py-2 text-sm font-semibold text-ink-soft transition-colors hover:bg-ink/5 hover:text-ink"
        >
          用户管理
        </Link>
      )}
      <div className="mt-auto border-t border-hud pt-4">
        <p className="micro leading-5">
          多 Agent 研究
          <br />
          与评测平台
        </p>
      </div>
    </nav>
  )
}

function Layout() {
  const { pathname } = useLocation()
  const onReport = /^\/task\/[^/]+\/report\/?$/.test(pathname)
  return (
    <div className="min-h-screen">
      <Header />
      {!onReport && (
        <div className="sticky top-[57px] z-20">
          <RunModeBanner />
        </div>
      )}
      <div className="mx-auto flex max-w-[1280px]">
        <Rail />
        <main className="min-w-0 flex-1">
          <ErrorBoundary>
            <Suspense fallback={<p className="micro px-6 py-10">加载中…</p>}>
              <Routes>
                <Route path="/" element={<TaskList />} />
                <Route path="/task/:id" element={<TaskDetail />} />
                <Route path="/task/:id/report" element={<Report />} />
                <Route path="/memories" element={<Memories />} />
                <Route path="/agents" element={<Agents />} />
                <Route path="/admin/users" element={<AdminUsers />} />
                <Route path="/login" element={<Login />} />
                <Route path="*" element={<NotFound />} />
              </Routes>
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>
      <footer className="border-t border-hud px-5 py-6 lg:px-8">
        <div className="mx-auto flex max-w-[1280px] flex-wrap items-center justify-between gap-3">
          <span className="micro">agentworkbench · 多 Agent 研究与评测平台</span>
          <span className="micro">MIT 许可证 · 结论可回溯 · 高风险有人签字 · 运行可回放</span>
        </div>
      </footer>
    </div>
  )
}

/** Redirect unauthenticated visitors to /login when the instance enables accounts. */
function AuthGate() {
  const auth = useAuth()
  const location = useLocation()
  if (auth.enabled && auth.loading) {
    return <p className="micro px-6 py-10">正在验证登录状态…</p>
  }
  if (auth.enabled && !auth.user) {
    if (location.pathname !== '/login') {
      return <Navigate to="/login" replace state={{ from: location.pathname }} />
    }
    return <Login />
  }
  return <Layout />
}

function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <MotionConfig reducedMotion="user">
        <BrowserRouter>
          <ScrollToHash />
          <AuthProvider>
            <AuthGate />
          </AuthProvider>
        </BrowserRouter>
      </MotionConfig>
    </QueryClientProvider>
  )
}

export default App
