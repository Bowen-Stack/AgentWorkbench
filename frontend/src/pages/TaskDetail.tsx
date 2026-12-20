import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Suspense, lazy, useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { TaskAgentUsage } from '../components/AgentUsage'
import { EventStream } from '../components/EventStream'
import { StatusIcon } from '../components/transit'
import { TransitDiagram } from '../components/TransitDiagram'
import { useDocumentTitle } from '../hooks/useDocumentTitle'
import { AGENT_COLORS, AGENT_LABELS, AGENT_ORDER, AGENT_TEXT_COLORS } from '../lib/agents'
import { api, ApiError, resetApiKeyPrompt } from '../lib/api'
import { pendingApprovals } from '../lib/eventIndex'
import type { AgentEvent, Stats, TaskMode, TaskStatus } from '../lib/types'
import { isTerminalStatus, taskRun } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'
import { useSSE } from '../hooks/useSSE'

const CostPanel = lazy(() => import('../components/CostPanel'))
const StepsByAgent = lazy(() =>
  import('../components/charts').then((m) => ({ default: m.StepsByAgent })),
)
const EventMix = lazy(() => import('../components/charts').then((m) => ({ default: m.EventMix })))
const LatencyBars = lazy(() =>
  import('../components/charts').then((m) => ({ default: m.LatencyBars })),
)

function ChartFallback() {
  return <p className="micro py-6 text-center">图表加载中…</p>
}

const CONNECTION_LABEL: Record<string, string> = {
  connecting: '连接中',
  open: '实时',
  reconnecting: '重连中',
  closed: '已关闭',
}

type AgentPhase = 'idle' | 'running' | 'done' | 'failed'
interface AgentSummary {
  phase: AgentPhase
  steps: number
  tools: number
}

function summarizeAgents(
  events: AgentEvent[],
  agents: readonly string[],
): Record<string, AgentSummary> {
  const summaries: Record<string, AgentSummary> = {}
  for (const agent of agents) {
    summaries[agent] = { phase: 'idle', steps: 0, tools: 0 }
  }
  // Single pass over events: long high-frequency streams stay O(n) instead of
  // re-filtering the whole list for every agent on each render.
  for (const event of events) {
    const agent = event.agent
    if (!agent) continue
    const summary = summaries[agent]
    if (!summary) continue
    if (event.type === 'agent.failed') summary.phase = 'failed'
    else if (event.type === 'agent.completed') summary.phase = 'done'
    else if (event.type === 'agent.started') summary.phase = 'running'
    if (event.type === 'agent.step') summary.steps += 1
    else if (event.type === 'tool.called') summary.tools += 1
  }
  return summaries
}

const PHASE_LABEL = { idle: '待机', running: '运行中', done: '完成', failed: '失败' }
const PHASE_COLOR = { idle: '#93A3BE', running: '#5B93FF', done: '#6FCF97', failed: '#FF6B5A' }

/** Map real SSE events to a position along the value-chain corridor. */
function chainProgress(events: AgentEvent[], status: TaskStatus, mode: TaskMode): number {
  if (status === 'completed') return 1
  if (mode === 'run') return events.length > 0 ? 0.55 : 0.04
  const has = (agent: string) => events.some((e) => e.agent === agent)
  if (has('reviewer')) return 0.8
  if (has('coder')) return 0.55
  if (has('researcher')) return 0.3
  if (has('supervisor')) return 0.1
  return 0.04
}

function Panel({
  title,
  right,
  children,
  className = '',
}: {
  title: string
  right?: React.ReactNode
  children: React.ReactNode
  className?: string
}) {
  return (
    <section className={`hud-panel ${className}`}>
      <header className="flex items-center gap-3 border-b border-hud px-4 py-2.5">
        <h2 className="display text-[12px] font-bold uppercase tracking-micro text-ink-soft">
          {title}
        </h2>
        <div className="ml-auto flex items-center gap-2">{right}</div>
      </header>
      <div className="p-4">{children}</div>
    </section>
  )
}

const DEFAULT_APPROVAL_TIMEOUT_S = 300

function approvalDeadlineMs(event: AgentEvent, fallbackTimeoutS: number): number {
  const payload = event.payload
  for (const key of ['expires_at', 'deadline_at', 'deadline_ts', 'deadline']) {
    const value = payload[key]
    if (typeof value === 'string') {
      const parsed = Date.parse(value)
      if (!Number.isNaN(parsed)) return parsed
    }
    if (typeof value === 'number') return value > 1e12 ? value : value * 1000
  }
  const created = Date.parse(event.ts)
  const base = Number.isNaN(created) ? Date.now() : created
  const timeoutS = typeof payload.timeout_s === 'number' ? payload.timeout_s : fallbackTimeoutS
  return base + timeoutS * 1000
}

function formatRemaining(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000))
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}

/** AW-15: always-visible notice at the top of the task page while an approval is pending. */
function ApprovalNotice({
  approvals,
  onJump,
  fallbackTimeoutS,
}: {
  approvals: AgentEvent[]
  onJump: (approvalId: string) => void
  fallbackTimeoutS: number
}) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (approvals.length === 0) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [approvals.length])
  if (approvals.length === 0) return null
  const deadlines = approvals.map((event) => approvalDeadlineMs(event, fallbackTimeoutS))
  const remaining = Math.min(...deadlines) - now
  const expired = remaining <= 0
  const firstId = String(approvals[0].payload.approval_id ?? '')
  const firstName = String(approvals[0].payload.name ?? '')
  return (
    <div
      role="alert"
      data-testid="approval-banner"
      className="flex flex-wrap items-center gap-3 rounded-lg border border-warning/60 bg-warning/15 px-4 py-3"
    >
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-warning-text">
          <span aria-hidden="true">⏳ </span>有 {approvals.length} 项高风险操作等待审批
          {firstName && <span className="font-normal text-ink-soft">（{firstName}）</span>}
        </p>
        <p className="mt-0.5 font-mono text-[12px] text-ink-soft">
          {expired
            ? '审批已超时，任务将按 fail-closed 拒绝'
            : `最早剩余时间 ${formatRemaining(remaining)}`}
        </p>
      </div>
      <button type="button" className="btn" onClick={() => onJump(firstId)}>
        前往审批
      </button>
    </div>
  )
}

function TaskStatePanel({
  title,
  message,
  tone = 'status',
  children,
}: {
  title: string
  message: string
  tone?: 'status' | 'alert'
  children?: React.ReactNode
}) {
  return (
    <div className="wrap pb-10 pt-10">
      <section className="hud-panel p-8 text-center" role={tone}>
        <h1 className="display text-xl font-bold text-ink">{title}</h1>
        <p className="mx-auto mt-2 max-w-lg break-words text-sm leading-6 text-ink-soft">
          {message}
        </p>
        {children && <div className="mt-5 flex flex-wrap justify-center gap-3">{children}</div>}
      </section>
    </div>
  )
}

function errorMessage(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc)
}

export function TaskDetail() {
  const { id } = useParams<{ id: string }>()
  const location = useLocation()
  const queryClient = useQueryClient()
  const events = useStreamStore((s) => s.events)
  const connection = useStreamStore((s) => s.connection)
  const streamTerminal = useStreamStore((s) => s.terminal)
  const streamError = useStreamStore((s) => s.error)

  const taskQuery = useQuery({
    queryKey: ['task', id],
    queryFn: () => api.getTask(id!),
    enabled: Boolean(id),
    retry: (failureCount, error) =>
      !(error instanceof ApiError && (error.status === 401 || error.status === 404)) &&
      failureCount < 2,
    /* FE-05 / AW-14: stop polling once the task is terminal or the request failed. */
    refetchInterval: (query) => {
      if (query.state.status === 'error') return false
      const data = query.state.data
      return data && isTerminalStatus(data.status) ? false : 2000
    },
  })
  const task = taskQuery.data
  const fatalQueryError =
    taskQuery.error instanceof ApiError &&
    (taskQuery.error.status === 401 || taskQuery.error.status === 404)
  // Pin the event stream to the task's current run; ?run=N is sent on connect
  // and on every reconnect/resume so stale terminal events from older runs are
  // neither replayed nor able to close the stream.
  useSSE(id, Boolean(id) && !fatalQueryError && Boolean(task), taskRun(task))
  const cachedStats = queryClient.getQueryData<Stats>(['stats'])
  const approvalTimeoutS = cachedStats?.approval_timeout_s ?? DEFAULT_APPROVAL_TIMEOUT_S

  const routeStartError = (location.state as { startError?: string } | null)?.startError ?? null
  const [confirmCancel, setConfirmCancel] = useState(false)

  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ['task', id] })
  const start = useMutation({
    mutationFn: () => api.startTask(id!),
    onSuccess: (updated) => {
      queryClient.setQueryData(['task', id], updated)
      invalidate()
    },
  })
  const cancel = useMutation({ mutationFn: () => api.cancelTask(id!), onSuccess: invalidate })
  const resume = useMutation({
    mutationFn: () => api.resumeTask(id!),
    onSuccess: (updated) => {
      // Resume bumps `run`; update the task immediately so useSSE reconnects
      // with ?run=N even before the background refetch returns.
      queryClient.setQueryData(['task', id], updated)
      useStreamStore.getState().incrementReconnect()
      invalidate()
    },
  })

  const pending = useMemo(() => pendingApprovals(events), [events])
  const jumpToApproval = (approvalId: string) => {
    const el = document.getElementById(`approval-${approvalId}`)
    if (!el) return
    const reduce =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    el.scrollIntoView?.({ behavior: reduce ? 'auto' : 'smooth', block: 'center' })
    el.focus({ preventScroll: true })
  }

  const status: TaskStatus = task?.status ?? 'pending'
  const mode: TaskMode = task?.mode ?? 'research'
  const done = streamTerminal || isTerminalStatus(status)
  const latencies = useMemo(
    () =>
      events
        .filter((e) => e.type === 'tool.result' && e.payload.duration_ms != null)
        .map((e) => ({ name: String(e.payload.name ?? ''), ms: Number(e.payload.duration_ms) })),
    [events],
  )
  const progress = useMemo(() => chainProgress(events, status, mode), [events, status, mode])
  const agents = useMemo(() => (mode === 'run' ? (['supervisor'] as const) : AGENT_ORDER), [mode])
  const agentStats = useMemo(() => summarizeAgents(events, agents), [events, agents])

  useDocumentTitle(
    taskQuery.isPending && id
      ? '任务加载中'
      : taskQuery.error instanceof ApiError && taskQuery.error.status === 401
        ? '需要授权'
        : taskQuery.error instanceof ApiError && taskQuery.error.status === 404
          ? '任务不存在'
          : taskQuery.isError
            ? '任务加载失败'
            : (task?.title ?? '任务详情'),
  )

  if (!id) {
    return (
      <TaskStatePanel title="任务不存在" message="地址中没有任务编号。" tone="alert">
        <Link to="/" className="btn">
          ◂ 返回任务列表
        </Link>
      </TaskStatePanel>
    )
  }

  if (taskQuery.isError) {
    const error = taskQuery.error
    if (error instanceof ApiError && error.status === 401) {
      return (
        <TaskStatePanel
          title="未授权访问任务"
          message="此服务需要 API key（AW_API_KEY）。请提供正确的密钥后重试。"
          tone="alert"
        >
          <button
            type="button"
            className="btn"
            onClick={() => {
              resetApiKeyPrompt()
              void taskQuery.refetch()
            }}
          >
            输入 API key 并重试
          </button>
          <Link to="/" className="btn ghost">
            ◂ 返回任务列表
          </Link>
        </TaskStatePanel>
      )
    }
    if (error instanceof ApiError && error.status === 404) {
      return (
        <TaskStatePanel title="任务不存在" message="该任务可能已被删除，或者任务编号有误。">
          <Link to="/" className="btn">
            ◂ 返回任务列表
          </Link>
        </TaskStatePanel>
      )
    }
    return (
      <TaskStatePanel title="任务加载失败" message={errorMessage(error)} tone="alert">
        <button type="button" className="btn" onClick={() => void taskQuery.refetch()}>
          重试 ↻
        </button>
        <Link to="/" className="btn ghost">
          ◂ 返回任务列表
        </Link>
      </TaskStatePanel>
    )
  }

  if (taskQuery.isPending || !task) {
    return <TaskStatePanel title="任务加载中…" message="正在读取任务信息，请稍候。" />
  }

  const resumeConflict = resume.error instanceof ApiError && resume.error.status === 409
  const actionFailure = start.error
    ? { label: '启动失败', message: errorMessage(start.error) }
    : cancel.error
      ? { label: '取消失败', message: errorMessage(cancel.error) }
      : resume.error
        ? {
            label: resumeConflict ? '无法重试' : '续跑失败',
            message: errorMessage(resume.error),
          }
        : routeStartError
          ? { label: '自动启动失败', message: routeStartError }
          : null

  return (
    <div className="wrap space-y-4 pb-10 pt-10">
      <section className="hud-panel flex flex-wrap items-center gap-4 px-4 py-3">
        <div className="min-w-0 flex-1">
          <p className="micro">
            任务 · {task.mode} · SSE {CONNECTION_LABEL[connection]}
          </p>
          <h1 className="display mt-1 truncate text-lg font-bold text-ink">{task.title}</h1>
          <TaskAgentUsage task={task} />
        </div>
        <span className="status-mark rounded-md border border-hud px-2.5 py-1 text-ink-soft">
          <StatusIcon status={status} />
          {status}
        </span>
        {/* P0-1 双轴：流程完成 ≠ 质量合格。评审未通过时显式标注，避免误读为成功。 */}
        {task.quality_status && task.quality_status !== 'not_evaluated' && (
          <span
            role="status"
            data-quality={task.quality_status}
            className={`rounded-md border px-2.5 py-1 text-[11px] ${
              task.quality_status === 'passed'
                ? 'border-hud text-ink-soft'
                : 'border-warning/50 bg-warning/10 text-warning-text'
            }`}
          >
            质量 ·{' '}
            {
              {
                passed: '评审通过',
                failed: '评审未通过',
                needs_human_review: '待人工复核',
                not_evaluated: '未评估',
              }[task.quality_status]
            }
          </span>
        )}
        {status === 'pending' && (
          <button disabled={start.isPending} onClick={() => start.mutate()} className="btn">
            {task.mode === 'research' ? '开始研究 ▸' : '开始执行 ▸'}
          </button>
        )}
        {status === 'running' && !done && !confirmCancel && (
          <button
            disabled={cancel.isPending}
            onClick={() => setConfirmCancel(true)}
            className="btn ghost"
          >
            中止
          </button>
        )}
        {status === 'running' && !done && confirmCancel && (
          <span className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={cancel.isPending}
              onClick={() => {
                setConfirmCancel(false)
                cancel.mutate()
              }}
              className="btn"
            >
              确认中止
            </button>
            <button
              type="button"
              disabled={cancel.isPending}
              onClick={() => setConfirmCancel(false)}
              className="btn ghost"
            >
              取消
            </button>
            <span className="micro text-warning-text">再次确认后取消任务</span>
          </span>
        )}
        {status === 'interrupted' && (
          <button disabled={resume.isPending} onClick={() => resume.mutate()} className="btn">
            续跑 ▸
          </button>
        )}
        {status === 'failed' && (
          <button disabled={resume.isPending} onClick={() => resume.mutate()} className="btn">
            重试 ▸
          </button>
        )}
        {status === 'failed' && task.error_retryable === false && (
          <span className="micro text-warning-text">此失败不可重试</span>
        )}
        {status === 'completed' && (
          <Link to={`/task/${id}/report`} className="btn">
            查看报告 ▸
          </Link>
        )}
      </section>

      <ApprovalNotice
        approvals={pending}
        onJump={jumpToApproval}
        fallbackTimeoutS={approvalTimeoutS}
      />

      {actionFailure && (
        <p
          role="alert"
          className="rounded-md border border-danger/40 bg-danger/10 px-3 py-2 font-mono text-[12px] text-danger"
        >
          {actionFailure.label}：{actionFailure.message}
          {resumeConflict && (
            <span className="mt-1 block font-sans text-[12px] leading-5">
              该任务当前不允许续跑：只有可重试的失败任务或已中断任务可以重试；不可重试的失败、正在运行或已结束的任务会被拒绝（409）。请根据上方错误说明处理，或返回任务列表新建任务。
            </span>
          )}
        </p>
      )}

      {connection === 'reconnecting' && streamError && (
        <p role="status" className="px-1 font-mono text-[12px] text-warning-text">
          连接中断（{streamError}），正在自动重连…
        </p>
      )}

      <Panel
        title={mode === 'run' ? '单 Agent 行车图' : '多 Agent 编排行车图'}
        right={
          <span className="micro">
            {mode === 'run' ? '目标 → 工具循环 → 回答' : '列车随实时事件移动'}
          </span>
        }
      >
        <TransitDiagram
          mode={mode}
          progress={progress}
          running={status === 'running'}
          showTrain={events.length > 0}
        />
      </Panel>

      <div
        className={`grid grid-cols-2 gap-4 ${mode === 'run' ? 'lg:grid-cols-2' : 'lg:grid-cols-4'}`}
      >
        {agents.map((agent) => {
          const summary = agentStats[agent] ?? { phase: 'idle' as const, steps: 0, tools: 0 }
          const { phase, steps, tools } = summary
          return (
            <div key={agent} className="hud-panel min-w-0 px-4 py-3">
              <div className="flex items-center gap-2">
                <span
                  className="h-2.5 w-2.5 rounded-full"
                  style={{ background: AGENT_COLORS[agent] }}
                />
                <span className="font-mono text-[12px]" style={{ color: AGENT_TEXT_COLORS[agent] }}>
                  {AGENT_LABELS[agent]}
                </span>
                <span className="micro ml-auto" style={{ color: PHASE_COLOR[phase] }}>
                  {PHASE_LABEL[phase]}
                </span>
              </div>
              <div className="mt-2 flex gap-4 font-mono text-[11px] text-muted">
                <span>{steps} 步</span>
                <span>{tools} 次工具</span>
              </div>
              <div className="mt-2 h-1 rounded-sm bg-ink/10">
                <div
                  className="h-full rounded-sm"
                  style={{
                    width: `${Math.min(100, steps * 12)}%`,
                    backgroundColor: AGENT_COLORS[agent],
                  }}
                />
              </div>
            </div>
          )
        })}
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <Panel
          title="事件流"
          right={<span className="micro">{events.length} 条事件</span>}
          className="min-w-0 lg:col-span-7"
        >
          <div className="h-[58vh] min-w-0">
            <EventStream taskId={id} events={events} />
          </div>
        </Panel>
        <div className="min-w-0 space-y-4 lg:col-span-5">
          <Panel title="成本遥测">
            <Suspense fallback={<ChartFallback />}>
              <CostPanel events={events} />
            </Suspense>
          </Panel>
          <Panel title="步数 / Agent">
            <Suspense fallback={<ChartFallback />}>
              <StepsByAgent events={events} />
            </Suspense>
          </Panel>
          <div className="grid gap-4 sm:grid-cols-2">
            <Panel title="事件分布">
              <Suspense fallback={<ChartFallback />}>
                <EventMix events={events} />
              </Suspense>
            </Panel>
            <Panel title="工具延迟">
              <Suspense fallback={<ChartFallback />}>
                <LatencyBars items={latencies} />
              </Suspense>
            </Panel>
          </div>
        </div>
      </div>
    </div>
  )
}

export default TaskDetail
