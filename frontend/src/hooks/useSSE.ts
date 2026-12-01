import { useEffect } from 'react'
import { authHeaders } from '../lib/api'
import { SSEParser } from '../lib/sse'
import type { AgentEvent } from '../lib/types'
import { isTerminal } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'

/**
 * FE-08: spec-compliant SSE consumption (see lib/sse.ts). Parse failures are
 * logged and skipped instead of killing the stream; connection errors are
 * surfaced through streamStore.error and retried with exponential backoff;
 * the reader is cancelled once a terminal event arrives.
 */
export function useSSE(taskId: string | undefined): void {
  const reset = useStreamStore((s) => s.reset)
  const reconnectCounter = useStreamStore((s) => s.reconnectCounter)

  useEffect(() => {
    if (!taskId) return
    reset()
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
        const response = await fetch(`/api/v1/tasks/${taskId}/events`, {
          headers,
          signal: controller.signal,
        })
        if (!response.ok || !response.body) throw new Error(`SSE ${response.status}`)
        useStreamStore.getState().setConnection('open')
        useStreamStore.getState().setError(null)
        attempt = 0

        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let terminalSeen = false
        const parser = new SSEParser((message) => {
          let event: AgentEvent
          try {
            event = JSON.parse(message.data) as AgentEvent
          } catch (error) {
            console.warn('SSE: skipping unparseable event', error)
            return
          }
          useStreamStore.getState().append([event])
          if (isTerminal(event.type)) terminalSeen = true
        })
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          parser.feed(decoder.decode(value, { stream: true }))
          if (parser.retryMs !== undefined) retryBaseMs = parser.retryMs
          if (terminalSeen) {
            await reader.cancel()
            useStreamStore.getState().setConnection('closed')
            return
          }
        }
        parser.finish()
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
  }, [taskId, reset, reconnectCounter])
}
