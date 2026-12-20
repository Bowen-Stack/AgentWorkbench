import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

/**
 * exit gate: 0 serious/critical axe violations on the core screens.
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
  egress_blocked: 0,
  approvals: 0,
  per_agent: {},
  latencies: [],
  recent: [],
  uptime_s: 0,
  budget_tokens: 200_000,
  max_steps: 20,
  concurrency: 2,
  llm: { calls: 0, tokens: 0, avg_ms: 0, max_ms: 0, recent: [] },
  cost_per_1k_tokens: 0,
  cost_estimate: 0,
}

const TASKS = [
  {
    id: 'a1b2c3d4e5f6',
    title: '调研 2026 年 LLM Agent 框架趋势',
    goal: '调研框架趋势',
    mode: 'research',
    status: 'completed',
    quality_status: 'passed',
    created_at: TS,
    updated_at: TS,
  },
  {
    id: 'f6e5d4c3b2a1',
    title: '分析基准测试数据',
    goal: '分析数据',
    mode: 'run',
    status: 'running',
    quality_status: 'not_evaluated',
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
  mock_llm: true,
  browser_mode: 'fake',
  sandbox_mode: 'local',
}

const REPORT_RESULT = {
  task_id: 'a1b2c3d4e5f6',
  status: 'completed',
  quality_status: 'passed',
  markdown: '# 研究结论\n\n这是最终报告正文。',
  review: { rounds: 1, approved: true, comments: '引用核对通过' },
  results: [
    {
      subtask_id: 's1',
      agent: 'researcher',
      summary: '摘要',
      content: '正文',
      citations: [{ url: 'https://example.com/source', excerpt: '来源摘录', verified: true }],
      artifacts: [],
    },
  ],
  artifacts: ['report/v1.md'],
}

function rawFrame(seq: number, type: string, agent: string | null, payload: object, ts = TS) {
  const data = JSON.stringify({
    id: `e${seq}`,
    task_id: 'a1b2c3d4e5f6',
    type,
    agent,
    payload,
    seq,
    ts,
  })
  return `event: ${type}\nid: ${seq}\ndata: ${data}\n\n`
}

function sseFrame(seq: number, type: string, agent: string | null): string {
  return rawFrame(seq, type, agent, type === 'agent.step' ? { step: seq, content: '检索完成' } : {})
}

// Entrance animations blend text opacity while running; scan in the app's
// reduced-motion mode (CSS forces final opacity) to measure settled colors.
test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
})

async function expectNoSeriousViolations(page: Page, context: string): Promise<void> {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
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
  await page.route('**/api/v1/tasks?**', (route) => route.fulfill({ json: [] }))
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: EMPTY_STATS }))
  await page.goto('/')
  await expect(page.getByText('暂无遥测数据')).toBeVisible()
  await expectNoSeriousViolations(page, 'TaskList empty')
})

test('TaskList (populated + mock banner) has no serious/critical accessibility violations', async ({
  page,
}) => {
  await page.route('**/api/v1/tasks?**', (route) => route.fulfill({ json: TASKS }))
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: POPULATED_STATS }))
  await page.goto('/')
  await expect(page.getByText('调研 2026 年 LLM Agent 框架趋势').first()).toBeVisible()
  await expect(page.getByText('流程完成率')).toBeVisible()
  await expect(page.getByTestId('mock-mode-banner')).toBeVisible()
  await expectNoSeriousViolations(page, 'TaskList populated')
})

test('TaskDetail has no serious/critical accessibility violations', async ({ page }) => {
  const task = TASKS[0]
  await page.route('**/api/v1/tasks/a1b2c3d4e5f6', (route) => route.fulfill({ json: task }))
  await page.route(/\/api\/v1\/tasks\/a1b2c3d4e5f6\/events(\?.*)?$/, (route) =>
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

test('TaskDetail approval banner has no serious/critical accessibility violations', async ({
  page,
}) => {
  const task = { ...TASKS[0], status: 'running', quality_status: 'not_evaluated' }
  await page.route('**/api/v1/tasks/a1b2c3d4e5f6', (route) => route.fulfill({ json: task }))
  await page.route(/\/api\/v1\/tasks\/a1b2c3d4e5f6\/events(\?.*)?$/, (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body:
        rawFrame(1, 'agent.started', 'coder', {}) +
        rawFrame(
          2,
          'approval.required',
          'coder',
          {
            approval_id: 'ap1',
            tool_call_id: 'c1',
            name: 'sandbox.run_python',
            risk_level: 'high',
            arguments: { code: 'print(1)' },
            timeout_s: 300,
          },
          new Date().toISOString(),
        ),
    }),
  )
  await page.goto('/task/a1b2c3d4e5f6')
  await expect(page.getByTestId('approval-banner')).toBeVisible()
  await expect(page.getByRole('button', { name: '前往审批' })).toBeVisible()
  await expect(page.getByRole('region', { name: /待审批操作/ })).toBeVisible()
  await expectNoSeriousViolations(page, 'TaskDetail approval')
})

test('Report page has no serious/critical accessibility violations', async ({ page }) => {
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: POPULATED_STATS }))
  await page.route('**/api/v1/tasks/a1b2c3d4e5f6', (route) => route.fulfill({ json: TASKS[0] }))
  await page.route('**/api/v1/tasks/a1b2c3d4e5f6/report', (route) =>
    route.fulfill({ json: { task_id: 'a1b2c3d4e5f6', markdown: REPORT_RESULT.markdown } }),
  )
  await page.route('**/api/v1/tasks/a1b2c3d4e5f6/result', (route) =>
    route.fulfill({ json: REPORT_RESULT }),
  )
  await page.goto('/task/a1b2c3d4e5f6/report')
  await expect(page.getByRole('heading', { name: '研究结论报告' })).toBeVisible()
  await expect(page.getByText('引用列表（1）')).toBeVisible()
  await expect(page.getByTestId('mock-mode-banner')).toBeVisible()
  await expectNoSeriousViolations(page, 'Report')
})

test('mobile navigation is accessible and has no serious/critical violations', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/v1/tasks?**', (route) => route.fulfill({ json: TASKS }))
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: POPULATED_STATS }))
  await page.goto('/')
  await page.getByRole('button', { name: '打开导航菜单' }).click()
  await expect(page.getByRole('navigation', { name: '移动导航' })).toBeVisible()
  await expectNoSeriousViolations(page, 'TaskList mobile nav')
})

test('Memories page has no serious/critical accessibility violations', async ({ page }) => {
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: POPULATED_STATS }))
  await page.route('**/api/v1/memories', (route) =>
    route.fulfill({
      json: [
        {
          id: 'm1',
          content: '多 Agent 框架调研结论：仅评审通过的任务会写入长期记忆。',
          task_id: 'a1b2c3d4e5f6',
          agent: 'supervisor',
          tags: ['task_conclusion'],
          created_at: TS,
        },
      ],
    }),
  )
  await page.goto('/memories')
  await expect(page.getByRole('heading', { name: '长期记忆' })).toBeVisible()
  await expect(
    page.getByText('多 Agent 框架调研结论：仅评审通过的任务会写入长期记忆。'),
  ).toBeVisible()
  await expectNoSeriousViolations(page, 'Memories')
})

test('Agents page has no serious/critical accessibility violations', async ({ page }) => {
  const AGENTS = { presets: [], custom: [] }
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: POPULATED_STATS }))
  await page.route('**/api/v1/agents', (route) => route.fulfill({ json: AGENTS }))
  await page.route('**/api/v1/agents/tools', (route) => route.fulfill({ json: [] }))
  await page.route('**/api/v1/agents/runtime', (route) =>
    route.fulfill({
      json: { provider: 'openai', model: 'gpt-4o-mini', providers: ['openai'], mock_mode: true },
    }),
  )
  await page.goto('/agents')
  await expect(page.getByRole('heading', { name: 'Agent 管理' })).toBeVisible()
  await expect(page.getByText('还没有自定义 Agent')).toBeVisible()
  await expectNoSeriousViolations(page, 'Agents')
})
