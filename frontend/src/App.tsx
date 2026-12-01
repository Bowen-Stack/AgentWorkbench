import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Suspense, lazy, useEffect, useRef } from 'react'
import { BrowserRouter, Link, Route, Routes, useLocation } from 'react-router-dom'
import { ErrorBoundary } from './components/ErrorBoundary'
import { initPointer, pointer, prefersReducedMotion } from './lib/pointer'
import { NotFound } from './pages/NotFound'
import { TaskList } from './pages/TaskList'

const TaskDetail = lazy(() => import('./pages/TaskDetail'))
const Report = lazy(() => import('./pages/Report'))

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
})

const NAV = [
  { href: '#gallery', label: '作品集' },
  { href: '#caps', label: '能力矩阵' },
  { href: '#live', label: '实时看板' },
  { href: '#about', label: '关于' },
]

const NAV_LINK_CLASS = 'group relative transition-colors hover:text-ink'

function PrismBackground() {
  const orbRef = useRef<HTMLDivElement>(null)
  const orb2Ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    initPointer()
    if (prefersReducedMotion()) return

    let frame = 0
    let t = 0
    const loop = () => {
      t += 0.006
      if (orbRef.current) {
        orbRef.current.style.transform = `translate(${pointer.x * 34 - pointer.scrollY * 0.02}px, ${
          pointer.y * 24 + Math.sin(t) * 14
        }px) scale(${1 + Math.sin(t * 0.7) * 0.04})`
      }
      if (orb2Ref.current) {
        orb2Ref.current.style.transform = `translate(${-pointer.x * 26}px, ${
          -pointer.y * 20 + Math.cos(t * 0.8) * 12
        }px)`
      }
      frame = requestAnimationFrame(loop)
    }
    frame = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(frame)
  }, [])

  return (
    <div className="prism-bg" aria-hidden="true">
      <div className="grid" />
      <div ref={orbRef} className="orb" />
      <div ref={orb2Ref} className="orb2" />
    </div>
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
 * FE-09: the in-page anchors only exist on the home page. On subpages they
 * become router links to `/#section` so they always lead somewhere real.
 */
function Header() {
  const { pathname } = useLocation()
  const onHome = pathname === '/'
  const underline = (
    <span className="absolute -bottom-[5px] left-0 right-full h-px bg-brand transition-[right] duration-300 group-hover:right-0" />
  )
  return (
    <header className="sticky top-0 z-30 border-b border-[var(--line)] bg-[rgba(243,244,242,0.78)] backdrop-blur-xl">
      <div className="mx-auto flex max-w-[1280px] items-center gap-7 px-5 py-[15px] lg:px-8">
        <Link to="/" className="group flex items-center gap-[11px]">
          <span className="grid h-[30px] w-[30px] place-items-center rounded-lg bg-ink transition-transform duration-500 group-hover:rotate-6 group-hover:scale-110 [transform:rotate(-8deg)]">
            <i className="h-3 w-3 rotate-[8deg] rounded-[3px] border-2 border-lime" />
          </span>
          <b className="display text-base font-bold tracking-tight">
            agent<span className="text-brand">workbench</span>
          </b>
        </Link>
        <nav
          aria-label="主导航"
          className="hidden items-center gap-7 text-[13px] text-ink-soft md:flex"
        >
          {NAV.map((item) =>
            onHome ? (
              <a key={item.href} href={item.href} className={NAV_LINK_CLASS}>
                {item.label}
                {underline}
              </a>
            ) : (
              <Link key={item.href} to={`/${item.href}`} className={NAV_LINK_CLASS}>
                {item.label}
                {underline}
              </Link>
            ),
          )}
        </nav>
        <div className="ml-auto flex items-center gap-3">
          {onHome ? (
            <a href="#live" className="btn ghost hidden sm:inline-flex">
              查看看板
            </a>
          ) : (
            <Link to="/#live" className="btn ghost hidden sm:inline-flex">
              查看看板
            </Link>
          )}
          {onHome ? (
            <a href="#console" className="btn">
              启动研究 ↗
            </a>
          ) : (
            <Link to="/#console" className="btn">
              启动研究 ↗
            </Link>
          )}
        </div>
      </div>
    </header>
  )
}

function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <ScrollToHash />
        <PrismBackground />
        <div className="prism-shell min-h-screen">
          <Header />
          <main>
            <ErrorBoundary>
              <Suspense fallback={<p className="micro px-6 py-10">加载中…</p>}>
                <Routes>
                  <Route path="/" element={<TaskList />} />
                  <Route path="/task/:id" element={<TaskDetail />} />
                  <Route path="/task/:id/report" element={<Report />} />
                  <Route path="*" element={<NotFound />} />
                </Routes>
              </Suspense>
            </ErrorBoundary>
          </main>

          <footer id="about" className="mt-16 border-t border-[var(--line)] px-5 py-7 lg:px-8">
            <div className="mx-auto flex max-w-[1280px] flex-wrap items-center justify-between gap-3">
              <span className="micro">agentworkbench · Python 后端 + React 控制台</span>
              <span className="micro">MIT 许可证 · 用心构建</span>
            </div>
          </footer>
        </div>
      </BrowserRouter>
    </QueryClientProvider>
  )
}

export default App
