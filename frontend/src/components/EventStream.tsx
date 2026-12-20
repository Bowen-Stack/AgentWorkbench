import { useEffect, useMemo, useRef, useState } from 'react'
import { AGENT_COLORS, AGENT_TEXT_COLORS } from '../lib/agents'
import { api } from '../lib/api'
import { buildEventIndex, isApprovalResolved, type EventIndex } from '../lib/eventIndex'
import { eventLabel, eventReason } from '../lib/eventLabels'
import type { AgentEvent, ToolCall } from '../lib/types'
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
  const timeoutS = typeof event.payload.timeout_s === 'number' ? event.payload.timeout_s : null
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
    <div
      id={`approval-${approvalId}`}
      tabIndex={-1}
      role="region"
      aria-label={`待审批操作：${name}`}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && armed) {
          event.stopPropagation()
          setArmed(false)
        }
      }}
      className="hud-panel relative border-warning/40 px-4 py-3 focus:outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand"
      title={event.type}
      data-event-type={event.type}
    >
      <p className="font-mono text-[11px] leading-5 text-ink/80">
        <span className="text-warning-text">⚠ {eventLabel(event.type)}</span> · {name} ·{' '}
        <span className={risk === 'high' ? 'text-danger' : 'text-ink/60'}>risk={risk}</span> · 超时
        {timeoutS != null ? ` ${timeoutS}s ` : ' '}fail-closed 拒绝
      </p>
      <pre
        data-testid="approval-arguments"
        className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all border border-hud bg-surface/60 p-2 font-mono text-[11px] leading-5 text-ink/80"
      >
        {JSON.stringify(args, null, 2)}
      </pre>
      {error && (
        <p role="alert" className="mt-2 font-mono text-[11px] text-danger">
          审批失败：{error}
        </p>
      )}
      <div className="mt-2.5 flex gap-2">
        <button type="button" disabled={busy} onClick={() => decide('approve')} className="btn">
          {armed ? '确认批准' : '批准'}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => decide('reject')}
          className="btn ghost"
        >
          拒绝
        </button>
      </div>
      {needsConfirm && !armed && (
        <p className="mt-2 font-mono text-[11px] text-warning-text">
          高风险代码执行：点击「批准」后需再次确认（Esc 取消）
        </p>
      )}
    </div>
  )
}

function Row({ children }: { children: React.ReactNode }) {
  return <div>{children}</div>
}

/** FE-05: render at most this many recent rows; earlier ones expand on demand. */
const WINDOW_SIZE = 200

/**
 * P3 §4: 把连续的 `agent.stream` 事件聚合成一个实时增长的文本块。
 * 流式事件逐 token 到达，若每条都独立成行会淹没列表；这里按 agent + 是否被
 * 其他事件隔断分组，每个流式段合并为一个正在输入的卡片。
 */
interface StreamGroup {
  agent: string
  text: string
  firstSeq: number
  lastSeq: number
}

function groupStreamEvents(events: AgentEvent[]): StreamGroup[] {
  // Collect deltas in arrays and join once: many fast chunks would otherwise
  // make repeated string concatenation quadratic.
  const groups: { agent: string; parts: string[]; firstSeq: number; lastSeq: number }[] = []
  for (const event of events) {
    if (event.type !== 'agent.stream') continue
    const delta = String(event.payload.delta ?? '')
    const last = groups[groups.length - 1]
    if (last && last.agent === event.agent && last.lastSeq === event.seq - 1) {
      last.parts.push(delta)
      last.lastSeq = event.seq
    } else {
      groups.push({
        agent: event.agent ?? 'system',
        parts: [delta],
        firstSeq: event.seq,
        lastSeq: event.seq,
      })
    }
  }
  return groups.map((group) => ({
    agent: group.agent,
    text: group.parts.join(''),
    firstSeq: group.firstSeq,
    lastSeq: group.lastSeq,
  }))
}

export function EventStream({ taskId, events }: EventStreamProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const [expanded, setExpanded] = useState(0)
  const [autoFollow, setAutoFollow] = useState(true)
  const [prevTaskId, setPrevTaskId] = useState(taskId)
  if (prevTaskId !== taskId) {
    setPrevTaskId(taskId)
    setExpanded(0)
    setAutoFollow(true)
  }
  useEffect(() => {
    const el = scrollRef.current
    if (el && autoFollow) el.scrollTop = el.scrollHeight
  }, [events.length, autoFollow])

  const index = useMemo(() => buildEventIndex(events), [events])
  const streamGroups = useMemo(() => groupStreamEvents(events), [events])
  const streamBySeq = useMemo(() => {
    const map = new Map<number, StreamGroup>()
    for (const group of streamGroups) {
      for (let seq = group.firstSeq; seq <= group.lastSeq; seq += 1) map.set(seq, group)
    }
    return map
  }, [streamGroups])
  const hidden = Math.max(0, events.length - WINDOW_SIZE - expanded)
  const visible = hidden > 0 ? events.slice(hidden) : events
  const orphanApprovals = useMemo(
    () =>
      hidden > 0
        ? events
            .slice(0, hidden)
            .filter(
              (event) => event.type === 'approval.required' && !isApprovalResolved(event, index),
            )
        : [],
    [events, hidden, index],
  )

  const handleScroll = () => {
    const el = scrollRef.current
    if (!el) return
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    setAutoFollow(distance <= 24)
  }

  const scrollToLatest = () => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
    setAutoFollow(true)
  }

  const renderedStreamGroups = new Set<number>()
  const rows = visible.map((event) => {
    const payload = event.payload
    const color = AGENT_COLORS[event.agent ?? ''] ?? '#5B93FF'
    const textColor = AGENT_TEXT_COLORS[event.agent ?? ''] ?? '#C3CEDF'
    switch (event.type) {
      case 'agent.stream': {
        const group = streamBySeq.get(event.seq)
        if (!group || renderedStreamGroups.has(group.firstSeq)) return null
        renderedStreamGroups.add(group.firstSeq)
        return (
          <Row key={`stream-${group.firstSeq}`}>
            <div className="relative pl-4">
              <span
                aria-hidden="true"
                className="absolute left-0 top-[5px] h-1.5 w-1.5 animate-pulse rounded-full"
                style={{ backgroundColor: color }}
              />
              <span
                aria-hidden="true"
                className="absolute bottom-[-14px] left-[2.5px] top-4 w-px bg-ink/10"
              />
              <p className="font-mono text-[11px]" title="agent.stream">
                <span style={{ color: textColor }}>{group.agent}</span>
                <span className="ml-2 text-muted">{eventLabel(event.type)}…</span>
              </p>
              <p className="mt-0.5 whitespace-pre-wrap break-words text-xs leading-5 text-ink/80">
                {group.text}
                <span
                  aria-hidden="true"
                  className="ml-0.5 inline-block h-3 w-[2px] animate-pulse bg-brand align-middle"
                />
              </p>
            </div>
          </Row>
        )
      }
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
            <p
              className="font-mono text-[10px] tracking-widest text-muted"
              title={event.type}
              data-event-type={event.type}
            >
              {eventLabel(event.type)} · {String(payload.from)} → {String(payload.to)}
            </p>
          </Row>
        )
      case 'injection.blocked':
      case 'egress.blocked':
      case 'budget.exceeded':
      case 'approval.timeout': {
        const reason = eventReason(event)
        return (
          <Row key={event.seq}>
            <p
              className="rounded-md border border-warning/40 bg-warning/10 px-3 py-1.5 font-mono text-[12px] text-warning-text"
              title={event.type}
              data-event-type={event.type}
            >
              <span aria-hidden="true">⚠ </span>
              {eventLabel(event.type)}
              {reason && ` · ${reason}`}
            </p>
          </Row>
        )
      }
      case 'agent.failed': {
        const reason = eventReason(event)
        return (
          <Row key={event.seq}>
            <p
              className="font-mono text-[11px] text-danger"
              title={event.type}
              data-event-type={event.type}
            >
              <span aria-hidden="true">✕ </span>
              {event.agent ? `${event.agent} · ` : ''}
              {eventLabel(event.type)}
              {reason && ` · ${reason}`}
            </p>
          </Row>
        )
      }
      case 'task.completed':
        return (
          <Row key={event.seq}>
            <p
              className="font-tech text-sm font-semibold tracking-wider text-brand"
              title={event.type}
              data-event-type={event.type}
            >
              <span aria-hidden="true">✓ </span>
              {eventLabel(event.type)}
            </p>
          </Row>
        )
      case 'task.failed':
      case 'task.cancelled': {
        const reason = eventReason(event)
        return (
          <Row key={event.seq}>
            <p
              className="font-mono text-[11px] text-danger"
              title={event.type}
              data-event-type={event.type}
            >
              <span aria-hidden="true">{event.type === 'task.failed' ? '✕ ' : '⊘ '}</span>
              {eventLabel(event.type)}
              {reason && ` · ${reason}`}
            </p>
          </Row>
        )
      }
      default: {
        const step = payload.step != null ? `第 ${payload.step} 步` : ''
        const tokens = payload.tokens_used != null ? `${payload.tokens_used} tok` : ''
        const meta = [step, tokens].filter(Boolean).join(' · ')
        const detail =
          (payload.content as string | null) ??
          (payload.subtask_id != null ? `子任务 ${payload.subtask_id}` : '')
        return (
          <Row key={event.seq}>
            <div className="relative min-w-0 pl-4" title={event.type} data-event-type={event.type}>
              <span
                aria-hidden="true"
                className="absolute left-0 top-[5px] h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: color }}
              />
              <span
                aria-hidden="true"
                className="absolute bottom-[-14px] left-[2.5px] top-4 w-px bg-ink/10"
              />
              <p className="font-mono text-[11px]">
                <span style={{ color: textColor }}>{event.agent ?? 'system'}</span>
                <span className="ml-2 text-muted">{eventLabel(event.type)}</span>
                {meta && <span className="ml-2 text-muted">{meta}</span>}
              </p>
              {detail && (
                <p className="mt-0.5 break-words text-xs leading-5 text-ink/60">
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
    <div className="relative h-full">
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        role="log"
        aria-label="任务事件流"
        tabIndex={0}
        className="h-full space-y-3.5 overflow-y-auto pr-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand"
        data-testid="event-stream"
      >
        {hidden > 0 && (
          <button
            type="button"
            onClick={() => setExpanded((count) => count + WINDOW_SIZE)}
            className="micro w-full rounded-md border border-hud py-1.5 transition-colors hover:text-ink"
          >
            ↑ 显示更早 · 还有 {hidden} 条
          </button>
        )}
        {orphanApprovals.map((event) => (
          <Row key={`orphan-${event.seq}`}>
            <ApprovalBar taskId={taskId} event={event} />
          </Row>
        ))}
        {rows}
        {events.length === 0 && <p className="font-mono text-[10px] text-muted">等待事件流…</p>}
      </div>
      {!autoFollow && (
        <button
          type="button"
          onClick={scrollToLatest}
          className="absolute bottom-2 right-4 z-10 rounded-full border border-hud bg-surface px-3 py-1.5 font-mono text-[11px] font-semibold text-ink shadow-panel hover:border-brand/60"
        >
          ↓ 回到最新
        </button>
      )}
    </div>
  )
}

export default EventStream
