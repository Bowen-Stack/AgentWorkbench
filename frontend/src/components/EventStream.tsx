import { motion } from 'framer-motion'
import { useEffect, useMemo, useRef, useState } from 'react'
import { AGENT_COLORS, AGENT_TEXT_COLORS } from '../lib/agents'
import { api } from '../lib/api'
import { buildEventIndex, isApprovalResolved, type EventIndex } from '../lib/eventIndex'
import type { AgentEvent, ToolCall } from '../lib/types'
import { Corners } from './hud'
import { ToolCallCard } from './ToolCallCard'

interface EventStreamProps {
  taskId: string
  events: AgentEvent[]
}

function buildToolCall(called: AgentEvent, index: EventIndex): ToolCall {
  const payload = called.payload
  const outcome =
    payload.tool_call_id != null ? index.outcomes.get(String(payload.tool_call_id)) : undefined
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
        <span className="text-amberink">⚠ APPROVAL REQUIRED</span> · {name} ·{' '}
        <span className={risk === 'high' ? 'text-roseink' : 'text-frost/60'}>risk={risk}</span> ·
        超时 fail-closed 拒绝
      </p>
      <pre
        data-testid="approval-arguments"
        className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all border border-hud bg-space/60 p-2 font-mono text-[11px] leading-5 text-frost/80"
      >
        {JSON.stringify(args, null, 2)}
      </pre>
      {error && <p className="mt-2 font-mono text-[11px] text-roseink">approve failed: {error}</p>}
      <div className="mt-2.5 flex gap-2">
        <button disabled={busy} onClick={() => decide('approve')} className="btn-hud">
          {armed ? 'CONFIRM APPROVE' : 'APPROVE'}
        </button>
        <button disabled={busy} onClick={() => decide('reject')} className="btn-ghost">
          REJECT
        </button>
      </div>
      {needsConfirm && !armed && (
        <p className="mt-2 font-mono text-[10px] text-amberink">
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

/** FE-05: render at most this many recent rows; earlier ones expand on demand. */
const WINDOW_SIZE = 200

export function EventStream({ taskId, events }: EventStreamProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const [expanded, setExpanded] = useState(0)
  const [prevTaskId, setPrevTaskId] = useState(taskId)
  if (prevTaskId !== taskId) {
    setPrevTaskId(taskId)
    setExpanded(0)
  }
  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [events.length])

  const index = useMemo(() => buildEventIndex(events), [events])
  const hidden = Math.max(0, events.length - WINDOW_SIZE - expanded)
  const visible = hidden > 0 ? events.slice(hidden) : events

  const rows = visible.map((event) => {
    const payload = event.payload
    const color = AGENT_COLORS[event.agent ?? ''] ?? '#4f46e5'
    const textColor = AGENT_TEXT_COLORS[event.agent ?? ''] ?? '#4f46e5'
    switch (event.type) {
      case 'tool.called':
        return (
          <Row key={event.seq}>
            <ToolCallCard call={buildToolCall(event, index)} />
          </Row>
        )
      case 'tool.result':
      case 'tool.failed':
        return null
      case 'approval.required':
        return isApprovalResolved(event, index) ? null : (
          <Row key={event.seq}>
            <ApprovalBar taskId={taskId} event={event} />
          </Row>
        )
      case 'state.transition':
        return (
          <Row key={event.seq}>
            <p className="font-mono text-[10px] tracking-widest text-slate">
              {String(payload.from)} → {String(payload.to)}
            </p>
          </Row>
        )
      case 'injection.blocked':
      case 'budget.exceeded':
      case 'approval.timeout':
        return (
          <Row key={event.seq}>
            <p className="border-l-2 border-amber/70 pl-3 font-mono text-[11px] text-amberink">
              <span aria-hidden="true">⚠ </span>
              {event.type} · {String(payload.reason ?? payload.name ?? '')}
            </p>
          </Row>
        )
      case 'task.completed':
        return (
          <Row key={event.seq}>
            <p className="font-tech text-sm font-semibold tracking-wider text-teal">
              <span aria-hidden="true">✓ </span>MISSION COMPLETE
            </p>
          </Row>
        )
      case 'task.failed':
      case 'task.cancelled':
        return (
          <Row key={event.seq}>
            <p className="font-mono text-[11px] text-roseink">
              <span aria-hidden="true">{event.type === 'task.failed' ? '✕ ' : '⊘ '}</span>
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
                aria-hidden="true"
                className="absolute left-0 top-[5px] h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: color, boxShadow: `0 0 6px ${color}88` }}
              />
              <span
                aria-hidden="true"
                className="absolute bottom-[-14px] left-[2.5px] top-4 w-px bg-ink/10"
              />
              <p className="font-mono text-[11px]">
                <span style={{ color: textColor }}>{event.agent ?? 'system'}</span>
                <span className="ml-2 text-slate">{event.type}</span>
                {meta && <span className="ml-2 text-slate">{meta}</span>}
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
      {hidden > 0 && (
        <button
          onClick={() => setExpanded((count) => count + WINDOW_SIZE)}
          className="micro w-full rounded-md border border-hud py-1.5 transition-colors hover:text-ink"
        >
          ↑ show earlier · {hidden} hidden
        </button>
      )}
      {rows}
      {events.length === 0 && (
        <p className="font-mono text-[10px] text-slate">awaiting event stream…</p>
      )}
    </div>
  )
}

export default EventStream
