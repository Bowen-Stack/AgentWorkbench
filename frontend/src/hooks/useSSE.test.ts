import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AgentEvent } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'
import { useSSE } from './useSSE'

// useSSE consumes the SSE endpoint via fetch + ReadableStream reader (not EventSource),
// so we stub fetch with a fake reader that yields encoded SSE frames.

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

function frame(e: AgentEvent): string {
  return `data: ${JSON.stringify(e)}\n\n`
}

function asciiBytes(text: string): Uint8Array {
  return Uint8Array.from(text, (c) => c.charCodeAt(0))
}

function streamResponse(frames: string[], status = 200) {
  const ok = status >= 200 && status < 300
  let index = 0
  const cancel = vi.fn(async () => {})
  return {
    ok,
    status,
    cancel,
    body: ok
      ? {
          getReader: () => ({
            read: async () =>
              index < frames.length
                ? { done: false, value: asciiBytes(frames[index++]) }
                : { done: true, value: undefined },
            cancel,
          }),
        }
      : null,
  }
}

const state = () => useStreamStore.getState()

async function flush(): Promise<void> {
  await act(async () => {})
}

beforeEach(() => {
  state().reset()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('useSSE', () => {
  it('does nothing without a task id', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE(undefined))
    await flush()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('parses SSE frames, appends events and stops on a terminal event', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(streamResponse([frame(event(1)), frame(event(2, 'task.completed'))]))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/tasks/t1/events')
    expect(state().events.map((e) => e.seq)).toEqual([1, 2])
    expect(state().terminal).toBe(true)
    expect(state().connection).toBe('closed')
  })

  it('deduplicates redelivered seqs within the stream', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        streamResponse([
          frame(event(1)),
          frame(event(1)),
          frame(event(2)),
          frame(event(3, 'task.completed')),
        ]),
      )
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(state().events.map((e) => e.seq)).toEqual([1, 2, 3])
  })

  it('reconnects after a dropped stream and resumes with Last-Event-ID', async () => {
    vi.useFakeTimers()
    const fetchMock = vi
      .fn()
      // First connection delivers seq 3 then ends without a terminal event.
      .mockResolvedValueOnce(streamResponse([frame(event(3))]))
      .mockResolvedValueOnce(streamResponse([frame(event(4, 'task.completed'))]))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(state().connection).toBe('reconnecting')

    // First backoff is 1000ms; nothing fires before it elapses.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(999)
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[1][1].headers['Last-Event-ID']).toBe('3')
    expect(state().events.map((e) => e.seq)).toEqual([3, 4])
    expect(state().connection).toBe('closed')
  })

  it('backs off exponentially on repeated failures', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([], 503))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(state().connection).toBe('reconnecting')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    expect(fetchMock).toHaveBeenCalledTimes(2)

    // Second backoff doubles to 2000ms.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1999)
    })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    expect(fetchMock).toHaveBeenCalledTimes(3)

    // Third backoff doubles again to 4000ms.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3999)
    })
    expect(fetchMock).toHaveBeenCalledTimes(3)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    expect(fetchMock).toHaveBeenCalledTimes(4)
  })

  it('stops reconnecting after unmount', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([], 503))
    vi.stubGlobal('fetch', fetchMock)
    const { unmount } = renderHook(() => useSSE('t1'))
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    unmount()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it.each([401, 404])('stops retrying on fatal SSE status %s', async (status) => {
    vi.useFakeTimers()
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([], status))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(state().connection).toBe('closed')
    expect(state().error).toBe(`SSE ${status}`)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('does not connect while disabled', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1', false))
    await flush()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('does not reconnect once a terminal event was seen', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([frame(event(1, 'task.failed'))]))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(state().terminal).toBe(true)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(state().connection).toBe('closed')
  })

  it('requests the current run number with ?run=N on connect and reconnect', async () => {
    vi.useFakeTimers()
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(streamResponse([frame(event(1, 'agent.step', 2))]))
      .mockResolvedValueOnce(streamResponse([frame(event(2, 'task.completed', 2))]))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1', true, 2))
    await flush()
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/tasks/t1/events?run=2')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/tasks/t1/events?run=2')
    expect(state().terminal).toBe(true)
  })

  it('ignores a terminal event carrying a different run number', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        streamResponse([
          frame(event(1, 'task.completed', 1)),
          frame(event(2, 'agent.step', 2)),
          frame(event(3, 'task.completed', 2)),
        ]),
      )
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1', true, 2))
    await flush()
    expect(state().events.map((e) => e.seq)).toEqual([1, 2, 3])
    expect(state().events.filter((e) => e.type === 'task.completed')[0].run).toBe(1)
    expect(state().terminal).toBe(true)
    // The stale run-1 terminal event must not close the reader before run 2's events.
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('useSSE spec compliance', () => {
  it('joins multi-line data: fields with newlines before parsing', async () => {
    const json = JSON.stringify(event(1, 'task.completed'))
    const split = json.indexOf(',', Math.floor(json.length / 2)) + 1
    const multiline = `data: ${json.slice(0, split)}\ndata: ${json.slice(split)}\n\n`
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamResponse([multiline])))
    renderHook(() => useSSE('t1'))
    await flush()
    expect(state().events.map((e) => e.seq)).toEqual([1])
    expect(state().terminal).toBe(true)
  })

  it('handles CRLF frames, comments and event/id fields', async () => {
    const crlf = `: ping\r\nevent: agent.step\r\nid: 1\r\ndata: ${JSON.stringify(event(1))}\r\n\r\n`
    const terminal = `event: task.completed\r\nid: 2\r\ndata: ${JSON.stringify(event(2, 'task.completed'))}\r\n\r\n`
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamResponse([crlf, terminal])))
    renderHook(() => useSSE('t1'))
    await flush()
    expect(state().events.map((e) => e.seq)).toEqual([1, 2])
    expect(state().connection).toBe('closed')
  })

  it('reassembles frames split across arbitrary chunk boundaries', async () => {
    const full = frame(event(1)) + frame(event(2, 'task.completed'))
    const chunks = [full.slice(0, 7), full.slice(7, 40), full.slice(40)]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamResponse(chunks)))
    renderHook(() => useSSE('t1'))
    await flush()
    expect(state().events.map((e) => e.seq)).toEqual([1, 2])
    expect(state().terminal).toBe(true)
  })

  it('logs and skips unparseable events without dropping the stream', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          streamResponse(['data: {not json\n\n', frame(event(2, 'task.completed'))]),
        ),
    )
    renderHook(() => useSSE('t1'))
    await flush()
    expect(warn).toHaveBeenCalled()
    expect(state().events.map((e) => e.seq)).toEqual([2])
    expect(state().terminal).toBe(true)
    warn.mockRestore()
  })

  it('cancels the reader once a terminal event arrives', async () => {
    const response = streamResponse([frame(event(1, 'task.completed'))])
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response))
    renderHook(() => useSSE('t1'))
    await flush()
    expect(response.cancel).toHaveBeenCalledTimes(1)
    expect(state().connection).toBe('closed')
  })

  it('surfaces connection errors in the store and clears them on recovery', async () => {
    vi.useFakeTimers()
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(streamResponse([], 503))
      .mockResolvedValueOnce(streamResponse([frame(event(1, 'task.completed'))]))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(state().error).toBe('SSE 503')
    expect(state().connection).toBe('reconnecting')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000)
    })
    await flush()
    expect(state().error).toBeNull()
    expect(state().connection).toBe('closed')
  })

  it('honors a server retry: field as the backoff base', async () => {
    vi.useFakeTimers()
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(streamResponse(['retry: 2000\n\n']))
      .mockResolvedValueOnce(streamResponse([frame(event(1, 'task.completed'))]))
    vi.stubGlobal('fetch', fetchMock)
    renderHook(() => useSSE('t1'))
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1999)
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    await flush()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(state().terminal).toBe(true)
  })
})
