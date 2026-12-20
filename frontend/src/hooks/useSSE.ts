import { useEffect } from 'react'
import { authHeaders } from '../lib/api'
import { SSEParser } from '../lib/sse'
import type { AgentEvent } from '../lib/types'
import { isTerminal, matchesRun } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'

/**
 * spec-compliant SSE consumption (see lib/sse.ts). Parse failures are
 * logged and skipped instead of killing the stream; connection errors are
 * surfaced through streamStore.error and retried with exponential backoff;
 * the reader is cancelled once a terminal event for the current run arrives.
 * Events parsed from one chunk are flushed to the store as a batch, and
 * auth/not-found responses stop the retry loop instead of hammering the
 * endpoint. `run` pins the subscription to the task's current run number
 * (`?run=N`) and prevents a stale terminal event from ending the stream.
 */
export function useSSE(taskId: string | undefined, enabled = true, run?: number | null): void {
  const reset = useStreamStore((s) => s.reset)
  const reconnectCounter = useStreamStore((s) => s.reconnectCounter)

  useEffect(() => {
    if (!taskId) return
    const currentRun = run ?? null
    reset(currentRun)
    if (!enabled) return
    const controller = new AbortController()
    let cancelled = false
    let attempt = 0
    let timer: number | undefined
    let retryBaseMs = 1000

    async function connect(): Promise<void> {
      const store = useStreamStore.getState()
      if (store.terminal) {
        store.setConnection('closed')
        return
      }
      store.setConnection(attempt === 0 ? 'connecting' : 'reconnecting')
      try {
        const headers: Record<string, string> = { ...authHeaders() }
        if (store.lastSeq > 0) headers['Last-Event-ID'] = String(store.lastSeq)
        const query = currentRun != null ? `?run=${encodeURIComponent(String(currentRun))}` : ''
        const response = await fetch(`/api/v1/tasks/${taskId}/events${query}`, {
          headers,
          signal: controller.signal,
        })
        if (response.status === 401 || response.status === 404) {
          store.setError(`SSE ${response.status}`)
          store.setConnection('closed')
          return
        }
        if (!response.ok || !response.body) throw new Error(`SSE ${response.status}`)
        useStreamStore.getState().setConnection('open')
        useStreamStore.getState().setError(null)
        attempt = 0

        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let terminalSeen = false
        const pending: AgentEvent[] = []
        let scheduled = false
        const flushPending = (): void => {
          scheduled = false
          if (pending.length === 0) return
          const batch = pending.splice(0, pending.length)
          useStreamStore.getState().append(batch)
        }
        const parser = new SSEParser((message) => {
          let event: AgentEvent
          try {
            event = JSON.parse(message.data) as AgentEvent
          } catch (error) {
            console.warn('SSE: skipping unparseable event', error)
            return
          }
          pending.push(event)
          if (isTerminal(event.type) && matchesRun(event.run, currentRun)) terminalSeen = true
          if (!scheduled) {
            scheduled = true
            queueMicrotask(flushPending)
          }
        })
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          parser.feed(decoder.decode(value, { stream: true }))
          if (parser.retryMs !== undefined) retryBaseMs = parser.retryMs
          if (terminalSeen) {
            flushPending()
            await reader.cancel()
            useStreamStore.getState().setConnection('closed')
            return
          }
        }
        parser.finish()
        flushPending()
        if (terminalSeen) {
          useStreamStore.getState().setConnection('closed')
          return
        }
        throw new Error('stream ended without terminal event')
      } catch (error) {
        if (cancelled || controller.signal.aborted) return
        const store = useStreamStore.getState()
        if (store.terminal) {
          store.setConnection('closed')
          return
        }
        const message = error instanceof Error ? error.message : String(error)
        console.warn('SSE connection error, will retry:', message)
        store.setError(message)
        attempt += 1
        const delay = Math.min(30_000, retryBaseMs * 2 ** (attempt - 1))
        store.setConnection('reconnecting')
        timer = window.setTimeout(connect, delay)
      }
    }

    void connect()
    return () => {
      cancelled = true
      controller.abort()
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [taskId, reset, reconnectCounter, enabled, run])
}
