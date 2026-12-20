import type { AgentEvent } from './types'

/** one pass over the events instead of a find/some per row (O(n²) → O(n)). */
export interface EventIndex {
  /** tool_call_id → first tool.result / tool.failed event */
  outcomes: Map<string, AgentEvent>
  /** approval_id → highest seq of any event mentioning it */
  approvalSeq: Map<string, number>
}

export function buildEventIndex(events: AgentEvent[]): EventIndex {
  const outcomes = new Map<string, AgentEvent>()
  const approvalSeq = new Map<string, number>()
  for (const event of events) {
    if (event.type === 'tool.result' || event.type === 'tool.failed') {
      const callId = event.payload.tool_call_id
      if (callId != null && !outcomes.has(String(callId))) {
        outcomes.set(String(callId), event)
      }
    }
    const approvalId = event.payload.approval_id
    if (approvalId != null) {
      const key = String(approvalId)
      approvalSeq.set(key, Math.max(approvalSeq.get(key) ?? -1, event.seq))
    }
  }
  return { outcomes, approvalSeq }
}

export function isApprovalResolved(event: AgentEvent, index: EventIndex): boolean {
  const payload = event.payload
  const approvalId = payload.approval_id != null ? String(payload.approval_id) : null
  if (approvalId != null && (index.approvalSeq.get(approvalId) ?? -1) > event.seq) return true
  if (payload.tool_call_id != null) {
    const outcome = index.outcomes.get(String(payload.tool_call_id))
    if (outcome && outcome.seq > event.seq) return true
  }
  return false
}

/** AW-15: approval.required events that have no later decision/outcome yet. */
export function pendingApprovals(events: AgentEvent[]): AgentEvent[] {
  const index = buildEventIndex(events)
  return events.filter(
    (event) => event.type === 'approval.required' && !isApprovalResolved(event, index),
  )
}
