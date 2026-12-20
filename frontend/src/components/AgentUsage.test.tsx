import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { AgentSnapshot } from '../lib/types'
import { TaskAgentUsage } from './AgentUsage'

function snapshot(name: string, version: number): AgentSnapshot {
  return {
    definition_id: `${name}-id`,
    version_id: `${name}-v${version}`,
    version,
    name,
    description: '',
    icon: 'bot',
    category: 'general',
    builtin: false,
    preset_role: null,
    spec: {
      system_prompt: '提示词',
      model: { provider: 'deployment', model: '', temperature: 0.7, max_tokens: null },
      tools: [],
      memory: { enabled: false, namespace: 'default' },
      max_steps: 20,
      token_budget: 200_000,
    },
  }
}

describe('TaskAgentUsage', () => {
  it('renders nothing when the task uses default platform agents', () => {
    const { container } = render(<TaskAgentUsage task={{ agent: null }} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows single-agent and role snapshots with name and version', () => {
    render(
      <TaskAgentUsage
        task={{
          agent: snapshot('单 Agent 助手', 2),
          role_agents: {
            researcher: snapshot('调研助手', 3),
            reviewer: snapshot('评审助手', 1),
          },
        }}
      />,
    )
    expect(screen.getByTestId('task-agent-usage')).toHaveTextContent('Agent · 单 Agent 助手 v2')
    expect(screen.getByText('调研 · 调研助手 v3')).toBeInTheDocument()
    expect(screen.getByText('评审 · 评审助手 v1')).toBeInTheDocument()
  })
})
