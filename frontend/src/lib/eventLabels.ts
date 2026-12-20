import type { AgentEvent } from './types'

/** AW3-12: plain-language Chinese labels for event types. */
export const EVENT_LABELS: Record<string, string> = {
  'agent.started': '开始执行',
  'agent.step': '模型思考',
  'model.called': '模型调用',
  'agent.stream': '正在生成',
  'agent.completed': '执行完成',
  'agent.failed': '执行失败',
  'plan.revised': '调整计划',
  'tool.called': '调用工具',
  'tool.result': '工具返回',
  'tool.failed': '工具失败',
  'state.transition': '状态变更',
  'budget.exceeded': '预算超限',
  'approval.required': '等待审批',
  'approval.decided': '审批完成',
  'approval.timeout': '审批超时',
  'injection.blocked': '注入拦截',
  'egress.blocked': '出网拦截',
  'task.completed': '任务完成',
  'task.failed': '任务失败',
  'task.cancelled': '任务取消',
}

export function eventLabel(type: string): string {
  return EVENT_LABELS[type] ?? type
}

export const WARNING_EVENTS = new Set([
  'budget.exceeded',
  'approval.timeout',
  'injection.blocked',
  'egress.blocked',
])

/** Human-readable failure / warning reason extracted from event payloads. */
export function eventReason(event: AgentEvent): string {
  const payload = event.payload
  switch (event.type) {
    case 'budget.exceeded': {
      const used = payload.tokens_used ?? payload.projected_tokens ?? payload.projected
      const budget = payload.budget_tokens ?? payload.limit
      if (used != null || budget != null) {
        return `已用 ${used ?? '?'} / 上限 ${budget ?? '?'} tokens`
      }
      break
    }
    case 'state.transition':
      return `${String(payload.from ?? '?')} → ${String(payload.to ?? '?')}`
    default:
      break
  }
  for (const key of ['reason', 'error', 'message', 'detail']) {
    const value = payload[key]
    if (typeof value === 'string' && value.trim().length > 0) return value.trim()
  }
  if (payload.name != null) return String(payload.name)
  return ''
}
