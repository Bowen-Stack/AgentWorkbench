import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Suspense, lazy } from 'react'
import { Link, useParams } from 'react-router-dom'
import { EventStream } from '../components/EventStream'
import { HudPanel, Led } from '../components/hud'
import { Reveal } from '../components/motion'
import { useSSE } from '../hooks/useSSE'
import { AGENT_COLORS, AGENT_ORDER, AGENT_TEXT_COLORS } from '../lib/agents'
import { api } from '../lib/api'
import type { AgentEvent, TaskStatus } from '../lib/types'
import { isTerminalStatus } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'

/* FE-03: recharts is heavy — load the chart panels on demand, not with the page. */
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

function agentPhase(events: AgentEvent[], agent: string): 'idle' | 'running' | 'done' | 'failed' {
  const own = events.filter((e) => e.agent === agent)
  // AW-15：以最后一个事件为准——多子任务同 role 时，
  // 第一个 completed 不应覆盖后续 started 的运行中状态。
  for (let i = own.length - 1; i >= 0; i--) {
    if (own[i].type === 'agent.failed') return 'failed'
    if (own[i].type === 'agent.completed') return 'done'
    if (own[i].type === 'agent.started') return 'running'
  }
  return 'idle'
}

const PHASE_LABEL = { idle: '待机', running: '运行中', done: '完成', failed: '失败' }
const PHASE_ICON = { idle: '◌', running: '▸', done: '✓', failed: '✕' }
const PHASE_COLOR = { idle: '#64809A', running: '#22D3EE', done: '#5EEAD4', failed: '#FB7185' }

const STATUS_ICON: Record<TaskStatus, string> = {
  pending: '◌',
  running: '▸',
  completed: '✓',
  failed: '✕',
  cancelled: '⊘',
  interrupted: '⏸',
}

export function TaskDetail() {
  const { id } = useParams<{ id: string }>()
  const queryClient = useQueryClient()
  const events = useStreamStore((s) => s.events)
  const connection = useStreamStore((s) => s.connection)
  const streamTerminal = useStreamStore((s) => s.terminal)
  const streamError = useStreamStore((s) => s.error)
  useSSE(id)

  const taskQuery = useQuery({
    queryKey: ['task', id],
    queryFn: () => api.getTask(id!),
    enabled: Boolean(id),
    /* FE-05: stop polling once the task reached a terminal state. */
    refetchInterval: (query) => {
      const data = query.state.data
      if (data && isTerminalStatus(data.status)) return false
      return useStreamStore.getState().terminal ? false : 2000
    },
  })
  const task = taskQuery.data

  // H4: derive status from the polled task.status (authoritative), not the last
  // task.* SSE event. After a resume, stale terminal events would otherwise keep
  // showing "cancelled" until the next terminal event arrives.
  const terminalEvent = [...events].reverse().find((e) => e.type.startsWith('task.'))
  const status: TaskStatus =
    task?.status ?? (terminalEvent?.type === 'task.completed'
      ? 'completed'
      : terminalEvent?.type === 'task.failed'
        ? 'failed'
        : terminalEvent?.type === 'task.cancelled'
          ? 'cancelled'
          : 'pending')
  const done = streamTerminal || isTerminalStatus(status)

  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ['task', id] })
  const start = useMutation({ mutationFn: () => api.startTask(id!), onSuccess: invalidate })
  const cancel = useMutation({ mutationFn: () => api.cancelTask(id!), onSuccess: invalidate })
  const resume = useMutation({
    mutationFn: () => api.resumeTask(id!),
    onSuccess: () => {
      // AW-05: increment reconnect counter to force useSSE effect re-run,
      // so the SSE connection is re-established after resume.
      useStreamStore.getState().incrementReconnect()
      invalidate()
    },
  })

  const latencies = events
    .filter((e) => e.type === 'tool.result' && e.payload.duration_ms != null)
    .map((e) => ({ name: String(e.payload.name ?? ''), ms: Number(e.payload.duration_ms) }))

  return (
    <div className="mx-auto max-w-7xl space-y-4 px-5 pb-8 pt-20">
      <Reveal>
        <header className="hud-panel flex flex-wrap items-center gap-4 px-4 py-3">
          <div className="min-w-0 flex-1">
            <p className="micro">
              任务 · {task?.mode ?? '—'} · SSE {CONNECTION_LABEL[connection]}
            </p>
            <h2 className="mt-1 truncate font-tech text-lg font-semibold text-ink">
              {task?.title ?? id?.slice(0, 8)}
            </h2>
          </div>
          <span className="micro rounded-sm border border-hud px-2.5 py-1">
            <span aria-hidden="true">{STATUS_ICON[status]} </span>
            {status}
          </span>
          {status === 'pending' && (
            <button disabled={start.isPending} onClick={() => start.mutate()} className="btn-hud">
              开始 ▸
            </button>
          )}
          {status === 'running' && !done && (
            <button
              disabled={cancel.isPending}
              onClick={() => cancel.mutate()}
              className="btn-ghost"
            >
              中止
            </button>
          )}
          {status === 'interrupted' && (
            <button
              disabled={resume.isPending}
              onClick={() => resume.mutate()}
              className="btn-hud"
            >
              续跑 ▸
            </button>
          )}
          {status === 'completed' && (
            <Link to={`/task/${id}/report`} className="btn-hud">
              查看报告 ▸
            </Link>
          )}
        </header>
      </Reveal>

      {/* FE-08: connection errors are surfaced, not swallowed. */}
      {connection === 'reconnecting' && streamError && (
        <p role="status" className="px-1 font-mono text-[11px] text-warning-text">
          连接中断（{streamError}），正在自动重连…
        </p>
      )}

      <Reveal delay={0.05}>
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          {AGENT_ORDER.map((agent) => {
            const phase = agentPhase(events, agent)
            const own = events.filter((e) => e.agent === agent)
            const steps = own.filter((e) => e.type === 'agent.step').length
            const tools = own.filter((e) => e.type === 'tool.called').length
            return (
              <div key={agent} className="hud-panel px-4 py-3">
                <div className="flex items-center gap-2">
                  <Led color={PHASE_COLOR[phase]} on={phase === 'running'} />
                  <span
                    className="font-mono text-[11px]"
                    style={{ color: AGENT_TEXT_COLORS[agent] }}
                  >
                    {agent}
                  </span>
                  <span className="micro ml-auto">
                    <span aria-hidden="true">{PHASE_ICON[phase]} </span>
                    {PHASE_LABEL[phase]}
                  </span>
                </div>
                <div className="mt-2 flex gap-4 font-mono text-[10px] text-muted">
                  <span>{steps} 步</span>
                  <span>{tools} 次工具</span>
                </div>
                <div className="mt-2 h-1 rounded-sm bg-brand/10">
                  <div
                    className="h-full rounded-sm"
                    style={{
                      width: `${Math.min(100, steps * 12)}%`,
                      backgroundColor: AGENT_COLORS[agent],
                      boxShadow: `0 0 8px ${AGENT_COLORS[agent]}88`,
                    }}
                  />
                </div>
              </div>
            )
          })}
        </div>
      </Reveal>

      <div className="grid gap-4 lg:grid-cols-12">
        <Reveal className="lg:col-span-7" delay={0.1}>
          <HudPanel
            index="01"
            title="事件流"
            scan
            right={<span className="micro">{events.length} 条事件</span>}
            className="h-full"
          >
            <div className="h-[58vh]">
              <EventStream taskId={id!} events={events} />
            </div>
          </HudPanel>
        </Reveal>
        <div className="space-y-4 lg:col-span-5">
          <Reveal delay={0.12}>
            <HudPanel index="02" title="成本遥测">
              <Suspense fallback={<ChartFallback />}>
                <CostPanel events={events} />
              </Suspense>
            </HudPanel>
          </Reveal>
          <Reveal delay={0.16}>
            <HudPanel index="03" title="步数 / Agent">
              <Suspense fallback={<ChartFallback />}>
                <StepsByAgent events={events} />
              </Suspense>
            </HudPanel>
          </Reveal>
          <div className="grid gap-4 sm:grid-cols-2">
            <Reveal delay={0.2}>
              <HudPanel index="04" title="事件分布" className="h-full">
                <Suspense fallback={<ChartFallback />}>
                  <EventMix events={events} />
                </Suspense>
              </HudPanel>
            </Reveal>
            <Reveal delay={0.24}>
              <HudPanel index="05" title="工具延迟" className="h-full">
                <Suspense fallback={<ChartFallback />}>
                  <LatencyBars items={latencies} />
                </Suspense>
              </HudPanel>
            </Reveal>
          </div>
        </div>
      </div>
    </div>
  )
}

export default TaskDetail
