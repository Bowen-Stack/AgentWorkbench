import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Suspense, lazy } from 'react'
import { Link, useParams } from 'react-router-dom'
import { EventStream } from '../components/EventStream'
import { StatusIcon } from '../components/transit'
import { TransitDiagram } from '../components/TransitDiagram'
import { AGENT_COLORS, AGENT_LABELS, AGENT_ORDER, AGENT_TEXT_COLORS } from '../lib/agents'
import { api } from '../lib/api'
import type { AgentEvent, TaskStatus } from '../lib/types'
import { isTerminalStatus } from '../lib/types'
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

function agentPhase(events: AgentEvent[], agent: string): 'idle' | 'running' | 'done' | 'failed' {
  const own = events.filter((e) => e.agent === agent)
  for (let i = own.length - 1; i >= 0; i--) {
    if (own[i].type === 'agent.failed') return 'failed'
    if (own[i].type === 'agent.completed') return 'done'
    if (own[i].type === 'agent.started') return 'running'
  }
  return 'idle'
}

const PHASE_LABEL = { idle: '待机', running: '运行中', done: '完成', failed: '失败' }
const PHASE_COLOR = { idle: '#93A3BE', running: '#5B93FF', done: '#6FCF97', failed: '#FF6B5A' }

/** Map real SSE events to a position along the value-chain corridor. */
function chainProgress(events: AgentEvent[], status: TaskStatus): number {
  if (status === 'completed') return 1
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
        <h3 className="display text-[12px] font-bold uppercase tracking-micro text-ink-soft">
          {title}
        </h3>
        <div className="ml-auto flex items-center gap-2">{right}</div>
      </header>
      <div className="p-4">{children}</div>
    </section>
  )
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
    /* FE-05: stop only after the authoritative task reaches a terminal state.
     * A terminal SSE event can arrive before the final task-store commit. */
    refetchInterval: (query) => {
      const data = query.state.data
      return data && isTerminalStatus(data.status) ? false : 2000
    },
  })
  const task = taskQuery.data

  // H4: derive status from the polled task.status (authoritative), not the last
  // task.* SSE event. After a resume, stale terminal events would otherwise keep
  // showing "cancelled" until the next terminal event arrives.
  const terminalEvent = [...events].reverse().find((e) => e.type.startsWith('task.'))
  const status: TaskStatus =
    task?.status ??
    (terminalEvent?.type === 'task.completed'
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
      useStreamStore.getState().incrementReconnect()
      invalidate()
    },
  })

  const latencies = events
    .filter((e) => e.type === 'tool.result' && e.payload.duration_ms != null)
    .map((e) => ({ name: String(e.payload.name ?? ''), ms: Number(e.payload.duration_ms) }))

  const progress = chainProgress(events, status)

  return (
    <div className="wrap space-y-4 pb-10 pt-10">
      <section className="hud-panel flex flex-wrap items-center gap-4 px-4 py-3">
        <div className="min-w-0 flex-1">
          <p className="micro">
            任务 · {task?.mode ?? '—'} · SSE {CONNECTION_LABEL[connection]}
          </p>
          <h2 className="display mt-1 truncate text-lg font-bold text-ink">
            {task?.title ?? id?.slice(0, 8)}
          </h2>
        </div>
        <span className="status-mark rounded-md border border-hud px-2.5 py-1 text-ink-soft">
          <StatusIcon status={status} />
          {status}
        </span>
        {/* P0-1 双轴：流程完成 ≠ 质量合格。评审未通过时显式标注，避免误读为成功。 */}
        {task?.quality_status && task.quality_status !== 'not_evaluated' && (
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
            开始 ▸
          </button>
        )}
        {status === 'running' && !done && (
          <button disabled={cancel.isPending} onClick={() => cancel.mutate()} className="btn ghost">
            中止
          </button>
        )}
        {status === 'interrupted' && (
          <button disabled={resume.isPending} onClick={() => resume.mutate()} className="btn">
            续跑 ▸
          </button>
        )}
        {status === 'completed' && (
          <Link to={`/task/${id}/report`} className="btn">
            查看报告 ▸
          </Link>
        )}
      </section>

      {connection === 'reconnecting' && streamError && (
        <p role="status" className="px-1 font-mono text-[12px] text-warning-text">
          连接中断（{streamError}），正在自动重连…
        </p>
      )}

      <Panel title="编排行车图" right={<span className="micro">列车随实时事件移动</span>}>
        <TransitDiagram
          progress={progress}
          running={status === 'running'}
          showTrain={events.length > 0}
        />
      </Panel>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {AGENT_ORDER.map((agent) => {
          const phase = agentPhase(events, agent)
          const own = events.filter((e) => e.agent === agent)
          const steps = own.filter((e) => e.type === 'agent.step').length
          const tools = own.filter((e) => e.type === 'tool.called').length
          return (
            <div key={agent} className="hud-panel px-4 py-3">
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
          className="lg:col-span-7"
        >
          <div className="h-[58vh]">
            <EventStream taskId={id!} events={events} />
          </div>
        </Panel>
        <div className="space-y-4 lg:col-span-5">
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
