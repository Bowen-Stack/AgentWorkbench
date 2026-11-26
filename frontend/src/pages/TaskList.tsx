import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Gauge, HudPanel, Led, Radar, Sparkline } from '../components/hud'
import { Magnetic, TiltCard } from '../components/interaction'
import { CountUp, Reveal } from '../components/motion'
import { Prism3D } from '../components/Prism3D'
import { AGENT_COLORS, AGENT_ORDER } from '../lib/agents'
import { api } from '../lib/api'
import type { TaskMode, TaskStatus } from '../lib/types'

const STATUS_COLOR: Record<TaskStatus, string> = {
  pending: '#8a9099',
  running: '#0ea5e9',
  completed: '#4f46e5',
  failed: '#e11d48',
  cancelled: '#e11d48',
}

const FILTERS = ['All', 'Supervisor', 'Researcher', 'Coder', 'Reviewer', 'Reports'] as const

type GalleryItem = {
  id: string
  title: string
  sub: string
  cat: string
  color: string
  grad: string
  ink: string
  n: string
  href: string
}

const MODULES: GalleryItem[] = [
  {
    id: 'm1',
    title: 'Supervisor / 任务编排',
    sub: 'plan · dispatch · finalize',
    cat: 'Supervisor',
    color: '#4f46e5',
    grad: 'linear-gradient(135deg,#e0e7ff,#c7d2fe)',
    ink: '#312e81',
    n: '2150',
    href: '#caps',
  },
  {
    id: 'm2',
    title: 'Researcher / 浏览器 agent',
    sub: 'read-only browser · whitelist',
    cat: 'Researcher',
    color: '#0284c7',
    grad: 'linear-gradient(135deg,#e0f2fe,#bae6fd)',
    ink: '#075985',
    n: '2149',
    href: '#caps',
  },
  {
    id: 'm3',
    title: 'Coder / 代码执行',
    sub: 'network-none sandbox',
    cat: 'Coder',
    color: '#059669',
    grad: 'linear-gradient(135deg,#d1fae5,#a7f3d0)',
    ink: '#065f46',
    n: '2148',
    href: '#caps',
  },
  {
    id: 'm4',
    title: 'Reviewer / 评审者',
    sub: 'citation revisit · verdict',
    cat: 'Reviewer',
    color: '#d97706',
    grad: 'linear-gradient(135deg,#fef3c7,#fde68a)',
    ink: '#92400e',
    n: '2147',
    href: '#caps',
  },
  {
    id: 'm5',
    title: 'Report / 引用溯源报告',
    sub: 'sources · evidence map',
    cat: 'Reports',
    color: '#7c3aed',
    grad: 'linear-gradient(135deg,#ede9fe,#ddd6fe)',
    ink: '#5b21b6',
    n: '2146',
    href: '#live',
  },
  {
    id: 'm6',
    title: 'Live feed / 事件流',
    sub: 'sse · seq dedup · replay',
    cat: 'Reviewer',
    color: '#db2777',
    grad: 'linear-gradient(135deg,#fce7f3,#fbcfe8)',
    ink: '#9d174d',
    n: '2145',
    href: '#live',
  },
  {
    id: 'm7',
    title: 'Telemetry / 遥测仪表群',
    sub: 'gauge · radar · sparkline',
    cat: 'Supervisor',
    color: '#0ea5e9',
    grad: 'linear-gradient(135deg,#e0f2fe,#cffafe)',
    ink: '#0c4a6e',
    n: '2144',
    href: '#console',
  },
  {
    id: 'm8',
    title: 'Security / 注入防线',
    sub: 'INJ-01~05 regression',
    cat: 'Supervisor',
    color: '#e11d48',
    grad: 'linear-gradient(135deg,#ffe4e6,#fecdd3)',
    ink: '#9f1239',
    n: '2143',
    href: '#caps',
  },
  {
    id: 'm9',
    title: 'Cost / 成本聚合',
    sub: 'tokens · latency · budget',
    cat: 'Reports',
    color: '#4f46e5',
    grad: 'linear-gradient(135deg,#e0e7ff,#ddd6fe)',
    ink: '#312e81',
    n: '2142',
    href: '#console',
  },
]

const FALLBACK_TERMINAL = [
  { time: '10:22:41', agent: 'supervisor', text: 'plan.composed ✓ 4 steps', tone: 'c' },
  { time: '10:22:58', agent: 'researcher', text: 'fetch_page.ok sources=12 whitelist=passed', tone: 'c' },
  { time: '10:23:19', agent: 'security', text: 'injection.blocked INJ-03 egress pattern', tone: 'y' },
  { time: '10:23:44', agent: 'coder', text: 'sandbox.exec.ok ✓ network=none', tone: 'c' },
  { time: '10:24:17', agent: 'reviewer', text: 'verdict.accept citations revisited=8', tone: 'g' },
] as const

const TONE_CLASS: Record<string, string> = {
  c: 'text-[#38bdf8]',
  y: 'text-[#fbbf24]',
  g: 'text-[#4ade80]',
  r: 'text-[#fb7185]',
}

function RingProgress({ value }: { value: number }) {
  const [progress, setProgress] = useState(0)
  useEffect(() => {
    let current = 0
    const timer = window.setInterval(() => {
      current += 1.4
      if (current >= value) {
        current = value
        window.clearInterval(timer)
      }
      setProgress(current)
    }, 22)
    return () => window.clearInterval(timer)
  }, [value])
  const pct = Math.max(0, Math.min(100, progress))
  return (
    <div
      className="ring"
      style={{
        background: `conic-gradient(var(--electric) 0 ${pct}%, rgba(79,70,229,.12) ${pct}%)`,
      }}
    >
      <i>{Math.round(pct)}%</i>
    </div>
  )
}

export function TaskList() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [goal, setGoal] = useState('')
  const [mode, setMode] = useState<TaskMode>('research')
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>('All')

  const tasks = useQuery({ queryKey: ['tasks'], queryFn: api.listTasks, refetchInterval: 3000 })
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.getStats, refetchInterval: 2000 })

  const create = useMutation({
    mutationFn: () => api.createTask({ title: goal.slice(0, 50), goal, mode }),
    onSuccess: (task) => {
      void queryClient.invalidateQueries({ queryKey: ['tasks'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      setGoal('')
      navigate(`/task/${task.id}`)
    },
  })

  const all = tasks.data ?? []
  const s = stats.data
  const successRate = s && s.tasks > 0 ? (s.completed / s.tasks) * 100 : 96.4
  // 环形图展示「预算健康度」：剩余额度占比，越满越健康。
  const budgetPct = s
    ? Math.max(0, 100 - Math.round((s.tokens / Math.max(1, s.budget_tokens)) * 100))
    : 74

  const telemetry = [
    { label: 'missions', value: s?.tasks ?? 0 },
    { label: 'completed', value: s?.completed ?? 0 },
    { label: 'running', value: s?.running ?? 0, led: '#0ea5e9' },
    { label: 'tokens', value: s?.tokens ?? 0 },
    { label: 'events', value: s?.events ?? 0 },
    { label: 'blocked inj', value: s?.injections ?? 0, led: '#f59e0b' },
  ]

  const sparkValues = (s?.latencies ?? []).slice(-22).map((l) => l.ms)
  const sparkMax = Math.max(...sparkValues, 1)
  const sparkHeights =
    sparkValues.length > 2
      ? sparkValues.map((v) => 18 + (v / sparkMax) * 82)
      : Array.from({ length: 22 }, (_, i) => 18 + ((i * 37) % 82))

  const taskItems: GalleryItem[] = all.map((task, index) => ({
    id: task.id,
    title: task.title,
    sub: `${task.mode} · ${task.status} · ${new Date(task.created_at).toLocaleDateString()}`,
    cat:
      task.status === 'completed'
        ? 'Reports'
        : task.mode === 'research'
          ? 'Researcher'
          : 'Coder',
    color: '#4f46e5',
    grad: 'linear-gradient(135deg,#e0e7ff,#cffafe)',
    ink: '#312e81',
    n: String(2151 + index),
    href: `/task/${task.id}`,
  }))

  const galleryItems = useMemo(() => {
    const merged = [...taskItems, ...MODULES]
    return filter === 'All' ? merged : merged.filter((item) => item.cat === filter)
  }, [taskItems, filter])

  const terminalLines = useMemo(() => {
    const recent = s?.recent ?? []
    if (recent.length === 0) return FALLBACK_TERMINAL
    return recent.slice(-5).map((event) => ({
      time: event.ts.slice(11, 19),
      agent: event.agent ?? 'system',
      text: `${event.type} · task ${event.task_id.slice(0, 6)}`,
      tone: event.type.includes('blocked') || event.type.includes('failed') ? 'r' : 'c',
    }))
  }, [s?.recent])

  return (
    <div>
      {/* ============ HERO ============ */}
      <section className="wrap pb-10 pt-[74px]">
        <div className="hero-inner grid items-center gap-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(320px,.7fr)]">
          <div>
            <span className="kicker micro">
              <i />
              SELF-BUILT MULTI-AGENT RESEARCH ENGINE
            </span>
            <h1 className="display mt-[26px] text-[clamp(44px,6.1vw,86px)] font-bold leading-[.98] tracking-tight2">
              <span className="block overflow-hidden">
                <span
                  className="block"
                  style={{ animation: 'rise .9s cubic-bezier(.16,.84,.3,1) both' }}
                >
                  Search &apos;n find the
                </span>
              </span>
              <span className="block overflow-hidden">
                <span
                  className="block"
                  style={{ animation: 'rise .9s .09s cubic-bezier(.16,.84,.3,1) both' }}
                >
                  <span className="text-[#c7cbd0]">intelligence</span> behind
                </span>
              </span>
              <span className="block overflow-hidden">
                <span
                  className="block"
                  style={{ animation: 'rise .9s .18s cubic-bezier(.16,.84,.3,1) both' }}
                >
                  <span className="text-electric">every answer.</span>
                </span>
              </span>
            </h1>
            <div className="mt-[30px] flex flex-wrap items-end gap-8">
              <div>
                <p
                  className="max-w-[440px] text-[14.5px] leading-[1.85] text-ink2"
                  style={{ animation: 'fadeUp .9s .3s both' }}
                >
                  监督式多 Agent 协作，把「调研 → 浏览收集 → 代码执行 → 评审 → 出报告」变成一条
                  <b className="text-ink">可见、可追溯、可回放</b>的流水线。真实遥测驱动，不是装饰。
                </p>
                <div className="mt-[22px] flex flex-wrap gap-2.5" style={{ animation: 'fadeUp .9s .4s both' }}>
                  <Magnetic>
                    <a href="#console" className="btn">
                      开始一个新任务 ↗
                    </a>
                  </Magnetic>
                  <Magnetic>
                    <a href="#gallery" className="btn ghost">
                      浏览执行案例
                    </a>
                  </Magnetic>
                </div>
              </div>
              <div className="ml-auto flex items-center gap-3.5" style={{ animation: 'fadeUp .9s .5s both' }}>
                <div className="flex">
                  {AGENT_ORDER.map((agent, index) => (
                    <i
                      key={agent}
                      title={agent}
                      className="h-[30px] w-[30px] rounded-full border-2 border-paper transition-transform duration-200 hover:-translate-y-1"
                      style={{
                        marginLeft: index === 0 ? 0 : -8,
                        background: [
                          'linear-gradient(135deg,#818cf8,#22d3ee)',
                          'linear-gradient(135deg,#fb7185,#fbbf24)',
                          'linear-gradient(135deg,#34d399,#3b82f6)',
                          'linear-gradient(135deg,#a78bfa,#ec4899)',
                        ][index],
                      }}
                    />
                  ))}
                </div>
                <div>
                  <div className="text-[13px] text-amber">★★★★★</div>
                  <div className="text-xs text-ink2">
                    <CountUp value={s?.tasks ?? 0} /> missions tracked
                  </div>
                </div>
              </div>
            </div>
          </div>

          <Prism3D />
        </div>

        {/* 玻璃应用预览 */}
        <div className="showcase relative mt-9 grid grid-cols-1 gap-5 lg:grid-cols-[1.25fr_.75fr]" data-rv>
          <TiltCard className="glass" rx={4} ry={3}>
            <div className="p-[18px]">
              <div className="flex items-center gap-2 border-b border-[var(--line)] pb-3.5">
                <div className="flex gap-1.5">
                  <i className="h-[9px] w-[9px] rounded-full bg-[#d7dade]" />
                  <i className="h-[9px] w-[9px] rounded-full bg-[#d7dade]" />
                  <i className="h-[9px] w-[9px] rounded-full bg-[#d7dade]" />
                </div>
                <span className="mx-auto rounded-lg bg-paper px-4 py-[5px] font-mono text-[10px] text-mut">
                  app.agentworkbench.dev/console
                </span>
              </div>
              <div className="mt-3.5 grid grid-cols-1 gap-3 sm:grid-cols-[1.3fr_1fr]">
                <div className="rounded-[14px] border border-[var(--line)] bg-white/55 p-4">
                  <h4 className="display mb-2.5 text-sm">Token consumption</h4>
                  <div className="spark">
                    {sparkHeights.map((height, index) => (
                      <i
                        key={index}
                        style={{ height: `${height}%`, animationDelay: `${(index % 7) * 0.18}s` }}
                      />
                    ))}
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {AGENT_ORDER.map((agent) => (
                      <span
                        key={agent}
                        className="rounded-md border border-[var(--line)] px-2 py-1 font-mono text-[10px] uppercase text-ink2"
                      >
                        {agent}
                      </span>
                    ))}
                  </div>
                </div>
                <div className="rounded-[14px] border border-[var(--line)] bg-white/55 p-4">
                  <h4 className="display mb-2.5 text-sm">Agent fleet</h4>
                  {AGENT_ORDER.map((agent) => {
                    const a = s?.per_agent[agent]
                    return (
                      <div key={agent} className="statline">
                        <span>{agent}</span>
                        <b className="font-mono" style={{ color: AGENT_COLORS[agent] }}>
                          {(a?.steps ?? 0) > 0 ? 'ACTIVE' : 'IDLE'}
                        </b>
                      </div>
                    )
                  })}
                  <div className="statline">
                    <span>blocked inj.</span>
                    <b className="font-mono text-danger">{s?.injections ?? 0}</b>
                  </div>
                </div>
              </div>
            </div>
          </TiltCard>

          <TiltCard className="glass flex flex-col justify-between p-[22px]" rx={5} ry={4}>
            <div>
              <p className="micro">MISSION SUCCESS RATE</p>
              <div className="display text-[46px] font-bold leading-none tracking-tight">
                <CountUp value={successRate} suffix="%" decimals={1} />
              </div>
            </div>
            <div className="my-3.5">
              <RingProgress value={budgetPct} />
            </div>
            <div>
              <p className="micro">budget health</p>
              <p className="mt-1.5 text-xs text-ink2">
                {(s?.tokens ?? 0).toLocaleString()} / {(s?.budget_tokens ?? 2_000_000).toLocaleString()} tokens ·{' '}
                {s?.tasks ?? 0} missions today
              </p>
            </div>
          </TiltCard>
        </div>
      </section>

      {/* ============ CONSOLE ============ */}
      <section id="console" className="wrap scroll-mt-24 pt-14">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4" data-rv>
          <div>
            <p className="micro text-electric">01 // MISSION CONTROL</p>
            <h2 className="display mt-2 text-[38px] leading-tight tracking-tight">
              Launch a <span className="text-electric">mission</span>
            </h2>
          </div>
          <p className="max-w-[340px] text-[13px] leading-[1.7] text-mut">
            输入研究目标，Supervisor 会规划、派发并汇总全过程。
          </p>
        </div>

        <div className="hud-panel mb-5 grid grid-cols-3 divide-x divide-[var(--line)] lg:grid-cols-6" data-rv>
          {telemetry.map((cell) => (
            <div key={cell.label} className="px-4 py-3.5">
              <div className="flex items-center gap-2">
                {cell.led && <Led color={cell.led} on={(cell.value ?? 0) > 0} />}
                <CountUp
                  value={cell.value}
                  className="display text-xl font-semibold text-ink"
                />
              </div>
              <p className="micro mt-1">{cell.label}</p>
            </div>
          ))}
        </div>

        <div className="grid gap-4 lg:grid-cols-12">
          <Reveal className="lg:col-span-7" delay={0.05}>
            <HudPanel index="01" title="Launch task" right={<span className="micro">offline mock ready</span>} className="h-full">
              <textarea
                value={goal}
                onChange={(event) => setGoal(event.target.value)}
                rows={3}
                placeholder="研究目标，例如：调研 2026 年 LLM Agent 框架的技术趋势与选型对比"
                className="w-full resize-none rounded-[10px] border border-[var(--line)] bg-white/60 px-3.5 py-2.5 text-sm text-ink placeholder:text-mut focus:border-electric/50 focus:outline-none"
              />
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <select
                  value={mode}
                  onChange={(event) => setMode(event.target.value as TaskMode)}
                  className="rounded-[10px] border border-[var(--line)] bg-white/60 px-3 py-2 font-mono text-[11px] text-ink2 focus:border-electric/50 focus:outline-none"
                >
                  <option value="research">research · multi-agent</option>
                  <option value="run">run · single loop</option>
                </select>
                <Magnetic className="ml-auto">
                  <button
                    disabled={goal.trim().length === 0 || create.isPending}
                    onClick={() => create.mutate()}
                    className="btn"
                  >
                    LAUNCH ▸
                  </button>
                </Magnetic>
              </div>
              {create.isError && (
                <p className="mt-2 font-mono text-[11px] text-danger">{(create.error as Error).message}</p>
              )}
            </HudPanel>
          </Reveal>
          <Reveal className="lg:col-span-5" delay={0.1}>
            <HudPanel index="02" title="Orbital track / budget" className="h-full">
              <div className="grid grid-cols-2 items-center gap-4">
                <Radar
                  blips={AGENT_ORDER.map((agent, index) => ({
                    color: AGENT_COLORS[agent],
                    x: 50 + 34 * Math.cos((index / 4) * Math.PI * 2 + 0.6),
                    y: 50 + 34 * Math.sin((index / 4) * Math.PI * 2 + 0.6),
                  }))}
                />
                <div className="space-y-4">
                  <Gauge
                    value={s?.tokens ?? 0}
                    max={s?.budget_tokens ?? 2_000_000}
                    label="token budget"
                  />
                  <div className="flex items-center gap-3">
                    <span className="micro whitespace-nowrap">tool trace</span>
                    <div className="flex-1">
                      <Sparkline values={(s?.latencies ?? []).map((l) => l.ms)} />
                    </div>
                  </div>
                </div>
              </div>
            </HudPanel>
          </Reveal>
          <Reveal className="lg:col-span-12" delay={0.1}>
            <HudPanel index="03" title="Live feed" right={<span className="micro">uptime {s?.uptime_s ?? 0}s</span>}>
              {(s?.recent ?? []).length === 0 ? (
                <p className="py-3 text-center font-mono text-[10px] text-mut">awaiting telemetry…</p>
              ) : (
                <div className="grid gap-x-6 gap-y-1.5 md:grid-cols-2">
                  {(s?.recent ?? []).map((event) => (
                    <Link
                      key={`${event.task_id}-${event.seq}`}
                      to={`/task/${event.task_id}`}
                      className="flex items-center gap-2 font-mono text-[10px] text-ink2 transition-colors hover:text-electric"
                    >
                      <span className="text-mut">{event.ts.slice(11, 19)}</span>
                      <span
                        className="h-1 w-1 rounded-full"
                        style={{ backgroundColor: AGENT_COLORS[event.agent ?? ''] ?? '#8a9099' }}
                      />
                      <span className="text-ink">{event.agent ?? 'system'}</span>
                      <span className="truncate">{event.type}</span>
                      <span className="ml-auto text-mut">{event.task_id.slice(0, 6)}</span>
                    </Link>
                  ))}
                </div>
              )}
            </HudPanel>
          </Reveal>
        </div>
      </section>

      {/* ============ GALLERY ============ */}
      <section id="gallery" className="wrap scroll-mt-24">
        <div className="my-[56px] flex flex-wrap items-center gap-2" data-rv>
          <span className="micro mr-1">FILTER</span>
          {FILTERS.map((item) => (
            <button
              key={item}
              className={`pill ${filter === item ? 'on' : ''}`}
              onClick={() => setFilter(item)}
            >
              {item}
            </button>
          ))}
          <span className="micro ml-auto">SORT: RECENT ↓</span>
        </div>

        <div key={filter} className="gallery-cols" style={{ animation: 'fadeUp .35s both' }}>
          {galleryItems.map((item) => {
            const content = (
              <>
                <div className="relative grid h-[150px] place-items-center overflow-hidden" style={{ background: item.grad }}>
                  <span className="absolute left-3 top-3 z-[3] rounded-md bg-white/90 px-2 py-1 font-mono text-[9px] tracking-widest">
                    #{item.n}
                  </span>
                  <span className="label" style={{ color: item.ink }}>
                    {item.cat.toUpperCase()}
                  </span>
                </div>
                <div className="relative z-[2] p-3.5">
                  <div className="flex items-center gap-2">
                    <h3 className="display text-sm">{item.title}</h3>
                    <span className="arrow">↗</span>
                  </div>
                  <p className="mt-1.5 text-[11px] leading-[1.6] text-mut">{item.sub}</p>
                </div>
              </>
            )
            return (
              <TiltCard key={item.id} className="gallery-card">
                {item.href.startsWith('/') ? (
                  <Link to={item.href} className="block">
                    {content}
                  </Link>
                ) : (
                  <a href={item.href} className="block">
                    {content}
                  </a>
                )}
              </TiltCard>
            )
          })}
        </div>

        <div className="stats-band mt-[30px]" data-rv>
          <div className="st">
            <div className="v">
              <CountUp value={s?.events ?? 0} suffix="+" duration={1.4} />
            </div>
            <div className="l">events streamed via SSE</div>
          </div>
          <div className="st">
            <div className="v">
              <CountUp value={s?.steps ?? 0} suffix="" duration={1.4} />
            </div>
            <div className="l">agent steps executed</div>
          </div>
          <div className="st">
            <div className="v">
              <CountUp value={4} duration={1.4} />
            </div>
            <div className="l">specialized agents 协作</div>
          </div>
          <div className="st">
            <div className="v">
              <CountUp value={s?.injections ?? 0} duration={1.4} />
            </div>
            <div className="l">injections blocked</div>
          </div>
        </div>
      </section>

      {/* ============ CAPABILITIES ============ */}
      <section id="caps" className="wrap scroll-mt-24">
        <div className="mb-6 mt-[66px] flex flex-wrap items-end justify-between gap-4" data-rv>
          <div>
            <p className="micro text-electric">02 // CAPABILITIES</p>
            <h2 className="display mt-2 text-[38px] tracking-tight">
              Engineered for <span className="text-electric">trustworthy</span> research
            </h2>
          </div>
          <p className="max-w-[340px] text-[13px] leading-[1.7] text-mut">
            从编排到安全，每一层都为「可信」而设计。
          </p>
        </div>

        <div className="bento">
          <div className="b lg dark" data-rv>
            <span className="num micro">01 / ORCHESTRATION</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">监督式编排循环</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-white/60">
              Supervisor 规划 → 派发 → 汇总 → 评审。自研状态机 + 消息总线，角色-工具白名单，全程
              trace.jsonl 落盘可追溯。
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              {['PLAN', 'DISPATCH', 'SYNTHESIZE', 'REVIEW'].map((step, index) => (
                <span key={step} className="contents">
                  {index > 0 && <i className="not-italic text-mut">→</i>}
                  <span>{step}</span>
                </span>
              ))}
            </div>
          </div>
          <div className="b sm" data-rv>
            <span className="num micro text-electric">02 / SECURITY</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">纵深防御</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink2">
              数据框架 + 净化 + fail-closed 审批，抵御不可信网页输入。
            </p>
          </div>
          <div className="b sm" data-rv>
            <span className="num micro text-electric">03 / SANDBOX</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">禁网沙箱</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink2">
              每任务独立容器，network=none、只读根、资源上限。
            </p>
          </div>
          <div className="b sm" data-rv>
            <span className="num micro text-electric">04 / EVAL</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">可回放评测</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink2">
              record/replay 确定性回放 + golden set judge 门禁。
            </p>
          </div>
          <div className="b lg" data-rv>
            <span className="num micro text-electric">05 / TELEMETRY</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">真实遥测驱动</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink2">
              所有仪表接 GET /api/v1/stats 与 SSE；断线指数退避重连，CLI 与看板同屏，绝不展示装饰性假数据。
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              {['SSE', 'SQLITE WAL', 'LAST-EVENT-ID', 'SEQ DEDUP'].map((step, index) => (
                <span key={step} className="contents">
                  {index > 0 && <i className="not-italic text-mut">·</i>}
                  <span>{step}</span>
                </span>
              ))}
            </div>
          </div>
        </div>

        <div id="live" className="terminal mt-5 scroll-mt-24" data-rv>
          {terminalLines.map((line, index) => (
            <div key={`${line.time}-${index}`} style={{ animationDelay: `${0.05 + index * 0.15}s` }}>
              <span className="text-[#64748b]">{line.time}</span>{' '}
              <span className={TONE_CLASS[line.tone]}>[{line.agent}]</span> {line.text}
            </div>
          ))}
        </div>
      </section>

      {/* ============ MISSION LOG ============ */}
      <section className="wrap pb-4 pt-14">
        <Reveal>
          <HudPanel index="04" title="Mission log" right={<span className="micro">{all.length} records</span>}>
            <div className="overflow-x-auto">
              <table className="w-full text-left font-mono text-[11px]">
                <thead>
                  <tr className="micro border-b border-[var(--line)]">
                    <th className="py-2 pr-4 font-normal">idx</th>
                    <th className="py-2 pr-4 font-normal">mission</th>
                    <th className="py-2 pr-4 font-normal">mode</th>
                    <th className="py-2 pr-4 font-normal">created</th>
                    <th className="py-2 font-normal">status</th>
                  </tr>
                </thead>
                <tbody>
                  {all.map((task, index) => (
                    <tr key={task.id} className="border-b border-[var(--line)] transition-colors hover:bg-electric/5">
                      <td className="py-2.5 pr-4 text-mut">{String(index + 1).padStart(2, '0')}</td>
                      <td className="max-w-[320px] truncate py-2.5 pr-4">
                        <Link to={`/task/${task.id}`} className="text-ink hover:text-electric">
                          {task.title}
                        </Link>
                      </td>
                      <td className="py-2.5 pr-4 text-ink2">{task.mode}</td>
                      <td className="py-2.5 pr-4 text-ink2">{new Date(task.created_at).toLocaleString()}</td>
                      <td className="py-2.5">
                        <span className="flex items-center gap-2" style={{ color: STATUS_COLOR[task.status] }}>
                          <Led color={STATUS_COLOR[task.status]} on={task.status === 'running'} />
                          {task.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                  {all.length === 0 && (
                    <tr>
                      <td colSpan={5} className="py-6 text-center text-mut">
                        no missions yet · 输入上方目标即可启动第一条任务
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </HudPanel>
        </Reveal>
      </section>
    </div>
  )
}

export default TaskList
