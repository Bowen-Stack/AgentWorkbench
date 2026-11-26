import { beforeEach, describe, expect, it } from 'vitest'
import type { Task } from '../lib/types'
import { useTaskStore } from './taskStore'

const task: Task = {
  id: 't1',
  title: 'demo',
  goal: 'research something',
  mode: 'research',
  status: 'pending',
  created_at: '2026-11-26T00:00:00Z',
  updated_at: '2026-11-26T00:00:00Z',
}

beforeEach(() => {
  useTaskStore.getState().setTask(null)
})

describe('taskStore', () => {
  it('starts empty', () => {
    expect(useTaskStore.getState().task).toBeNull()
  })

  it('stores the active task', () => {
    useTaskStore.getState().setTask(task)
    expect(useTaskStore.getState().task).toEqual(task)
  })

  it('clears the active task', () => {
    useTaskStore.getState().setTask(task)
    useTaskStore.getState().setTask(null)
    expect(useTaskStore.getState().task).toBeNull()
  })
})
