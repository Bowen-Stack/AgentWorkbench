import { motion } from 'framer-motion'
import { useEffect, useRef, useState } from 'react'
import { AGENT_COLORS } from '../lib/agents'
import { api } from '../lib/api'
import type { AgentEvent, ToolCall } from '../lib/types'
import { Corners } from './hud'
import { ToolCallCard } from './ToolCallCard'

interface EventStreamProps {
  taskId: string
  events: AgentEvent[]
}

function buildToolCall(called: AgentEvent, events: AgentEvent[]): ToolCall {
  const payload = called.payload
  const outcome = events.find(
    (e) =>
      (e.type === 'tool.result' || e.type === 'tool.failed') &&
      e.payload.tool_call_id === payload.tool_call_id,
  )
  return {
    id: String(payload.tool_call_id ?? called.id),
    name: String(payload.name ?? ''),
    arguments: (payload.arguments ?? {}) as Record<string, unknown>,
    result: outcome?.payload.result as string | null | undefined,
    error: outcome?.payload.error as string | null | undefined,
    risk_level: outcome?.payload.risk_level as ToolCall['risk_level'],
    approval: outcome?.payload.approval as ToolCall['approval'],
    duration_ms: outcome?.payload.duration_ms as number | null | undefined,
  }
}

function ApprovalBar({ taskId, event }: { taskId: string; event: AgentEvent }) {
  const [busy, setBusy] = useState(false)
  const [armed, setArmed] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const approvalId = String(event.payload.approval_id ?? '')
  const name = String(event.payload.name ?? '')
  const risk = String(event.payload.risk_level ?? 'unknown')
  const args = (event.payload.arguments ?? {}) as Record<string, unknown>
  const needsConfirm = name === 'sandbox.run_python'
  const decide = async (decision: 'approve' | 'reject') => {
    if (decision === 'approve' && needsConfirm && !armed) {
      setArmed(true)
      return
    }
    setBusy(true)
    setError(null)
    try {
      await api.approve(taskId, approvalId, decision)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc))
      setArmed(false)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="hud-panel relative border-amber/40 px-4 py-3">
      <Corners className="border-amber/60" />
      <p className="font-mono text-[11px] leading-5 text-frost/80">
        <span className="text-amber">APPROVAL REQUIRED</span> · {name} ·{' '}
        <span className={risk === 'high' ? 'text-rose' : 'text-frost/60'}>risk={risk}</span> ·
        超时 fail-closed 拒绝
      </p>
      <pre
        data-testid="approval-arguments"
        className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all border border-hud bg-space/60 p-2 font-mono text-[11px] leading-5 text-frost/80"
      >
        {JSON.stringify(args, null, 2)}
      </pre>
      {error && (
        <p className="mt-2 font-mono text-[11px] text-rose">approve failed: {error}</p>
      )}
      <div className="mt-2.5 flex gap-2">
        <button disabled={busy} onClick={() => decide('approve')} className="btn-hud">
          {armed ? 'CONFIRM APPROVE' : 'APPROVE'}
        </button>
        <button disabled={busy} onClick={() => decide('reject')} className="btn-ghost">
          REJECT
        </button>
      </div>
      {needsConfirm && !armed && (
        <p className="mt-2 font-mono text-[10px] text-amber/80">
          高风险代码执行：点击 APPROVE 后需再次确认
        </p>
      )}
    </div>
  )
}

function Row({ children }: { children: React.ReactNode }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
    >
      {children}
    </motion.div>
  )
}

export function EventStream({ taskId, events }: EventStreamProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [events.length])

  const rows = events.map((event) => {
    const payload = event.payload
    const color = AGENT_COLORS[event.agent ?? ''] ?? '#4f46e5'
    switch (event.type) {
      case 'tool.called':
        return (
          <Row key={event.seq}>
            <ToolCallCard call={buildToolCall(event, events)} />
          </Row>
        )
      case 'tool.result':
      case 'tool.failed':
        return null
      case 'approval.required': {
        const resolved = events.some(
          (e) =>
            e.seq > event.seq &&
            (e.payload.approval_id === payload.approval_id ||
              ((e.type === 'tool.result' || e.type === 'tool.failed') &&
                e.payload.tool_call_id === payload.tool_call_id)),
        )
        return resolved ? null : (
          <Row key={event.seq}>
            <ApprovalBar taskId={taskId} event={event} />
          </Row>
        )
      }
      case 'state.transition':
        return (
          <Row key={event.seq}>
            <p className="font-mono text-[10px] tracking-widest text-slate/70">
              {String(payload.from)} → {String(payload.to)}
            </p>
          </Row>
        )
      case 'injection.blocked':
      case 'budget.exceeded':
      case 'approval.timeout':
        return (
          <Row key={event.seq}>
            <p className="border-l-2 border-amber/70 pl-3 font-mono text-[11px] text-amber/90">
              {event.type} · {String(payload.reason ?? payload.name ?? '')}
            </p>
          </Row>
        )
      case 'task.completed':
        return (
          <Row key={event.seq}>
            <p className="font-tech text-sm font-semibold tracking-wider text-teal">
              MISSION COMPLETE
            </p>
          </Row>
        )
      case 'task.failed':
      case 'task.cancelled':
        return (
          <Row key={event.seq}>
            <p className="font-mono text-[11px] text-rose">
              {event.type} · {String(payload.error ?? '')}
            </p>
          </Row>
        )
      default: {
        const step = payload.step != null ? `step ${payload.step}` : ''
        const tokens = payload.tokens_used != null ? `${payload.tokens_used} tok` : ''
        const meta = [step, tokens].filter(Boolean).join(' · ')
        const detail =
          (payload.content as string | null) ??
          (payload.subtask_id != null ? `subtask ${payload.subtask_id}` : '')
        return (
          <Row key={event.seq}>
            <div className="relative pl-4">
              <span
                className="absolute left-0 top-[5px] h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: color, boxShadow: `0 0 6px ${color}88` }}
              />
              <span className="absolute bottom-[-14px] left-[2.5px] top-4 w-px bg-hud" />
              <p className="font-mono text-[11px]">
                <span style={{ color }}>{event.agent ?? 'system'}</span>
                <span className="ml-2 text-slate">{event.type}</span>
                {meta && <span className="ml-2 text-slate/60">{meta}</span>}
              </p>
              {detail && (
                <p className="mt-0.5 text-xs leading-5 text-frost/60">
                  {String(detail).slice(0, 140)}
                </p>
              )}
            </div>
          </Row>
        )
      }
    }
  })

  return (
    <div ref={scrollRef} className="h-full space-y-3.5 overflow-y-auto pr-2">
      {rows}
      {events.length === 0 && (
        <p className="font-mono text-[10px] text-slate">awaiting event stream…</p>
      )}
    </div>
  )
}

export default EventStream
