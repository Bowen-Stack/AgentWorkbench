import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { Link, useParams } from 'react-router-dom'
import { CostPanel } from '../components/CostPanel'
import { EventStream } from '../components/EventStream'
import { EventMix, LatencyBars, StepsByAgent } from '../components/charts'
import { HudPanel, Led } from '../components/hud'
import { Reveal } from '../components/motion'
import { useSSE } from '../hooks/useSSE'
import { AGENT_COLORS, AGENT_ORDER } from '../lib/agents'
import { api } from '../lib/api'
import type { AgentEvent, TaskStatus } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'
import { useTaskStore } from '../stores/taskStore'

const CONNECTION_LABEL: Record<string, string> = {
  connecting: 'connecting',
  open: 'live',
  reconnecting: 'reconnecting',
  closed: 'closed',
}

function agentPhase(events: AgentEvent[], agent: string): 'idle' | 'running' | 'done' | 'failed' {
  const own = events.filter((e) => e.agent === agent)
  if (own.some((e) => e.type === 'agent.failed')) return 'failed'
  if (own.some((e) => e.type === 'agent.completed')) return 'done'
  if (own.some((e) => e.type === 'agent.started')) return 'running'
  return 'idle'
}

const PHASE_LABEL = { idle: 'standby', running: 'running', done: 'done', failed: 'failed' }
const PHASE_COLOR = { idle: '#64809A', running: '#22D3EE', done: '#5EEAD4', failed: '#FB7185' }

export function TaskDetail() {
  const { id } = useParams<{ id: string }>()
  const queryClient = useQueryClient()
  const events = useStreamStore((s) => s.events)
  const connection = useStreamStore((s) => s.connection)
  const setTask = useTaskStore((s) => s.setTask)
  useSSE(id)

  const taskQuery = useQuery({
    queryKey: ['task', id],
    queryFn: () => api.getTask(id!),
    enabled: Boolean(id),
    refetchInterval: 2000,
  })
  const task = taskQuery.data
  useEffect(() => {
    if (task) setTask(task)
  }, [task, setTask])

  const terminalEvent = [...events].reverse().find((e) => e.type.startsWith('task.'))
  const status: TaskStatus =
    terminalEvent?.type === 'task.completed'
      ? 'completed'
      : terminalEvent?.type === 'task.failed'
        ? 'failed'
        : terminalEvent?.type === 'task.cancelled'
          ? 'cancelled'
          : (task?.status ?? 'pending')

  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ['task', id] })
  const start = useMutation({ mutationFn: () => api.startTask(id!), onSuccess: invalidate })
  const cancel = useMutation({ mutationFn: () => api.cancelTask(id!), onSuccess: invalidate })

  const latencies = events
    .filter((e) => e.type === 'tool.result' && e.payload.duration_ms != null)
    .map((e) => ({ name: String(e.payload.name ?? ''), ms: Number(e.payload.duration_ms) }))

  return (
    <div className="mx-auto max-w-7xl space-y-4 px-5 pb-8 pt-20">
      <Reveal>
        <header className="hud-panel flex flex-wrap items-center gap-4 px-4 py-3">
          <div className="min-w-0 flex-1">
            <p className="micro">
              mission · {task?.mode ?? '—'} · sse {CONNECTION_LABEL[connection]}
            </p>
            <h2 className="mt-1 truncate font-tech text-lg font-semibold text-frost">
              {task?.title ?? id?.slice(0, 8)}
            </h2>
          </div>
          <span className="micro rounded-sm border border-hud px-2.5 py-1">{status}</span>
          {status === 'pending' && (
            <button disabled={start.isPending} onClick={() => start.mutate()} className="btn-hud">
              START ▸
            </button>
          )}
          {status === 'running' && (
            <button
              disabled={cancel.isPending}
              onClick={() => cancel.mutate()}
              className="btn-ghost"
            >
              ABORT
            </button>
          )}
          {status === 'completed' && (
            <Link to={`/task/${id}/report`} className="btn-hud">
              REPORT ▸
            </Link>
          )}
        </header>
      </Reveal>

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
                  <span className="font-mono text-[11px]" style={{ color: AGENT_COLORS[agent] }}>
                    {agent}
                  </span>
                  <span className="micro ml-auto">{PHASE_LABEL[phase]}</span>
                </div>
                <div className="mt-2 flex gap-4 font-mono text-[10px] text-slate">
                  <span>{steps} steps</span>
                  <span>{tools} tools</span>
                </div>
                <div className="mt-2 h-1 rounded-sm bg-teal/10">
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
            title="Event stream"
            scan
            right={<span className="micro">{events.length} events</span>}
            className="h-full"
          >
            <div className="h-[58vh]">
              <EventStream taskId={id!} events={events} />
            </div>
          </HudPanel>
        </Reveal>
        <div className="space-y-4 lg:col-span-5">
          <Reveal delay={0.12}>
            <HudPanel index="02" title="Cost telemetry">
              <CostPanel events={events} />
            </HudPanel>
          </Reveal>
          <Reveal delay={0.16}>
            <HudPanel index="03" title="Steps / agent">
              <StepsByAgent events={events} />
            </HudPanel>
          </Reveal>
          <div className="grid gap-4 sm:grid-cols-2">
            <Reveal delay={0.2}>
              <HudPanel index="04" title="Event mix" className="h-full">
                <EventMix events={events} />
              </HudPanel>
            </Reveal>
            <Reveal delay={0.24}>
              <HudPanel index="05" title="Tool latency" className="h-full">
                <LatencyBars items={latencies} />
              </HudPanel>
            </Reveal>
          </div>
        </div>
      </div>
    </div>
  )
}

export default TaskDetail
