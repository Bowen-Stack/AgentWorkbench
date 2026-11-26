import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Suspense, lazy, useEffect, useRef } from 'react'
import { BrowserRouter, Link, Route, Routes } from 'react-router-dom'
import { ErrorBoundary } from './components/ErrorBoundary'
import { Loader } from './components/Loader'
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
    <div className="prism-bg">
      <div className="grid" />
      <div ref={orbRef} className="orb" />
      <div ref={orb2Ref} className="orb2" />
    </div>
  )
}

function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Loader />
        <PrismBackground />
        <div className="prism-shell min-h-screen">
          <header className="sticky top-0 z-30 border-b border-[var(--line)] bg-[rgba(243,244,242,0.78)] backdrop-blur-xl">
            <div className="mx-auto flex max-w-[1280px] items-center gap-7 px-5 py-[15px] lg:px-8">
              <Link to="/" className="group flex items-center gap-[11px]">
                <span className="grid h-[30px] w-[30px] place-items-center rounded-lg bg-ink transition-transform duration-500 group-hover:rotate-6 group-hover:scale-110 [transform:rotate(-8deg)]">
                  <i className="h-3 w-3 rotate-[8deg] rounded-[3px] border-2 border-lime" />
                </span>
                <b className="display text-base font-bold tracking-tight">
                  agent<span className="text-electric">workbench</span>
                </b>
              </Link>
              <nav className="hidden items-center gap-7 text-[13px] text-ink2 md:flex">
                {NAV.map((item) => (
                  <a
                    key={item.href}
                    href={item.href}
                    className="group relative transition-colors hover:text-ink"
                  >
                    {item.label}
                    <span className="absolute -bottom-[5px] left-0 right-full h-px bg-electric transition-[right] duration-300 group-hover:right-0" />
                  </a>
                ))}
              </nav>
              <div className="ml-auto flex items-center gap-3">
                <a href="#live" className="btn ghost hidden sm:inline-flex">
                  查看看板
                </a>
                <a href="#console" className="btn">
                  启动研究 ↗
                </a>
              </div>
            </div>
          </header>

          <main>
            <ErrorBoundary>
              <Suspense fallback={<p className="micro px-6 py-10">loading…</p>}>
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
              <span className="micro">agentworkbench · pure-python backend + react console</span>
              <span className="micro">MIT license · built with intentions</span>
            </div>
          </footer>
        </div>
      </BrowserRouter>
    </QueryClientProvider>
  )
}

export default App
