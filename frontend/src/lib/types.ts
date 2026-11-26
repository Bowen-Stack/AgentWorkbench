export type TaskStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled'
export type TaskMode = 'run' | 'research'
export type RiskLevel = 'low' | 'high'
export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'timeout'

export interface Task {
  id: string
  title: string
  goal: string
  mode: TaskMode
  status: TaskStatus
  created_at: string
  updated_at: string
}

export interface ToolCall {
  id: string
  name: string
  arguments: Record<string, unknown>
  result?: string | null
  error?: string | null
  risk_level?: RiskLevel | null
  approval?: ApprovalStatus | null
  duration_ms?: number | null
  tokens?: number | null
}

export interface AgentEvent {
  id: string
  task_id: string
  type: string
  agent?: string | null
  payload: Record<string, unknown>
  seq: number
  ts: string
}

export interface Citation {
  url: string
  excerpt: string
  verified?: boolean | null
}

export interface TaskResult {
  subtask_id: string
  agent: string
  summary: string
  content: string
  citations: Citation[]
  artifacts: string[]
}

export interface RecentEvent {
  task_id: string
  type: string
  agent?: string | null
  seq: number
  ts: string
}

export interface Stats {
  tasks: number
  completed: number
  running: number
  failed: number
  tokens: number
  steps: number
  events: number
  tool_calls: number
  injections: number
  approvals: number
  per_agent: Record<string, { steps: number; tools: number; done: number }>
  latencies: { name: string; ms: number }[]
  recent: RecentEvent[]
  uptime_s: number
  budget_tokens: number
  max_steps: number
  concurrency: number
}

export const TERMINAL_EVENTS = ['task.completed', 'task.failed', 'task.cancelled'] as const

export function isTerminal(type: string): boolean {
  return (TERMINAL_EVENTS as readonly string[]).includes(type)
}
