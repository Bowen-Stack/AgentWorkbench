import { beforeEach, describe, expect, it } from 'vitest'
import type { AgentEvent } from '../lib/types'
import { MAX_STREAM_EVENTS, useStreamStore } from './streamStore'

function event(seq: number, type = 'agent.step', run?: number): AgentEvent {
  return {
    id: `e${seq}`,
    task_id: 't1',
    type,
    agent: 'supervisor',
    payload: {},
    seq,
    run,
    ts: '2026-11-26T00:00:00Z',
  }
}

const state = () => useStreamStore.getState()

beforeEach(() => {
  state().reset()
})

describe('streamStore.append', () => {
  it('sorts out-of-order events by seq and tracks lastSeq', () => {
    state().append([event(3), event(1), event(2)])
    expect(state().events.map((e) => e.seq)).toEqual([1, 2, 3])
    expect(state().lastSeq).toBe(3)
  })

  it('deduplicates redelivered seqs', () => {
    state().append([event(1), event(2)])
    state().append([event(1), event(2), event(3)])
    expect(state().events.map((e) => e.seq)).toEqual([1, 2, 3])
  })

  it('drops stale events at or below lastSeq', () => {
    state().append([event(5)])
    const before = state()
    state().append([event(4), event(5)])
    expect(state()).toBe(before)
    expect(state().events).toHaveLength(1)
  })

  it('keeps state identity when nothing fresh arrives', () => {
    const before = state()
    state().append([])
    expect(state()).toBe(before)
  })

  it('flags terminal on task.completed and stays terminal', () => {
    state().append([event(1, 'task.completed')])
    expect(state().terminal).toBe(true)
    state().append([event(2)])
    expect(state().terminal).toBe(true)
  })

  it.each(['task.failed', 'task.cancelled'])('flags terminal on %s', (type) => {
    state().append([event(1, type)])
    expect(state().terminal).toBe(true)
  })

  it('does not flag terminal for non-terminal events', () => {
    state().append([event(1, 'agent.completed')])
    expect(state().terminal).toBe(false)
  })

  it('ignores a terminal event from an older run than the current one', () => {
    state().reset(2)
    state().append([event(1, 'task.completed', 1)])
    expect(state().terminal).toBe(false)
    state().append([event(2, 'agent.step', 2)])
    expect(state().terminal).toBe(false)
    state().append([event(3, 'task.completed', 2)])
    expect(state().terminal).toBe(true)
  })

  it('treats legacy events without a run number as matching the current run', () => {
    state().reset(2)
    state().append([event(1, 'task.completed')])
    expect(state().terminal).toBe(true)
  })

  it('caps the retained list so long runs do not grow memory or copy cost', () => {
    const batch = Array.from({ length: MAX_STREAM_EVENTS + 500 }, (_, i) => event(i + 1))
    state().append(batch)
    expect(state().events).toHaveLength(MAX_STREAM_EVENTS)
    expect(state().events[0].seq).toBe(501)
    expect(state().events[state().events.length - 1].seq).toBe(MAX_STREAM_EVENTS + 500)
    expect(state().lastSeq).toBe(MAX_STREAM_EVENTS + 500)
  })
})

describe('streamStore stream compaction', () => {
  it('preserves every streamed delta when the event window trims old events', () => {
    const count = MAX_STREAM_EVENTS + 500
    const batch = Array.from({ length: count }, (_, i) => ({
      id: `s${i + 1}`,
      task_id: 't1',
      type: 'agent.stream',
      agent: 'supervisor',
      payload: { delta: String(i % 10), tokens: 0, done: false },
      seq: i + 1,
      ts: '2026-11-26T00:00:00Z',
    }))
    state().append(batch)
    expect(state().events.length).toBe(MAX_STREAM_EVENTS)
    const text = state()
      .events.filter((e) => e.type === 'agent.stream')
      .map((e) => String(e.payload.delta))
      .join('')
    const expected = Array.from({ length: count }, (_, i) => String(i % 10)).join('')
    expect(text).toBe(expected)
    expect(state().lastSeq).toBe(count)
  })
})

describe('streamStore connection lifecycle', () => {
  it('setConnection updates the connection state', () => {
    state().setConnection('open')
    expect(state().connection).toBe('open')
    state().setConnection('reconnecting')
    expect(state().connection).toBe('reconnecting')
  })

  it('reset clears events, seq, terminal and connection', () => {
    state().append([event(1, 'task.completed')])
    state().setConnection('closed')
    state().reset(3)
    expect(state()).toMatchObject({
      connection: 'connecting',
      events: [],
      lastSeq: 0,
      terminal: false,
      currentRun: 3,
    })
  })
})

describe('streamStore.error', () => {
  it('stores and clears connection errors', () => {
    state().setError('SSE 503')
    expect(state().error).toBe('SSE 503')
    state().setError(null)
    expect(state().error).toBeNull()
  })

  it('reset clears a pending error', () => {
    state().setError('boom')
    state().reset()
    expect(state().error).toBeNull()
  })
})
