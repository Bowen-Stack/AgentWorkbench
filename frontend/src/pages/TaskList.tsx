import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { CountUp, Reveal } from '../components/motion'
import { RuntimeModeReadout } from '../components/RunModeBanner'
import { LatencyTicks, StatusIcon, TrackBar } from '../components/transit'
import { TransitDiagram } from '../components/TransitDiagram'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { AGENT_COLORS, AGENT_LABELS, AGENT_ORDER, AGENT_TEXT_COLORS } from '../lib/agents'
import { ApiError, api, resetApiKeyPrompt } from '../lib/api'
import { extractRuntimeModes } from '../lib/runtimeMode'
import type { TaskCreate, TaskMode, TaskStatus, WorkRole } from '../lib/types'
import { isDeletableStatus } from '../lib/types'

const WORK_ROLES: { role: WorkRole; label: string }[] = [
  { role: 'researcher', label: '调研 Researcher' },
  { role: 'coder', label: '编码 Coder' },
  { role: 'reviewer', label: '评审 Reviewer' },
]

const STATUS_COLOR: Record<TaskStatus, string> = {
  pending: '#93A3BE',
  running: '#5B93FF',
  completed: '#6FCF97',
  failed: '#FF6B5A',
  cancelled: '#FF6B5A',
  interrupted: '#F2BE6B',
}

const STATUS_LABEL: Record<TaskStatus, string> = {
  pending: '待启动',
  running: '运行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
}

const FILTER_OPTIONS = [
  { key: 'all', label: '全部' },
  { key: 'research', label: '多 Agent (research)' },
  { key: 'run', label: '单 Agent (run)' },
  { key: 'completed', label: '已完成' },
] as const
type FilterKey = (typeof FILTER_OPTIONS)[number]['key']

function StatusMark({ status }: { status: TaskStatus }) {
  return (
    <span className="status-mark" style={{ color: STATUS_COLOR[status] }}>
      <StatusIcon status={status} />
      {STATUS_LABEL[status]}
    </span>
  )
}

export function TaskList() {
  useDocumentTitle('线网总览')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [goal, setGoal] = useState('')
  const [mode, setMode] = useState<TaskMode>('research')
  const [agentId, setAgentId] = useState('')
  const [roleAgents, setRoleAgents] = useState<Record<WorkRole, string>>({
    researcher: '',
    coder: '',
    reviewer: '',
  })
  const [filter, setFilter] = useState<FilterKey>('all')
  const [sortDesc, setSortDesc] = useState(true)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const pageSize = 50
  const [page, setPage] = useState(0)

  const listParams = useMemo(() => {
    const params: {
      limit: number
      offset: number
      status?: string
      mode?: string
      sort: 'created_asc' | 'created_desc'
    } = {
      limit: pageSize,
      offset: page * pageSize,
      sort: sortDesc ? 'created_desc' : 'created_asc',
    }
    if (filter === 'research' || filter === 'run') params.mode = filter
    else if (filter === 'completed') params.status = 'completed'
    return params
  }, [page, pageSize, filter, sortDesc])

  const tasks = useQuery({
    queryKey: ['tasks', pageSize, page, filter, sortDesc],
    queryFn: () => api.listTasks(listParams),
    refetchInterval: 3000,
  })
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.getStats, refetchInterval: 2000 })
  const agentsQuery = useQuery({ queryKey: ['agents'], queryFn: api.listAgents })
  const usableAgents = useMemo(
    () => (agentsQuery.data?.custom ?? []).filter((item) => item.published_version != null),
    [agentsQuery.data],
  )

  // AW: creating a task starts it immediately so the user lands on a running task
  // instead of a pending screen. A start failure is carried to the detail page.
  const create = useMutation({
    mutationFn: async (preset?: {
      goal: string
      mode: TaskMode
      agentId?: string
      roleAgents?: Record<WorkRole, string>
    }) => {
      const g = preset?.goal ?? goal
      const m = preset?.mode ?? mode
      const chosenAgent = preset?.agentId ?? agentId
      const chosenRoles = preset?.roleAgents ?? roleAgents
      const body: TaskCreate = { title: g.slice(0, 50), goal: g, mode: m }
      if (m === 'run' && chosenAgent) {
        body.agent_id = chosenAgent
      }
      if (m === 'research') {
        const selected: Record<string, { agent_id: string }> = {}
        for (const { role } of WORK_ROLES) {
          if (chosenRoles[role]) selected[role] = { agent_id: chosenRoles[role] }
        }
        if (Object.keys(selected).length > 0) {
          body.role_agents = selected as TaskCreate['role_agents']
        }
      }
      const task = await api.createTask(body)
      try {
        await api.startTask(task.id)
        return { task, startError: null as string | null }
      } catch (exc) {
        return {
          task,
          startError: exc instanceof Error ? exc.message : String(exc),
        }
      }
    },
    onSuccess: ({ task, startError }) => {
      void queryClient.invalidateQueries({ queryKey: ['tasks'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      setGoal('')
      setAgentId('')
      setRoleAgents({ researcher: '', coder: '', reviewer: '' })
      navigate(`/task/${task.id}`, startError ? { state: { startError } } : undefined)
    },
  })

  const remove = useMutation({
    mutationFn: (taskId: string) => api.deleteTask(taskId),
    onSuccess: () => {
      setConfirmDelete(null)
      void queryClient.invalidateQueries({ queryKey: ['tasks'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
    },
  })

  const all = useMemo(() => tasks.data ?? [], [tasks.data])
  const filtered = all
  const s = stats.data
  const successRate = s && s.tasks > 0 ? (s.completed / s.tasks) * 100 : null
  const budgetPct = s
    ? Math.max(0, 100 - Math.round((s.tokens / Math.max(1, s.budget_tokens)) * 100))
    : null

  const hasMore = all.length === pageSize
  const offline = tasks.isError || stats.isError
  const err = tasks.error ?? stats.error
  const authFail = err instanceof ApiError && err.status === 401
  const running = (s?.running ?? 0) > 0
  const homeProgress = useMemo(() => {
    const recent = s?.recent ?? []
    const agent = recent[recent.length - 1]?.agent
    if (agent === 'reviewer') return 0.8
    if (agent === 'coder') return 0.55
    if (agent === 'researcher') return 0.3
    if (agent === 'supervisor') return 0.1
    return 0.04
  }, [s?.recent])

  return (
    <div className="pb-10">
      {/* ============ NETWORK OVERVIEW (first viewport) ============ */}
      <section id="network" className="wrap flex scroll-mt-20 flex-col pt-6">
        <Reveal>
          <h1 className="display text-[clamp(24px,3vw,32px)] font-extrabold leading-tight tracking-tight2">
            四个 Agent，四条线路，<span className="whitespace-nowrap text-brand">一张运行图</span>
          </h1>
          <p className="mt-2 max-w-[680px] text-[13.5px] leading-[1.7] text-ink-soft">
            监督式多 Agent 协作，把「调研 → 浏览收集 → 代码执行 → 评审 → 出报告」变成一条
            <b className="text-ink">可见、可追溯、可回放</b>的流水线。每张仪表都接真实遥测。
          </p>
        </Reveal>

        {offline && (
          <div
            role="alert"
            className="mt-4 flex flex-wrap items-center gap-3 rounded-lg border border-danger/40 bg-danger/10 px-4 py-2.5"
          >
            <span className="text-sm font-semibold text-danger">
              {authFail ? '需要 API key' : '后端未连接'}
            </span>
            <span className="text-[13px] text-ink-soft">
              {authFail
                ? '请在弹窗中输入启动脚本打印的 AW_API_KEY（awb- 开头），不是模型 API key。'
                : '遥测与任务列表暂时不可用，请确认 API 已启动。'}
            </span>
            <button
              className="btn ghost ml-auto"
              onClick={() => {
                resetApiKeyPrompt()
                void tasks.refetch()
                void stats.refetch()
              }}
            >
              重试
            </button>
          </div>
        )}

        <div className="order-2 mt-5 grid gap-4 lg:order-1 lg:grid-cols-[1.25fr_.75fr]">
          <Reveal className="hud-panel p-4">
            <div className="flex items-center justify-between">
              <h2 className="display text-sm font-bold">编排行车图</h2>
              <span className="micro">
                {running ? '多 Agent 研究模式 · 实时' : '多 Agent 研究模式 · 机制示意'}
              </span>
            </div>
            <TransitDiagram
              className="mt-1"
              mode="research"
              progress={homeProgress}
              running={running}
              showTrain={running}
            />
            <div className="mt-2 flex flex-wrap gap-4 border-t border-hud pt-2.5">
              {AGENT_ORDER.map((agent) => (
                <span key={agent} className="line-chip">
                  <i style={{ background: AGENT_COLORS[agent] }} />
                  {AGENT_LABELS[agent]} · {agent}
                </span>
              ))}
            </div>
          </Reveal>

          {/* Corridor overview board — station-sign readouts, not a hero metric. */}
          <Reveal className="hud-panel p-4" delay={0.05}>
            <h2 className="display text-sm font-bold">走廊总览</h2>
            {s && successRate !== null && budgetPct !== null ? (
              <div className="mt-3 space-y-3">
                <div className="flex items-end justify-between border-b border-hud pb-3">
                  <div>
                    <p className="micro">流程完成率</p>
                    <p className="mt-0.5 text-[11px] text-muted">执行轴完成比例 · 不等于评审通过</p>
                  </div>
                  <span className="display text-3xl font-extrabold leading-none">
                    <CountUp value={successRate} suffix="%" decimals={1} />
                  </span>
                </div>
                <TrackBar value={budgetPct} max={100} label="预算剩余" color="#3FA66A" />
                <div className="grid grid-cols-3 gap-2 border-t border-hud pt-3">
                  <div>
                    <CountUp
                      value={s.running}
                      className="display text-lg font-bold"
                      style={{ color: '#5B93FF' }}
                    />
                    <p className="micro mt-0.5">运行中</p>
                  </div>
                  <div>
                    <CountUp value={s.tasks} className="display text-lg font-bold" />
                    <p className="micro mt-0.5">任务</p>
                  </div>
                  <div>
                    <CountUp
                      value={s.injections}
                      className="display text-lg font-bold"
                      style={{ color: '#F2BE6B' }}
                    />
                    <p className="micro mt-0.5">拦截注入</p>
                  </div>
                </div>
                <p className="text-[11px] leading-5 text-muted">
                  {s.tokens.toLocaleString()} / {s.budget_tokens.toLocaleString()} tokens ·{' '}
                  {s.events} 事件
                </p>
                <RuntimeModeReadout modes={extractRuntimeModes(s)} />
              </div>
            ) : (
              <div className="grid h-[calc(100%-2rem)] place-items-center py-8">
                <p className="text-center font-mono text-[12px] leading-6 text-muted">
                  暂无遥测数据
                  <br />
                  启动任务后展示真实统计
                </p>
              </div>
            )}
          </Reveal>
        </div>

        {/* Task table — inside the first viewport (leads on mobile). */}
        <div id="tasks" className="order-1 mt-4 scroll-mt-20 lg:order-2 lg:mt-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="micro mr-1">筛选</span>
            {FILTER_OPTIONS.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={filter === item.key}
                className={`pill ${filter === item.key ? 'on' : ''}`}
                onClick={() => {
                  setFilter(item.key)
                  setPage(0)
                }}
              >
                {item.label}
              </button>
            ))}
            <button
              type="button"
              className="pill ml-auto"
              onClick={() => {
                setSortDesc((v) => !v)
                setPage(0)
              }}
              title="切换服务端排序方向"
            >
              创建时间 {sortDesc ? '最新 ↓' : '最早 ↑'}
            </button>
            <p className="w-full font-mono text-[11px] text-muted" data-testid="filter-scope-note">
              筛选与排序由服务端处理（每页 {pageSize} 条）；查看其他任务请翻页。
            </p>
          </div>

          <Reveal className="hud-panel mt-3 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="data-table">
                <caption className="sr-only">任务列表（当前页 {all.length} 条）</caption>
                <thead>
                  <tr>
                    <th scope="col">编号</th>
                    <th scope="col">任务</th>
                    <th scope="col">模式</th>
                    <th scope="col">创建时间</th>
                    <th scope="col">状态</th>
                    <th scope="col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((task, index) => (
                    <tr key={task.id}>
                      <td className="font-mono text-muted">{String(index + 1).padStart(2, '0')}</td>
                      <td className="max-w-[320px] truncate">
                        <Link
                          to={`/task/${task.id}`}
                          className="font-semibold text-ink hover:text-brand"
                        >
                          {task.title}
                        </Link>
                      </td>
                      <td className="font-mono">{task.mode}</td>
                      <td className="font-mono">{new Date(task.created_at).toLocaleString()}</td>
                      <td>
                        <StatusMark status={task.status} />
                      </td>
                      <td>
                        {isDeletableStatus(task.status) ? (
                          confirmDelete === task.id ? (
                            <span className="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                className="pill text-danger"
                                disabled={remove.isPending}
                                onClick={() => remove.mutate(task.id)}
                              >
                                确认删除
                              </button>
                              <button
                                type="button"
                                className="pill"
                                disabled={remove.isPending}
                                onClick={() => setConfirmDelete(null)}
                              >
                                取消
                              </button>
                            </span>
                          ) : (
                            <button
                              type="button"
                              className="pill"
                              aria-label={`删除任务 ${task.title}`}
                              onClick={() => setConfirmDelete(task.id)}
                            >
                              删除
                            </button>
                          )
                        ) : (
                          <span className="micro">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                  {filtered.length === 0 && (
                    <tr>
                      <td colSpan={6} className="py-6 text-center text-muted">
                        暂无任务 · 在下方输入目标即可启动第一条任务
                        {!offline && (
                          <button
                            className="btn ghost ml-3"
                            disabled={create.isPending}
                            onClick={() =>
                              create.mutate({
                                goal: '调研 2026 年 LLM Agent 框架的技术趋势与选型对比',
                                mode: 'research',
                              })
                            }
                          >
                            载入演示任务
                          </button>
                        )}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {remove.isError && (
              <p
                role="alert"
                className="border-t border-hud px-4 py-2 font-mono text-[12px] text-danger"
              >
                删除失败：{(remove.error as Error).message}
              </p>
            )}
            <div className="flex items-center justify-between border-t border-hud px-4 py-2.5">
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
                <button className="pill" disabled={!hasMore} onClick={() => setPage((p) => p + 1)}>
                  下一页 →
                </button>
              </div>
            </div>
          </Reveal>
        </div>
      </section>

      {/* ============ CONSOLE ============ */}
      <section id="console" className="wrap scroll-mt-20 pt-12">
        <Reveal>
          <h2 className="display text-[26px] font-extrabold tracking-tight">
            {mode === 'research' ? (
              <>
                启动一个<span className="text-brand">多 Agent 研究</span>任务
              </>
            ) : (
              <>
                启动一个<span className="text-brand">单 Agent</span>任务
              </>
            )}
          </h2>
          <p className="mt-2 max-w-[560px] text-[13px] leading-[1.7] text-muted">
            {mode === 'research'
              ? '输入研究目标，Supervisor 会规划、派发并汇总全过程；高风险动作会停下来等你签字。创建后自动开始。'
              : '输入目标，单 Agent 循环会调用工具并给出最终回答；高风险动作会停下来等你签字。创建后自动开始。'}
          </p>
        </Reveal>

        <div className="mt-5 grid gap-4 lg:grid-cols-12">
          <Reveal className="lg:col-span-7" delay={0.05}>
            <div className="hud-panel h-full p-5">
              <h3 className="display text-sm font-bold">新建任务</h3>
              <textarea
                value={goal}
                onChange={(event) => setGoal(event.target.value)}
                rows={3}
                aria-label="研究目标"
                placeholder="研究目标，例如：调研 2026 年 LLM Agent 框架的技术趋势与选型对比"
                className="mt-3 w-full resize-none rounded-md border border-hud bg-paper/60 px-3.5 py-2.5 text-sm text-ink placeholder:text-muted focus:border-brand/60"
              />
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <select
                  value={mode}
                  onChange={(event) => setMode(event.target.value as TaskMode)}
                  aria-label="任务模式"
                  className="rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink-soft focus:border-brand/60"
                >
                  <option value="research">research · 多 Agent 协作</option>
                  <option value="run">run · 单循环</option>
                </select>
                <button
                  disabled={goal.trim().length === 0 || create.isPending}
                  onClick={() => create.mutate(undefined)}
                  className="btn ml-auto"
                >
                  {mode === 'research' ? '创建并开始研究任务' : '创建并开始单 Agent 任务'}
                </button>
              </div>
              <div className="mt-3 rounded-md border border-hud bg-paper/40 p-3">
                {mode === 'run' ? (
                  <label className="block text-[12px] text-ink-soft">
                    Agent 定义（可选）
                    <select
                      value={agentId}
                      onChange={(event) => setAgentId(event.target.value)}
                      aria-label="Agent 定义"
                      className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-3 py-2 font-mono text-[12px] text-ink-soft focus:border-brand/60"
                    >
                      <option value="">默认平台 Agent（行为与之前一致）</option>
                      {usableAgents.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.name} · 已发布 v{item.published_version}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <fieldset>
                    <legend className="text-[12px] text-ink-soft">
                      工作角色 Agent（可选；Supervisor 规划与派发保持不变）
                    </legend>
                    <div className="mt-2 grid gap-2 sm:grid-cols-3">
                      {WORK_ROLES.map(({ role, label }) => (
                        <label key={role} className="block text-[12px] text-ink-soft">
                          {label}
                          <select
                            value={roleAgents[role]}
                            onChange={(event) =>
                              setRoleAgents((prev) => ({ ...prev, [role]: event.target.value }))
                            }
                            aria-label={`${label} Agent`}
                            className="mt-1 w-full rounded-md border border-hud bg-paper/60 px-2 py-2 font-mono text-[12px] text-ink-soft focus:border-brand/60"
                          >
                            <option value="">默认角色</option>
                            {usableAgents.map((item) => (
                              <option key={item.id} value={item.id}>
                                {item.name} · v{item.published_version}
                              </option>
                            ))}
                          </select>
                        </label>
                      ))}
                    </div>
                  </fieldset>
                )}
                {usableAgents.length === 0 && !agentsQuery.isPending && (
                  <p className="mt-2 font-mono text-[11px] text-muted">
                    暂无已发布的自定义 Agent；可在{' '}
                    <Link to="/agents" className="text-brand underline underline-offset-2">
                      Agent 管理
                    </Link>{' '}
                    创建并发布。
                  </p>
                )}
              </div>
              {create.isError && (
                <p role="alert" className="mt-2 font-mono text-[12px] text-danger">
                  创建失败：{(create.error as Error).message}
                </p>
              )}
            </div>
          </Reveal>

          <Reveal className="lg:col-span-5" delay={0.1}>
            <div className="hud-panel h-full p-5">
              <h3 className="display text-sm font-bold">预算轨道</h3>
              <div className="mt-4 space-y-4">
                <TrackBar value={s?.tokens ?? 0} max={s?.budget_tokens ?? 0} label="token 已用" />
                <div>
                  <div className="flex items-center justify-between">
                    <span className="micro">工具延迟</span>
                    <span className="font-mono text-[11px] text-muted">月台刻度 · ms</span>
                  </div>
                  <div className="mt-2">
                    <LatencyTicks values={(s?.latencies ?? []).map((l) => l.ms)} />
                  </div>
                  {(s?.latencies ?? []).length < 2 && (
                    <p className="mt-2 font-mono text-[12px] text-muted">暂无延迟采样</p>
                  )}
                </div>
              </div>
            </div>
          </Reveal>

          <Reveal className="lg:col-span-12" delay={0.1}>
            <div className="hud-panel p-5">
              <div className="flex items-center justify-between">
                <h3 className="display text-sm font-bold">实时动态</h3>
                <span className="micro">已运行 {Math.round(s?.uptime_s ?? 0)}s</span>
              </div>
              {(s?.recent ?? []).length === 0 ? (
                <p className="py-3 text-center font-mono text-[12px] text-muted">等待遥测…</p>
              ) : (
                <div className="mt-3 grid gap-x-6 gap-y-1.5 md:grid-cols-2">
                  {(s?.recent ?? []).map((event) => (
                    <Link
                      key={`${event.task_id}-${event.seq}`}
                      to={`/task/${event.task_id}`}
                      className="flex items-center gap-2 font-mono text-[12px] text-ink-soft transition-colors hover:text-brand"
                    >
                      <span className="text-muted">{event.ts.slice(11, 19)}</span>
                      <span
                        className="h-1.5 w-1.5 rounded-full"
                        style={{ backgroundColor: AGENT_COLORS[event.agent ?? ''] ?? '#93A3BE' }}
                      />
                      <span style={{ color: AGENT_TEXT_COLORS[event.agent ?? ''] ?? '#C3CEDF' }}>
                        {event.agent ?? 'system'}
                      </span>
                      <span className="truncate">{event.type}</span>
                      <span className="ml-auto text-muted">{event.task_id.slice(0, 6)}</span>
                    </Link>
                  ))}
                </div>
              )}
            </div>
          </Reveal>
        </div>
      </section>

      {/* ============ CAPABILITIES (claim + proof) ============ */}
      <section id="caps" className="wrap scroll-mt-20 pt-12">
        <Reveal>
          <h2 className="display text-[26px] font-extrabold tracking-tight">
            为<span className="text-brand">可信</span>研究而设计
          </h2>
          <p className="mt-2 max-w-[560px] text-[13px] leading-[1.7] text-muted">
            三条主张，每条都能在运行中的任务里被验证，而不是只写在墙上。
          </p>
        </Reveal>

        <div className="mt-5 grid gap-4 lg:grid-cols-3">
          <Reveal className="hud-panel p-5" delay={0.05}>
            <span className="line-chip">
              <i style={{ background: AGENT_COLORS.researcher }} />
              结论可回溯
            </span>
            <p className="mt-3 text-[13px] leading-[1.8] text-ink-soft">
              每个结论带引用，全过程写入 append-only 的{' '}
              <code className="font-mono text-brand">trace.jsonl</code>，
              评审记录随报告版本化保存。打开任意已完成任务的报告即可逐条回访。
            </p>
          </Reveal>
          <Reveal className="hud-panel p-5" delay={0.1}>
            <span className="line-chip">
              <i style={{ background: AGENT_COLORS.reviewer }} />
              高风险有人签字
            </span>
            <p className="mt-3 text-[13px] leading-[1.8] text-ink-soft">
              代码执行等高风险动作触发 fail-closed 审批：载荷带脱敏参数，超时默认拒绝。
              在任务详情页的审批栏里，你能看到每一次签字。
            </p>
          </Reveal>
          <Reveal className="hud-panel p-5" delay={0.15}>
            <span className="line-chip">
              <i style={{ background: AGENT_COLORS.supervisor }} />
              运行可确定性回放
            </span>
            <p className="mt-3 text-[13px] leading-[1.8] text-ink-soft">
              record/replay 让同一运行确定性复现，golden set 作为评测门禁。 中断的任务可续跑，事件按
              seq 去重，不会留下永久 running。
            </p>
          </Reveal>
        </div>

        <Reveal className="terminal mt-5" delay={0.1}>
          {(s?.recent ?? []).length === 0 ? (
            <div className="text-muted">等待遥测… 启动任务后这里显示真实事件</div>
          ) : (
            (s?.recent ?? []).slice(-5).map((event, index) => (
              <div key={`${event.task_id}-${event.seq}-${index}`}>
                <span className="text-muted">{event.ts.slice(11, 19)}</span>{' '}
                <span style={{ color: AGENT_TEXT_COLORS[event.agent ?? ''] ?? '#C3CEDF' }}>
                  [{event.agent ?? 'system'}]
                </span>{' '}
                {event.type} · task {event.task_id.slice(0, 6)}
              </div>
            ))
          )}
        </Reveal>
      </section>
    </div>
  )
}

export default TaskList
