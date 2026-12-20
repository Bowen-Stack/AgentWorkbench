import { expect, test } from '@playwright/test'

const TS = '2026-12-20T10:00:00Z'
const TASK_ID = 'a1b2c3d4e5f6'

const STATS = {
  tasks: 1,
  completed: 1,
  running: 0,
  failed: 0,
  tokens: 100,
  steps: 2,
  events: 4,
  tool_calls: 1,
  injections: 0,
  egress_blocked: 0,
  approvals: 0,
  per_agent: {},
  latencies: [],
  recent: [],
  uptime_s: 10,
  budget_tokens: 200_000,
  max_steps: 20,
  concurrency: 2,
  llm: { calls: 1, tokens: 100, avg_ms: 10, max_ms: 10, recent: [] },
  cost_per_1k_tokens: 0,
  cost_estimate: 0,
  mock_llm: false,
  browser_mode: 'playwright',
  sandbox_mode: 'docker',
  approval_timeout_s: 300,
}

const TASK = {
  id: TASK_ID,
  title: '超长任务标题 '.repeat(30),
  goal: '调研目标',
  mode: 'research',
  status: 'completed',
  quality_status: 'passed',
  run: 1,
  error_retryable: false,
  created_at: TS,
  updated_at: TS,
}

function rawFrame(seq: number, type: string, agent: string | null, payload: object): string {
  const data = JSON.stringify({
    id: `e${seq}`,
    task_id: TASK_ID,
    type,
    agent,
    payload,
    seq,
    run: 1,
    ts: TS,
  })
  return `event: ${type}\nid: ${seq}\ndata: ${data}\n\n`
}

test('task detail does not overflow horizontally on a narrow phone viewport', async ({ page }) => {
  const longText = '超长内容-'.repeat(240)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: STATS }))
  await page.route(`**/api/v1/tasks/${TASK_ID}`, (route) => route.fulfill({ json: TASK }))
  await page.route(/\/api\/v1\/tasks\/a1b2c3d4e5f6\/events(\?.*)?$/, (route) =>
    route.fulfill({
      contentType: 'text/event-stream',
      body:
        rawFrame(1, 'agent.started', 'supervisor', {}) +
        rawFrame(2, 'agent.step', 'supervisor', {
          step: 1,
          tokens_used: 10,
          content: longText,
          tool_calls: [],
        }) +
        rawFrame(3, 'tool.called', 'researcher', {
          tool_call_id: 'c1',
          name: 'browser.fetch_page',
          arguments: { url: `https://example.com/${longText}` },
        }) +
        rawFrame(4, 'tool.result', 'researcher', {
          tool_call_id: 'c1',
          name: 'browser.fetch_page',
          result: longText,
          duration_ms: 12,
        }) +
        rawFrame(5, 'task.completed', null, { output: longText }),
    }),
  )
  await page.goto(`/task/${TASK_ID}`)
  await expect(page.getByText('任务完成')).toBeVisible()
  await expect(page.getByText('成本遥测')).toBeVisible()
  await page.waitForTimeout(300)
  const result = await page.evaluate(() => {
    const width = window.innerWidth
    const offenders: string[] = []
    for (const element of Array.from(document.querySelectorAll('main *'))) {
      const rect = element.getBoundingClientRect()
      if (rect.width > 0 && rect.right > width + 1) {
        offenders.push(`${element.tagName}.${String(element.className).slice(0, 80)}`)
      }
    }
    return {
      overflow: document.documentElement.scrollWidth - width,
      offenders: offenders.slice(0, 10),
    }
  })
  expect(result.offenders).toEqual([])
  expect(result.overflow).toBeLessThanOrEqual(1)
})

test('home shows runtime degradation warnings for local sandbox', async ({ page }) => {
  await page.route('**/api/v1/tasks?**', (route) => route.fulfill({ json: [] }))
  await page.route('**/api/v1/stats', (route) =>
    route.fulfill({
      json: {
        ...STATS,
        sandbox_mode: 'local',
        degradations: [
          { code: 'local_sandbox', message: '沙箱降级：本地模式运行，没有网络与文件系统隔离。' },
        ],
      },
    }),
  )
  await page.goto('/')
  const banner = page.getByTestId('runtime-warning-banner')
  await expect(banner).toBeVisible()
  await expect(banner).toContainText('沙箱降级')
})

test('memories page lists and clears memories', async ({ page }) => {
  let memories = [
    {
      id: 'm1',
      content: '多 Agent 框架调研结论',
      task_id: TASK_ID,
      agent: 'supervisor',
      tags: ['task_conclusion'],
      created_at: TS,
    },
  ]
  await page.route('**/api/v1/stats', (route) => route.fulfill({ json: STATS }))
  await page.route('**/api/v1/memories**', async (route) => {
    if (route.request().method() === 'DELETE') {
      memories = []
      await route.fulfill({ json: { status: 'cleared', deleted: 1 } })
      return
    }
    await route.fulfill({ json: memories })
  })
  await page.goto('/memories')
  await expect(page.getByRole('heading', { name: '长期记忆' })).toBeVisible()
  await expect(page.getByText('多 Agent 框架调研结论')).toBeVisible()
  await page.getByRole('button', { name: '清空全部记忆' }).click()
  await page.getByRole('button', { name: '确认清空全部' }).click()
  await expect(page.getByText('暂无长期记忆')).toBeVisible()
})
