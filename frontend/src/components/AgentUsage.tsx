import type { AgentSnapshot, Task, WorkRole } from '../lib/types'

const ROLE_LABEL: Record<WorkRole, string> = {
  researcher: '调研',
  coder: '编码',
  reviewer: '评审',
}

function badge(snapshot: AgentSnapshot, role: WorkRole | null): string {
  const prefix = role ? `${ROLE_LABEL[role]} · ` : ''
  return `${prefix}${snapshot.name} v${snapshot.version}`
}

/** Shows the custom agent definition name/version frozen into a task snapshot. */
export function TaskAgentUsage({ task }: { task: Pick<Task, 'agent' | 'role_agents'> }) {
  const roles = Object.entries(task.role_agents ?? {}) as [WorkRole, AgentSnapshot][]
  if (!task.agent && roles.length === 0) return null
  return (
    <div
      data-testid="task-agent-usage"
      className="mt-1.5 flex flex-wrap items-center gap-1.5"
      aria-label="使用的 Agent"
    >
      {task.agent && (
        <span className="rounded border border-brand/50 bg-brand/10 px-1.5 py-0.5 font-mono text-[11px] text-ink">
          Agent · {badge(task.agent, null)}
        </span>
      )}
      {roles.map(([role, snapshot]) => (
        <span
          key={role}
          className="rounded border border-hud px-1.5 py-0.5 font-mono text-[11px] text-ink-soft"
        >
          {badge(snapshot, role)}
        </span>
      ))}
    </div>
  )
}

export default TaskAgentUsage
