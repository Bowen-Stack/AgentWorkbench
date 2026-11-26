import { create } from 'zustand'
import type { AgentEvent } from '../lib/types'
import { isTerminal } from '../lib/types'

export type ConnectionState = 'connecting' | 'open' | 'reconnecting' | 'closed'

interface StreamState {
  connection: ConnectionState
  events: AgentEvent[]
  lastSeq: number
  terminal: boolean
  /** FE-08: last connection error, surfaced in the UI while reconnecting. */
  error: string | null
  setConnection: (state: ConnectionState) => void
  setError: (error: string | null) => void
  append: (incoming: AgentEvent[]) => void
  reset: () => void
}

export const useStreamStore = create<StreamState>((set) => ({
  connection: 'connecting',
  events: [],
  lastSeq: 0,
  terminal: false,
  error: null,
  setConnection: (connection) => set({ connection }),
  setError: (error) => set({ error }),
  append: (incoming) =>
    set((state) => {
      const known = new Set(state.events.map((e) => e.seq))
      const fresh = incoming.filter((e) => e.seq > state.lastSeq && !known.has(e.seq))
      if (fresh.length === 0) return state
      const events = [...state.events, ...fresh].sort((a, b) => a.seq - b.seq)
      const lastSeq = events[events.length - 1].seq
      return {
        events,
        lastSeq,
        terminal: state.terminal || fresh.some((e) => isTerminal(e.type)),
      }
    }),
  reset: () =>
    set({ connection: 'connecting', events: [], lastSeq: 0, terminal: false, error: null }),
}))
