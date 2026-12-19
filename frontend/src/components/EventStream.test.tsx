import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { api } from '../lib/api'
import { buildEventIndex } from '../lib/eventIndex'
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

describe('ApprovalBar', () => {
  it('renders risk level and full arguments instead of blind signing', () => {
    render(<EventStream taskId="t1" events={[approvalEvent()]} />)
    expect(screen.getByTestId('approval-arguments')).toHaveTextContent(
      'import os; print(os.environ)',
    )
    expect(screen.getByText(/risk=high/)).toBeInTheDocument()
  })

  it('shows the approval timeout reported by the backend', () => {
    render(<EventStream taskId="t1" events={[approvalEvent({ timeout_s: 45 })]} />)
    expect(screen.getByText(/超时 45s fail-closed 拒绝/)).toBeInTheDocument()
  })

  it('requires a second confirm for sandbox.run_python before approving', async () => {
    const spy = vi.spyOn(api, 'approve').mockResolvedValue({ status: 'ok' })
    render(<EventStream taskId="t1" events={[approvalEvent()]} />)
    fireEvent.click(screen.getByRole('button', { name: '批准' }))
    expect(spy).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认批准' }))
    await waitFor(() => expect(spy).toHaveBeenCalledWith('t1', 'a1', 'approve'))
    spy.mockRestore()
  })

  it('rejects without a second confirm', async () => {
    const spy = vi.spyOn(api, 'approve').mockResolvedValue({ status: 'ok' })
    render(<EventStream taskId="t1" events={[approvalEvent()]} />)
    fireEvent.click(screen.getByRole('button', { name: '拒绝' }))
    await waitFor(() => expect(spy).toHaveBeenCalledWith('t1', 'a1', 'reject'))
    spy.mockRestore()
  })

  it('surfaces API errors instead of an unhandled rejection', async () => {
    const spy = vi.spyOn(api, 'approve').mockRejectedValue(new Error('no matching approval'))
    render(<EventStream taskId="t1" events={[approvalEvent({ name: 'builtin.write_report' })]} />)
    fireEvent.click(screen.getByRole('button', { name: '批准' }))
    await waitFor(() =>
      expect(screen.getByText(/审批失败：no matching approval/)).toBeInTheDocument(),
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

function toolEvent(
  seq: number,
  type: 'tool.called' | 'tool.result' | 'tool.failed',
  callId: string,
  extra: Record<string, unknown> = {},
): AgentEvent {
  return {
    id: `e${seq}`,
    task_id: 't1',
    type,
    agent: 'coder',
    seq,
    ts: '2026-11-26T00:00:00Z',
    payload: { tool_call_id: callId, name: `tool.${callId}`, ...extra },
  }
}

describe('event index (FE-05)', () => {
  it('indexes outcomes by tool_call_id and approvals by max seq', () => {
    const events = [
      toolEvent(1, 'tool.called', 'c1'),
      toolEvent(2, 'tool.called', 'c2'),
      toolEvent(3, 'tool.result', 'c2', { result: 'B' }),
      toolEvent(4, 'tool.failed', 'c1', { error: 'A failed' }),
      approvalEvent(),
    ]
    const index = buildEventIndex(events)
    expect(index.outcomes.get('c1')?.seq).toBe(4)
    expect(index.outcomes.get('c2')?.seq).toBe(3)
    expect(index.approvalSeq.get('a1')).toBe(1)
  })

  it('matches each tool result to its call by id, not by position', () => {
    const events = [
      toolEvent(1, 'tool.called', 'c1'),
      toolEvent(2, 'tool.called', 'c2'),
      toolEvent(3, 'tool.result', 'c2', { result: 'RESULT-B' }),
      toolEvent(4, 'tool.result', 'c1', { result: 'RESULT-A' }),
    ]
    render(<EventStream taskId="t1" events={events} />)
    const cardA = screen.getByText('tool.c1').closest('.hud-panel')
    const cardB = screen.getByText('tool.c2').closest('.hud-panel')
    expect(cardA).toHaveTextContent('RESULT-A')
    expect(cardA).not.toHaveTextContent('RESULT-B')
    expect(cardB).toHaveTextContent('RESULT-B')
    expect(cardB).not.toHaveTextContent('RESULT-A')
  })

  it('hides the approval bar once the matching tool outcome arrives', () => {
    const events = [approvalEvent(), toolEvent(2, 'tool.failed', 'c1', { error: 'rejected' })]
    render(<EventStream taskId="t1" events={events} />)
    expect(screen.queryByTestId('approval-arguments')).not.toBeInTheDocument()
  })
})

describe('event stream windowing (FE-05)', () => {
  function stepEvents(count: number): AgentEvent[] {
    return Array.from({ length: count }, (_, i) => ({
      id: `e${i + 1}`,
      task_id: 't1',
      type: 'agent.step',
      agent: 'researcher',
      seq: i + 1,
      ts: '2026-11-26T00:00:00Z',
      payload: { step: i + 1, content: `msg-${i + 1}` },
    }))
  }

  it('caps long lists and expands earlier events on demand', () => {
    render(<EventStream taskId="t1" events={stepEvents(250)} />)
    expect(screen.queryByText('msg-1')).not.toBeInTheDocument()
    expect(screen.getByText('msg-250')).toBeInTheDocument()
    const button = screen.getByRole('button', { name: /显示更早 · 还有 50 条/ })
    fireEvent.click(button)
    expect(screen.getByText('msg-1')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /显示更早/ })).not.toBeInTheDocument()
  })

  it('renders short lists without a window button', () => {
    render(<EventStream taskId="t1" events={stepEvents(10)} />)
    expect(screen.getByText('msg-1')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /显示更早/ })).not.toBeInTheDocument()
  })
})

describe('token streaming (P3 §4)', () => {
  function streamEvent(seq: number, delta: string, done = false): AgentEvent {
    return {
      id: `s${seq}`,
      task_id: 't1',
      type: 'agent.stream',
      agent: 'supervisor',
      seq,
      ts: '2026-11-26T00:00:00Z',
      payload: { delta, tokens: 0, done },
    }
  }

  it('aggregates consecutive agent.stream deltas into one growing block', () => {
    const events = [
      streamEvent(1, '你'),
      streamEvent(2, '好'),
      streamEvent(3, '世'),
      streamEvent(4, '界'),
    ]
    render(<EventStream taskId="t1" events={events} />)
    expect(screen.getByText('你好世界')).toBeInTheDocument()
    expect(screen.getByText(/正在生成/)).toBeInTheDocument()
  })

  it('splits stream groups when a non-stream event interleaves', () => {
    const events = [
      streamEvent(1, '第一段'),
      {
        id: 'x',
        task_id: 't1',
        type: 'agent.step',
        agent: 'supervisor',
        seq: 2,
        ts: '2026-11-26T00:00:00Z',
        payload: { step: 1 },
      },
      streamEvent(3, '第二段'),
    ]
    render(<EventStream taskId="t1" events={events} />)
    expect(screen.getByText('第一段')).toBeInTheDocument()
    expect(screen.getByText('第二段')).toBeInTheDocument()
  })
})

describe('event presentation (AW-13 / AW3-12)', () => {
  it('shows Chinese event labels and keeps the raw event name as a tooltip', () => {
    const events = [
      {
        id: 'e1',
        task_id: 't1',
        type: 'agent.step',
        agent: 'researcher',
        seq: 1,
        ts: '2026-11-26T00:00:00Z',
        payload: { step: 1, content: '检索完成' },
      },
    ]
    render(<EventStream taskId="t1" events={events} />)
    const label = screen.getByText('模型思考')
    expect(label).toBeInTheDocument()
    expect(label.closest('[title="agent.step"]')).not.toBeNull()
  })

  it('shows failure reasons and token budget overrun details', () => {
    const events: AgentEvent[] = [
      {
        id: 'e1',
        task_id: 't1',
        type: 'budget.exceeded',
        agent: 'supervisor',
        seq: 1,
        ts: '2026-11-26T00:00:00Z',
        payload: { tokens_used: 15000, budget_tokens: 10000 },
      },
      {
        id: 'e2',
        task_id: 't1',
        type: 'agent.failed',
        agent: 'coder',
        seq: 2,
        ts: '2026-11-26T00:00:01Z',
        payload: { error: 'sandbox crashed' },
      },
      {
        id: 'e3',
        task_id: 't1',
        type: 'task.failed',
        agent: null,
        seq: 3,
        ts: '2026-11-26T00:00:02Z',
        payload: { error: 'budget exceeded' },
      },
    ]
    render(<EventStream taskId="t1" events={events} />)
    expect(screen.getByText(/预算超限 · 已用 15000 \/ 上限 10000 tokens/)).toBeInTheDocument()
    expect(screen.getByText(/执行失败 · sandbox crashed/)).toBeInTheDocument()
    expect(screen.getByText(/任务失败 · budget exceeded/)).toBeInTheDocument()
  })

  it('keeps the accumulated streaming text visible after older events leave the window', () => {
    const events: AgentEvent[] = Array.from({ length: 250 }, (_, i) => ({
      id: `s${i + 1}`,
      task_id: 't1',
      type: 'agent.stream',
      agent: 'supervisor',
      seq: i + 1,
      ts: '2026-11-26T00:00:00Z',
      payload: { delta: 'x' },
    }))
    render(<EventStream taskId="t1" events={events} />)
    expect(screen.getByText('x'.repeat(250))).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /显示更早/ })).toBeInTheDocument()
  })

  it('pauses auto-scroll when the user scrolls up and offers a back-to-latest button', () => {
    const events: AgentEvent[] = Array.from({ length: 5 }, (_, i) => ({
      id: `e${i + 1}`,
      task_id: 't1',
      type: 'agent.step',
      agent: 'researcher',
      seq: i + 1,
      ts: '2026-11-26T00:00:00Z',
      payload: { step: i + 1, content: `msg-${i + 1}` },
    }))
    render(<EventStream taskId="t1" events={events} />)
    const stream = screen.getByTestId('event-stream')
    Object.defineProperty(stream, 'scrollHeight', { value: 1000, configurable: true })
    Object.defineProperty(stream, 'clientHeight', { value: 200, configurable: true })
    stream.scrollTop = 100
    fireEvent.scroll(stream)
    const button = screen.getByRole('button', { name: /回到最新/ })
    expect(button).toBeInTheDocument()
    fireEvent.click(button)
    expect(stream.scrollTop).toBe(1000)
    expect(screen.queryByRole('button', { name: /回到最新/ })).not.toBeInTheDocument()
  })

  it('supports keyboard access on the approval card (Escape cancels the armed state)', () => {
    render(<EventStream taskId="t1" events={[approvalEvent()]} />)
    const region = screen.getByRole('region', { name: /待审批操作/ })
    expect(region).toHaveAttribute('id', 'approval-a1')
    fireEvent.click(screen.getByRole('button', { name: '批准' }))
    expect(screen.getByRole('button', { name: '确认批准' })).toBeInTheDocument()
    fireEvent.keyDown(region, { key: 'Escape' })
    expect(screen.getByRole('button', { name: '批准' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '确认批准' })).not.toBeInTheDocument()
  })
})
