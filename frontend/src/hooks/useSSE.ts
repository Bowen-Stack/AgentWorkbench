import { useEffect } from 'react'
import type { AgentEvent } from '../lib/types'
import { isTerminal } from '../lib/types'
import { useStreamStore } from '../stores/streamStore'

export function useSSE(taskId: string | undefined): void {
  const reset = useStreamStore((s) => s.reset)

  useEffect(() => {
    if (!taskId) return
    reset()
    const controller = new AbortController()
    let cancelled = false
    let attempt = 0
    let timer: number | undefined

    async function connect(): Promise<void> {
      const store = useStreamStore.getState()
      if (store.terminal) {
        store.setConnection('closed')
        return
      }
      store.setConnection(attempt === 0 ? 'connecting' : 'reconnecting')
      try {
        const headers: Record<string, string> = {}
        if (store.lastSeq > 0) headers['Last-Event-ID'] = String(store.lastSeq)
        const response = await fetch(`/api/v1/tasks/${taskId}/events`, {
          headers,
          signal: controller.signal,
        })
        if (!response.ok || !response.body) throw new Error(`SSE ${response.status}`)
        useStreamStore.getState().setConnection('open')
        attempt = 0

        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        let dataLines: string[] = []
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          buffer += decoder.decode(value, { stream: true })
          let index: number
          while ((index = buffer.indexOf('\n')) >= 0) {
            const line = buffer.slice(0, index).replace(/\r$/, '')
            buffer = buffer.slice(index + 1)
            if (line.startsWith('data:')) {
              dataLines.push(line.slice(5).trim())
            } else if (line === '' && dataLines.length > 0) {
              const event = JSON.parse(dataLines.join('')) as AgentEvent
              dataLines = []
              useStreamStore.getState().append([event])
              if (isTerminal(event.type)) {
                useStreamStore.getState().setConnection('closed')
                return
              }
            }
          }
        }
        throw new Error('stream ended without terminal event')
      } catch {
        if (cancelled || controller.signal.aborted) return
        const store = useStreamStore.getState()
        if (store.terminal) {
          store.setConnection('closed')
          return
        }
        attempt += 1
        const delay = Math.min(30_000, 1000 * 2 ** (attempt - 1))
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
  }, [taskId, reset])
}
