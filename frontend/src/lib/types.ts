/**
 * API shapes are derived from the FastAPI OpenAPI schema via
 * `npm run types:generate` (openapi-typescript → ./api-types.ts).
 * Only types the schema does not describe (SSE payloads, the untyped /stats
 * dict, frontend projections) are declared here by hand.
 */
import type { components } from './api-types'

/** Backend enum — now includes `interrupted` (resume support). */
export type TaskStatus = components['schemas']['TaskStatus']
/** 质量轴：与执行轴正交，评审未通过不得当作任务成功。 */
export type QualityStatus = components['schemas']['QualityStatus']
export type TaskMode = components['schemas']['Task']['mode']

/**
 * OpenAPI marks id/created_at/updated_at optional because the pydantic model
 * has defaults; every task returned by the API carries them, so tighten here.
 * `run` and `error_retryable` stay optional for old backends/historical data
 * (readers default run to 1 and retryable to false on the backend side).
 */
export type WorkRole = 'researcher' | 'coder' | 'reviewer'
export type AgentSnapshot = components['schemas']['AgentSnapshot']
export type Task = Required<
  Omit<
    components['schemas']['Task'],
    'run' | 'error_retryable' | 'agent' | 'role_agents' | 'owner_id'
  >
> & {
  run?: number
  error_retryable?: boolean
  agent?: AgentSnapshot | null
  role_agents?: Partial<Record<WorkRole, AgentSnapshot>>
  owner_id?: string
}
export type TaskCreate = components['schemas']['TaskCreate']
export type ApprovalDecision = components['schemas']['ApprovalDecision']

/* ---- Custom agent definitions (generated from OpenAPI) ---- */
export type AgentVersionStatus = components['schemas']['AgentVersion']['status']
export type AgentModelConfig = components['schemas']['AgentModelConfig']
export type AgentMemoryConfig = components['schemas']['AgentMemoryConfig']
export type AgentSpec = components['schemas']['AgentSpec']
export type AgentContent = components['schemas']['AgentContent']
export type AgentVersion = components['schemas']['AgentVersion']
export type AgentSummary = components['schemas']['AgentSummary']
export type AgentDetail = components['schemas']['AgentDetail']
export type AgentListResponse = components['schemas']['AgentListResponse']
export type AgentToolInfo = components['schemas']['AgentToolInfo']
export type AgentRuntimeInfo = components['schemas']['AgentRuntimeInfo']
export type AgentCreateBody = components['schemas']['AgentCreateBody']
export type AgentImportBody = components['schemas']['AgentImportBody']
export type AgentExport = {
  format: 'agent-workbench.agent/v1'
  exported_at: string
  agent: AgentContent
}
export type DryRunMessage = components['schemas']['DryRunMessage']
export type DryRunBody = components['schemas']['DryRunBody']
export type DryRunApprovalBody = components['schemas']['DryRunApprovalBody']

/** 自定义 Agent 长期记忆命名空间（GET /api/v1/memories/namespaces）。 */
export interface MemoryNamespaceAgent {
  id: string
  name: string
}
export interface MemoryNamespaceInfo {
  namespace: string
  agents: MemoryNamespaceAgent[]
}

/* ---- Users & authentication (hand-written until types are regenerated) ---- */

export interface UserPublic {
  id: string
  username: string
  email?: string | null
  is_admin: boolean
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface AuthConfig {
  auth_enabled: boolean
  registration_open: boolean
}

export interface AuthResponse {
  token: string
  expires_at: string
  user: UserPublic
}

export interface AdminUserCreateBody {
  username: string
  email?: string | null
  password: string
  is_admin?: boolean
}

export interface AdminUserUpdateBody {
  is_active?: boolean
  is_admin?: boolean
  password?: string
}

/* ---- Not in the OpenAPI schema (SSE event payloads / untyped responses) ---- */

export type RiskLevel = 'low' | 'high'
export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'timeout'

/** Frontend projection of tool.called + tool.result/tool.failed SSE payloads. */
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

/** SSE `data:` payload (backend AgentEvent.model_dump_json). */
export interface AgentEvent {
  id: string
  task_id: string
  type: string
  agent?: string | null
  payload: Record<string, unknown>
  seq: number
  /** Run number (start/resume increments); absent on events from old backends. */
  run?: number
  ts: string
}

/** /api/v1/stats returns an untyped dict; keep in sync with backend State.stats. */
export interface RecentEvent {
  task_id: string
  type: string
  agent?: string | null
  seq: number
  ts: string
}

export interface LlmMetrics {
  calls: number
  tokens: number
  input_tokens?: number
  output_tokens?: number
  avg_ms: number
  max_ms: number
  cost_estimate?: number
  by_model?: Record<
    string,
    {
      calls: number
      tokens: number
      input_tokens?: number
      output_tokens?: number
      avg_ms: number
      max_ms: number
      total_ms?: number
      cost_estimate?: number
    }
  >
  recent: { task_id: string; duration_ms: number; tokens: number; model?: string }[]
}

export interface RuntimeDegradation {
  code: string
  message: string
}

export interface MemoryItem {
  id: string
  content: string
  task_id?: string | null
  agent?: string | null
  tags: string[]
  created_at: string
  user_id?: string | null
  expires_at?: string | null
}

export interface ReplayStep {
  seq: number
  kind: 'model_call' | 'tool_call'
  ts: string
  agent?: string | null
  model?: string | null
  step?: number | null
  duration_ms?: number | null
  tokens?: number | null
  input_tokens?: number | null
  output_tokens?: number | null
  tool_calls?: string[]
  tool_call_id?: string
  name?: string | null
  arguments?: Record<string, unknown>
  status?: string
  completed_ts?: string | null
  error?: string | null
  error_code?: string | null
}

export interface ReplayExport {
  task_id: string
  exported_at: string
  task: Task
  steps: ReplayStep[]
  summary: {
    model_calls: number
    tool_calls: number
    tokens: number
    input_tokens?: number
    output_tokens?: number
    model_duration_ms?: number
    tool_duration_ms?: number
    events_total?: number
  }
}

/**
 * Optional runtime-mode fields. The backend is adding them to /api/v1/stats;
 * every field is optional so the UI stays compatible with older responses.
 */
export interface RuntimeMode {
  mock_llm?: boolean
  llm_mock?: boolean
  mock_provider?: boolean
  is_mock?: boolean
  using_mock?: boolean
  mock?: boolean
  mock_model?: boolean
  llm_provider?: string | null
  llm_model?: string | null
  llm_mode?: string | null
  browser_mode?: string | null
  sandbox_mode?: string | null
  sandbox_image?: string | null
  provider?: string | null
  browser?: string | null
  sandbox?: string | null
  [key: string]: unknown
}

export interface Citation {
  url: string
  excerpt?: string
  verified?: boolean | null
  selector?: string | null
}

export interface ResultItem {
  subtask_id: string
  agent: string
  summary: string
  content: string
  citations?: Citation[]
  artifacts?: string[]
}

export interface ReviewRecord {
  rounds: number
  approved: boolean
  comments: string
}

/** GET /api/v1/tasks/{id}/result */
export interface TaskResult {
  task_id: string
  status: TaskStatus
  quality_status: QualityStatus
  markdown: string | null
  review: ReviewRecord | null
  results: ResultItem[]
  artifacts: string[]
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
  egress_blocked: number
  approvals: number
  per_agent: Record<string, { steps: number; tools: number; done: number }>
  latencies: { name: string; ms: number }[]
  recent: RecentEvent[]
  uptime_s: number
  budget_tokens: number
  max_steps: number
  concurrency: number
  llm: LlmMetrics
  cost_per_1k_tokens: number
  cost_input_per_1k_tokens?: number
  cost_output_per_1k_tokens?: number
  cost_estimate: number
  status_counts?: Record<string, number>
  approvals_pending?: number
  approval_timeouts?: number
  budget_exceeded?: number
  sse_connections?: number
  queued_tasks?: number
  avg_queue_wait_ms?: number
  memory_bytes?: number
  runtime_health?: Record<string, string>
  degradations?: RuntimeDegradation[]
  /* Runtime mode — optional until every backend version reports it. */
  mock_llm?: boolean
  llm_mode?: string | null
  llm_provider?: string | null
  llm_model?: string | null
  browser_mode?: string | null
  sandbox_mode?: string | null
  approval_timeout_s?: number
  runtime?: RuntimeMode | null
  runtime_mode?: RuntimeMode | null
  modes?: RuntimeMode | null
}

/* ---- Frontend-only helpers ---- */

export const TERMINAL_EVENTS = ['task.completed', 'task.failed', 'task.cancelled'] as const

export function isTerminal(type: string): boolean {
  return (TERMINAL_EVENTS as readonly string[]).includes(type)
}

export function isTerminalStatus(status: TaskStatus): boolean {
  return status === 'completed' || status === 'failed' || status === 'cancelled'
}

/**
 * Backend allows deleting terminal tasks plus interrupted (no active runner)
 * and pending (never started) tasks. Keep old backends working via fallback.
 */
export function isDeletableStatus(status: TaskStatus): boolean {
  return isTerminalStatus(status) || status === 'interrupted' || status === 'pending'
}

/** Events from legacy backends omit `run`; backend treats those as run 1. */
export function taskRun(task: Pick<Task, 'run'> | null | undefined): number {
  return task?.run ?? 1
}

/**
 * A terminal event only ends the current run when it carries no run (legacy)
 * or matches the task's current run number.
 */
export function matchesRun(
  eventRun: number | null | undefined,
  currentRun: number | null | undefined,
): boolean {
  if (eventRun == null || currentRun == null) return true
  return eventRun === currentRun
}

export const QUALITY_LABEL: Record<QualityStatus, string> = {
  not_evaluated: '未评估',
  passed: '评审通过',
  failed: '评审未通过',
  needs_human_review: '待人工复核',
}
