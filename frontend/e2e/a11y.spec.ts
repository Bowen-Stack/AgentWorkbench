import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

/**
 * P2 exit gate: 0 serious/critical axe violations on the core screens.
 * API responses are mocked at the network layer so the scans are deterministic
 * (empty vs populated) and do not depend on backend state left by other specs.
 */

const TS = '2026-11-26T10:00:00Z'

const EMPTY_STATS = {
  tasks: 0,
  completed: 0,
  running: 0,
  failed: 0,
  tokens: 0,
  steps: 0,
  events: 0,
  tool_calls: 0,
  injections: 0,
  approvals: 0,
  per_agent: {},
  latencies: [],
  recent: [],
  uptime_s: 0,
  budget_tokens: 200_000,
  max_steps: 20,
  concurrency: 2,
}

const TASKS = [
  {
    id: 'a1b2c3d4e5f6',
    title: '调研 2026 年 LLM Agent 框架趋势',
    goal: '调研框架趋势',
    mode: 'research',
    status: 'completed',
    created_at: TS,
    updated_at: TS,
  },
  {
    id: 'f6e5d4c3b2a1',
    title: '分析基准测试数据',
    goal: '分析数据',
    mode: 'run',
    status: 'running',
    created_at: TS,
    updated_at: TS,
  },
]

const POPULATED_STATS = {
  ...EMPTY_STATS,
  tasks: 2,
  completed: 1,
  running: 1,
  tokens: 12_345,
  steps: 42,
  events: 120,
  tool_calls: 10,
  injections: 1,
  approvals: 2,
  per_agent: {
    supervisor: { steps: 8, tools: 3, done: 1 },
    researcher: { steps: 20, tools: 5, done: 1 },
    coder: { steps: 10, tools: 2, done: 0 },
    reviewer: { steps: 4, tools: 0, done: 1 },
  },
  latencies: [
    { name: 'web.search', ms: 120 },
    { name: 'web.fetch', ms: 260 },
    { name: 'sandbox.run_python', ms: 480 },
    { name: 'builtin.write_report', ms: 90 },
  ],
  recent: [
    { task_id: 'a1b2c3d4e5f6', type: 'agent.step', agent: 'researcher', seq: 5, ts: TS },
    { task_id: 'f6e5d4c3b2a1', type: 'tool.called', agent: 'coder', seq: 3, ts: TS },
  ],
  uptime_s: 120,
}

function sseFrame(seq: number, type: string, agent: string | null): string {
  const data = JSON.stringify({
    id: `e${seq}`,
    task_id: 'a1b2c3d4e5f6',
    type,
    agent,
    payload: type === 'agent.step' ? { step: seq, content: '检索完成' } : {},
    seq,
    ts: TS,
  })
  return `event: ${type}\nid: ${seq}\ndata: ${data}\n\n`
}

// Entrance animations blend text opacity while running; scan in the app's
// reduced-motion mode (CSS forces final opacity) to measure settled colors.
test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
})

async function expectNoSeriousViolations(page: Page, context: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze()
  const blocking = results.violations.filter(
    (v) => v.impact === 'serious' || v.impact === 'critical',
  )
  const summary = blocking.map((v) => ({
    id: v.id,
    impact: v.impact,
    help: v.help,
    nodes: v.nodes.map((n) => ({ target: n.target, failure: n.failureSummary })),
  }))
  expect(summary, `axe serious/critical violations on ${context}`).toEqual([])
}

test('TaskList (empty) has no serious/critical accessibility violations', async ({ page }) => {
  await page.route(/\/api\/v1\/tasks(?:\?.*)?$/, (route) => route.fulfill({ json: [] }))
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: EMPTY_STATS }))
  await page.goto('/')
  await expect(page.getByText('暂无遥测数据')).toBeVisible()
  await expectNoSeriousViolations(page, 'TaskList empty')
})

test('TaskList (populated) has no serious/critical accessibility violations', async ({ page }) => {
  await page.route(/\/api\/v1\/tasks(?:\?.*)?$/, (route) => route.fulfill({ json: TASKS }))
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: POPULATED_STATS }))
  await page.goto('/')
  await expect(page.getByText('调研 2026 年 LLM Agent 框架趋势').first()).toBeVisible()
  await expect(page.getByText('任务成功率')).toBeVisible()
  await expectNoSeriousViolations(page, 'TaskList populated')
})

test('TaskDetail has no serious/critical accessibility violations', async ({ page }) => {
  const task = TASKS[0]
  await page.route('**/api/v1/tasks/a1b2c3d4e5f6', (route) => route.fulfill({ json: task }))
  await page.route('**/api/v1/tasks/a1b2c3d4e5f6/events', (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body:
        sseFrame(1, 'agent.started', 'supervisor') +
        sseFrame(2, 'agent.step', 'researcher') +
        sseFrame(3, 'tool.called', 'coder') +
        sseFrame(4, 'task.completed', null),
    }),
  )
  await page.goto('/task/a1b2c3d4e5f6')
  await expect(page.getByText('任务完成')).toBeVisible()
  // Let the lazy chart panels settle before scanning.
  await expect(page.getByText('成本遥测')).toBeVisible()
  await page.waitForTimeout(500)
  await expectNoSeriousViolations(page, 'TaskDetail')
})
