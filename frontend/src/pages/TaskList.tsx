import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Gauge, HudPanel, Led, Radar, Sparkline } from '../components/hud'
import { Magnetic, TiltCard } from '../components/interaction'
import { CountUp, Reveal } from '../components/motion'
import { Prism3D } from '../components/Prism3D'
import { AGENT_COLORS, AGENT_ORDER, AGENT_TEXT_COLORS } from '../lib/agents'
import { api } from '../lib/api'
import type { TaskMode, TaskStatus } from '../lib/types'

/* Bright LED colors (decorative); text uses the AA variants below (FE-01). */
const STATUS_COLOR: Record<TaskStatus, string> = {
  pending: '#8a9099',
  running: '#0ea5e9',
  completed: '#4f46e5',
  failed: '#e11d48',
  cancelled: '#e11d48',
  interrupted: '#f59e0b',
}

const STATUS_TEXT_COLOR: Record<TaskStatus, string> = {
  pending: '#656c7a',
  running: '#0e7490',
  completed: '#4f46e5',
  failed: '#be123c',
  cancelled: '#be123c',
  interrupted: '#b45309',
}

const STATUS_ICON: Record<TaskStatus, string> = {
  pending: '◌',
  running: '▸',
  completed: '✓',
  failed: '✕',
  cancelled: '⊘',
  interrupted: '⏸',
}

const FILTERS = ['全部', '调研', '代码', '报告'] as const

type GalleryItem = {
  id: string
  title: string
  sub: string
  cat: string
  color: string
  grad: string
  ink: string
  href: string
}

const TONE_CLASS: Record<string, string> = {
  c: 'text-[#38bdf8]',
  y: 'text-[#fbbf24]',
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
        background: `conic-gradient(var(--brand) 0 ${pct}%, rgba(79,70,229,.12) ${pct}%)`,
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
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>('全部')
  // L30：分页状态，列表按 limit/offset 拉取，避免一次性加载全量
  const pageSize = 50
  const [page, setPage] = useState(0)

  const tasks = useQuery({
    queryKey: ['tasks', pageSize, page],
    queryFn: () => api.listTasks({ limit: pageSize, offset: page * pageSize }),
    refetchInterval: 3000,
  })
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

  // L30：稳定 all 引用，避免每次渲染新建空数组导致下游 useMemo 失效
  const all = useMemo(() => tasks.data ?? [], [tasks.data])
  const s = stats.data
  const successRate = s && s.tasks > 0 ? (s.completed / s.tasks) * 100 : null
  // 环形图展示「预算健康度」：剩余额度占比，越满越健康。
  const budgetPct = s
    ? Math.max(0, 100 - Math.round((s.tokens / Math.max(1, s.budget_tokens)) * 100))
    : null

  const telemetry = [
    { label: '任务', value: s?.tasks ?? 0 },
    { label: '已完成', value: s?.completed ?? 0 },
    { label: '运行中', value: s?.running ?? 0, led: '#0ea5e9' },
    { label: 'tokens', value: s?.tokens ?? 0 },
    { label: '事件', value: s?.events ?? 0 },
    { label: '拦截注入', value: s?.injections ?? 0, led: '#f59e0b' },
  ]

  const sparkValues = (s?.latencies ?? []).slice(-22).map((l) => l.ms)
  const sparkMax = Math.max(...sparkValues, 1)
  const sparkHeights =
    sparkValues.length >= 2 ? sparkValues.map((v) => 18 + (v / sparkMax) * 82) : []

  // L30：taskItems 一并纳入 useMemo，避免每次渲染新建数组导致下游 memo 失效
  const taskItems: GalleryItem[] = useMemo(
    () =>
      all.map((task) => ({
        id: task.id,
        title: task.title,
        sub: `${task.mode} · ${task.status} · ${new Date(task.created_at).toLocaleDateString()}`,
        cat: task.status === 'completed' ? '报告' : task.mode === 'research' ? '调研' : '代码',
        color: '#4f46e5',
        grad: 'linear-gradient(135deg,#e0e7ff,#cffafe)',
        ink: '#312e81',
        href: `/task/${task.id}`,
      })),
    [all],
  )

  const galleryItems = useMemo(() => {
    return filter === '全部' ? taskItems : taskItems.filter((item) => item.cat === filter)
  }, [taskItems, filter])

  // L30：当前页是否还有更多（等于页大小时可能还有下一页）
  const hasMore = all.length === pageSize

  const terminalLines = useMemo(() => {
    const recent = s?.recent ?? []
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
              自研多 Agent 研究引擎
            </span>
            <h1 className="display mt-[26px] text-[clamp(44px,6.1vw,86px)] font-bold leading-[.98] tracking-tight2">
              <span className="block overflow-hidden">
                <span
                  className="block"
                  style={{ animation: 'rise .9s cubic-bezier(.16,.84,.3,1) both' }}
                >
                  看清每个答案
                </span>
              </span>
              <span className="block overflow-hidden">
                <span
                  className="block"
                  style={{ animation: 'rise .9s .09s cubic-bezier(.16,.84,.3,1) both' }}
                >
                  背后的<span className="text-muted">智能</span>
                </span>
              </span>
              <span className="block overflow-hidden">
                <span
                  className="block"
                  style={{ animation: 'rise .9s .18s cubic-bezier(.16,.84,.3,1) both' }}
                >
                  <span className="text-brand">如何诞生。</span>
                </span>
              </span>
            </h1>
            <div className="mt-[30px] flex flex-wrap items-end gap-8">
              <div>
                <p
                  className="max-w-[440px] text-[14.5px] leading-[1.85] text-ink-soft"
                  style={{ animation: 'fadeUp .9s .3s both' }}
                >
                  监督式多 Agent 协作，把「调研 → 浏览收集 → 代码执行 → 评审 → 出报告」变成一条
                  <b className="text-ink">可见、可追溯、可回放</b>的流水线。真实遥测驱动，不是装饰。
                </p>
                <div
                  className="mt-[22px] flex flex-wrap gap-2.5"
                  style={{ animation: 'fadeUp .9s .4s both' }}
                >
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
              <div
                className="ml-auto flex items-center gap-3.5"
                style={{ animation: 'fadeUp .9s .5s both' }}
              >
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
                <div className="text-xs text-ink-soft">
                  <CountUp value={s?.tasks ?? 0} /> 个任务跟踪中
                </div>
              </div>
            </div>
          </div>

          <Prism3D />
        </div>

        {/* 玻璃应用预览 */}
        <div
          className="showcase relative mt-9 grid grid-cols-1 gap-5 lg:grid-cols-[1.25fr_.75fr]"
          data-rv
        >
          <TiltCard className="glass" rx={4} ry={3}>
            <div className="p-[18px]">
              <div className="flex items-center gap-2 border-b border-[var(--line)] pb-3.5">
                <div className="flex gap-1.5">
                  <i className="h-[9px] w-[9px] rounded-full bg-[#d7dade]" />
                  <i className="h-[9px] w-[9px] rounded-full bg-[#d7dade]" />
                  <i className="h-[9px] w-[9px] rounded-full bg-[#d7dade]" />
                </div>
                <span className="mx-auto rounded-lg bg-paper px-4 py-[5px] font-mono text-[10px] text-muted">
                  agentworkbench · 本地控制台
                </span>
              </div>
              <div className="mt-3.5 grid grid-cols-1 gap-3 sm:grid-cols-[1.3fr_1fr]">
                <div className="rounded-[14px] border border-[var(--line)] bg-white/55 p-4">
                  <h4 className="display mb-2.5 text-sm">工具延迟（ms）</h4>
                  {sparkHeights.length >= 2 ? (
                    <div className="spark">
                      {sparkHeights.map((height, index) => (
                        <i
                          key={index}
                          style={{ height: `${height}%`, animationDelay: `${(index % 7) * 0.18}s` }}
                        />
                      ))}
                    </div>
                  ) : (
                    <p className="py-4 text-center font-mono text-[10px] text-muted">
                      暂无延迟采样
                    </p>
                  )}
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {AGENT_ORDER.map((agent) => (
                      <span
                        key={agent}
                        className="rounded-md border border-[var(--line)] px-2 py-1 font-mono text-[10px] uppercase text-ink-soft"
                      >
                        {agent}
                      </span>
                    ))}
                  </div>
                </div>
                <div className="rounded-[14px] border border-[var(--line)] bg-white/55 p-4">
                  <h4 className="display mb-2.5 text-sm">Agent 编队</h4>
                  {AGENT_ORDER.map((agent) => {
                    const a = s?.per_agent[agent]
                    return (
                      <div key={agent} className="statline">
                        <span>{agent}</span>
                        <b className="font-mono" style={{ color: AGENT_TEXT_COLORS[agent] }}>
                          {(a?.steps ?? 0) > 0 ? '活跃' : '空闲'}
                        </b>
                      </div>
                    )
                  })}
                  <div className="statline">
                    <span>已拦截注入</span>
                    <b className="font-mono text-danger">{s?.injections ?? 0}</b>
                  </div>
                </div>
              </div>
            </div>
          </TiltCard>

          <TiltCard className="glass flex flex-col justify-between p-[22px]" rx={5} ry={4}>
            {s && successRate !== null && budgetPct !== null ? (
              <>
                <div>
                  <p className="micro">任务成功率</p>
                  <div className="display text-[46px] font-bold leading-none tracking-tight">
                    <CountUp value={successRate} suffix="%" decimals={1} />
                  </div>
                </div>
                <div className="my-3.5">
                  <RingProgress value={budgetPct} />
                </div>
                <div>
                  <p className="micro">预算健康度</p>
                  <p className="mt-1.5 text-xs text-ink-soft">
                    {s.tokens.toLocaleString()} / {s.budget_tokens.toLocaleString()} tokens · 共{' '}
                    {s.tasks} 个任务
                  </p>
                </div>
              </>
            ) : (
              <div className="grid h-full place-items-center py-6">
                <p className="text-center font-mono text-[11px] leading-6 text-muted">
                  暂无遥测数据
                  <br />
                  启动任务后展示真实统计
                </p>
              </div>
            )}
          </TiltCard>
        </div>
      </section>

      {/* ============ CONSOLE ============ */}
      <section id="console" className="wrap scroll-mt-24 pt-14">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4" data-rv>
          <div>
            <p className="micro text-brand">01 // 任务控制台</p>
            <h2 className="display mt-2 text-[38px] leading-tight tracking-tight">
              启动一个<span className="text-brand">研究任务</span>
            </h2>
          </div>
          <p className="max-w-[340px] text-[13px] leading-[1.7] text-muted">
            输入研究目标，Supervisor 会规划、派发并汇总全过程。
          </p>
        </div>

        <div
          className="hud-panel mb-5 grid grid-cols-3 divide-x divide-[var(--line)] lg:grid-cols-6"
          data-rv
        >
          {telemetry.map((cell) => (
            <div key={cell.label} className="px-4 py-3.5">
              <div className="flex items-center gap-2">
                {cell.led && <Led color={cell.led} on={(cell.value ?? 0) > 0} />}
                <CountUp value={cell.value} className="display text-xl font-semibold text-ink" />
              </div>
              <p className="micro mt-1">{cell.label}</p>
            </div>
          ))}
        </div>

        <div className="grid gap-4 lg:grid-cols-12">
          <Reveal className="lg:col-span-7" delay={0.05}>
            <HudPanel
              index="01"
              title="启动任务"
              right={<span className="micro">离线 mock 就绪</span>}
              className="h-full"
            >
              <textarea
                value={goal}
                onChange={(event) => setGoal(event.target.value)}
                rows={3}
                aria-label="研究目标"
                placeholder="研究目标，例如：调研 2026 年 LLM Agent 框架的技术趋势与选型对比"
                className="w-full resize-none rounded-[10px] border border-[var(--line)] bg-white/60 px-3.5 py-2.5 text-sm text-ink placeholder:text-muted focus:border-brand/50"
              />
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <select
                  value={mode}
                  onChange={(event) => setMode(event.target.value as TaskMode)}
                  aria-label="任务模式"
                  className="rounded-[10px] border border-[var(--line)] bg-white/60 px-3 py-2 font-mono text-[11px] text-ink-soft focus:border-brand/50"
                >
                  <option value="research">research · 多 Agent 协作</option>
                  <option value="run">run · 单循环</option>
                </select>
                <Magnetic className="ml-auto">
                  <button
                    disabled={goal.trim().length === 0 || create.isPending}
                    onClick={() => create.mutate()}
                    className="btn"
                  >
                    启动 ▸
                  </button>
                </Magnetic>
              </div>
              {create.isError && (
                <p className="mt-2 font-mono text-[11px] text-danger">
                  {(create.error as Error).message}
                </p>
              )}
            </HudPanel>
          </Reveal>
          <Reveal className="lg:col-span-5" delay={0.1}>
            <HudPanel index="02" title="预算轨道" className="h-full">
              <div className="grid grid-cols-2 items-center gap-4">
                <Radar
                  blips={AGENT_ORDER.map((agent, index) => ({
                    color: AGENT_COLORS[agent],
                    x: 50 + 34 * Math.cos((index / 4) * Math.PI * 2 + 0.6),
                    y: 50 + 34 * Math.sin((index / 4) * Math.PI * 2 + 0.6),
                  }))}
                />
                <div className="space-y-4">
                  <Gauge value={s?.tokens ?? 0} max={s?.budget_tokens ?? 0} label="token 预算" />
                  <div className="flex items-center gap-3">
                    <span className="micro whitespace-nowrap">工具轨迹</span>
                    <div className="flex-1">
                      <Sparkline values={(s?.latencies ?? []).map((l) => l.ms)} />
                    </div>
                  </div>
                </div>
              </div>
            </HudPanel>
          </Reveal>
          <Reveal className="lg:col-span-12" delay={0.1}>
            <HudPanel
              index="03"
              title="实时动态"
              right={<span className="micro">已运行 {s?.uptime_s ?? 0}s</span>}
            >
              {(s?.recent ?? []).length === 0 ? (
                <p className="py-3 text-center font-mono text-[10px] text-muted">等待遥测…</p>
              ) : (
                <div className="grid gap-x-6 gap-y-1.5 md:grid-cols-2">
                  {(s?.recent ?? []).map((event) => (
                    <Link
                      key={`${event.task_id}-${event.seq}`}
                      to={`/task/${event.task_id}`}
                      className="flex items-center gap-2 font-mono text-[10px] text-ink-soft transition-colors hover:text-brand"
                    >
                      <span className="text-muted">{event.ts.slice(11, 19)}</span>
                      <span
                        className="h-1 w-1 rounded-full"
                        style={{ backgroundColor: AGENT_COLORS[event.agent ?? ''] ?? '#8a9099' }}
                      />
                      <span className="text-ink">{event.agent ?? 'system'}</span>
                      <span className="truncate">{event.type}</span>
                      <span className="ml-auto text-muted">{event.task_id.slice(0, 6)}</span>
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
          <span className="micro mr-1">筛选</span>
          {FILTERS.map((item) => (
            <button
              key={item}
              className={`pill ${filter === item ? 'on' : ''}`}
              onClick={() => setFilter(item)}
            >
              {item}
            </button>
          ))}
          <span className="micro ml-auto">排序：最新 ↓</span>
        </div>

        {galleryItems.length === 0 && (
          <p className="py-10 text-center font-mono text-[11px] text-muted">
            暂无任务 · 在上方任务控制台输入目标即可启动第一条任务
          </p>
        )}
        <div key={filter} className="gallery-cols" style={{ animation: 'fadeUp .35s both' }}>
          {galleryItems.map((item) => {
            const content = (
              <>
                <div
                  className="relative grid h-[150px] place-items-center overflow-hidden"
                  style={{ background: item.grad }}
                >
                  <span className="label" style={{ color: item.ink }}>
                    {item.cat}
                  </span>
                </div>
                <div className="relative z-[2] p-3.5">
                  <div className="flex items-center gap-2">
                    <h3 className="display text-sm">{item.title}</h3>
                    <span className="arrow">↗</span>
                  </div>
                  <p className="mt-1.5 text-[11px] leading-[1.6] text-muted">{item.sub}</p>
                </div>
              </>
            )
            return (
              <TiltCard key={item.id} className="gallery-card">
                <Link to={item.href} className="block">
                  {content}
                </Link>
              </TiltCard>
            )
          })}
        </div>

        <div className="stats-band mt-[30px]" data-rv>
          <div className="st">
            <div className="v">
              <CountUp value={s?.events ?? 0} suffix="+" duration={1.4} />
            </div>
            <div className="l">SSE 推送事件</div>
          </div>
          <div className="st">
            <div className="v">
              <CountUp value={s?.steps ?? 0} suffix="" duration={1.4} />
            </div>
            <div className="l">Agent 执行步数</div>
          </div>
          <div className="st">
            <div className="v">
              <CountUp value={4} duration={1.4} />
            </div>
            <div className="l">专职 Agent 协作</div>
          </div>
          <div className="st">
            <div className="v">
              <CountUp value={s?.injections ?? 0} duration={1.4} />
            </div>
            <div className="l">已拦截注入</div>
          </div>
        </div>
      </section>

      {/* ============ CAPABILITIES ============ */}
      <section id="caps" className="wrap scroll-mt-24">
        <div className="mb-6 mt-[66px] flex flex-wrap items-end justify-between gap-4" data-rv>
          <div>
            <p className="micro text-brand">02 // 能力矩阵</p>
            <h2 className="display mt-2 text-[38px] tracking-tight">
              为<span className="text-brand">可信</span>研究而设计
            </h2>
          </div>
          <p className="max-w-[340px] text-[13px] leading-[1.7] text-muted">
            从编排到安全，每一层都为「可信」而设计。
          </p>
        </div>

        <div className="bento">
          <div className="b lg dark" data-rv>
            <span className="num micro">01 / 编排</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">监督式编排循环</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-white/60">
              Supervisor 规划 → 派发 → 汇总 → 评审。自研状态机 + 消息总线，角色-工具白名单，全程
              trace.jsonl 落盘可追溯。
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              {['规划', '派发', '汇总', '评审'].map((step, index) => (
                <span key={step} className="contents">
                  {index > 0 && <i className="not-italic text-white/60">→</i>}
                  <span>{step}</span>
                </span>
              ))}
            </div>
          </div>
          <div className="b sm" data-rv>
            <span className="num micro text-brand">02 / 安全</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">纵深防御</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink-soft">
              数据框架 + 净化 + fail-closed 审批，抵御不可信网页输入。
            </p>
          </div>
          <div className="b sm" data-rv>
            <span className="num micro text-brand">03 / 沙箱</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">禁网沙箱</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink-soft">
              每任务独立容器，network=none、只读根、资源上限。
            </p>
          </div>
          <div className="b sm" data-rv>
            <span className="num micro text-brand">04 / 评测</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">可回放评测</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink-soft">
              record/replay 确定性回放 + golden set judge 门禁。
            </p>
          </div>
          <div className="b lg" data-rv>
            <span className="num micro text-brand">05 / 遥测</span>
            <h3 className="display mt-3.5 text-[19px] tracking-tight">真实遥测驱动</h3>
            <p className="mt-2 text-[13px] leading-[1.8] text-ink-soft">
              所有仪表接 GET /api/v1/stats 与 SSE；断线指数退避重连，CLI
              与看板同屏，绝不展示装饰性假数据。
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              {['SSE', 'SQLITE WAL', 'LAST-EVENT-ID', 'SEQ DEDUP'].map((step, index) => (
                <span key={step} className="contents">
                  {index > 0 && <i className="not-italic text-muted">·</i>}
                  <span>{step}</span>
                </span>
              ))}
            </div>
          </div>
        </div>

        <div id="live" className="terminal mt-5 scroll-mt-24" data-rv>
          {terminalLines.length === 0 ? (
            <div className="text-[#94a3b8]">等待遥测… 启动任务后这里显示真实事件</div>
          ) : (
            terminalLines.map((line, index) => (
              <div
                key={`${line.time}-${index}`}
                style={{ animationDelay: `${0.05 + index * 0.15}s` }}
              >
                <span className="text-[#94a3b8]">{line.time}</span>{' '}
                <span className={TONE_CLASS[line.tone]}>[{line.agent}]</span> {line.text}
              </div>
            ))
          )}
        </div>
      </section>

      {/* ============ MISSION LOG ============ */}
      <section className="wrap pb-4 pt-14">
        <Reveal>
          <HudPanel
            index="04"
            title="任务记录"
            right={<span className="micro">{all.length} 条记录</span>}
          >
            <div className="overflow-x-auto">
              <table className="w-full text-left font-mono text-[11px]">
                <thead>
                  <tr className="micro border-b border-[var(--line)]">
                    <th className="py-2 pr-4 font-normal">序号</th>
                    <th className="py-2 pr-4 font-normal">任务</th>
                    <th className="py-2 pr-4 font-normal">模式</th>
                    <th className="py-2 pr-4 font-normal">创建时间</th>
                    <th className="py-2 font-normal">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {all.map((task, index) => (
                    <tr
                      key={task.id}
                      className="border-b border-[var(--line)] transition-colors hover:bg-brand/5"
                    >
                      <td className="py-2.5 pr-4 text-muted">
                        {String(index + 1).padStart(2, '0')}
                      </td>
                      <td className="max-w-[320px] truncate py-2.5 pr-4">
                        <Link to={`/task/${task.id}`} className="text-ink hover:text-brand">
                          {task.title}
                        </Link>
                      </td>
                      <td className="py-2.5 pr-4 text-ink-soft">{task.mode}</td>
                      <td className="py-2.5 pr-4 text-ink-soft">
                        {new Date(task.created_at).toLocaleString()}
                      </td>
                      <td className="py-2.5">
                        <span
                          className="flex items-center gap-2"
                          style={{ color: STATUS_TEXT_COLOR[task.status] }}
                        >
                          <Led color={STATUS_COLOR[task.status]} on={task.status === 'running'} />
                          <span aria-hidden="true">{STATUS_ICON[task.status]}</span>
                          {task.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                  {all.length === 0 && (
                    <tr>
                      <td colSpan={5} className="py-6 text-center text-muted">
                        暂无任务 · 输入上方目标即可启动第一条任务
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <div className="mt-3 flex items-center justify-between">
              <span className="micro text-muted">
                第 {page + 1} 页 · 每页 {pageSize} 条
              </span>
              <div className="flex gap-2">
                <button
                  className="pill"
                  disabled={page === 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                >
                  ← 上一页
                </button>
                <button
                  className="pill"
                  disabled={!hasMore}
                  onClick={() => setPage((p) => p + 1)}
                >
                  下一页 →
                </button>
              </div>
            </div>
          </HudPanel>
        </Reveal>
      </section>
    </div>
  )
}

export default TaskList
