import { describe, expect, it } from 'vitest'
import { AGENT_COLORS, AGENT_ORDER, AGENT_TEXT_COLORS } from './agents'
import { isTerminal, isTerminalStatus, TERMINAL_EVENTS } from './types'

describe('isTerminal', () => {
  it.each([...TERMINAL_EVENTS])('treats %s as terminal', (type) => {
    expect(isTerminal(type)).toBe(true)
  })

  it.each(['agent.step', 'task.started', 'tool.called', 'approval.required', ''])(
    'treats %s as non-terminal',
    (type) => {
      expect(isTerminal(type)).toBe(false)
    },
  )
})

describe('isTerminalStatus (FE-05)', () => {
  it.each(['completed', 'failed', 'cancelled'] as const)('treats %s as terminal', (status) => {
    expect(isTerminalStatus(status)).toBe(true)
  })

  it.each(['pending', 'running', 'interrupted'] as const)('treats %s as non-terminal', (status) => {
    expect(isTerminalStatus(status)).toBe(false)
  })
})

describe('agent registry', () => {
  it('defines a color for every agent in display order', () => {
    expect(AGENT_ORDER).toHaveLength(4)
    for (const agent of AGENT_ORDER) {
      expect(AGENT_COLORS[agent]).toMatch(/^#[0-9A-Fa-f]{6}$/)
    }
  })

  it('defines a distinct AA text color for every agent (FE-01)', () => {
    for (const agent of AGENT_ORDER) {
      expect(AGENT_TEXT_COLORS[agent]).toMatch(/^#[0-9a-f]{6}$/)
      expect(AGENT_TEXT_COLORS[agent]).not.toBe(AGENT_COLORS[agent])
    }
  })
})
