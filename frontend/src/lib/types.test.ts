import { describe, expect, it } from 'vitest'
import { AGENT_COLORS, AGENT_ORDER } from './agents'
import { isTerminal, TERMINAL_EVENTS } from './types'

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

describe('agent registry', () => {
  it('defines a color for every agent in display order', () => {
    expect(AGENT_ORDER).toHaveLength(4)
    for (const agent of AGENT_ORDER) {
      expect(AGENT_COLORS[agent]).toMatch(/^#[0-9A-Fa-f]{6}$/)
    }
  })
})
