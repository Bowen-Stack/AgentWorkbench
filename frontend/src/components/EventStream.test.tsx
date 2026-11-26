import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import type { AgentEvent } from '../lib/types'
import { EventStream } from './EventStream'

function approvalEvent(overrides: Partial<AgentEvent['payload']> = {}): AgentEvent {
  return {
    id: 'e1',
    task_id: 't1',
    type: 'approval.required',
    agent: 'coder',
    seq: 1,
    ts: '2026-11-26T00:00:00Z',
    payload: {
      approval_id: 'a1',
      tool_call_id: 'c1',
      name: 'sandbox.run_python',
      risk_level: 'high',
      arguments: { task_id: 'f'.repeat(32), code: 'import os; print(os.environ)' },
      ...overrides,
    },
  }
}

describe('ApprovalBar (SEC-04)', () => {
  it('renders risk level and full arguments instead of blind signing', () => {
    render(<EventStream taskId="t1" events={[approvalEvent()]} />)
    expect(screen.getByTestId('approval-arguments')).toHaveTextContent(
      'import os; print(os.environ)',
    )
    expect(screen.getByText(/risk=high/)).toBeInTheDocument()
  })

  it('requires a second confirm for sandbox.run_python before approving', async () => {
    const spy = vi.spyOn(api, 'approve').mockResolvedValue({ status: 'ok' })
    render(<EventStream taskId="t1" events={[approvalEvent()]} />)
    fireEvent.click(screen.getByRole('button', { name: 'APPROVE' }))
    expect(spy).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'CONFIRM APPROVE' }))
    await waitFor(() => expect(spy).toHaveBeenCalledWith('t1', 'a1', 'approve'))
    spy.mockRestore()
  })

  it('rejects without a second confirm', async () => {
    const spy = vi.spyOn(api, 'approve').mockResolvedValue({ status: 'ok' })
    render(<EventStream taskId="t1" events={[approvalEvent()]} />)
    fireEvent.click(screen.getByRole('button', { name: 'REJECT' }))
    await waitFor(() => expect(spy).toHaveBeenCalledWith('t1', 'a1', 'reject'))
    spy.mockRestore()
  })

  it('surfaces API errors instead of an unhandled rejection', async () => {
    const spy = vi.spyOn(api, 'approve').mockRejectedValue(new Error('no matching approval'))
    render(<EventStream taskId="t1" events={[approvalEvent({ name: 'builtin.write_report' })]} />)
    fireEvent.click(screen.getByRole('button', { name: 'APPROVE' }))
    await waitFor(() =>
      expect(screen.getByText(/approve failed: no matching approval/)).toBeInTheDocument(),
    )
    spy.mockRestore()
  })

  it('hides the bar once approval.decided arrives', () => {
    const decided: AgentEvent = {
      id: 'e2',
      task_id: 't1',
      type: 'approval.decided',
      agent: 'coder',
      seq: 2,
      ts: '2026-11-26T00:00:01Z',
      payload: { approval_id: 'a1', decision: 'approved', operator: 'user' },
    }
    render(<EventStream taskId="t1" events={[approvalEvent(), decided]} />)
    expect(screen.queryByTestId('approval-arguments')).not.toBeInTheDocument()
  })
})
