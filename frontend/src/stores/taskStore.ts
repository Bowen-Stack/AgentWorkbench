import { create } from 'zustand'
import type { Task } from '../lib/types'

interface TaskState {
  task: Task | null
  setTask: (task: Task | null) => void
}

export const useTaskStore = create<TaskState>((set) => ({
  task: null,
  setTask: (task) => set({ task }),
}))
