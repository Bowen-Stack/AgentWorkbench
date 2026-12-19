import { create } from 'zustand'
import type { AgentEvent } from '../lib/types'
import { isTerminal } from '../lib/types'

export type ConnectionState = 'connecting' | 'open' | 'reconnecting' | 'closed'

/**
 * AW3-12: bound the in-memory event list so a long-running task cannot make
 * every append copy an ever-growing array. The UI only shows a recent window.
 */
export const MAX_STREAM_EVENTS = 2000

interface StreamState {
  connection: ConnectionState
  events: AgentEvent[]
  lastSeq: number
  terminal: boolean
  /** last connection error, surfaced in the UI while reconnecting. */
  error: string | null
  /** M9: set when a sequence gap is detected (server dropped events for a slow client). */
  gap: boolean
  /** incremented on resume to force useSSE effect re-run and reconnect. */
  reconnectCounter: number
  setConnection: (state: ConnectionState) => void
  setError: (error: string | null) => void
  append: (incoming: AgentEvent[]) => void
  reset: () => void
  incrementReconnect: () => void
}

export const useStreamStore = create<StreamState>((set) => ({
  connection: 'connecting',
  events: [],
  lastSeq: 0,
  terminal: false,
  error: null,
  gap: false,
  reconnectCounter: 0,
  setConnection: (connection) => set({ connection }),
  setError: (error) => set({ error }),
  append: (incoming) =>
    set((state) => {
      // M6: events are mostly in order; only sort the small incoming batch
      // (dedup by seq), then append to the already-sorted history.
      const fresh = incoming.filter((e) => e.seq > state.lastSeq).sort((a, b) => a.seq - b.seq)
      if (fresh.length === 0) return state
      // M9: a gap exists when any incoming seq skips ahead of the previous one
      const hasGap = fresh.some((e, i, arr) => {
        const prev = i === 0 ? state.lastSeq : arr[i - 1].seq
        return e.seq > prev + 1
      })
      const events = [...state.events, ...fresh]
      const capped =
        events.length > MAX_STREAM_EVENTS ? events.slice(events.length - MAX_STREAM_EVENTS) : events
      const lastSeq = fresh[fresh.length - 1].seq
      return {
        events: capped,
        lastSeq,
        gap: state.gap || hasGap,
        terminal: state.terminal || fresh.some((e) => isTerminal(e.type)),
      }
    }),
  reset: () =>
    set({
      connection: 'connecting',
      events: [],
      lastSeq: 0,
      terminal: false,
      error: null,
      gap: false,
    }),
  incrementReconnect: () =>
    set((state) => ({
      reconnectCounter: state.reconnectCounter + 1,
      terminal: false,
      connection: 'connecting',
      error: null,
    })),
}))
